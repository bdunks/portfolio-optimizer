from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

from app.domain.financial_inputs import FinancialInputs, LotInput, TransactionInput


class WashAssessmentDeadlineError(TimeoutError):
    """Raised when wash-sale owner assessment reaches its shared deadline."""


def _check_deadline(deadline: float | None, index: int = 0) -> None:
    if deadline is not None and index % 64 == 0 and time.monotonic() >= deadline:
        raise WashAssessmentDeadlineError("wash-sale assessment deadline exceeded")


@dataclass(frozen=True, slots=True)
class ProposedLotSale:
    ticker: str
    broker_lot_id: str
    shares: Decimal
    realized_pl_usd: Decimal
    trade_group_id: str
    sale_date: date

    realized_pl_exact_usd: Fraction | None = None


@dataclass(frozen=True, slots=True)
class ProposedBuy:
    ticker: str
    shares: Decimal
    trade_group_id: str
    buy_date: date


@dataclass(frozen=True, slots=True)
class WashHistoryReview:
    """Verified coverage and uncovered dates, all expressed as inclusive intervals."""

    reason: str
    proposed_trade_date: date
    verified_interval: tuple[date, date]
    missing_intervals: tuple[tuple[date, date], ...]


@dataclass(frozen=True, slots=True)
class _WashAssessment:
    ticker: str
    trade_group_id: str
    blocking_reasons: tuple[str, ...]
    conflicting_transaction_keys: tuple[str, ...]
    no_buy_through: date | None
    next_eligible_purchase_date: date | None
    history_review: WashHistoryReview | None

    @property
    def planning_eligible(self) -> bool:
        return not self.blocking_reasons

    @property
    def eligible(self) -> bool:
        """Conservative eligibility for consumers not yet using planning review."""
        return self.planning_eligible and self.history_review is None

    @property
    def reasons(self) -> tuple[str, ...]:
        """Conservative reasons for consumers not yet using planning review."""
        if self.history_review is None:
            return self.blocking_reasons
        return tuple(sorted((*self.blocking_reasons, self.history_review.reason)))


@dataclass(frozen=True, slots=True)
class WashSaleAssessment(_WashAssessment):
    broker_lot_id: str


@dataclass(frozen=True, slots=True)
class BuyWashSaleAssessment(_WashAssessment):
    pass


def _assess_history_coverage(
    inputs: FinancialInputs, trade_date: date, reason: str
) -> tuple[set[str], WashHistoryReview | None]:
    metadata = inputs.source_metadata
    start = metadata.transaction_history_start_date
    end = metadata.transaction_history_end_date
    if (
        metadata.sync_complete is False
        or metadata.transaction_history_complete is not True
        or start is None
        or end is None
        or start > end
    ):
        return {reason}, None

    one_day = timedelta(days=1)
    required_start = trade_date - timedelta(days=30)
    missing: list[tuple[date, date]] = []
    if start > required_start:
        missing.append((required_start, min(trade_date, start - one_day)))
    if end < trade_date:
        missing.append((max(required_start, end + one_day), trade_date))
    return set(), WashHistoryReview(
        reason, trade_date, (start, end), tuple(missing)
    ) if missing else None


def _is_recent_buy(transaction: TransactionInput, ticker: str, sale_date: date) -> bool:
    return (
        transaction.ticker.upper() == ticker
        and transaction.is_acquisition
        and sale_date - timedelta(days=30) <= transaction.trade_date <= sale_date
    )


