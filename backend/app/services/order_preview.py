"""Preview the exact saved order. Financial eligibility belongs to the owner."""

from datetime import UTC, datetime, timedelta
from time import monotonic

from sqlalchemy.orm import Session

from app.broker.etrade_preview import validate_equity_order
from app.broker.etrade_read import EtradeReadAdapter
from app.schemas import OrderPreviewResponse, OrderReviewInput
from app.services.errors import AppError
from app.services.optimizer_service import resolve_order
from app.services.order_intent import begin_preview, finish_preview


def request_preview(
    session: Session, broker: EtradeReadAdapter, leg_id: str, payload: OrderReviewInput
) -> tuple[OrderPreviewResponse, str]:
    login = broker.preview_session_id()
    with session.begin():
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        proposal = resolve_order(session, leg_id, payload)
        validate_equity_order(proposal.review)
        client_id = begin_preview(
            session, proposal.account_key, proposal.transition_id, proposal.review, login
        )

    start = datetime.now(UTC)
    tick = monotonic()
    preview_id, terms = broker.preview_order(
        proposal.review, client_id, proposal.account_key, login
    )
    observed = datetime.now(UTC)
    deadline = None
    blockers = []
    if terms.preview_time is None or terms.preview_time > observed:
        blockers.append("Broker preview time is unconfirmed. Request a fresh preview.")
    else:
        deadline = terms.preview_time + timedelta(minutes=3)
    result = OrderPreviewResponse(
        review=proposal.review,
        broker=terms,
        observed_at=observed,
        expires_at=deadline,
        blockers=blockers,
    )
    with session.begin():
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        session.expire_all()
        if (
            broker.preview_session_id() != login
            or resolve_order(session, leg_id, payload) != proposal
        ):
            raise AppError(
                "order_changed", "Order or login changed. Review again.", status_code=409
            )
        now = datetime.now(UTC)
        if (
            now < observed
            or observed < start
            or (
                deadline is not None
                and max(now, start + timedelta(seconds=monotonic() - tick)) >= deadline
            )
        ):
            raise AppError(
                "order_preview_expired", "Preview expired. Request a new preview.", status_code=409
            )
        binding = finish_preview(session, client_id, preview_id, result)
    return result, binding
