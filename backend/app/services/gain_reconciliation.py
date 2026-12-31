"""Reconcile expanded E*TRADE sales without inferring order or lot identities."""

import csv
import re
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from fractions import Fraction
from io import StringIO
from typing import Literal

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    ManagedTransition,
    OrderIntent,
    OrderLotContribution,
    OrderTicket,
    Policy,
    ReconciledSale,
)
from app.domain.decimal_math import fraction_to_decimal
from app.domain.trade_dates import current_eastern_trade_date
from app.domain.transition import ZERO_PROVISIONAL_TOTALS, ProvisionalTotals
from app.schemas import StrictModel, TransitionBudgetResponse
from app.services.errors import AppError
from app.services.managed_transition import (
    assert_transition_current,
    describe_budget,
    record_transition_advance,
    transition_budget,
)
from app.services.order_budget import VerifiedLotSale, recorded_lot, sale_totals


class GainReviewInput(StrictModel):
    report: str = Field(max_length=8_000_000)
    expected_revision: int | None = None
    selected: list[str] = Field(default_factory=list)
    accept: bool = False


class ReportLot(StrictModel):
    acquired: date
    shares: Decimal
    cost_per_share: Decimal
    term: Literal["Short", "Long"]
    gain: Decimal


class LotComparison(StrictModel):
    acquired: date | None
    cost_per_share: Decimal | None
    app_shares: Decimal
    broker_shares: Decimal
    difference: Decimal


class GainDifference(StrictModel):
    key: str
    ticker: str
    sold: date
    lots: list[ReportLot]
    comparison: list[LotComparison]
    counted: Fraction | None
    reported: Fraction
    gross_delta: Fraction
    short_delta: Fraction
    long_delta: Fraction


class GainReview(StrictModel):
    revision: int
    start: date
    through: date
    account_suffix: str
    differences: list[GainDifference]
    matched: int
    projected: TransitionBudgetResponse
    gross_delta: Fraction
    short_delta: Fraction
    long_delta: Fraction
    tax_delta: Fraction | None
    has_estimates: bool


type Day = tuple[str, date]


def _amount(value: str) -> Decimal:
    if not re.fullmatch(r"-?\d{0,18}\.?\d{1,60}", value):
        raise ValueError
    return Decimal(value)


def _date(value: str) -> date:
    return datetime.strptime(value, "%m/%d/%Y").date()


def _parse(report: str, start: date) -> tuple[str, date, dict[Day, list[ReportLot]]]:
    rows = list(csv.reader(StringIO(report.lstrip("\ufeff")), strict=True))
    header = [
        "Symbol",
        "Quantity",
        "Date",
        "Cost/Share $",
        "Total Cost $",
        "Date",
        "Price/Share $",
        "Proceeds $",
        "Gain $",
        "Deferred Loss $",
        "Term",
        "Lot Selection",
    ]
    index = rows.index(header)
    filters = rows[6]
    suffix = re.search(r"(\d{4})$", filters[0])
    through = _date(filters[2])
    if (
        not suffix
        or filters[0] != rows[2][0]
        or _date(filters[1]) != date(start.year, 1, 1)
        or not start <= through <= current_eastern_trade_date()
        or filters[3] != "All"
        or filters[5:7] != ["All", "All"]
        or not {"Stocks", "ETFs"} <= set(filters[4].split())
    ):
        raise AppError(
            "report_scope",
            "Use the managed account unfiltered year-to-date report for this transition.",
            status_code=422,
        )
    groups: dict[Day, list[ReportLot]] = defaultdict(list)
    ticker = ""
    remaining = Fraction()
    for fields in rows[index + 1 :]:
        if not fields:
            continue
        name = fields[0].strip()
        if name == "Total":
            if not ticker or abs(remaining) > Fraction(1, 10**12):
                raise ValueError
            return suffix[1], through, groups
        if name != "Sell":
            if abs(remaining) > Fraction(1, 10**12) or fields[2] != "--" or not name:
                raise ValueError
            ticker = name
            remaining = Fraction(_amount(fields[1]))
            if remaining <= 0:
                raise ValueError
            continue
        shares = _amount(fields[1])
        sold = _date(fields[5])
        acquired = _date(fields[2])
        if (
            not ticker
            or shares <= 0
            or acquired > sold
            or sold > through
            or sold.year != start.year
        ):
            raise ValueError
        remaining -= Fraction(shares)
        if sold < start:
            continue
        if fields[9] != "--" and _amount(fields[9]) != 0:
            raise AppError(
                "deferred_loss",
                "Deferred-loss treatment is unverified. No changes applied.",
                status_code=422,
            )
        term = fields[10]
        if term not in ("Long", "Short"):
            raise ValueError
        groups[ticker, sold].append(
            ReportLot(
                acquired=acquired,
                shares=shares,
                cost_per_share=_amount(fields[3]),
                term=term,
                gain=_amount(fields[8]),
            )
        )
    raise ValueError


