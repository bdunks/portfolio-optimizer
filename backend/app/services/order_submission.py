"""Single-use approval and committed dispatch."""

import logging
from dataclasses import asdict
from datetime import UTC, datetime
from functools import partial
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.broker.etrade_fields import EtradeAccountCandidate
from app.broker.etrade_placement import BoundPost, PlacementRejection, place_once
from app.broker.etrade_read import EtradeReadAdapter
from app.db.models import OrderIntent, OrderPreview, OrderTicket
from app.dependencies import AppRuntime
from app.schemas import OrderApproval
from app.services.errors import AppError
from app.services.order_intent import (
    check_order_account,
    claim_dispatch,
    placement_failed,
    record_receipt,
)


def _invalid(message: str) -> AppError:
    return AppError("order_recheck_failed", message, status_code=409)


def place_approved(runtime: AppRuntime, leg_id: str, approval: OrderApproval) -> str | None:
    broker = runtime.broker
    if not isinstance(broker, EtradeReadAdapter) or not approval.confirm:
        raise _invalid("This order is not approved for placement.")
    factory = runtime.session_factory
    with factory.begin() as session:
        row = session.execute(
            select(OrderTicket, OrderPreview)
            .join(OrderPreview)
            .where(
                OrderPreview.binding == approval.approval_token,
                OrderTicket.leg_id == leg_id,
            )
        ).one_or_none()
        if row is None:
            raise _invalid("Review the exact order again.")
        ticket, preview = row
        client_id, login = ticket.client_order_id, ticket.session_id
        check_order_account(session, ticket.account_key)
        previous = session.get(OrderIntent, client_id)
        if previous is not None:
            if previous.rejection is not None:
                raise placement_failed(previous.rejection)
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

    account = broker.placement_account(login)
    return submit_approved_order(
        factory,
        request_id=approval.request_id,
        client_order_id=client_id,
        approved_binding=approval.approval_token,
        account=account,
        session_id=login,
        post=partial(broker.post_placement, login, account.account_id_key),
    )


def submit_approved_order(
    factory: sessionmaker[Session],
    *,
    request_id: UUID,
    client_order_id: str,
    approved_binding: str,
    account: EtradeAccountCandidate,
    session_id: str,
    post: BoundPost,
) -> str | None:
    """Return a pending receipt ID, or None for possibly placed. Never resend.

    The caller must authenticate the individual action against the exact saved preview.
    The broker transport must sign with the login that produced the preview.
    Only the committed winner obtains the exact server-side ticket, never a replay.
    """
    if not account.is_brokerage or not account.account_id:
        raise AppError("order_not_authorized", "Check the managed account.", status_code=409)
    claim = claim_dispatch(
        factory,
        request_id=request_id,
        client_order_id=client_order_id,
        account_key=account.account_id_key,
        session_id=session_id,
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

    if claim.review is None or claim.preview_id is None or claim.send_before is None:
        return abort("incomplete claim")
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
            if isinstance(receipt, PlacementRejection):
                intent = session.get_one(OrderIntent, client_order_id)
                if intent.request_id != str(request_id) or intent.broker_order_id is not None:
                    raise _invalid("Placement evidence changed.")
                intent.rejection = asdict(receipt)
            else:
                record_receipt(
                    session,
                    account.account_id_key,
                    client_order_id,
                    receipt.broker_order_id,
                    receipt.received_at,
                )
    except SQLAlchemyError, AppError:
        # A failed commit cannot establish a release.
        logging.getLogger(__name__).exception(
            "Could not save E*TRADE outcome for request %s: %r. Do not resubmit.",
            request_id,
            receipt,
        )
        return None
    if isinstance(receipt, PlacementRejection):
        raise placement_failed(asdict(receipt))
    return receipt.broker_order_id
