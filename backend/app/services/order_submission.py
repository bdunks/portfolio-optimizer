"""Unreleased dispatch boundary. No application caller or live transport."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.broker.etrade_placement import BoundPost, place_once
from app.broker.etrade_read import EtradeAccountCandidate
from app.schemas import OrderPreviewResponse
from app.services.errors import AppError
from app.services.order_commitments import Exposure
from app.services.order_intent import claim_dispatch, record_receipt


def submit_approved_order(
    factory: sessionmaker[Session],
    *,
    request_id: UUID,
    client_order_id: str,
    approved_binding: str,
    account: EtradeAccountCandidate,
    authorized_session: Callable[[], str],
    revalidate: Callable[[Session, OrderPreviewResponse], Exposure],
    post: BoundPost,
) -> str | None:
    """Return a pending receipt ID, or None for possibly placed. Never resend.

    The caller must authenticate the individual action and obtain fresh evidence first.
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
        margin=timedelta(seconds=10),
        revalidate=revalidate,
    )
    if not claim.won:
        return claim.broker_order_id
    try:
        current_login = authorized_session()
    except AppError:
        return None
    if (
        claim.review is None
        or claim.preview_id is None
        or claim.send_before is None
        or current_login != login
        or datetime.now(UTC) >= claim.send_before
    ):
        return None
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
