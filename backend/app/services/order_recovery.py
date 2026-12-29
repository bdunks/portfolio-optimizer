"""Bound manual observations and local recovery. No broker access or settlement inference."""

from datetime import UTC, datetime
from decimal import Decimal
from fractions import Fraction
from typing import Literal, cast

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.db.models import (
    Account,
    ManagedTransition,
    OrderIntent,
    OrderLotContribution,
    OrderObservation,
    OrderPreview,
    OrderTicket,
    OrderTicketLot,
    canonical_decimal,
)
from app.domain.decimal_math import fraction_to_decimal
from app.schemas import (
    BrokerOrderDetail,
    OrderActivityResponse,
    OrderCheckResponse,
    OrderReservationDeletion,
    OrderSaleAccounting,
    OrderSubmission,
)
from app.services.errors import AppError
from app.services.order_intent import record_observation

_TERMINAL = {
    "EXECUTED": "Filled",
    "CANCELLED": "Cancelled",
    "REJECTED": "Rejected",
    "EXPIRED": "Expired",
}


def _matches(
    ticket: OrderTicket | OrderSubmission,
    order_id: str | None,
    detail: BrokerOrderDetail,
) -> bool:
    if len(detail.legs) != 1 or detail.order_number not in (None, order_id):
        return False
    leg = detail.legs[0]
    return (
        leg.security_type == "EQ"
        and leg.symbol == ticket.ticker
        and leg.action == ticket.side
        and leg.ordered is not None
        and Decimal(leg.ordered) == Decimal(ticket.shares)
    )


def observe_orders(
    session: Session, listing: OrderCheckResponse, activity: OrderActivityResponse | None = None
) -> None:
    """Called only after the adapter has checked the singleton binding and all pages."""
    session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
    by_id = {order.order_id: order for order in listing.orders}
    if not by_id:
        return
    for ticket, intent in session.execute(
        _submissions().where(OrderIntent.broker_order_id.is_not(None))
    ):
        order = by_id.get(intent.broker_order_id or "")
        if order is None or intent.receipt_at is None or listing.observed_at < intent.receipt_at:
            continue
        # Retain a conflicting listing for review, never attach fills to mismatched terms.
        evidence = (
            activity
            if activity
            and activity.order_id == order.order_id
            and order.order_type == "EQ"
            and len(order.details) == 1
            and _matches(ticket, order.order_id, order.details[0])
            else None
        )
        record_observation(
            session,
            ticket.account_key,
            order,
            listing.observed_at,
            activity=evidence,
        )


def _submissions() -> Select[OrderTicket, OrderIntent]:
    return (
        select(OrderTicket, OrderIntent)
        .join(OrderIntent, OrderTicket.client_order_id == OrderIntent.client_order_id)
        .join(Account, Account.broker_account_id_key == OrderTicket.account_key)
        .where(Account.source == "ETRADE")
        .order_by(OrderIntent.claimed_at.desc(), OrderIntent.client_order_id)
    )


def _sale_accounting(session: Session, intent: OrderIntent) -> OrderSaleAccounting:
    shares = gross = net = Fraction()
    held = Fraction(intent.gross_gain_hold_usd)
    for lot, fill in session.execute(
        select(OrderTicketLot, OrderLotContribution)
        .join(OrderLotContribution)
        .where(OrderTicketLot.client_order_id == intent.client_order_id)
    ):
        gain = (
            Fraction(fill.gross_proceeds_usd)
            - Fraction(fill.adjusted_basis_usd)
            - Fraction(fill.fees_usd)
        )
        shares += Fraction(fill.shares)
        gross += max(Fraction(), gain)
        net += gain
        # The actual replaces the planned slice, not an equal dollar amount of the hold.
        held -= (
            Fraction(lot.planned_positive_usd or "0") * Fraction(fill.shares) / Fraction(lot.shares)
        )
    return OrderSaleAccounting(
        accounted_shares=canonical_decimal(fraction_to_decimal(shares)),
        verified_gross_gain_usd=canonical_decimal(fraction_to_decimal(gross)),
        verified_net_gain_usd=canonical_decimal(fraction_to_decimal(net)),
        outstanding_gain_hold_usd=canonical_decimal(fraction_to_decimal(held)),
    )


def _deletable_reservations() -> Select[OrderIntent]:
    return (
        _submissions()
        .join(OrderPreview, OrderPreview.client_order_id == OrderIntent.client_order_id)
        .where(
            OrderPreview.expires_at <= datetime.now(UTC),
            OrderIntent.broker_order_id.is_(None),
            OrderIntent.receipt_at.is_(None),
            ~select(OrderObservation.id)
            .where(OrderObservation.client_order_id == OrderIntent.client_order_id)
            .exists(),
            ~select(OrderLotContribution.lot_id)
            .where(OrderLotContribution.client_order_id == OrderIntent.client_order_id)
            .exists(),
        )
        .with_only_columns(OrderIntent)
    )