def _combine(a: ProvisionalTotals, b: ProvisionalTotals, sign: int = 1) -> ProvisionalTotals:
    return ProvisionalTotals(
        gross_gain_usd=a.gross_gain_usd + sign * b.gross_gain_usd,
        realized_st_usd=a.realized_st_usd + sign * b.realized_st_usd,
        realized_lt_usd=a.realized_lt_usd + sign * b.realized_lt_usd,
    )


def _share_display(value: Fraction) -> Decimal:
    # Suppress binary export noise only at the broker's thousandth-share grid.
    nearest = round(value, 3)
    if abs(nearest - value) < Fraction(1, 10**12):
        return fraction_to_decimal(nearest).quantize(Decimal("0.001"))
    return fraction_to_decimal(value)


def _compare_lots(app: list[VerifiedLotSale], report: list[ReportLot]) -> list[LotComparison]:
    if not app:
        return []
    broker: dict[tuple[date, Decimal], Fraction] = defaultdict(Fraction)
    selected: dict[tuple[date, Decimal], Fraction] = defaultdict(Fraction)
    for lot in report:
        broker[lot.acquired, lot.cost_per_share] += Fraction(lot.shares)
    for sale in app:
        cost = sale.adjusted_basis_usd / Fraction(sale.shares)
        # The CSV has no IDs and per-share basis is displayed only to cents.
        candidates = [
            key
            for key in broker
            if key[0] == sale.holding_start and abs(Fraction(key[1]) - cost) < Fraction(1, 100)
        ]
        key = (
            candidates[0]
            if len(candidates) == 1
            else (sale.holding_start, fraction_to_decimal(round(cost, 2)))
        )
        selected[key] += Fraction(sale.shares)

    def row(day: date | None, price: Decimal | None, a: Fraction, b: Fraction) -> LotComparison:
        return LotComparison(
            acquired=day,
            cost_per_share=price,
            app_shares=_share_display(a),
            broker_shares=_share_display(b),
            difference=_share_display(b - a),
        )

    keys = [*selected, *(key for key in broker if key not in selected)]
    rows = [row(day, price, selected[day, price], broker[day, price]) for day, price in keys]
    rows.append(
        row(None, None, sum(selected.values(), Fraction()), sum(broker.values(), Fraction()))
    )
    return rows


def _counted(
    session: Session, transition_id: str
) -> tuple[dict[Day, ProvisionalTotals], dict[Day, list[VerifiedLotSale]]]:
    accepted = {
        (r.ticker, r.trade_date): r
        for r in session.scalars(
            select(ReconciledSale).where(ReconciledSale.transition_id == transition_id)
        )
    }
    totals = {
        day: ProvisionalTotals(
            gross_gain_usd=Fraction(r.gross),
            realized_st_usd=Fraction(r.short),
            realized_lt_usd=Fraction(r.long),
        )
        for day, r in accepted.items()
    }
    original: dict[Day, list[VerifiedLotSale]] = defaultdict(list)
    fills: dict[Day, list[VerifiedLotSale]] = defaultdict(list)
    for lot, ticker, claimed in session.execute(
        select(OrderLotContribution, OrderTicket.ticker, OrderIntent.claimed_at)
        .join(OrderIntent, OrderIntent.client_order_id == OrderLotContribution.client_order_id)
        .join(OrderTicket, OrderTicket.client_order_id == OrderIntent.client_order_id)
        .where(OrderTicket.transition_id == transition_id)
    ):
        day = (ticker, lot.trade_date)
        sale = recorded_lot(lot)
        original[day].append(sale)
        if day not in accepted or claimed > accepted[day].accepted_at:
            fills[day].append(sale)
    for day, lots in fills.items():
        totals[day] = _combine(totals.get(day, ZERO_PROVISIONAL_TOTALS), sale_totals(tuple(lots)))
    return totals, original