def _recent_lot_issues(
    inputs: FinancialInputs,
    sale: ProposedLotSale,
    group_sales: Sequence[ProposedLotSale],
    recent_buys: Sequence[TransactionInput],
    deadline: float | None = None,
) -> tuple[set[str], set[str]]:
    reasons: set[str] = set()
    transaction_keys: set[str] = set()
    lots_by_id: dict[str, LotInput] = {}
    for index, lot in enumerate(inputs.lots):
        _check_deadline(deadline, index)
        if lot.ticker.upper() == sale.ticker.upper():
            lots_by_id[lot.broker_lot_id] = lot
    buys_by_lot: dict[str, list[TransactionInput]] = defaultdict(list)
    for index, transaction in enumerate(recent_buys):
        _check_deadline(deadline, index)
        if transaction.broker_lot_id is None:
            reasons.add("unattributed_recent_acquisition")
            transaction_keys.add(transaction.broker_transaction_key)
        else:
            buys_by_lot[transaction.broker_lot_id].append(transaction)

    recent_lot_ids = set(buys_by_lot)
    for index, lot in enumerate(inputs.lots):
        _check_deadline(deadline, index)
        if (
            lot.ticker.upper() == sale.ticker.upper()
            and sale.sale_date - timedelta(days=30) <= lot.acquired_date <= sale.sale_date
        ):
            recent_lot_ids.add(lot.broker_lot_id)

    group_sold_by_lot: dict[str, Fraction] = defaultdict(Fraction)
    for index, group_sale in enumerate(group_sales):
        _check_deadline(deadline, index)
        if group_sale.ticker.upper() == sale.ticker.upper():
            group_sold_by_lot[group_sale.broker_lot_id] += Fraction(group_sale.shares)

    for index, lot_id in enumerate(recent_lot_ids):
        _check_deadline(deadline, index)
        acquisitions = buys_by_lot.get(lot_id, [])
        lot = lots_by_id.get(lot_id)
        if lot is None:
            reasons.add("recent_acquisition_not_fully_disposed")
            for acquisition_index, transaction in enumerate(acquisitions):
                _check_deadline(deadline, acquisition_index)
                transaction_keys.add(transaction.broker_transaction_key)
            continue

        acquired_shares = Fraction(0)
        for acquisition_index, transaction in enumerate(acquisitions):
            _check_deadline(deadline, acquisition_index)
            acquired_shares += Fraction(transaction.shares)
        if acquisitions and acquired_shares != Fraction(lot.shares):
            reasons.add("recent_acquisition_quantity_mismatch")
            for acquisition_index, transaction in enumerate(acquisitions):
                _check_deadline(deadline, acquisition_index)
                transaction_keys.add(transaction.broker_transaction_key)
            continue
        if group_sold_by_lot.get(lot_id, Fraction(0)) != Fraction(lot.shares):
            reasons.add("recent_acquisition_not_fully_disposed")
            for acquisition_index, transaction in enumerate(acquisitions):
                _check_deadline(deadline, acquisition_index)
                transaction_keys.add(transaction.broker_transaction_key)

    return reasons, transaction_keys


def _validate_action_dates(
    inputs: FinancialInputs,
    proposed_sales: Sequence[ProposedLotSale],
    proposed_buys: Sequence[ProposedBuy],
    deadline: float | None = None,
) -> None:
    _check_deadline(deadline)
    for index, sale in enumerate(proposed_sales):
        _check_deadline(deadline, index)
        if sale.sale_date != inputs.proposed_trade_date:
            raise ValueError("wash-sale action date must match frozen proposed trade date")
    for index, buy in enumerate(proposed_buys):
        _check_deadline(deadline, index)
        if buy.buy_date != inputs.proposed_trade_date:
            raise ValueError("wash-sale action date must match frozen proposed trade date")


def assess_wash_sales(
    inputs: FinancialInputs,
    proposed_sales: Sequence[ProposedLotSale],
    proposed_buys: Sequence[ProposedBuy] = (),
    *,
    deadline: float | None = None,
) -> tuple[WashSaleAssessment, ...]:
    """Check same-security 30-day wash rules on exact proposed lot sales and basket buys.

    A recent acquisition is cleared only when its currently retained shares are fully
    available and sold in the same trade group as the loss sale. Verified date gaps
    require planning review; unknown coverage fails closed.

    When supplied, ``deadline`` is an absolute monotonic deadline shared with the optimizer
    and owner validation. Expiration raises :class:`WashAssessmentDeadlineError`; no partial
    assessment tuple is returned.
    """
    _validate_action_dates(inputs, proposed_sales, proposed_buys, deadline)
    assessments: list[WashSaleAssessment] = []
    for sale_index, sale in enumerate(proposed_sales):
        _check_deadline(deadline, sale_index)
        ticker = sale.ticker.upper()
        if (
            sale.realized_pl_exact_usd
            if sale.realized_pl_exact_usd is not None
            else Fraction(sale.realized_pl_usd)
        ) >= 0:
            assessments.append(
                WashSaleAssessment(
                    ticker=ticker,
                    broker_lot_id=sale.broker_lot_id,
                    trade_group_id=sale.trade_group_id,
                    blocking_reasons=(),
                    conflicting_transaction_keys=(),
                    no_buy_through=None,
                    next_eligible_purchase_date=None,
                    history_review=None,
                )
            )
            continue

        reasons, history_review = _assess_history_coverage(
            inputs, sale.sale_date, "incomplete_acquisition_history"
        )
        recent_buys: list[TransactionInput] = []
        for transaction_index, transaction in enumerate(inputs.transactions):
            _check_deadline(deadline, transaction_index)
            if _is_recent_buy(transaction, ticker, sale.sale_date):
                recent_buys.append(transaction)
        same_group_sales: list[ProposedLotSale] = []
        for proposal_index, candidate in enumerate(proposed_sales):
            _check_deadline(deadline, proposal_index)
            if candidate.trade_group_id == sale.trade_group_id:
                same_group_sales.append(candidate)
        acquisition_reasons, transaction_keys = _recent_lot_issues(
            inputs, sale, same_group_sales, recent_buys, deadline
        )
        reasons.update(acquisition_reasons)

        no_buy_through = sale.sale_date + timedelta(days=30)
        next_eligible = no_buy_through + timedelta(days=1)
        for buy_index, buy in enumerate(proposed_buys):
            _check_deadline(deadline, buy_index)
            if buy.ticker.upper() == ticker and sale.sale_date <= buy.buy_date <= no_buy_through:
                reasons.add("proposed_same_security_buy")
                break

        _check_deadline(deadline)
        sorted_reasons = tuple(sorted(reasons))
        sorted_transaction_keys = tuple(sorted(transaction_keys))
        _check_deadline(deadline)
        assessments.append(
            WashSaleAssessment(
                ticker=ticker,
                broker_lot_id=sale.broker_lot_id,
                trade_group_id=sale.trade_group_id,
                blocking_reasons=sorted_reasons,
                conflicting_transaction_keys=sorted_transaction_keys,
                no_buy_through=no_buy_through,
                next_eligible_purchase_date=next_eligible,
                history_review=history_review,
            )
        )
    _check_deadline(deadline)
    return tuple(assessments)


