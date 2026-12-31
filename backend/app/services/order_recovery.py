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
from app.domain.trade_dates import current_eastern_trade_date
from app.schemas import (
    BrokerOrder,
    BrokerOrderDetail,
    OrderActivityResponse,
    OrderAttempt,
    OrderCheckResponse,
    OrderReceiptLink,
    OrderReservationDeletion,
    OrderSaleAccounting,
    OrderSubmission,
)
from app.services.errors import AppError
from app.services.order_budget import VerifiedLotSale, VerifiedOrderSale, apply_verified_sale
from app.services.order_intent import record_observation, record_receipt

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


def sale_targets(session: Session) -> tuple[int, set[str]]:
    transition = session.get(ManagedTransition, 1)
    if transition is None or transition.status != "active":
        return 0, set()
    return transition.revision, {
        intent.broker_order_id
        for _, intent in session.execute(
            _submissions().where(
                OrderTicket.side == "SELL", OrderTicket.transition_id == transition.transition_id
            )
        )
        if intent.broker_order_id
    }


def _completed_sale(
    session: Session,
    ticket: OrderTicket,
    intent: OrderIntent,
    order: BrokerOrder,
    fragments: list[BrokerOrder],
    observed_at: datetime,
) -> VerifiedOrderSale | None:
    detail = order.details[0]
    if (
        order.order_type != "EQ"
        or order.messages
        or detail.messages
        or not _matches(ticket, order.order_id, detail)
        or detail.status != "EXECUTED"
        or detail.legs[0].progress.startswith("Conflicting")
        or detail.legs[0].filled is None
        or Decimal(detail.legs[0].filled) != ticket.shares
        or detail.executed_at is None
        or not intent.claimed_at <= detail.executed_at <= observed_at
        or (
            detail.placed_at is not None
            and not intent.claimed_at <= detail.placed_at <= detail.executed_at
        )
    ):
        return None
    trade_date = current_eastern_trade_date(detail.executed_at)
    shares = proceeds = Fraction()
    for fragment in fragments:
        if fragment.order_type != "EQ" or fragment.messages or len(fragment.details) != 1:
            return None
        fill = fragment.details[0]
        if (
            fill.messages
            or fill.status != "EXECUTED"
            or len(fill.legs) != 1
            or fill.order_number not in (None, order.order_id)
            or fill.executed_at is None
            or not (detail.placed_at or intent.claimed_at) <= fill.executed_at <= observed_at
            or current_eastern_trade_date(fill.executed_at) != trade_date
            or fill.order_value is None
            or Decimal(fill.order_value) <= 0
        ):
            return None
        leg = fill.legs[0]
        if (
            leg.symbol != ticket.ticker
            or leg.security_type != "EQ"
            or leg.action != "SELL"
            or leg.progress.startswith("Conflicting")
            or leg.filled is None
            or Decimal(leg.filled) <= 0
        ):
            return None
        shares += Fraction(leg.filled)
        proceeds += Fraction(fill.order_value)
    if shares != ticket.shares:
        return None

    # A new terminal state cannot silently override an earlier cancellation or rejection.
    if (
        session.scalar(
            select(OrderObservation.id)
            .where(
                OrderObservation.client_order_id == ticket.client_order_id,
                OrderObservation.details[0]["status"]
                .as_string()
                .in_(("CANCELLED", "REJECTED", "EXPIRED")),
            )
            .limit(1)
        )
        is not None
    ):
        return None
    lots = []
    for lot in session.scalars(
        select(OrderTicketLot).where(OrderTicketLot.client_order_id == ticket.client_order_id)
    ):
        if lot.acquired_date is None or lot.adjusted_basis_usd is None:
            return None
        # d-0129: model only the split. Individual orderValue is already net of fees.
        lots.append(
            VerifiedLotSale(
                lot_id=lot.lot_id,
                shares=lot.shares,
                holding_start=lot.acquired_date,
                trade_date=trade_date,
                adjusted_basis_usd=Fraction(lot.adjusted_basis_usd),
                gross_proceeds_usd=proceeds * Fraction(lot.shares) / shares,
                fees_usd=Fraction(),
            )
        )
    return VerifiedOrderSale(
        account_key=ticket.account_key,
        broker_order_id=order.order_id,
        transition_id=ticket.transition_id,
        ticker=ticket.ticker,
        cumulative_shares=ticket.shares,
        lots=tuple(lots),
    )


