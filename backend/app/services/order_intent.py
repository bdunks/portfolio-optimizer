"""Local order evidence and commitments. No broker I/O."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from secrets import token_hex
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    Account,
    ManagedTransition,
    OrderFillObservation,
    OrderIntent,
    OrderObservation,
    OrderPreview,
    OrderTicket,
    OrderTicketLot,
    RecommendationSelectedLot,
)
from app.domain.financial_inputs import lot_basis_per_share_fraction
from app.domain.portfolio_accounting import planning_mark_fraction_from_inputs
from app.schemas import (
    BrokerOrder,
    ObservedFill,
    OrderActivityResponse,
    OrderPreviewResponse,
    OrderReviewInput,
    OrderReviewResponse,
)
from app.services.errors import AppError
from app.services.optimizer_service import resolve_order


def _conflict() -> AppError:
    return AppError(
        "order_intent_conflict",
        "The order evidence is stale, conflicting or already used",
        status_code=409,
    )


def _digest(*facts: object) -> str:
    return sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()


def _review_digest(review: OrderReviewResponse) -> str:
    # The broker instruction is bound to the ticket but excluded from the public response.
    return _digest(review.model_dump(mode="json"), review.full_position_exit)


def check_order_account(session: Session, account_key: str) -> None:
    account = session.get(Account, 1)
    if (
        not account_key.strip()
        or account is None
        or account.source != "ETRADE"
        or account.broker_account_id_key != account_key
    ):
        raise _conflict()


def has_order_intent(
    session: Session, run_id: str, basket_revision: int, leg_id: str | None = None
) -> bool:
    query = (
        select(OrderTicket.client_order_id)
        .join(OrderIntent, OrderIntent.client_order_id == OrderTicket.client_order_id)
        .where(
            OrderIntent.rejection.is_(None),
            OrderTicket.run_id == run_id,
            OrderTicket.basket_revision == basket_revision,
        )
    )
    if leg_id is not None:
        query = query.where(OrderTicket.leg_id == leg_id)
    return session.scalar(query.limit(1)) is not None


def _check_available(session: Session, review: OrderReviewResponse) -> None:
    if has_order_intent(session, review.run_id, review.basket_revision, review.leg_id):
        raise _conflict()
    if (
        review.lots
        and session.scalar(
            select(OrderTicketLot.client_order_id)
            .join(OrderIntent, OrderTicketLot.client_order_id == OrderIntent.client_order_id)
            .where(
                OrderIntent.rejection.is_(None),
                OrderTicketLot.lot_id.in_([lot.lot_id for lot in review.lots]),
            )
            .limit(1)
        )
        is not None
    ):
        raise _conflict()


def begin_preview(
    session: Session,
    account_key: str,
    transition_id: str,
    review: OrderReviewResponse,
    session_id: str,
) -> str:
    """Persist the unique client ID and exact proposal before the caller commits and previews."""
    check_order_account(session, account_key)
    transition = session.get(ManagedTransition, 1)
    if (
        transition is None
        or transition.status != "active"
        or transition.transition_id != transition_id
        or not session_id.strip()
    ):
        raise _conflict()
    shares = Fraction(Decimal(review.shares))
    if (
        shares <= 0
        or (review.side == "SELL") != bool(review.lots)
        or len({lot.lot_id for lot in review.lots}) != len(review.lots)
        or any(not lot.lot_id.strip() or Decimal(lot.shares) <= 0 for lot in review.lots)
        or (review.lots and sum(Fraction(Decimal(lot.shares)) for lot in review.lots) != shares)
    ):
        raise _conflict()
    _check_available(session, review)
    client_order_id = token_hex(10)
    session.add(
        OrderTicket(
            client_order_id=client_order_id,
            account_key=account_key,
            transition_id=transition_id,
            transition_revision=transition.revision,
            session_id=session_id,
            review_digest=_review_digest(review),
            **review.model_dump(exclude={"lots"}),
        )
    )
    session.flush()
    session.add_all(
        OrderTicketLot(
            client_order_id=client_order_id, lot_id=lot.lot_id, shares=Decimal(lot.shares)
        )
        for lot in review.lots
    )
    session.flush()
    return client_order_id


def _binding(ticket: OrderTicket, preview_id: str, result: OrderPreviewResponse) -> str:
    return _digest(
        ticket.client_order_id,
        ticket.account_key,
        ticket.transition_id,
        ticket.transition_revision,
        ticket.session_id,
        preview_id,
        "MARKET",
        "REGULAR",
        "GOOD_FOR_DAY",
        result.review.full_position_exit,
        result.model_dump(mode="json"),
    )


def finish_preview(
    session: Session, client_order_id: str, preview_id: str, result: OrderPreviewResponse
) -> str:
    """Insert once, including blocked previews. Neither preview step reserves anything."""
    ticket = session.get(OrderTicket, client_order_id)
    if (
        ticket is None
        or not preview_id.strip()
        or ticket.review_digest != _review_digest(result.review)
        or session.get(OrderPreview, client_order_id) is not None
        or session.scalar(
            select(OrderPreview.client_order_id).where(OrderPreview.preview_id == preview_id)
        )
        is not None
    ):
        raise _conflict()
    _check_available(session, result.review)
    binding = _binding(ticket, preview_id, result)
    session.add(
        OrderPreview(
            client_order_id=client_order_id,
            preview_id=preview_id,
            observed_at=result.observed_at,
            expires_at=result.expires_at,
            evidence=result.model_dump(
                mode="json", exclude={"review", "observed_at", "expires_at"}
            ),
            binding=binding,
        )
    )
    session.flush()
    return binding


@dataclass(frozen=True)
class Claim:
    won: bool
    broker_order_id: str | None
    review: OrderReviewResponse | None = None
    preview_id: str | None = None
    send_before: datetime | None = None


def placement_failed(error: dict[str, int | str | None]) -> AppError:
    code = error.get("code")
    label = f"E*TRADE error {code}" if code is not None else "E*TRADE error"
    message = error.get("message")
    return AppError(
        "order_placement_rejected",
        f"{label}: {message}" if message else label,
        status_code=409,
        details={"Error": error},
    )


def claim_dispatch(
    factory: sessionmaker[Session],
    *,
    request_id: UUID,
    client_order_id: str,
    account_key: str,
    session_id: str,
    approved_binding: str,
) -> Claim:
    """Claim once under the write lock. Revalidate with previously fetched evidence only."""
    with factory.begin() as session:
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        check_order_account(session, account_key)
        ticket = session.get(OrderTicket, client_order_id)
        preview = session.get(OrderPreview, client_order_id)
        if (
            ticket is None
            or preview is None
            or ticket.account_key != account_key
            or ticket.session_id != session_id
            or preview.binding != approved_binding
        ):
            raise _conflict()
        consumed = session.get(OrderIntent, client_order_id)
        if consumed is not None and consumed.rejection is not None:
            raise placement_failed(consumed.rejection)
        previous = session.scalar(
            select(OrderIntent).where(OrderIntent.request_id == str(request_id))
        )
        if previous is not None:
            if previous.client_order_id != client_order_id:
                raise _conflict()
            return Claim(False, previous.broker_order_id)
        proposal = resolve_order(
            session,
            ticket.leg_id,
            OrderReviewInput(run_id=UUID(ticket.run_id), basket_revision=ticket.basket_revision),
        )
        _check_available(session, proposal.review)
        result = OrderPreviewResponse.model_validate(
            dict(
                preview.evidence,
                review=proposal.review,
                observed_at=preview.observed_at,
                expires_at=preview.expires_at,
            )
        )
        broker = result.broker
        if (
            proposal.transition_id != ticket.transition_id
            or proposal.transition_revision != ticket.transition_revision
            or _binding(ticket, preview.preview_id, result) != approved_binding
            or result.blockers
            or broker.blockers
            or broker.preview_time is None
            or preview.expires_at is None
        ):
            raise _conflict()
        send_before = min(preview.expires_at, broker.preview_time + timedelta(minutes=3))
        now = datetime.now(UTC)
        if not broker.preview_time <= preview.observed_at <= now:
            raise _conflict()
        if now >= send_before:
            raise AppError(
                "order_preview_expired", "Preview expired. Review again.", status_code=409
            )

        # Retain frozen bookkeeping for reconciliation, never test it against today's limits.
        positive = {"ST": Fraction(), "LT": Fraction()}
        debit = None
        if ticket.side == "BUY":
            debit = Decimal(
                broker.estimated_net_usd
                or broker.estimated_total_usd
                or broker.estimated_order_value_usd
                or result.review.estimated_notional_usd
            ).copy_abs()
        else:
            mark = (
                planning_mark_fraction_from_inputs(proposal.inputs, ticket.ticker)
                if proposal.inputs.uses_etrade_planning_marks
                else None
            )
            price = mark if mark is not None else Fraction(ticket.estimated_unit_price_usd)
            frozen = {
                lot.broker_lot_id: lot
                for lot in proposal.inputs.lots
                if lot.ticker == ticket.ticker
            }
            selected = {
                lot.broker_lot_id: lot
                for lot in session.scalars(
                    select(RecommendationSelectedLot).where(
                        RecommendationSelectedLot.leg_id == ticket.leg_id,
                        RecommendationSelectedLot.selected.is_(True),
                    )
                )
            }
            for lot in session.scalars(
                select(OrderTicketLot).where(OrderTicketLot.client_order_id == client_order_id)
            ):
                row = selected.pop(lot.lot_id, None)
                source = frozen.get(lot.lot_id)
                if (
                    row is None
                    or row.shares != lot.shares
                    or source is None
                    or lot.shares > source.shares
                ):
                    raise _conflict()
                basis = lot_basis_per_share_fraction(source) * Fraction(lot.shares)
                lot.acquired_date = source.acquired_date
                lot.adjusted_basis_usd = str(basis)
                gain = max(Fraction(), price * Fraction(lot.shares) - basis)
                lot.planned_term = row.st_lt_term
                lot.planned_positive_usd = str(gain)
                positive[row.st_lt_term] += gain
            if selected:
                raise _conflict()
        session.add(
            OrderIntent(
                client_order_id=client_order_id,
                request_id=str(request_id),
                claimed_at=now,
                buy_debit_usd=debit,
                gross_gain_hold_usd=str(positive["ST"] + positive["LT"]),
                positive_st_hold_usd=str(positive["ST"]),
                positive_lt_hold_usd=str(positive["LT"]),
                # No separate tax hold is assessed at dispatch (d-0124).
                tax_hold_usd="0",
            )
        )
        return Claim(True, None, result.review, preview.preview_id, send_before)


def record_receipt(
    session: Session,
    account_key: str,
    client_order_id: str,
    broker_order_id: str,
    received_at: datetime,
) -> None:
    """Attach an independently verified receipt in a caller-owned IMMEDIATE transaction."""
    check_order_account(session, account_key)
    intent = session.get(OrderIntent, client_order_id)
    if intent is None or intent.rejection is not None or not broker_order_id.strip():
        raise _conflict()
    if intent.broker_order_id == broker_order_id:
        return
    if (
        intent.broker_order_id is not None
        or session.scalar(
            select(OrderIntent.client_order_id).where(
                OrderIntent.broker_order_id == broker_order_id
            )
        )
        is not None
    ):
        raise _conflict()
    intent.broker_order_id = broker_order_id
    intent.receipt_at = received_at
    session.flush()


def record_observation(
    session: Session,
    account_key: str,
    order: BrokerOrder,
    observed_at: datetime,
    *,
    fills: Sequence[ObservedFill] = (),
    fills_observed_at: datetime | None = None,
    activity: OrderActivityResponse | None = None,
    sale_check: dict[str, object] | None = None,
) -> None:
    """Append verified order-linked observations; never infer attribution or release holds."""
    check_order_account(session, account_key)
    client_id = session.scalar(
        select(OrderIntent.client_order_id).where(OrderIntent.broker_order_id == order.order_id)
    )
    if client_id is None or (fills and fills_observed_at is None):
        raise _conflict()
    details = [detail.model_dump(mode="json") for detail in order.details]
    if sale_check is not None:
        details[0]["sale_check"] = sale_check
    if activity is not None:
        if activity.order_id != order.order_id or len(details) != 1:
            raise _conflict()
        fills, fills_observed_at = activity.fills, activity.fills_observed_at
        # This is a dated comparison, not a transaction ledger or a fill key.
        details[0]["activity"] = {
            "observed_at": activity.observed_at.isoformat(),
            "excluded_before_start": activity.excluded_before_start,
            "fill_status": activity.fill_status,
            "comparisons": [
                row.model_dump(mode="json")
                for row in activity.comparisons
                if row.comparison == "verified"
                and row.order_no == order.order_id
                and row.detail
                and row.detail.order_no == order.order_id
            ],
        }
    observation = OrderObservation(
        client_order_id=client_id,
        observed_at=observed_at,
        order_type=order.order_type,
        messages=order.messages,
        details=details,
    )
    session.add(observation)
    session.flush()
    for fill in fills:
        session.add(
            OrderFillObservation(
                observation_id=observation.id,
                observed_at=fills_observed_at,
                executed_at=fill.executed_at,
                shares=Decimal(fill.shares),
                price=Decimal(fill.price) if fill.price is not None else None,
            )
        )
    session.flush()