def assess_proposed_buys(
    inputs: FinancialInputs,
    proposed_buys: Sequence[ProposedBuy],
    proposed_sales: Sequence[ProposedLotSale] = (),
) -> tuple[BuyWashSaleAssessment, ...]:
    """Check buy eligibility against frozen executed losses and proposed loss sales.

    Unknown attribution or unverified history fails closed. Verified date gaps require
    planning review rather than clearing or blocking an otherwise eligible buy.
    """
    _validate_action_dates(inputs, proposed_sales, proposed_buys)
    assessments: list[BuyWashSaleAssessment] = []
    for buy in proposed_buys:
        ticker = buy.ticker.upper()
        reasons, history_review = _assess_history_coverage(
            inputs, buy.buy_date, "incomplete_executed_loss_history"
        )
        transaction_keys: set[str] = set()
        no_buy_through: date | None = None

        lookback_start = buy.buy_date - timedelta(days=30)
        for transaction in inputs.transactions:
            if (
                transaction.ticker.upper() != ticker
                or transaction.transaction_kind.upper() != "SELL"
                or not lookback_start <= transaction.trade_date <= buy.buy_date
            ):
                continue
            if transaction.realized_pl_usd is None:
                reasons.add("executed_loss_attribution_unknown")
                transaction_keys.add(transaction.broker_transaction_key)
                restriction_end = transaction.trade_date + timedelta(days=30)
            elif transaction.realized_pl_usd < 0:
                reasons.add("executed_loss_restriction")
                transaction_keys.add(transaction.broker_transaction_key)
                restriction_end = transaction.trade_date + timedelta(days=30)
            elif transaction.broker_lot_id is None:
                # A consolidated order-level gain can conceal loss-making lots.
                reasons.add("executed_loss_attribution_unknown")
                transaction_keys.add(transaction.broker_transaction_key)
                restriction_end = transaction.trade_date + timedelta(days=30)
            else:
                continue
            no_buy_through = max(no_buy_through or restriction_end, restriction_end)

        proposed_loss_sales = tuple(
            sale
            for sale in proposed_sales
            if sale.ticker.upper() == ticker
            and (
                sale.realized_pl_exact_usd
                if sale.realized_pl_exact_usd is not None
                else Fraction(sale.realized_pl_usd)
            )
            < 0
        )
        if proposed_loss_sales:
            reasons.add("proposed_loss_sale_restriction")
            no_buy_through = max(
                no_buy_through or buy.buy_date,
                max(sale.sale_date + timedelta(days=30) for sale in proposed_loss_sales),
            )

        next_eligible = no_buy_through + timedelta(days=1) if no_buy_through is not None else None
        assessments.append(
            BuyWashSaleAssessment(
                ticker=ticker,
                trade_group_id=buy.trade_group_id,
                blocking_reasons=tuple(sorted(reasons)),
                conflicting_transaction_keys=tuple(sorted(transaction_keys)),
                no_buy_through=no_buy_through,
                next_eligible_purchase_date=next_eligible,
                history_review=history_review,
            )
        )
    return tuple(assessments)
