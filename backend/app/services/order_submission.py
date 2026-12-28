"""Single-use approval and committed dispatch."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.broker.etrade_placement import BoundPost, place_once
from app.broker.etrade_read import EtradeAccountCandidate, EtradeReadAdapter
from app.db.models import OrderIntent, OrderPreview, OrderTicket
from app.dependencies import AppRuntime
from app.schemas import OrderApproval
from app.services.errors import AppError
from app.services.order_intent import check_order_account, claim_dispatch, record_receipt


def _invalid(message: str) -> AppError:
    return AppError("order_recheck_failed", message, status_code=409)


def place_approved(runtime: AppRuntime, leg_id: str, approval: OrderApproval) -> str | None:
    release = runtime.placement
    broker = runtime.broker
    if (
        not release
        or not isinstance(broker, EtradeReadAdapter)
        or not approval.confirm
        or release.leg_id != leg_id
    ):
        raise _invalid("This order is not approved for placement.")
    factory = runtime.session_factory
    with factory.begin() as session:
        row = session.execute(
            select(OrderTicket, OrderPreview)
            .join(OrderPreview)
            .where(
                OrderPreview.binding == approval.approval_token,
                OrderTicket.leg_id == leg_id,
                OrderTicket.run_id == release.run_id,
                OrderTicket.basket_revision == release.basket_revision,
            )
        ).one_or_none()
        if row is None:
            raise _invalid("Review the exact order again.")
        ticket, preview = row
        client_id, login = ticket.client_order_id, ticket.session_id
        check_order_account(session, ticket.account_key)
        if broker.preview_session_id() != login or runtime.placement is not release:
            raise _invalid("Placement stopped or login changed. Review again.")
        previous = session.get(OrderIntent, client_id)
        if previous is not None:
            if previous.request_id == str(approval.request_id):
                return previous.broker_order_id
            raise AppError(
                "order_already_submitted", "Already submitted. Check order status.", status_code=409
            )
        if session.scalar(
            select(OrderIntent).where(OrderIntent.request_id == str(approval.request_id))
        ):
            raise _invalid("This request ID belongs to another preview.")
        if not preview.expires_at or datetime.now(UTC) >= preview.expires_at:
            raise _invalid("Preview expired. Review again.")

    def authorized() -> str:
        if runtime.placement is not release or broker.preview_session_id() != login:
            raise _invalid("Placement stopped or login changed. Review again.")
        return login

    authorized()
    account = broker.placement_account(login)
    return submit_approved_order(
        factory,
        request_id=approval.request_id,
        client_order_id=client_id,
        approved_binding=approval.approval_token,
        account=account,
        authorized_session=authorized,
        post=partial(broker.post_placement, login, account.account_id_key),
    )


def submit_approved_order(
    factory: sessionmaker[Session],
    *,
    request_id: UUID,
    client_order_id: str,
    approved_binding: str,
    account: EtradeAccountCandidate,
    authorized_session: Callable[[], str],
    post: BoundPost,
) -> str | None:
    """Return a pending receipt ID, or None for possibly placed. Never resend.

    The caller must authenticate the individual action against the exact saved preview.
    authorized_session must reject disabled dispatch or logout; post must use that login.
    Only the committed winner obtains the exact server-side ticket, never a replay.
    """
    login = authorized_session()
    if not login or not account.is_brokerage or not account.account_id:
        raise AppError("order_not_authorized", "Check the managed account.", status_code=409)
    claim = claim_dispatch(
        factory,
        request_id=request_id,
        client_order_id=client_order_id,
        account_key=account.account_id_key,
        session_id=login,
        approved_binding=approved_binding,
    )
    if not claim.won:
        return claim.broker_order_id

    def abort(reason: str) -> None:
        logging.getLogger(__name__).warning(
            "Claimed client %s request %s: no POST sent (%s). Do not resubmit.",
            client_order_id,
            request_id,
            reason,
        )

    try:
        current_login = authorized_session()
    except AppError as exc:
        return abort(exc.code)
    if claim.review is None or claim.preview_id is None or claim.send_before is None:
        return abort("incomplete claim")
    if current_login != login:
        return abort("login changed")
    if datetime.now(UTC) >= claim.send_before:
        return abort("preview expired")
    receipt = place_once(
        post,
        account=account,
        account_key=account.account_id_key,
        review=claim.review,
        client_order_id=client_order_id,
        preview_id=claim.preview_id,
    )
    if receipt is None:
        return None
    try:
        with factory.begin() as session:
            session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
            record_receipt(
                session,
                account.account_id_key,
                client_order_id,
                receipt.broker_order_id,
                receipt.received_at,
            )
    except SQLAlchemyError, AppError:
        # The durable intent remains unresolved. Keep the authoritative ID for manual recovery.
        logging.getLogger(__name__).exception(
            "Could not save verified E*TRADE receipt for request %s: %r. Do not resubmit.",
            request_id,
            receipt,
        )
        return None
    return receipt.broker_order_id