def reconcile(session: Session, payload: GainReviewInput, correlation_id: str) -> GainReview:
    row = session.get(ManagedTransition, 1)
    if not row or row.status != "active":
        raise AppError(
            "inactive_transition",
            "Start or resume a transition to reconcile sales.",
            status_code=409,
        )
    if payload.accept and (not payload.selected or payload.expected_revision is None):
        raise AppError("missing_review", "Review and select differences first.", status_code=422)
    assert_transition_current(
        session,
        row.revision if payload.expected_revision is None else payload.expected_revision,
        current_eastern_trade_date(),
    )
    start = current_eastern_trade_date(row.started_at)
    try:
        suffix, through, groups = _parse(payload.report, start)
    except (ValueError, IndexError, csv.Error) as exc:
        raise AppError(
            "invalid_gain_report",
            "Upload the complete E*TRADE Gains & Losses CSV with all lots expanded.",
            status_code=422,
        ) from exc
    existing, original = _counted(session, row.transition_id)
    budget = transition_budget(row)
    attributed = ZERO_PROVISIONAL_TOTALS
    for totals in existing.values():
        attributed = _combine(attributed, totals)
    policy = session.get_one(Policy, 1)
    before = describe_budget(budget, policy.gain_budget_usd, policy.max_incremental_tax_cost_usd)
    selected = set(payload.selected)
    differences: list[GainDifference] = []
    combined = budget.counted
    for (ticker, sold), lots in sorted(groups.items(), key=lambda item: item[0][1], reverse=True):
        old = existing.get((ticker, sold), ZERO_PROVISIONAL_TOTALS)
        new = ProvisionalTotals(
            gross_gain_usd=sum((Fraction(lot.gain) for lot in lots if lot.gain > 0), Fraction()),
            realized_st_usd=sum(
                (Fraction(lot.gain) for lot in lots if lot.term == "Short"), Fraction()
            ),
            realized_lt_usd=sum(
                (Fraction(lot.gain) for lot in lots if lot.term == "Long"), Fraction()
            ),
        )
        gross = new.gross_gain_usd - old.gross_gain_usd
        short = new.realized_st_usd - old.realized_st_usd
        long = new.realized_lt_usd - old.realized_lt_usd
        if max(abs(gross), abs(short), abs(long), abs(short + long)) <= Fraction(1, 100):
            continue
        key = f"{sold}:{ticker}"
        if key in selected:
            selected.remove(key)
            combined = _combine(_combine(combined, old, -1), new)
            if payload.accept:
                session.merge(
                    ReconciledSale(
                        transition_id=row.transition_id,
                        ticker=ticker,
                        trade_date=sold,
                        accepted_at=datetime.now(UTC),
                        gross=fraction_to_decimal(new.gross_gain_usd),
                        short=fraction_to_decimal(new.realized_st_usd),
                        long=fraction_to_decimal(new.realized_lt_usd),
                    )
                )
                continue
        differences.append(
            GainDifference(
                key=key,
                ticker=ticker,
                sold=sold,
                lots=lots,
                comparison=_compare_lots(original[ticker, sold], lots),
                counted=old.realized_st_usd + old.realized_lt_usd
                if (ticker, sold) in existing
                else None,
                reported=new.realized_st_usd + new.realized_lt_usd,
                gross_delta=gross,
                short_delta=short,
                long_delta=long,
            )
        )
    if selected:
        raise AppError(
            "stale_review", "Differences changed. Review the report again.", status_code=409
        )
    if payload.accept:
        record_transition_advance(session, row, combined, correlation_id, source="reconciled")
    after = describe_budget(
        replace(budget, counted=combined),
        policy.gain_budget_usd,
        policy.max_incremental_tax_cost_usd,
    )
    cost, previous = after.counted_cumulative_tax_usd, before.counted_cumulative_tax_usd
    return GainReview(
        revision=row.revision,
        start=start,
        through=through,
        account_suffix=suffix,
        differences=differences,
        matched=len(groups) - len(differences),
        projected=after,
        gross_delta=combined.gross_gain_usd - budget.counted.gross_gain_usd,
        short_delta=combined.realized_st_usd - budget.counted.realized_st_usd,
        long_delta=combined.realized_lt_usd - budget.counted.realized_lt_usd,
        tax_delta=cost - previous if cost is not None and previous is not None else None,
        has_estimates=attributed != budget.counted,
    )