def observe_orders(
    session: Session,
    listing: OrderCheckResponse,
    activity: OrderActivityResponse | None = None,
    *,
    fills: OrderCheckResponse | None = None,
    expected_revision: int = 0,
    correlation_id: str = "",
    account_key: str | None = None,
) -> None:
    """Called only after the adapter has checked the singleton binding and all pages."""
    session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
    fragments: dict[str, list[BrokerOrder]] = {}
    if fills:
        transition = session.get(ManagedTransition, 1)
        if transition is None or transition.revision != expected_revision:
            raise AppError(
                "stale_transition_revision",
                "Transition changed. Check status again.",
                status_code=409,
            )
        for fragment in fills.orders:
            fragments.setdefault(fragment.order_id, []).append(fragment)
    by_id = {order.order_id: order for order in listing.orders}
    if not by_id:
        return
    for ticket, intent in session.execute(
        _submissions().where(OrderIntent.broker_order_id.is_not(None))
    ):
        if account_key is not None and ticket.account_key != account_key:
            raise AppError(
                "order_account_changed", "Account changed. Check status again.", status_code=409
            )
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
        sale_check: dict[str, object] | None = None
        if (
            fills
            and ticket.side == "SELL"
            and len(order.details) == 1
            and order.details[0].status == "EXECUTED"
        ):
            rows = fragments.get(order.order_id, [])
            sale = _completed_sale(session, ticket, intent, order, rows, listing.observed_at)
            counted = False
            if sale is not None and not listing.messages and not fills.messages:
                try:
                    result = apply_verified_sale(
                        session,
                        sale,
                        expected_revision=expected_revision,
                        correlation_id=correlation_id,
                    )
                except AppError as exc:
                    if exc.code not in {
                        "invalid_order_contribution",
                        "transition_planning_blocked",
                    }:
                        raise
                else:
                    listing.budget_changed = (
                        listing.budget_changed or result.revision != expected_revision
                    )
                    expected_revision = result.revision
                    counted = True
            sale_check = {
                "observed_at": fills.observed_at.isoformat(),
                "counted": counted,
                "fills": [row.model_dump(mode="json") for row in rows],
            }
        record_observation(
            session,
            ticket.account_key,
            order,
            listing.observed_at,
            activity=evidence,
            sale_check=sale_check,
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
            OrderIntent.rejection.is_(None),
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


def _unresolved_attempt(session: Session, request: OrderAttempt) -> OrderIntent | None:
    return session.scalars(
        _deletable_reservations().where(
            OrderTicket.run_id == str(request.run_id),
            OrderTicket.basket_revision == request.basket_revision,
            OrderTicket.leg_id == request.leg_id,
            OrderIntent.claimed_at == request.claimed_at,
        )
    ).one_or_none()


def link_receipt(
    session: Session, request: OrderReceiptLink, account_key: str, listing: OrderCheckResponse
) -> None:
    intent = _unresolved_attempt(session, request)
    order = next((row for row in listing.orders if row.order_id == request.broker_order_id), None)
    if (
        intent is not None
        and request.confirmed_placement
        and order
        and order.order_type == "EQ"
        and len(order.details) == 1
    ):
        ticket = session.get_one(OrderTicket, intent.client_order_id)
        preview = session.get_one(OrderPreview, intent.client_order_id)
        detail = order.details[0]
        if (
            ticket.account_key == account_key
            and _matches(ticket, order.order_id, detail)
            and not detail.legs[0].progress.startswith("Conflicting")
            and detail.placed_at == request.placed_at
            and preview.expires_at is not None
            and intent.claimed_at <= request.placed_at <= preview.expires_at
            and request.placed_at <= listing.observed_at
            and not listing.messages
            and not order.messages
            and not detail.messages
        ):
            record_receipt(
                session, account_key, ticket.client_order_id, order.order_id, listing.observed_at
            )
            record_observation(session, account_key, order, listing.observed_at)
            return
    raise AppError(
        "order_link_conflict",
        "Cannot verify this attempt and receipt. Check the original placement at E*TRADE.",
        status_code=409,
    )


def delete_reservation(session: Session, request: OrderReservationDeletion) -> None:
    intent = _unresolved_attempt(session, request)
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
        rejected = intent.rejection is not None
        error = intent.rejection or {}
        code = error.get("code")
        message = error.get("message")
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
            rejection_code=code,
            rejection_message=str(message) if message else None,
            status=(f"Failed · E*TRADE error {code}" if code is not None else "Failed")
            if rejected
            else "Submitted · pending"
            if intent.broker_order_id
            else "May have been placed. Do not resubmit.",
            filled=None,
            observed_at=None,
            notices=[*([str(message)] if message else []), "Reservation released."]
            if rejected
            else ["Reservations retained. Verify at E*TRADE."],
            sale_accounting=_sale_accounting(session, intent)
            if not rejected
            and ticket.side == "SELL"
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
    for result in results.values():
        accounting = result.sale_accounting
        if accounting and accounting.accounted_shares == result.shares:
            result.notices[0] = (
                "Sale counted using selected basis and net individual fills. Multi-lot splits use modeled average net proceeds per share. Settlement unverified."
            )
        elif accounting and result.status == "Filled":
            result.notices.append(
                "Budget pending. Check status to verify all individual fills and selected basis."
            )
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
    sale_check = data.pop("sale_check", None)
    detail = BrokerOrderDetail.model_validate(data)
    if not _matches(result, result.broker_order_id, detail):
        notice(mismatch)
        return
    if sale_check and result.sale_accounting:
        pending = "Sale not reconciled on the latest fill check. Prior accounting retained. Verify fills and saved basis, then Check status."
        if not sale_check["counted"]:
            notice(pending)
        elif pending in result.notices:
            result.notices.remove(pending)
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
