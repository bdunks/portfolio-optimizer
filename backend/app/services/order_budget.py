"""Exact replacement accounting for verified app sales, including net-of-fee proceeds."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    Account,
    ManagedTransition,
    OrderIntent,
    OrderLotContribution,
    OrderTicket,
    OrderTicketLot,
    ReconciledSale,
)
from app.domain.trade_dates import classify_holding_period, current_eastern_trade_date
from app.domain.transition import ProvisionalTotals
from app.schemas import ManagedTransitionResponse
from app.services.errors import AppError
from app.services.managed_transition import (
    assert_transition_current,
    read_transition,
    record_transition_advance,
    transition_budget,
)


@dataclass(frozen=True, kw_only=True)
class VerifiedLotSale:
    """Cumulative actuals for one lot. Basis and fees apply only to the sold shares."""

    lot_id: str
    shares: Decimal
    trade_date: date
    holding_start: date
    gross_proceeds_usd: Fraction
    adjusted_basis_usd: Fraction
    fees_usd: Fraction


@dataclass(frozen=True, kw_only=True)
class VerifiedOrderSale:
    account_key: str
    broker_order_id: str
    transition_id: str
    ticker: str
    cumulative_shares: Decimal
    lots: tuple[VerifiedLotSale, ...]


def _invalid() -> AppError:
    return AppError(
        "invalid_order_contribution",
        "Verified sale evidence does not establish this order's complete contribution",
        status_code=409,
    )


def _validate(
    session: Session, ticket: OrderTicket, sale: VerifiedOrderSale, year: int, claimed: date
) -> None:
    limits = {
        lot.lot_id: lot.shares
        for lot in session.scalars(
            select(OrderTicketLot).where(OrderTicketLot.client_order_id == ticket.client_order_id)
        )
    }
    if (
        not sale.lots
        or not isinstance(sale.cumulative_shares, Decimal)
        or not sale.cumulative_shares.is_finite()
    ):
        raise _invalid()
    today = current_eastern_trade_date()
    total = Fraction()
    for lot in sale.lots:
        limit = limits.pop(lot.lot_id, None)
        if (
            limit is None
            or not isinstance(lot.shares, Decimal)
            or not lot.shares.is_finite()
            or not 0 < lot.shares <= limit
            or lot.trade_date.year != year
            or not claimed <= lot.trade_date <= today
            or lot.holding_start > lot.trade_date
            or any(
                not isinstance(value, Fraction) or value < 0
                for value in (lot.gross_proceeds_usd, lot.adjusted_basis_usd, lot.fees_usd)
            )
            or lot.gross_proceeds_usd == 0
        ):
            raise _invalid()
        total += Fraction(lot.shares)
    if total != sale.cumulative_shares or total > ticket.shares:
        raise _invalid()


def recorded_lot(lot: OrderLotContribution) -> VerifiedLotSale:
    return VerifiedLotSale(
        lot_id=lot.lot_id,
        shares=lot.shares,
        trade_date=lot.trade_date,
        holding_start=lot.holding_start,
        gross_proceeds_usd=Fraction(lot.gross_proceeds_usd),
        adjusted_basis_usd=Fraction(lot.adjusted_basis_usd),
        fees_usd=Fraction(lot.fees_usd),
    )


def sale_totals(lots: tuple[VerifiedLotSale, ...]) -> ProvisionalTotals:
    gross = short = long = Fraction()
    for lot in lots:
        gain = lot.gross_proceeds_usd - lot.adjusted_basis_usd - lot.fees_usd
        gross += max(Fraction(), gain)
        if classify_holding_period(lot.holding_start, lot.trade_date) == "ST":
            short += gain
        else:
            long += gain
    return ProvisionalTotals(gross_gain_usd=gross, realized_st_usd=short, realized_lt_usd=long)


def replace_verified_sale(
    factory: sessionmaker[Session],
    sale: VerifiedOrderSale,
    *,
    expected_revision: int,
    correlation_id: str,
) -> ManagedTransitionResponse:
    """Pin the revision before gathering evidence; never rebase an older read on conflict.

    Replace one whole order atomically. Keep all reservations pending independent
    reconciliation; never infer a reversal from empty or incomplete evidence.
    """
    with factory.begin() as session:
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        return apply_verified_sale(
            session, sale, expected_revision=expected_revision, correlation_id=correlation_id
        )


def apply_verified_sale(
    session: Session,
    sale: VerifiedOrderSale,
    *,
    expected_revision: int,
    correlation_id: str,
) -> ManagedTransitionResponse:
    """Replace one contribution inside the caller's IMMEDIATE transaction."""
    row = session.get(ManagedTransition, 1)
    match = session.execute(
        select(OrderTicket, OrderIntent.claimed_at)
        .join(OrderIntent, OrderTicket.client_order_id == OrderIntent.client_order_id)
        .join(Account, OrderTicket.account_key == Account.broker_account_id_key)
        .where(
            Account.source == "ETRADE",
            OrderTicket.account_key == sale.account_key,
            OrderTicket.transition_id == sale.transition_id,
            OrderTicket.ticker == sale.ticker,
            OrderTicket.side == "SELL",
            OrderIntent.broker_order_id == sale.broker_order_id,
            OrderIntent.receipt_at.is_not(None),
        )
    ).one_or_none()
    if (
        row is None
        or row.status != "active"
        or row.transition_id != sale.transition_id
        or match is None
    ):
        raise _invalid()
    ticket, claimed_at = match
    _validate(session, ticket, sale, row.tax_year, current_eastern_trade_date(claimed_at))
    key = OrderLotContribution.client_order_id == ticket.client_order_id
    previous = tuple(
        recorded_lot(lot) for lot in session.scalars(select(OrderLotContribution).where(key))
    )
    if set(previous) == set(sale.lots):
        return read_transition(session)
    assert_transition_current(session, expected_revision, sale.lots[0].trade_date)
    # Subtract only this order, preserving other orders and counted external plans.
    counted = transition_budget(row).counted

    # A confirmed day already includes earlier orders, even if their fills arrive late.
    def uncovered(lots: tuple[VerifiedLotSale, ...]) -> ProvisionalTotals:
        accepted = (
            session.get(ReconciledSale, (row.transition_id, ticket.ticker, lots[0].trade_date))
            if lots
            else None
        )
        return sale_totals(() if accepted and claimed_at <= accepted.accepted_at else lots)

    old, new = uncovered(previous), uncovered(sale.lots)
    if counted.gross_gain_usd < old.gross_gain_usd:
        raise _invalid()
    combined = ProvisionalTotals(
        gross_gain_usd=counted.gross_gain_usd - old.gross_gain_usd + new.gross_gain_usd,
        realized_st_usd=counted.realized_st_usd - old.realized_st_usd + new.realized_st_usd,
        realized_lt_usd=counted.realized_lt_usd - old.realized_lt_usd + new.realized_lt_usd,
    )
    session.execute(delete(OrderLotContribution).where(key))
    session.add_all(
        OrderLotContribution(
            client_order_id=ticket.client_order_id,
            lot_id=lot.lot_id,
            shares=lot.shares,
            trade_date=lot.trade_date,
            holding_start=lot.holding_start,
            gross_proceeds_usd=str(lot.gross_proceeds_usd),
            adjusted_basis_usd=str(lot.adjusted_basis_usd),
            fees_usd=str(lot.fees_usd),
        )
        for lot in sale.lots
    )
    record_transition_advance(session, row, combined, correlation_id, source="verified_sale")
    return read_transition(session)