def delete_reservation(session: Session, request: OrderReservationDeletion) -> None:
    intent = session.scalars(
        _deletable_reservations().where(
            OrderTicket.run_id == str(request.run_id),
            OrderTicket.basket_revision == request.basket_revision,
            OrderTicket.leg_id == request.leg_id,
            OrderIntent.claimed_at == request.claimed_at,
        )
    ).one_or_none()
    if not request.confirmed_not_placed or intent is None:
        raise AppError(
            "order_reservation_conflict",
            "Cannot delete this reservation. Refresh submissions and verify the attempt at E*TRADE.",
            status_code=409,
        )
    session.delete(intent)


def list_submissions(session: Session, *, allow_deletion: bool) -> list[OrderSubmission]:
    """Recover without a run, connection or broker read. Never sum across observations."""
    transition = session.get(ManagedTransition, 1)
    results: dict[str, OrderSubmission] = {}
    deletable = (
        {intent.client_order_id for intent in session.scalars(_deletable_reservations())}
        if allow_deletion
        else set()
    )
    for ticket, intent in session.execute(_submissions()):
        results[ticket.client_order_id] = OrderSubmission(
            run_id=ticket.run_id,
            basket_revision=ticket.basket_revision,
            leg_id=ticket.leg_id,
            side=cast(Literal["BUY", "SELL"], ticket.side),
            ticker=ticket.ticker,
            shares=canonical_decimal(ticket.shares),
            claimed_at=intent.claimed_at,
            can_delete_reservation=ticket.client_order_id in deletable,
            broker_order_id=intent.broker_order_id,
            receipt_at=intent.receipt_at,
            status="Submitted · pending"
            if intent.broker_order_id
            else "May have been placed. Do not resubmit.",
            filled=None,
            observed_at=None,
            notices=["Reservations retained. Verify at E*TRADE."],
            sale_accounting=_sale_accounting(session, intent)
            if ticket.side == "SELL"
            and transition is not None
            and transition.status != "finished"
            and ticket.transition_id == transition.transition_id
            else None,
        )
    if not results:
        return []
    for row in session.scalars(
        select(OrderObservation).order_by(OrderObservation.observed_at, OrderObservation.id)
    ):
        result = results.get(row.client_order_id)
        if result is not None:
            _apply(result, row)
    return list(results.values())


def _apply(result: OrderSubmission, row: OrderObservation) -> None:
    """Keep dated cumulative evidence through gaps, contradictions and terminal states."""

    def notice(message: str) -> None:
        if message not in result.notices:
            result.notices.append(message)

    mismatch = "Order details differ from the submitted ticket. Verify at E*TRADE."
    if row.order_type != "EQ" or len(row.details) != 1:
        notice(mismatch)
        return
    data = row.details[0].copy()
    activity = data.pop("activity", None)
    detail = BrokerOrderDetail.model_validate(data)
    if not _matches(result, result.broker_order_id, detail):
        notice(mismatch)
        return
    leg = detail.legs[0]
    if activity:
        if activity["excluded_before_start"]:
            notice("Transaction history coverage is incomplete.")
        if activity["fill_status"] == "conflict":
            notice("Individual fill evidence conflicts. Check activity at E*TRADE.")
        if activity["comparisons"]:
            notice(
                "Linked transaction observed. Attribution, fees and settlement remain unverified."
            )
    status = _TERMINAL.get(detail.status)
    if detail.status in {"OPEN", "ACCEPTED"}:
        status = (
            "Partially filled" if leg.filled and Decimal(leg.filled) > 0 else detail.status.title()
        )
    elif detail.status == "CANCEL_REQUESTED":
        status = "Cancellation requested"
    if (
        status is None
        or leg.progress.startswith("Conflicting")
        or (
            detail.status == "EXECUTED"
            and (leg.filled is None or Decimal(leg.filled) != Decimal(result.shares))
        )
        or (
            result.filled is not None
            and leg.filled is not None
            and Decimal(leg.filled) < Decimal(result.filled)
        )
        or (result.status in _TERMINAL.values() and status != result.status)
    ):
        notice("Incomplete or contradictory order evidence. Check status at E*TRADE.")
        return
    result.status = status
    if leg.filled is None and result.filled is not None:
        notice("Fill quantity missing on a later check. Prior reported fills retained.")
    else:
        result.filled = leg.filled
    result.observed_at = row.observed_at
