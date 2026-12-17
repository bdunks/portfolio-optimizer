"""Two-pass, deadline-bounded top-K tax-lot optimizer worker.

This module proposes canonical legs only. The caller must validate the returned basket independently
through :func:`app.optimizer.validation.validate_candidate` before storing or displaying it as feasible.
"""

from __future__ import annotations

import math
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
from importlib.metadata import PackageNotFoundError, version
from itertools import product
from typing import Any

import cvxpy as cp

from app.domain.allocation import resolve_cash
from app.domain.decimal_math import (
    BUY_SHARE_INCREMENT,
    ceil_to_increment,
    decimal_or_fraction,
    exact_difference,
    exact_percent_product,
    exact_product,
    exact_sum,
    floor_to_increment,
    fraction_is_decimal_terminating,
    fraction_to_decimal,
    fraction_to_decimal_preserving_sign,
    share_quantity_floor,
)
from app.domain.financial_inputs import (
    FinancialInputs,
    LotInput,
    PositionInput,
    QuoteInput,
    configured_buy_candidates,
    configured_buy_rank_candidates,
    lot_realized_pl_fraction,
)
from app.domain.portfolio_accounting import (
    BasketValidationError,
    ConsolidatedLeg,
    LotAllocation,
    PortfolioEvaluation,
    _proportional_amount,
    evaluate_portfolio,
    planning_mark_fraction_from_inputs,
    quote_is_current_for_inputs,
)
from app.domain.tax import (
    TaxAffineRegion,
    TaxProfile,
    enumerate_tax_regions,
    evaluate_tax,
    tax_value,
)
from app.domain.trade_dates import classify_holding_period
from app.domain.wash import (
    ProposedBuy,
    ProposedLotSale,
    WashAssessmentDeadlineError,
    assess_proposed_buys,
    assess_wash_sales,
)
from app.optimizer.diagnostics import (
    DETAIL_LIMIT,
    Samples,
    ScreeningCounts,
    bounded,
    exact_text,
    objective,
    quantities,
)
from app.optimizer.validation import (
    CandidateValidation,
    ObjectivePolicy,
    WashHistoryReviewEvidence,
    read_objective_policy,
    validate_candidate,
)

_ZERO = Decimal(0)
_ONE = Decimal(1)
_HUNDRED = Decimal(100)
_SOLVER_ROUNDING_TOLERANCE = Decimal("1e-5")
_SUBSET_MIN_SELL_SHARES = Decimal("0.001")
_QUANTITY_GRID_SEARCH_INCOMPLETE = (
    "share_quantity_grid_search_incomplete_continuous_relaxation_repaired"
)
_DOWNSTREAM_TIME_RESERVE_SECONDS = 1.0
_DOWNSTREAM_TIME_RESERVE_FRACTION = 0.2
type _HarvestDepth = tuple[tuple[str, ...], frozenset[str], str | None]

_HARVEST_VARIANT_LIMIT = 4
_HARVEST_VARIANTS_TRUNCATED = "etf_harvest_variants_truncated"
OPTIMIZER_IMPLEMENTATION_VERSION = "t-0180-core-v1"


@dataclass(frozen=True, slots=True)
class OptimizerRequest:
    inputs: FinancialInputs
    sell_lot_ids: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class TradeGroupPriority:
    group_id: str
    rank: int
    priority_score: Decimal | None
    objective_components: tuple[tuple[str, Decimal], ...]
    rationale: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OptimizerMetadata:
    input_generation: int
    source_checksum: str | None
    status: str
    solver: str | None
    solver_statuses: tuple[str, ...]
    elapsed_seconds: float
    screening_seconds: float
    solve_seconds: float
    tax_regions_considered: int
    tax_regions_solved: int
    tax_region_search_complete: bool
    quantity_grid_search_complete: bool
    screened_lot_count: int
    selected_lot_ids: tuple[str, ...]
    candidate_types: tuple[str, ...]
    objective_value: Decimal | None
    baseline_objective_value: Decimal | None
    estimated_tax_benefit_usd: Decimal | None
    estimated_trading_cost_usd: Decimal | None
    rounding_attempts: int
    warnings: tuple[str, ...]
    implementation_version: str = OPTIMIZER_IMPLEMENTATION_VERSION
    solver_versions: tuple[tuple[str, str], ...] = ()
    trade_group_priorities: tuple[TradeGroupPriority, ...] = ()
    repair_validate_rank_seconds: float = 0.0
    decision_diagnostics: dict[str, object] | None = None
    no_trade_message: str | None = None


@dataclass(frozen=True, slots=True)
class OptimizerResult:
    status: str
    legs: tuple[ConsolidatedLeg, ...]
    metadata: OptimizerMetadata
    wash_history_reviews: tuple[WashHistoryReviewEvidence, ...] = ()


@dataclass(frozen=True, slots=True)
class _SaleCandidate:
    lot: LotInput
    maximum_shares: Decimal
    mark_price: Decimal
    execution_price: Decimal
    mark_price_exact: Fraction
    gain_per_share: Decimal
    term: str
    categories: tuple[str, ...]
    rank: Fraction
    gain_total_exact: Fraction = Fraction(0)
    sleeve: str | None = None
    rank_components: tuple[Fraction, ...] = ()

    def diagnostic_row(self) -> dict[str, object]:
        return {
            "ticker": self.lot.ticker.upper(),
            "lot_id": self.lot.broker_lot_id,
            "sleeve": self.sleeve,
            "types": list(self.categories),
            "score": exact_text(self.rank),
            "weighted_components": {
                name: exact_text(value)
                for name, value in zip(
                    ("tax", "band", "allocation", "us_mix", "cleanup"),
                    self.rank_components,
                    strict=True,
                )
            },
        }


@dataclass(frozen=True, slots=True)
class _SaleUnit:
    priority: Fraction
    tie_ticker: str
    tie_lot_id: str
    trigger: _SaleCandidate
    clearance_lot_ids: frozenset[str]
    clearance_candidates: tuple[_SaleCandidate, ...]


@dataclass(frozen=True, slots=True)
class _BuyCandidate:
    ticker: str
    maximum_shares: Decimal
    mark_price: Decimal
    execution_price: Decimal
    mark_price_exact: Fraction
    sleeve_key: tuple[str, ...]
    priority: int
    us_bucket: str | None = None


@dataclass(frozen=True, slots=True)
class _Screen:
    baseline: PortfolioEvaluation
    sales: tuple[_SaleCandidate, ...]
    buys: tuple[_BuyCandidate, ...]
    warnings: tuple[str, ...]
    candidate_types: tuple[str, ...]
    screened_lot_count: int

    mandatory_clearance_shares: tuple[tuple[str, Decimal], ...] = ()
    harvest_buy_blockers: tuple[tuple[str, tuple[frozenset[str], ...]], ...] = ()
    diagnostic_variant: int = 0


@dataclass(frozen=True, slots=True)
class _RegionSolve:
    region: TaxAffineRegion | None
    problem: cp.Problem
    sell_variables: tuple[cp.Variable, ...]
    buy_variables: tuple[cp.Variable, ...]
    solver: str
    status: str


def _repairable_drift(reasons: tuple[str, ...], sell: str, buy: str) -> set[str]:
    """A sale-only probe can also lack the very replacement being tested."""
    sleeves: set[str] = set()
    for reason in reasons:
        if reason.startswith("sleeve_drift_worsened:"):
            sleeves.add(reason.partition(":")[2])
        elif reason != f"etf_tlh_replacement_missing:{sell}:{buy}":
            return set()
    return sleeves


def _replacement_witness_shares(
    inputs: FinancialInputs,
    evaluation: PortfolioEvaluation,
    buy: _BuyCandidate,
    violated_sleeves: set[str],
    minimum_shares: Decimal,
    maximum_shares: Decimal,
    deadline: float,
) -> Decimal | None:
    """Find a 0.01-share BUY witness that keeps every affected sleeve within its owner bounds."""
    if not violated_sleeves or minimum_shares > maximum_shares:
        return None

    sleeve_policy = {row.key: row for row in inputs.policy.allocation.sleeves}
    target_rows = {row.sleeve_key: row for row in evaluation.allocation.target.sleeves}
    current_values = dict(evaluation.current_exact.sleeve_values_usd)
    proposed_values = dict(evaluation.proposed_exact.sleeve_values_usd)
    buy_path = set(buy.sleeve_key)
    cash_resolution = resolve_cash(inputs.policy.allocation)
    cash_path = (
        {cash_resolution.assignment.sleeve_key} if cash_resolution.assignment is not None else set()
    )
    affected_sleeves = {
        key
        for key, sleeve in sleeve_policy.items()
        if key in violated_sleeves or key in buy_path or key in cash_path
    }
    minimum = Fraction(minimum_shares)
    maximum = Fraction(maximum_shares)
    buy_price = buy.mark_price_exact
    hundred = Fraction(100)
    zero = Fraction(0)

    for index, key in enumerate(affected_sleeves):
        if index % 64 == 0 and time.monotonic() >= deadline:
            return None
        sleeve = sleeve_policy.get(key)
        target_row = target_rows.get(key)
        if sleeve is None or target_row is None:
            return None
        target = Fraction(target_row.target_whole_portfolio_pct)
        band = Fraction(sleeve.drift_band_pp or _ZERO)
        current_parent = evaluation.current_exact.portfolio_total_usd
        current_pct = (
            hundred * current_values.get(key, zero) / current_parent
            if current_parent > zero
            else zero
        )
        lower_bound = min(current_pct, target - band)
        upper_bound = max(current_pct, target + band)
        denominator = evaluation.proposed_exact.portfolio_total_usd
        numerator = proposed_values.get(key, zero) * hundred
        key_delta = buy_price * hundred * (int(key in buy_path) - int(key in cash_path))
        parent_delta = zero
        lower_coefficient = key_delta - lower_bound * parent_delta
        lower_required = lower_bound * denominator - numerator
        if lower_coefficient > zero:
            minimum = max(minimum, lower_required / lower_coefficient)
        elif lower_coefficient < zero:
            maximum = min(maximum, lower_required / lower_coefficient)
        elif lower_required > zero:
            return None

        upper_coefficient = key_delta - upper_bound * parent_delta
        upper_allowed = upper_bound * denominator - numerator
        if upper_coefficient > zero:
            maximum = min(maximum, upper_allowed / upper_coefficient)
        elif upper_coefficient < zero:
            minimum = max(minimum, upper_allowed / upper_coefficient)
        elif upper_allowed < zero:
            return None

    buy_minimum = ceil_to_increment(minimum, BUY_SHARE_INCREMENT)
    buy_maximum = floor_to_increment(maximum, BUY_SHARE_INCREMENT)
    return buy_minimum if buy_minimum <= buy_maximum else None


def _quote_is_current(inputs: FinancialInputs, quote: QuoteInput | None) -> bool:
    return quote_is_current_for_inputs(inputs, quote)


def _planning_mark(inputs: FinancialInputs, ticker: str) -> tuple[Decimal, Fraction] | None:
    exact = planning_mark_fraction_from_inputs(inputs, ticker)
    return (fraction_to_decimal_preserving_sign(exact), exact) if exact is not None else None


def _asset_flags(asset_type: str) -> tuple[bool, bool, bool]:
    normalized = asset_type.upper()
    is_equity = normalized == "EQUITY"
    is_muni = "MUNI" in normalized or "MUNICIPAL" in normalized
    is_etf = not is_equity and not is_muni and ("ETF" in normalized or "MUTUAL_FUND" in normalized)
    return is_equity, is_etf, is_muni


def _validate_target_sums(inputs: FinancialInputs) -> tuple[str, ...]:
    sleeves = tuple(inputs.policy.allocation.sleeves)
    total = exact_sum(row.target_pct or _ZERO for row in sleeves)
    return () if total == _HUNDRED else ("allocation_target_sum_not_100:top_level",)


def _configured_limits(
    inputs: FinancialInputs,
) -> tuple[int, int, int] | None:
    settings = inputs.policy.settings
    sell_ticker_limit = settings.max_sell_tickers_per_batch
    sell_lot_limit = settings.max_sell_lots_per_batch
    order_limit = settings.max_total_orders_per_batch
    if (
        sell_ticker_limit is None
        or sell_ticker_limit <= 0
        or sell_lot_limit is None
        or sell_lot_limit <= 0
        or order_limit is None
        or order_limit <= 0
    ):
        return None
    return sell_ticker_limit, sell_lot_limit, order_limit


def _read_screening_policy(
    inputs: FinancialInputs,
) -> tuple[Decimal | None, Decimal, Decimal, tuple[str, ...]]:
    settings = inputs.policy.settings
    errors: list[str] = []
    gain_budget = settings.gain_budget_usd
    if gain_budget is not None and (not gain_budget.is_finite() or gain_budget < _ZERO):
        errors.append("invalid_configuration:gain_budget_usd")

    min_tlh_loss_pct = settings.min_tlh_loss_pct
    if not min_tlh_loss_pct.is_finite() or min_tlh_loss_pct < _ZERO or min_tlh_loss_pct > _HUNDRED:
        errors.append("invalid_configuration:min_tlh_loss_pct")
        min_tlh_loss_pct = _ZERO

    min_tlh_loss_usd = settings.min_tlh_loss_usd
    if not min_tlh_loss_usd.is_finite() or min_tlh_loss_usd < _ZERO:
        errors.append("invalid_configuration:min_tlh_loss_usd")
        min_tlh_loss_usd = _ZERO

    return gain_budget, min_tlh_loss_pct, min_tlh_loss_usd, tuple(errors)


def _current_overweight_rank(
    inputs: FinancialInputs,
    baseline: PortfolioEvaluation,
    position: PositionInput,
    sale_notional: Decimal,
) -> tuple[Decimal, Decimal]:
    if position.assignment is None:
        return _ZERO, _ZERO
    key = position.assignment.sleeve_key
    target_row = next(
        (row for row in baseline.allocation.target.sleeves if row.sleeve_key == key), None
    )
    sleeve = next((row for row in inputs.policy.allocation.sleeves if row.key == key), None)
    if target_row is None or sleeve is None:
        return _ZERO, _ZERO
    total = baseline.current.portfolio_total_usd
    current_value = dict(baseline.current.sleeve_values_usd).get(key, _ZERO)
    current_pct = current_value / total * _HUNDRED if total else _ZERO
    sale_pct = sale_notional / total * _HUNDRED if total else _ZERO
    band_excess = max(
        _ZERO, current_pct - target_row.target_whole_portfolio_pct - (sleeve.drift_band_pp or _ZERO)
    )
    allocation_excess = max(_ZERO, current_pct - target_row.target_whole_portfolio_pct)
    return min(band_excess, sale_pct) / _HUNDRED, min(allocation_excess, sale_pct) / _HUNDRED


def _sleeve_cleanup_flags(
    inputs: FinancialInputs,
    baseline: PortfolioEvaluation,
    position: PositionInput,
) -> tuple[bool, bool]:
    assignment = position.assignment
    if assignment is None:
        return False, False
    sleeve = next(
        (row for row in inputs.policy.allocation.sleeves if row.key == assignment.sleeve_key), None
    )
    if sleeve is None:
        return False, False
    target = sleeve.target_pct or _ZERO
    if sleeve.direct_index_container:
        if assignment.us_bucket != "direct_index":
            return target == _ZERO, False
        us_value = dict(baseline.current.sleeve_values_usd).get(sleeve.key, _ZERO)
        etf_value = dict(baseline.current.us_etf_values_usd).get(sleeve.key, _ZERO)
        direct_index_value = exact_difference(us_value, etf_value)
        direct_index_target_pct = exact_difference(
            _HUNDRED, inputs.policy.allocation.us_etf_target_pct
        )
        direct_index_target_value = exact_percent_product(us_value, direct_index_target_pct)
        return target == _ZERO, direct_index_value > direct_index_target_value
    return target == _ZERO, False


def _us_etf_mix_loss(us_value: Decimal, etf_value: Decimal, target_pct: Decimal) -> Decimal:
    if us_value <= _ZERO:
        return _ZERO
    residual = exact_difference(etf_value, exact_percent_product(us_value, target_pct)) / us_value
    return exact_product(residual, residual)


def _us_mix_improvement_rank(
    inputs: FinancialInputs,
    baseline: PortfolioEvaluation,
    position: PositionInput,
    sale_shares: Decimal,
) -> Decimal:
    marked_position = next(
        (
            row
            for row in baseline.current.positions
            if row.ticker.upper() == position.ticker.upper()
        ),
        None,
    )
    if (
        marked_position is None
        or marked_position.assignment is None
        or marked_position.shares <= _ZERO
    ):
        return _ZERO
    assignment = marked_position.assignment
    us_sleeve = next(
        (row for row in inputs.policy.allocation.sleeves if row.direct_index_container), None
    )
    if (
        us_sleeve is None
        or assignment.sleeve_key != us_sleeve.key
        or assignment.us_bucket not in {"direct_index", "etf"}
    ):
        return _ZERO

    current_us_value = dict(baseline.current.sleeve_values_usd).get(us_sleeve.key, _ZERO)
    current_etf_value = dict(baseline.current.us_etf_values_usd).get(us_sleeve.key, _ZERO)
    target_pct = inputs.policy.allocation.us_etf_target_pct
    before_loss = _us_etf_mix_loss(current_us_value, current_etf_value, target_pct)
    marked_value_removed = _proportional_amount(
        marked_position.market_value_usd, sale_shares, marked_position.shares
    )
    proposed_us_value = exact_difference(current_us_value, marked_value_removed)
    proposed_etf_value = (
        exact_difference(current_etf_value, marked_value_removed)
        if assignment.us_bucket == "etf"
        else current_etf_value
    )
    after_loss = _us_etf_mix_loss(proposed_us_value, proposed_etf_value, target_pct)
    return exact_difference(before_loss, after_loss)


def _screen(
    request: OptimizerRequest,
    config: ObjectivePolicy,
    deadline: float,
    counts: ScreeningCounts,
    variants: list[dict[str, object]],
    evidence: dict[str, object],
) -> tuple[tuple[_Screen, ...] | None, tuple[str, ...]]:
    inputs = request.inputs
    if time.monotonic() >= deadline:
        return None, ("deadline_exceeded_during_screen",)
    if inputs.source_metadata.sync_complete is not True:
        return None, ("source_sync_incomplete",)
    try:
        baseline = evaluate_portfolio(inputs, ())
    except BasketValidationError as error:
        return None, (f"current_portfolio_invalid:{error.code}",)
    warnings: list[str] = []
    position_by_ticker = {row.ticker.upper(): row for row in inputs.positions}
    security_by_ticker = {row.identity.ticker.upper(): row for row in inputs.securities}
    inputs_profile = TaxProfile.from_policy_settings(inputs.policy.settings)
    gain_budget, min_tlh_loss_pct, min_tlh_loss_usd, screening_errors = _read_screening_policy(
        inputs
    )
    if screening_errors:
        return None, screening_errors
    gain_sales_allowed = gain_budget is None or gain_budget > _ZERO
    total = baseline.current.portfolio_total_usd
    target_errors = _validate_target_sums(inputs)
    if target_errors:
        return None, target_errors

    candidates: list[_SaleCandidate] = []
    candidate_types: set[str] = set()
    seen_lots = 0
    for lot in inputs.lots:
        if time.monotonic() >= deadline:
            warnings.append("deadline_during_screening")
            break
        seen_lots += 1
        ticker = lot.ticker.upper()
        position = position_by_ticker.get(ticker)
        security = security_by_ticker.get(ticker)
        sleeve = position.assignment.sleeve_key if position and position.assignment else None
        counts.record("examined", "SELL", ticker, sleeve)
        planning_mark = _planning_mark(inputs, ticker)
        if position is None or security is None or planning_mark is None:
            counts.record("missing_position_security_or_mark", "SELL", ticker, sleeve)
            continue
        sell_price, sell_price_exact = planning_mark
        if not security.tradable:
            counts.record("not_tradable", "SELL", ticker, sleeve)
            continue
        if not (inputs.holding_row_is_current(position) and inputs.holding_row_is_current(lot)):
            counts.record("stale", "SELL", ticker, sleeve)
            continue
        maximum_shares = lot.shares
        if sell_price_exact <= 0:
            counts.record("invalid_mark", "SELL", ticker, sleeve)
            continue
        gain_total_exact = lot_realized_pl_fraction(
            lot, maximum_shares, sell_price_exact, Decimal(0)
        )
        gain_per_share_exact = gain_total_exact / Fraction(maximum_shares)
        gain_per_share = fraction_to_decimal(gain_per_share_exact)
        is_equity, is_etf, _is_muni = _asset_flags(security.identity.asset_type)
        sale_notional = fraction_to_decimal(sell_price_exact * Fraction(maximum_shares))
        band_bonus, allocation_bonus = _current_overweight_rank(
            inputs, baseline, position, sale_notional
        )
        has_zero_target_sleeve, di_cleanup_active = _sleeve_cleanup_flags(
            inputs, baseline, position
        )
        meets_tlh_thresholds = False
        if gain_total_exact < 0:
            unrealized_loss_exact = -gain_total_exact
            unrealized_loss_pct_exact = (
                unrealized_loss_exact * 100 / (sell_price_exact * Fraction(maximum_shares))
            )
            meets_tlh_thresholds = (
                min_tlh_loss_usd == _ZERO or unrealized_loss_exact >= Fraction(min_tlh_loss_usd)
            ) and (
                min_tlh_loss_pct == _ZERO or unrealized_loss_pct_exact >= Fraction(min_tlh_loss_pct)
            )

        categories: list[str] = []
        if gain_total_exact < 0 and meets_tlh_thresholds:
            if is_equity:
                categories.append("stock_tlh")
            elif is_etf:
                categories.append("etf_tlh")
        if di_cleanup_active and (gain_total_exact <= 0 or gain_sales_allowed):
            categories.append("gain_aware_stock_cleanup")
        if gain_sales_allowed and gain_total_exact > 0:
            if is_equity and "gain_aware_stock_cleanup" not in categories:
                categories.append("gain_aware_stock_cleanup")
            elif is_etf:
                categories.append("allowed_etf_swap_exit")
        if (band_bonus > _ZERO or has_zero_target_sleeve) and (
            gain_total_exact <= 0 or gain_sales_allowed
        ):
            categories.append("allocation_exit")
        if not categories:
            counts.record("no_eligible_candidate_type", "SELL", ticker, sleeve)
            continue
        types = tuple(categories)
        counts.record("qualified", "SELL", ticker, sleeve, types)

        if gain_total_exact > 0 and not inputs_profile.tax_rates_complete:
            counts.record("incomplete_tax_rates", "SELL", ticker, sleeve, types)
            continue
        quantity_gain = decimal_or_fraction(gain_total_exact)
        term = classify_holding_period(lot.acquired_date, inputs.proposed_trade_date)
        st_gain = quantity_gain if term == "ST" else _ZERO
        lt_gain = quantity_gain if term == "LT" else _ZERO
        tax_eval = evaluate_tax(inputs_profile, st_gain, lt_gain)
        tax_benefit_exact = (
            -tax_eval.incremental_tax_cost_exact_usd
            if tax_eval.incremental_tax_cost_exact_usd is not None
            else Fraction(0)
        )
        mix_improvement = _us_mix_improvement_rank(inputs, baseline, position, maximum_shares)
        rank_components = (
            Fraction(config.weight("objective_tax_weight")) * tax_benefit_exact / Fraction(total)
            if total
            else Fraction(0),
            Fraction(config.weight("objective_band_weight")) * Fraction(band_bonus),
            Fraction(config.weight("objective_allocation_weight")) * Fraction(allocation_bonus),
            Fraction(config.weight("objective_allocation_weight")) * Fraction(mix_improvement),
            Fraction(config.weight("objective_cleanup_weight"))
            * Fraction(1, max(1, len(inputs.lots))),
        )
        rank = sum(rank_components, Fraction(0))
        candidates.append(
            _SaleCandidate(
                lot,
                maximum_shares,
                sell_price,
                sell_price,
                sell_price_exact,
                gain_per_share,
                term,
                types,
                rank,
                gain_total_exact=gain_total_exact,
                sleeve=sleeve,
                rank_components=rank_components,
            )
        )
        candidate_types.update(categories)

    candidates_by_ticker: dict[str, list[_SaleCandidate]] = defaultdict(list)
    for candidate in candidates:
        candidates_by_ticker[candidate.lot.ticker.upper()].append(candidate)
    limits = _configured_limits(inputs)
    if limits is None:
        return None, ("configuration_required:batch_limits_and_cash_policy",)
    sell_ticker_limit, sell_lot_limit, order_limit = limits
    wash_blocked: set[str] = set()
    wash_dependency_groups: list[tuple[frozenset[str], tuple[_SaleCandidate, ...]]] = []

    requested_lots = set(request.sell_lot_ids) if request.sell_lot_ids is not None else None

    def proposed_sale(candidate: _SaleCandidate) -> ProposedLotSale:
        ticker = candidate.lot.ticker.upper()

        gain_exact = lot_realized_pl_fraction(
            candidate.lot,
            candidate.maximum_shares,
            candidate.mark_price_exact,
            Decimal(0),
        )
        return ProposedLotSale(
            ticker,
            candidate.lot.broker_lot_id,
            candidate.maximum_shares,
            fraction_to_decimal(gain_exact),
            f"sale:{ticker}",
            inputs.proposed_trade_date,
            realized_pl_exact_usd=gain_exact,
        )

    recent_acquisition_ids: dict[str, set[str]] = defaultdict(set)
    recent_start = inputs.proposed_trade_date - timedelta(days=30)
    for index, transaction in enumerate(inputs.transactions):
        if index % 64 == 0 and time.monotonic() >= deadline:
            return None, ("deadline_during_sell_wash_screening",)
        if (
            transaction.is_acquisition
            and recent_start <= transaction.trade_date <= inputs.proposed_trade_date
            and transaction.broker_lot_id is not None
        ):
            recent_acquisition_ids[transaction.ticker.upper()].add(transaction.broker_lot_id)
    for index, lot in enumerate(inputs.lots):
        if index % 64 == 0 and time.monotonic() >= deadline:
            return None, ("deadline_during_sell_wash_screening",)
        if recent_start <= lot.acquired_date <= inputs.proposed_trade_date:
            recent_acquisition_ids[lot.ticker.upper()].add(lot.broker_lot_id)

    for ticker, ticker_candidates in candidates_by_ticker.items():
        if time.monotonic() >= deadline:
            return None, ("deadline_during_sell_wash_screening",)
        eligible_rows: list[_SaleCandidate] = []
        loss_rows: list[_SaleCandidate] = []
        for index, candidate in enumerate(ticker_candidates):
            if index % 64 == 0 and time.monotonic() >= deadline:
                return None, ("deadline_during_sell_wash_screening",)
            if requested_lots is None or candidate.lot.broker_lot_id in requested_lots:
                eligible_rows.append(candidate)
                if candidate.gain_total_exact < 0:
                    loss_rows.append(candidate)
        eligible_group = tuple(eligible_rows)
        loss_candidates = tuple(loss_rows)
        if not loss_candidates:
            continue

        recent_ids = recent_acquisition_ids.get(ticker.upper(), set())
        if recent_ids and requested_lots is None:
            feasible_losses: list[_SaleCandidate] = []
            for index, candidate in enumerate(loss_candidates):
                if index % 64 == 0 and time.monotonic() >= deadline:
                    return None, ("deadline_during_sell_wash_screening",)
                lot_id = candidate.lot.broker_lot_id
                required_lots = len(recent_ids) + (lot_id not in recent_ids)
                if required_lots <= sell_lot_limit:
                    feasible_losses.append(candidate)
                else:
                    wash_blocked.add(lot_id)
                    counts.record(
                        "clearance_lot_cap", "SELL", ticker, candidate.sleeve, candidate.categories
                    )
            loss_candidates = tuple(feasible_losses)
            if not loss_candidates:
                continue

        # Every loss in this same-ticker, same-date trade group has identical wash-rule
        # conditions. Check one representative with the shared recent-lot clearances;
        # the final basket still goes through the authoritative owner validation.
        representative = loss_candidates[0]
        owner_candidates = {representative.lot.broker_lot_id: representative}
        for index, candidate in enumerate(eligible_group):
            if index % 64 == 0 and time.monotonic() >= deadline:
                return None, ("deadline_during_sell_wash_screening",)
            if candidate.lot.broker_lot_id in recent_ids:
                owner_candidates[candidate.lot.broker_lot_id] = candidate
        owner_proposals: list[ProposedLotSale] = []
        for index, candidate in enumerate(owner_candidates.values()):
            if index % 64 == 0 and time.monotonic() >= deadline:
                return None, ("deadline_during_sell_wash_screening",)
            owner_proposals.append(proposed_sale(candidate))
        if time.monotonic() >= deadline:
            return None, ("deadline_during_sell_wash_screening",)
        try:
            assessments = assess_wash_sales(inputs, tuple(owner_proposals), deadline=deadline)
        except WashAssessmentDeadlineError:
            return None, ("deadline_during_sell_wash_screening",)
        if time.monotonic() >= deadline:
            return None, ("deadline_during_sell_wash_screening",)
        representative_assessment = None
        for index, assessment in enumerate(assessments):
            if index % 64 == 0 and time.monotonic() >= deadline:
                return None, ("deadline_during_sell_wash_screening",)
            if assessment.broker_lot_id == representative.lot.broker_lot_id:
                representative_assessment = assessment
                break
        if representative_assessment is None:
            return None, ("sell_wash_owner_assessment_mismatch",)
        wash_reasons = representative_assessment.blocking_reasons
        if wash_reasons:
            for index, candidate in enumerate(loss_candidates):
                if index % 64 == 0 and time.monotonic() >= deadline:
                    return None, ("deadline_during_sell_wash_screening",)
                lot_id = candidate.lot.broker_lot_id
                wash_blocked.add(lot_id)
                counts.record(
                    "wash_excluded", "SELL", ticker, candidate.sleeve, candidate.categories
                )
                counts.wash_blocks.add(
                    {
                        "side": "SELL",
                        "ticker": ticker,
                        "lot_id": lot_id,
                        "reasons": bounded(
                            wash_reasons,
                            len(wash_reasons),
                        ),
                    }
                    if counts.wash_blocks.has_room
                    else None
                )
        elif recent_ids:
            # The owner assessment establishes that these available lots, at their maximum
            # quantities, clear the shared recent acquisitions. Keep triggers separate while
            # retaining one immutable clearance requirement set for the ticker.
            clearance_ids = frozenset(recent_ids)

            wash_dependency_groups.append((clearance_ids, loss_candidates))

    if wash_blocked:
        candidates = [
            candidate for candidate in candidates if candidate.lot.broker_lot_id not in wash_blocked
        ]
    sell_order_capacity = min(sell_ticker_limit, order_limit)
    if time.monotonic() >= deadline:
        return None, ("deadline_during_sell_wash_screening",)
    candidates.sort(key=lambda row: (-row.rank, row.lot.ticker.upper(), row.lot.broker_lot_id))
    if time.monotonic() >= deadline:
        return None, ("deadline_during_sell_wash_screening",)
    if request.sell_lot_ids is not None:
        requested = set(request.sell_lot_ids)
        matched: set[str] = set()
        for index, candidate in enumerate(candidates):
            if index % 64 == 0 and time.monotonic() >= deadline:
                return None, ("deadline_during_sell_wash_screening",)
            matched.add(candidate.lot.broker_lot_id)
        known_lots: set[str] = set()
        for index, lot in enumerate(inputs.lots):
            if index % 64 == 0 and time.monotonic() >= deadline:
                return None, ("deadline_during_sell_wash_screening",)
            known_lots.add(lot.broker_lot_id)
        unknown = requested - known_lots
        ineligible = requested - matched
        if unknown:
            return None, tuple(f"unknown_selected_lot:{lot_id}" for lot_id in sorted(unknown))
        if ineligible:
            return None, tuple(
                f"selected_lot_not_eligible:{lot_id}" for lot_id in sorted(ineligible)
            )
        candidates = [
            candidate for candidate in candidates if candidate.lot.broker_lot_id in requested
        ]
        if len(candidates) > sell_lot_limit:
            return None, ("selected_subset_exceeds_max_sell_lots_per_batch",)
        if len({candidate.lot.ticker.upper() for candidate in candidates}) > sell_order_capacity:
            return None, ("selected_subset_exceeds_max_sell_tickers_per_batch",)

    candidate_by_id: dict[str, _SaleCandidate] = {}
    for index, candidate in enumerate(candidates):
        if index % 64 == 0 and time.monotonic() >= deadline:
            return None, ("deadline_during_sell_wash_screening",)
        candidate_by_id[candidate.lot.broker_lot_id] = candidate
        counts.record(
            "shortlist_pool",
            "SELL",
            candidate.lot.ticker.upper(),
            candidate.sleeve,
            candidate.categories,
        )

    def candidate_order_key(candidate: _SaleCandidate) -> tuple[Fraction, str, str]:
        return (-candidate.rank, candidate.lot.ticker.upper(), candidate.lot.broker_lot_id)

    bundled_ids: set[str] = set()
    sale_units: list[_SaleUnit] = []
    for group_index, (clearance_ids, triggers) in enumerate(wash_dependency_groups):
        if group_index % 64 == 0 and time.monotonic() >= deadline:
            return None, ("deadline_during_sell_wash_screening",)
        clearance_candidates: list[_SaleCandidate] = []
        for clearance_index, lot_id in enumerate(clearance_ids):
            if clearance_index % 64 == 0 and time.monotonic() >= deadline:
                return None, ("deadline_during_sell_wash_screening",)
            clearance_candidate = candidate_by_id.get(lot_id)
            if clearance_candidate is None:
                return None, ("sell_wash_owner_assessment_mismatch",)
            clearance_candidates.append(clearance_candidate)
            bundled_ids.add(lot_id)
        clearance_candidates.sort(key=candidate_order_key)
        if time.monotonic() >= deadline:
            return None, ("deadline_during_sell_wash_screening",)
        shared_clearances = tuple(clearance_candidates)

        for trigger_index, trigger in enumerate(triggers):
            if trigger_index % 64 == 0 and time.monotonic() >= deadline:
                return None, ("deadline_during_sell_wash_screening",)
            selected_trigger = candidate_by_id.get(trigger.lot.broker_lot_id)
            if selected_trigger is None:
                return None, ("sell_wash_owner_assessment_mismatch",)
            bundled_ids.add(selected_trigger.lot.broker_lot_id)
            first_member = selected_trigger
            if shared_clearances and candidate_order_key(
                shared_clearances[0]
            ) < candidate_order_key(first_member):
                first_member = shared_clearances[0]
            sale_units.append(
                _SaleUnit(
                    max(
                        selected_trigger.rank,
                        shared_clearances[0].rank if shared_clearances else selected_trigger.rank,
                    ),
                    first_member.lot.ticker.upper(),
                    first_member.lot.broker_lot_id,
                    selected_trigger,
                    clearance_ids,
                    shared_clearances,
                )
            )
    for index, candidate in enumerate(candidates):
        if index % 64 == 0 and time.monotonic() >= deadline:
            return None, ("deadline_during_sell_wash_screening",)
        if candidate.lot.broker_lot_id not in bundled_ids:
            sale_units.append(
                _SaleUnit(
                    candidate.rank,
                    candidate.lot.ticker.upper(),
                    candidate.lot.broker_lot_id,
                    candidate,
                    frozenset(),
                    (),
                )
            )
    if time.monotonic() >= deadline:
        return None, ("deadline_during_sell_wash_screening",)
    sale_units.sort(key=lambda unit: (-unit.priority, unit.tie_ticker, unit.tie_lot_id))
    if time.monotonic() >= deadline:
        return None, ("deadline_during_sell_wash_screening",)

    def select_sales(
        order_capacity: int,
        excluded_losses: frozenset[str] = frozenset(),
    ) -> tuple[list[_SaleCandidate], set[str], dict[str, object]] | None:
        trace: dict[str, object] = {"effective_sell_ticker_slots": order_capacity}
        if request.sell_lot_ids is not None:
            selected = list(candidates)
            trace["selection"] = "requested_subset"
            return selected, {candidate.lot.ticker.upper() for candidate in selected}, trace
        misses: dict[str, Samples] = defaultdict(Samples)
        cutoff: _SaleUnit | None = None

        def prune(reason: str, unit: _SaleUnit) -> None:
            sample = misses[reason]
            sample.add(
                {
                    **unit.trigger.diagnostic_row(),
                    "unit_score": exact_text(unit.priority),
                    "clearance_lots": len(unit.clearance_lot_ids),
                }
                if sample.has_room
                else None
            )

        selected: list[_SaleCandidate] = []
        selected_ids: set[str] = set()
        selected_tickers: set[str] = set()
        for unit_index, unit in enumerate(sale_units):
            if unit_index % 64 == 0 and time.monotonic() >= deadline:
                return None
            if (
                unit.trigger.lot.broker_lot_id in excluded_losses
                or not unit.clearance_lot_ids.isdisjoint(excluded_losses)
            ):
                prune("harvest_variant_exclusion", unit)
                continue
            new_count = 0
            over_lot_limit = False
            for clearance_index, candidate in enumerate(unit.clearance_candidates):
                if clearance_index % 64 == 0 and time.monotonic() >= deadline:
                    return None
                if candidate.lot.broker_lot_id not in selected_ids:
                    new_count += 1
                    if len(selected) + new_count > sell_lot_limit:
                        over_lot_limit = True
                        break
            trigger_id = unit.trigger.lot.broker_lot_id
            if trigger_id not in selected_ids and trigger_id not in unit.clearance_lot_ids:
                new_count += 1
                if len(selected) + new_count > sell_lot_limit:
                    over_lot_limit = True
            if over_lot_limit or new_count == 0:
                if over_lot_limit:
                    prune("sell_lot_cap", unit)
                continue
            ticker = unit.trigger.lot.ticker.upper()
            if ticker not in selected_tickers and len(selected_tickers) + 1 > order_capacity:
                prune(
                    "sell_ticker_cap" if order_capacity == sell_ticker_limit else "order_slots",
                    unit,
                )
                continue
            for clearance_index, candidate in enumerate(unit.clearance_candidates):
                if clearance_index % 64 == 0 and time.monotonic() >= deadline:
                    return None
                lot_id = candidate.lot.broker_lot_id
                if lot_id not in selected_ids:
                    selected.append(candidate)
                    selected_ids.add(lot_id)
            if trigger_id not in selected_ids:
                selected.append(unit.trigger)
                selected_ids.add(trigger_id)
            selected_tickers.add(ticker)
            cutoff = unit
        trace.update(
            {
                "pruned_units": {reason: sample.payload() for reason, sample in misses.items()},
                "last_admitted_unit": {
                    "score": exact_text(cutoff.priority),
                    "tie_ticker": cutoff.tie_ticker,
                    "tie_lot_id": cutoff.tie_lot_id,
                }
                if cutoff is not None
                else None,
            }
        )
        return selected, selected_tickers, trace

    selection = select_sales(sell_order_capacity)
    if selection is None:
        return None, ("deadline_during_sell_wash_screening",)
    selected_sales, selected_tickers, sell_trace = selection

    potential_sale_proceeds = sum(
        (
            candidate.mark_price_exact * Fraction(candidate.maximum_shares)
            for candidate in candidate_by_id.values()
        ),
        Fraction(0),
    )
    available_buying_power = min(
        Fraction(inputs.account.cash_usd) + potential_sale_proceeds,
        Fraction(inputs.account.settled_buying_power_usd) + potential_sale_proceeds,
    )

    def sale_losses(sales: list[_SaleCandidate]) -> set[str]:
        return {row.lot.ticker.upper() for row in sales if row.gain_total_exact < 0}

    ranked_buys: dict[str, list[tuple[str, _BuyCandidate | None]]] = defaultdict(list)
    tradable_buys = {candidate.ticker: candidate for candidate in configured_buy_candidates(inputs)}
    for rank in configured_buy_rank_candidates(inputs):
        if time.monotonic() >= deadline:
            return None, ("deadline_during_buy_screening",)
        ticker = rank.ticker.upper()
        sleeve = rank.sleeve_key
        counts.record("examined", "BUY", ticker, sleeve, ("ranked_etf",))
        (buy_wash_assessment,) = assess_proposed_buys(
            inputs,
            (ProposedBuy(ticker, _ONE, f"screen-buy:{ticker}", inputs.proposed_trade_date),),
        )
        if time.monotonic() >= deadline:
            return None, ("deadline_during_buy_screening",)
        wash_reasons = buy_wash_assessment.blocking_reasons
        if wash_reasons:
            counts.record("wash_excluded", "BUY", ticker, sleeve, ("ranked_etf",))
            counts.wash_blocks.add(
                {
                    "side": "BUY",
                    "ticker": ticker,
                    "sleeve": sleeve,
                    "reasons": bounded(wash_reasons),
                }
                if counts.wash_blocks.has_room
                else None
            )
            continue
        # Retain unavailable ranks: only wash ineligibility can give the next ticker its turn.
        buy = None
        if (candidate := tradable_buys.get(ticker)) is not None:
            planning_mark = _planning_mark(inputs, ticker)
            if planning_mark is not None:
                price, price_exact = planning_mark
                if price_exact > 0 and available_buying_power > 0:
                    shares = share_quantity_floor(
                        available_buying_power, price_exact, BUY_SHARE_INCREMENT
                    )
                    if shares > 0:
                        buy = _BuyCandidate(
                            ticker,
                            shares,
                            price,
                            price,
                            price_exact,
                            (sleeve,),
                            candidate.priority,
                            candidate.assignment.us_bucket,
                        )
        counts.record(
            "shortlist_pool" if buy is not None else "unavailable_mark_tradability_or_funding",
            "BUY",
            ticker,
            sleeve,
            ("ranked_etf",),
        )
        ranked_buys[sleeve].append((ticker, buy))

    def ranked_picks(sales: list[_SaleCandidate]) -> list[_BuyCandidate]:
        losses = sale_losses(sales)
        picks = (
            next((buy for ticker, buy in ranks if ticker not in losses), None)
            for ranks in ranked_buys.values()
        )
        return sorted(
            (buy for buy in picks if buy is not None),
            key=lambda buy: (buy.priority, buy.ticker),
        )

    def finish_screen(
        selected_sales: list[_SaleCandidate],
        selected_tickers: set[str],
        sell_trace: dict[str, object],
        excluded_losses: frozenset[str],
        replacements: dict[str, tuple[str, ...]],
        detail: dict[str, object],
    ) -> tuple[_Screen | None, tuple[str, ...]]:
        detail["sell_pass"] = sell_trace
        buy_candidates = ranked_picks(selected_sales)
        if replacements and len(selected_tickers) + len(replacements) > order_limit:
            reserve = select_sales(
                min(sell_ticker_limit, order_limit - len(replacements)), excluded_losses
            )
            if reserve is None:
                return None, ("deadline_during_sell_buy_capacity_screening",)
            selected_sales, selected_tickers, sell_trace = reserve
            detail["sell_pass"] = sell_trace
            detail["reserved_buy_slots"] = len(replacements)
            buy_candidates = ranked_picks(selected_sales)
        if replacements.keys() - {
            buy.ticker for buy in buy_candidates if buy.ticker not in selected_tickers
        }:
            detail["rejection"] = "required_ranked_replacement_unavailable"
            return None, ()

        # Reserve a BUY order only when a fundable replacement repairs a hard boundary that an
        # actual screened sale would worsen. Keep this replacement with the reduced sale set so
        # later global BUY truncation cannot discard the witness for reserving its order slot.
        reserved_buy_ticker: str | None = None
        if (
            request.sell_lot_ids is None
            and not replacements
            and order_limit > 1
            and len(selected_tickers) >= order_limit
        ):
            reserve_selection = select_sales(
                min(sell_ticker_limit, order_limit - 1), excluded_losses
            )
            if reserve_selection is None:
                return None, ("deadline_during_sell_wash_screening",)
            reserve_sales, reserve_tickers, reserve_trace = reserve_selection
            reserve_buy_candidates = ranked_picks(reserve_sales)
            potential_buys = [
                candidate
                for candidate in reserve_buy_candidates
                if candidate.ticker not in reserve_tickers
            ]
            whole_sale_proceeds = sum(
                (
                    candidate.mark_price_exact * Fraction(candidate.maximum_shares)
                    for candidate in reserve_sales
                ),
                Fraction(0),
            )
            fundable_notional = min(
                Fraction(inputs.account.cash_usd) + whole_sale_proceeds,
                Fraction(inputs.account.settled_buying_power_usd) + whole_sale_proceeds,
            )

            for candidate in reserve_sales:
                if time.monotonic() >= deadline:
                    return None, ("deadline_during_sell_buy_capacity_screening",)
                if candidate.maximum_shares <= 0:
                    continue
                sale_leg = ConsolidatedLeg(
                    f"sell:{candidate.lot.ticker.upper()}",
                    "SELL",
                    candidate.lot.ticker.upper(),
                    candidate.maximum_shares,
                    candidate.execution_price,
                    (LotAllocation(candidate.lot.broker_lot_id, candidate.maximum_shares),),
                    (),
                    0,
                    (f"sale:{candidate.lot.ticker.upper()}",),
                )
                validation = validate_candidate(inputs, (sale_leg,), deadline)
                if validation.evaluation is None or not validation.reasons:
                    continue
                for buy in potential_buys:
                    violated_sleeves = _repairable_drift(
                        validation.reasons, sale_leg.ticker, buy.ticker
                    )
                    if not violated_sleeves:
                        continue
                    if time.monotonic() >= deadline:
                        return None, ("deadline_during_sell_buy_capacity_screening",)
                    if fundable_notional <= 0:
                        continue
                    fundable_shares = min(
                        buy.maximum_shares,
                        share_quantity_floor(
                            fundable_notional, buy.mark_price_exact, BUY_SHARE_INCREMENT
                        ),
                    )
                    witness_evaluation = validation.evaluation
                    witness_violated_sleeves = violated_sleeves
                    partial_sale_exact = (
                        buy.mark_price_exact
                        * Fraction(fundable_shares)
                        / candidate.mark_price_exact
                    )
                    if fraction_is_decimal_terminating(
                        partial_sale_exact
                    ) and 0 < partial_sale_exact <= Fraction(candidate.maximum_shares):
                        partial_sale_shares = fraction_to_decimal(partial_sale_exact)
                        partial_sale = replace(
                            sale_leg,
                            shares=partial_sale_shares,
                            selected_lots=(
                                LotAllocation(candidate.lot.broker_lot_id, partial_sale_shares),
                            ),
                        )
                        partial_validation = validate_candidate(inputs, (partial_sale,), deadline)
                        if time.monotonic() >= deadline:
                            return None, ("deadline_during_sell_buy_capacity_screening",)
                        partial_drift = _repairable_drift(
                            partial_validation.reasons, sale_leg.ticker, buy.ticker
                        )
                        if partial_drift and partial_validation.evaluation is not None:
                            witness_evaluation = partial_validation.evaluation
                            witness_violated_sleeves = partial_drift
                    witness_shares = _replacement_witness_shares(
                        inputs,
                        witness_evaluation,
                        buy,
                        witness_violated_sleeves,
                        BUY_SHARE_INCREMENT,
                        fundable_shares,
                        deadline,
                    )
                    if time.monotonic() >= deadline:
                        return None, ("deadline_during_sell_buy_capacity_screening",)
                    if witness_shares is None:
                        continue

                    reserved_buy_ticker = buy.ticker
                    break
                if reserved_buy_ticker is not None:
                    break
            if reserved_buy_ticker is not None:
                selected_sales, selected_tickers = reserve_sales, reserve_tickers
                detail["sell_pass"] = reserve_trace
                detail["reserved_buy_slots"] = 1
                detail["reservation_witness_ticker"] = reserved_buy_ticker
                buy_candidates = reserve_buy_candidates

        selected_sale_ids: set[str] = set()
        for index, candidate in enumerate(selected_sales):
            if index % 64 == 0 and time.monotonic() >= deadline:
                return None, ("deadline_during_sell_wash_screening",)
            selected_sale_ids.add(candidate.lot.broker_lot_id)
        mandatory_clearance_ids: set[str] = set()
        for group_index, (clearance_ids, triggers) in enumerate(wash_dependency_groups):
            if group_index % 64 == 0 and time.monotonic() >= deadline:
                return None, ("deadline_during_sell_wash_screening",)
            if len(clearance_ids) > len(selected_sale_ids):
                continue
            all_clearances_selected = True
            for clearance_index, lot_id in enumerate(clearance_ids):
                if clearance_index % 64 == 0 and time.monotonic() >= deadline:
                    return None, ("deadline_during_sell_wash_screening",)
                if lot_id not in selected_sale_ids:
                    all_clearances_selected = False
                    break
            if not all_clearances_selected:
                continue
            for trigger_index, trigger in enumerate(triggers):
                if trigger_index % 64 == 0 and time.monotonic() >= deadline:
                    return None, ("deadline_during_sell_wash_screening",)
                if trigger.lot.broker_lot_id in selected_sale_ids:
                    for clearance_index, lot_id in enumerate(clearance_ids):
                        if clearance_index % 64 == 0 and time.monotonic() >= deadline:
                            return None, ("deadline_during_sell_wash_screening",)
                        mandatory_clearance_ids.add(lot_id)
                    break
        mandatory_clearance_shares_list: list[tuple[str, Decimal]] = []
        for index, lot_id in enumerate(mandatory_clearance_ids):
            if index % 64 == 0 and time.monotonic() >= deadline:
                return None, ("deadline_during_sell_wash_screening",)
            candidate = candidate_by_id.get(lot_id)
            if candidate is None:
                return None, ("sell_wash_owner_assessment_mismatch",)
            mandatory_clearance_shares_list.append((lot_id, candidate.maximum_shares))
        if time.monotonic() >= deadline:
            return None, ("deadline_during_sell_wash_screening",)
        mandatory_clearance_shares = tuple(sorted(mandatory_clearance_shares_list))
        if time.monotonic() >= deadline:
            return None, ("deadline_during_sell_wash_screening",)
        rank_picks = buy_candidates
        # Filter against the final SELL set: a dropped gain trim can make room to BUY that ticker.
        buy_candidates = [
            candidate for candidate in buy_candidates if candidate.ticker not in selected_tickers
        ]
        harvest_sleeves = {
            position.assignment.sleeve_key
            for sale in selected_sales
            if sale.gain_total_exact < 0
            and "etf_tlh" in sale.categories
            and "allocation_exit" not in sale.categories
            and "gain_aware_stock_cleanup" not in sale.categories
            and (position := position_by_ticker.get(sale.lot.ticker.upper())) is not None
            and position.assignment is not None
        }
        prioritized_buys = set(replacements) | {
            candidate.ticker
            for candidate in buy_candidates
            if harvest_sleeves.intersection(candidate.sleeve_key)
        }
        if reserved_buy_ticker is not None or prioritized_buys:
            buy_candidates.sort(
                key=lambda candidate: (
                    candidate.ticker != reserved_buy_ticker
                    and candidate.ticker not in prioritized_buys,
                    candidate.priority,
                    candidate.ticker,
                )
            )
        available_buy_slots = max(0, order_limit - len(selected_tickers))

        def buy_row(buy: _BuyCandidate) -> dict[str, object]:
            return {
                "ticker": buy.ticker,
                "sleeve": buy.sleeve_key[0],
                "priority": buy.priority,
                "type": "ranked_etf",
                "promoted": buy.ticker == reserved_buy_ticker or buy.ticker in prioritized_buys,
            }

        detail.update(
            {
                "sell_shortlist": bounded(
                    (sale.diagnostic_row() for sale in selected_sales), len(selected_sales)
                ),
                "buy_slots": available_buy_slots,
                "buy_order_cap_near_misses": bounded(
                    (
                        buy_row(row)
                        for row in buy_candidates[
                            available_buy_slots : available_buy_slots + DETAIL_LIMIT
                        ]
                    ),
                    max(0, len(buy_candidates) - available_buy_slots),
                ),
            }
        )
        buy_candidates = buy_candidates[:available_buy_slots]
        detail.update(
            {
                "buy_shortlist": bounded(map(buy_row, buy_candidates), len(buy_candidates)),
                "last_admitted_buy": buy_row(buy_candidates[-1]) if buy_candidates else None,
                "shortlist_capacity_used": {
                    "sell_lots": len(selected_sales),
                    "sell_tickers": len(selected_tickers),
                    "total_orders": len(selected_tickers) + len(buy_candidates),
                },
            }
        )
        variant_counts = ScreeningCounts()
        for sale in selected_sales:
            if time.monotonic() >= deadline:
                return None, ("deadline_during_sell_wash_screening",)
            variant_counts.record(
                "shortlisted", "SELL", sale.lot.ticker.upper(), sale.sleeve, sale.categories
            )
        picked = {buy.ticker for buy in rank_picks}
        shortlisted = {buy.ticker for buy in buy_candidates}
        rank_near_misses = Samples()
        for sleeve, ranks in ranked_buys.items():
            for ticker, buy in ranks:
                if time.monotonic() >= deadline:
                    return None, ("deadline_during_buy_screening",)
                if buy is None:
                    continue
                if ticker in shortlisted:
                    stage = "shortlisted"
                elif ticker in selected_tickers:
                    stage = "sell_ticker_conflict"
                elif ticker in picked:
                    stage = "order_slots"
                else:
                    stage = "sleeve_rank_not_picked"
                    rank_near_misses.add(buy_row(buy) if rank_near_misses.has_room else None)
                variant_counts.record(stage, "BUY", ticker, sleeve, ("ranked_etf",))
        detail["buy_rank_near_misses"] = rank_near_misses.payload()
        detail["shortlist_counts"] = variant_counts.payload()
        loss_ids: dict[str, set[str]] = defaultdict(set)
        for sale in selected_sales:
            if sale.gain_total_exact < 0:
                loss_ids[sale.lot.ticker.upper()].add(sale.lot.broker_lot_id)
        if any(not loss_ids[ticker] for blockers in replacements.values() for ticker in blockers):
            detail["rejection"] = "replacement_trigger_not_shortlisted"
            return None, ()
        screen = _Screen(
            baseline,
            tuple(selected_sales),
            tuple(buy_candidates),
            tuple(dict.fromkeys(warnings)),
            tuple(sorted(candidate_types)),
            seen_lots,
            mandatory_clearance_shares,
            tuple(
                (buy, tuple(frozenset(loss_ids[ticker]) for ticker in blockers))
                for buy, blockers in replacements.items()
            ),
            len(variants) - 1,
        )
        return screen, ()

    # Plan only the depths exposed by the initial greedy loss signature.
    initial_losses = sale_losses(selected_sales)
    cleanup_losses = {
        sale.lot.ticker.upper()
        for sale in selected_sales
        if sale.gain_total_exact < 0
        and ("allocation_exit" in sale.categories or "gain_aware_stock_cleanup" in sale.categories)
    }
    plans: list[tuple[int, tuple[_HarvestDepth, ...]]] = [(order_limit, ())]
    truncated = False
    order_cap_pruned_prefixes = 0
    if request.sell_lot_ids is None:
        for ranks in ranked_buys.values():
            if ranks[0][0] not in initial_losses:
                continue
            options: list[_HarvestDepth] = []
            prefix: list[str] = []
            for index, (ticker, buy) in enumerate(ranks):
                if not prefix or buy is not None:
                    options.append(
                        (
                            tuple(prefix),
                            frozenset(ticker for ticker, _ in ranks[index:]),
                            ticker if prefix else None,
                        )
                    )
                if ticker not in initial_losses:
                    break
                prefix.append(ticker)
            # Independent cleanup does not need a replacement.
            if set(prefix) <= cleanup_losses:
                options.append(((), frozenset(), None))

            # Every prefix can extend with depth zero. Keep only the first four feasible
            # prefixes so rejected combinations cannot exhaust the deadline before solving.
            extended: list[tuple[int, tuple[_HarvestDepth, ...]]] = []
            for (remaining, plan), option in product(plans, reversed(options)):
                required = len(option[0]) + int(option[2] is not None)
                if required > remaining:
                    order_cap_pruned_prefixes += 1
                    continue
                if len(extended) == _HARVEST_VARIANT_LIMIT:
                    truncated = True
                    break
                extended.append((remaining - required, (*plan, option)))
            plans = extended

    evidence["plan_prefixes_pruned_by_order_cap"] = order_cap_pruned_prefixes
    evidence["plans_retained"] = len(plans)
    screens: list[_Screen] = []
    for _, combination in plans:
        if combination and time.monotonic() >= deadline:
            return tuple(screens), (_HARVEST_VARIANTS_TRUNCATED,)
        excluded_losses = frozenset(
            candidate.lot.broker_lot_id
            for _, excluded, _ in combination
            for ticker in excluded
            for candidate in candidates_by_ticker.get(ticker, ())
            if candidate.gain_total_exact < 0
        )
        replacements = {buy: prefix for prefix, _, buy in combination if buy is not None}
        selection = (
            select_sales(sell_order_capacity, excluded_losses)
            if excluded_losses
            else (selected_sales, selected_tickers, sell_trace)
        )
        if selection is None:
            return tuple(screens), (_HARVEST_VARIANTS_TRUNCATED,)
        detail: dict[str, object] = {
            "id": len(variants),
            "status": "screening",
            "regions_attempted": 0,
            "replacement_buys": bounded(iter(replacements), len(replacements)),
            "variant_excluded_loss_lots": len(excluded_losses),
        }
        variants.append(detail)
        screen, errors = finish_screen(*selection, excluded_losses, replacements, detail)
        detail["status"] = (
            "screen_incomplete"
            if errors
            else "queued"
            if screen is not None
            else "replacement_unavailable"
        )
        if errors:
            if combination and time.monotonic() >= deadline:
                return tuple(screens), (_HARVEST_VARIANTS_TRUNCATED,)
            return None, errors
        if screen is not None:
            screens.append(screen)
    return tuple(screens), (_HARVEST_VARIANTS_TRUNCATED,) if truncated else ()


def _cp_float(value: Decimal) -> float:
    return float(value)


def _model_region(
    request: OptimizerRequest,
    screen: _Screen,
    config: ObjectivePolicy,
    profile: TaxProfile,
    region: TaxAffineRegion | None,
) -> tuple[cp.Problem, tuple[cp.Variable, ...], tuple[cp.Variable, ...]]:
    inputs = request.inputs
    baseline = screen.baseline
    sell_vars = tuple(
        cp.Variable(nonneg=True, name=f"sell_{index}") for index in range(len(screen.sales))
    )
    buy_vars = tuple(
        cp.Variable(nonneg=True, name=f"buy_{index}") for index in range(len(screen.buys))
    )
    constraints: list[Any] = []
    for variable, candidate in zip(sell_vars, screen.sales, strict=True):
        constraints.append(variable <= _cp_float(candidate.maximum_shares))
    mandatory_clearance_shares = dict(screen.mandatory_clearance_shares)
    for variable, candidate in zip(sell_vars, screen.sales, strict=True):
        lot_id = candidate.lot.broker_lot_id
        minimum = mandatory_clearance_shares.get(lot_id, _ZERO)
        if request.sell_lot_ids is not None and lot_id in request.sell_lot_ids:
            # Enforce the minimum positive lot sale floor for lots selected in group re-solve.
            minimum = max(minimum, min(_SUBSET_MIN_SELL_SHARES, candidate.maximum_shares))
        if minimum > _ZERO:
            constraints.append(variable >= _cp_float(minimum))
    for variable, candidate in zip(buy_vars, screen.buys, strict=True):
        constraints.append(variable <= _cp_float(candidate.maximum_shares))

    sell_by_ticker: dict[str, list[tuple[int, _SaleCandidate]]] = defaultdict(list)
    for index, candidate in enumerate(screen.sales):
        sell_by_ticker[candidate.lot.ticker.upper()].append((index, candidate))
    current_positions = {row.ticker.upper(): row for row in inputs.positions}
    sleeve_deltas: dict[str, Any] = defaultdict(lambda: cp.Constant(0.0))
    cash_resolution = resolve_cash(inputs.policy.allocation)
    cash_path = (
        (cash_resolution.assignment.sleeve_key,) if cash_resolution.assignment is not None else ()
    )
    us_etf_delta: Any = cp.Constant(0.0)
    sell_proceeds: Any = cp.Constant(0.0)
    buy_spend: Any = cp.Constant(0.0)
    realized_st: Any = cp.Constant(0.0)
    realized_lt: Any = cp.Constant(0.0)
    net_st_gain_budget: Any = cp.Constant(0.0)
    net_lt_gain_budget: Any = cp.Constant(0.0)
    lot_cleanup: Any = cp.Constant(0.0)
    position_cleanup: Any = cp.Constant(0.0)

    for ticker, rows in sell_by_ticker.items():
        position = current_positions[ticker]
        if position.assignment is None:
            continue
        path = (position.assignment.sleeve_key,)
        position_value_per_share = (
            rows[0][1].execution_price
            if inputs.uses_etrade_market_quotes
            else position.market_value_usd / position.shares
        )
        total_ticker_shares: Any = cp.Constant(0.0)
        for index, candidate in rows:
            variable = sell_vars[index]
            total_ticker_shares += variable
            sell_proceeds += _cp_float(candidate.execution_price) * variable

            for key in path:
                sleeve_deltas[key] -= _cp_float(position_value_per_share) * variable
            if position.assignment.us_bucket == "etf":
                us_etf_delta -= _cp_float(position_value_per_share) * variable
            gain = candidate.gain_per_share
            if candidate.term == "ST":
                realized_st += _cp_float(gain) * variable
                if gain > 0:
                    net_st_gain_budget += _cp_float(gain) * variable
            else:
                realized_lt += _cp_float(gain) * variable
                if gain > 0:
                    net_lt_gain_budget += _cp_float(gain) * variable
            lot_cleanup += variable / _cp_float(candidate.maximum_shares)
        for key in cash_path:
            sleeve_deltas[key] += sum(
                _cp_float(candidate.execution_price) * sell_vars[index] for index, candidate in rows
            )
        position_cleanup += total_ticker_shares / _cp_float(position.shares)

    for index, candidate in enumerate(screen.buys):
        variable = buy_vars[index]
        amount = _cp_float(candidate.execution_price) * variable
        buy_spend += amount

        for key in candidate.sleeve_key:
            sleeve_deltas[key] += amount
        if candidate.us_bucket == "etf":
            us_etf_delta += amount
        for key in cash_path:
            sleeve_deltas[key] -= amount

    constraints.append(_cp_float(inputs.account.cash_usd) + sell_proceeds - buy_spend >= 0)
    constraints.append(
        _cp_float(inputs.account.settled_buying_power_usd) + sell_proceeds - buy_spend >= 0
    )

    gain_budget = inputs.policy.settings.gain_budget_usd
    if gain_budget is not None:
        constraints.append(net_st_gain_budget + net_lt_gain_budget <= _cp_float(gain_budget))

    max_tax = inputs.policy.settings.max_incremental_tax_cost_usd
    if max_tax is not None and not max_tax.is_finite():
        raise ValueError("invalid decimal policy setting: max_incremental_tax_cost_usd")
    incremental_tax: Any = cp.Constant(0.0)
    if region is not None:
        post_st = _cp_float(profile.baseline_st_net_usd) + realized_st
        post_lt = _cp_float(profile.baseline_lt_net_usd) + realized_lt
        for half_plane in region.inequalities:
            constraints.append(
                _cp_float(half_plane.short_term_coefficient) * post_st
                + _cp_float(half_plane.long_term_coefficient) * post_lt
                <= _cp_float(half_plane.upper_bound_usd)
            )
        baseline_tax = tax_value(profile, profile.baseline_st_net_usd, profile.baseline_lt_net_usd)
        assert baseline_tax is not None
        incremental_tax = (
            _cp_float(region.short_term_coefficient) * post_st
            + _cp_float(region.long_term_coefficient) * post_lt
            + _cp_float(region.constant_usd)
            - _cp_float(baseline_tax)
        )
        if max_tax is not None:
            constraints.append(incremental_tax <= _cp_float(max_tax))
    elif max_tax is not None and (screen.sales or screen.buys):
        # Without complete rates the configured tax-cost cap cannot be independently proven.
        constraints.extend(variable == 0 for variable in (*sell_vars, *buy_vars))
    total = baseline.current.portfolio_total_usd
    sleeve_by_key = {row.key: row for row in inputs.policy.allocation.sleeves}
    target_by_key = {row.sleeve_key: row for row in baseline.allocation.target.sleeves}
    current_values = dict(baseline.current.sleeve_values_usd)
    post_values = {
        key: _cp_float(current_values.get(key, _ZERO)) + sleeve_deltas[key] for key in target_by_key
    }
    post_weights = {key: post_values[key] * _cp_float(_HUNDRED / total) for key in target_by_key}
    allocation_terms: list[Any] = []
    band_terms: list[Any] = []
    for key, target_row in target_by_key.items():
        current_value = current_values.get(key, _ZERO)
        post_weight = post_weights[key]
        sleeve = sleeve_by_key[key]
        target = target_row.target_whole_portfolio_pct
        band = sleeve.drift_band_pp or _ZERO
        current_weight = current_value * _HUNDRED / total if total else _ZERO
        deviation = post_weight - _cp_float(target)
        allocation_terms.append(cp.square(deviation / _cp_float(_HUNDRED)))
        band_terms.append(cp.pos(cp.abs(deviation) - _cp_float(band)) / _cp_float(_HUNDRED))
        lower_bound = min(current_weight, target - band)
        upper_bound = max(current_weight, target + band)
        constraints.append(post_weight >= _cp_float(lower_bound))
        constraints.append(post_weight <= _cp_float(upper_bound))

    mix_terms: list[Any] = []
    us_sleeve = next(
        (row for row in inputs.policy.allocation.sleeves if row.direct_index_container), None
    )
    if us_sleeve is not None:
        current_etf_value = dict(baseline.current.us_etf_values_usd).get(us_sleeve.key, _ZERO)
        us_post_value = post_values[us_sleeve.key]
        etf_post_value = _cp_float(current_etf_value) + us_etf_delta
        target_etf_fraction = inputs.policy.allocation.us_etf_target_pct / _HUNDRED
        total_weight = _cp_float(total)
        mix_deviation = (
            etf_post_value / total_weight
            - _cp_float(target_etf_fraction) * us_post_value / total_weight
        )
        strategic_fraction = target_by_key[us_sleeve.key].target_whole_portfolio_pct / _HUNDRED
        mix_scale = max(strategic_fraction, Decimal("0.01")) if strategic_fraction > _ZERO else _ONE
        mix_terms.append(cp.square(mix_deviation / _cp_float(mix_scale)))
    cleanup_denominator = max(1, baseline.lot_count_before + baseline.position_count_before)
    cleanup_reward = (lot_cleanup + position_cleanup) / cleanup_denominator
    objective = cp.Minimize(
        _cp_float(config.weight("objective_band_weight")) * sum(band_terms, cp.Constant(0.0))
        + _cp_float(config.weight("objective_allocation_weight"))
        * sum(allocation_terms, cp.Constant(0.0))
        + _cp_float(config.weight("objective_allocation_weight")) * sum(mix_terms, cp.Constant(0.0))
        + _cp_float(config.weight("objective_tax_weight")) * incremental_tax / _cp_float(total)
        - _cp_float(config.weight("objective_cleanup_weight")) * cleanup_reward
    )
    problem = cp.Problem(objective, constraints)
    return problem, sell_vars, buy_vars


def _solve_problem(
    problem: cp.Problem,
    deadline: float,
    regions_remaining: int,
    attempts: list[tuple[str, str]],
) -> tuple[str | None, str]:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None, "deadline_exceeded"
    downstream_reserve = min(
        _DOWNSTREAM_TIME_RESERVE_SECONDS,
        remaining * _DOWNSTREAM_TIME_RESERVE_FRACTION,
    )
    solver_budget = remaining - downstream_reserve
    if solver_budget <= 0:
        return None, "deadline_exceeded_with_downstream_reserve"
    native_limit = solver_budget / max(1, regions_remaining)
    try:
        problem.solve(
            solver=cp.OSQP,
            verbose=False,
            warm_start=False,
            max_iter=20000,
            eps_abs=1e-7,
            eps_rel=1e-7,
            time_limit=native_limit,
        )
        status = problem.status
        attempts.append(("OSQP", status))
        if status in {cp.OPTIMAL, cp.OPTIMAL_INACCURATE, cp.INFEASIBLE}:
            return "OSQP", status
    except cp.error.SolverError, ValueError, TypeError:
        attempts.append(("OSQP", "solver_error"))
    remaining = deadline - time.monotonic()
    if remaining <= downstream_reserve:
        return None, "deadline_exceeded_after_osqp_with_downstream_reserve"
    fallback_limit = remaining - downstream_reserve
    try:
        problem.solve(solver=cp.CLARABEL, verbose=False, time_limit=fallback_limit)
        attempts.append(("CLARABEL", problem.status))
        return "CLARABEL", problem.status
    except cp.error.SolverError, ValueError, TypeError:
        attempts.append(("CLARABEL", "solver_error"))
        return None, "solver_error"


def _canonical_legs(
    screen: _Screen,
    sell_values: tuple[Decimal, ...],
    buy_values: tuple[Decimal, ...],
) -> tuple[ConsolidatedLeg, ...]:
    allocations: dict[str, list[LotAllocation]] = defaultdict(list)
    prices: dict[str, Decimal] = {}
    for candidate, shares in zip(screen.sales, sell_values, strict=True):
        if shares <= 0:
            continue
        ticker = candidate.lot.ticker.upper()
        allocations[ticker].append(LotAllocation(candidate.lot.broker_lot_id, shares))
        prices[ticker] = candidate.execution_price
    sells: list[ConsolidatedLeg] = []
    for ticker in sorted(allocations):
        lot_allocations = tuple(sorted(allocations[ticker], key=lambda item: item.broker_lot_id))
        shares = exact_sum(row.shares for row in lot_allocations)
        sells.append(
            ConsolidatedLeg(
                leg_id=f"sell:{ticker}",
                side="SELL",
                ticker=ticker,
                shares=shares,
                estimated_unit_price_usd=prices[ticker],
                selected_lots=lot_allocations,
                sequence=0,
                group_ids=(f"sale:{ticker}",),
            )
        )
    sale_groups = tuple(leg.group_ids[0] for leg in sells)
    dependencies = tuple(leg.leg_id for leg in sells)
    buys: list[ConsolidatedLeg] = []
    for candidate, shares in zip(screen.buys, buy_values, strict=True):
        if shares <= 0:
            continue
        buys.append(
            ConsolidatedLeg(
                leg_id=f"buy:{candidate.ticker}",
                side="BUY",
                ticker=candidate.ticker,
                shares=shares,
                estimated_unit_price_usd=candidate.execution_price,
                depends_on_leg_ids=dependencies,
                sequence=1,
                group_ids=sale_groups or (f"buy:{candidate.ticker}",),
            )
        )
    return (*sells, *buys)


def _decimal_solution(
    value: object,
    maximum: Decimal,
    minimum: Decimal = _ZERO,
    snap_tolerance: Decimal = _ZERO,
    increment: Decimal | None = None,
) -> Decimal:
    if value is None:
        return _ZERO
    shape = getattr(value, "shape", None)
    if shape is not None and shape != ():
        return _ZERO
    item = getattr(value, "item", None)
    if callable(item):
        try:
            value = item()
        except TypeError, ValueError:
            return _ZERO
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return _ZERO
    try:
        numeric = float(value)
    except OverflowError, TypeError, ValueError:
        return _ZERO
    if not math.isfinite(numeric) or numeric <= 0:
        return _ZERO
    try:
        raw = min(Decimal(str(value)), maximum)
    except ArithmeticError, TypeError, ValueError:
        return _ZERO
    if minimum == _ZERO and snap_tolerance > _ZERO and raw <= snap_tolerance:
        return _ZERO
    if minimum > raw and minimum - raw <= snap_tolerance:
        raw = minimum
    if snap_tolerance > _ZERO and maximum - raw <= snap_tolerance:
        raw = maximum
    if increment is None:
        return raw
    if snap_tolerance > _ZERO and raw > _ZERO:
        ceiled = ceil_to_increment(raw, increment)
        if ceiled <= maximum and ceiled - raw <= snap_tolerance:
            return ceiled
    return floor_to_increment(raw, increment)


def _scaled_legs(
    legs: tuple[ConsolidatedLeg, ...],
    factor: Decimal,
    mandatory_clearance_shares: tuple[tuple[str, Decimal], ...] = (),
) -> tuple[ConsolidatedLeg, ...]:
    required_clearance = dict(mandatory_clearance_shares)
    scaled: list[ConsolidatedLeg] = []
    for leg in legs:
        if leg.side == "SELL":
            allocations = tuple(
                LotAllocation(
                    row.broker_lot_id,
                    required_clearance.get(row.broker_lot_id, exact_product(row.shares, factor)),
                )
                for row in leg.selected_lots
            )
            allocations = tuple(row for row in allocations if row.shares > 0)
            shares = exact_sum(row.shares for row in allocations)
            if not allocations:
                continue
            scaled.append(
                ConsolidatedLeg(
                    leg.leg_id,
                    leg.side,
                    leg.ticker,
                    shares,
                    leg.estimated_unit_price_usd,
                    allocations,
                    (),
                    leg.sequence,
                    leg.group_ids,
                )
            )
        else:
            shares = floor_to_increment(exact_product(leg.shares, factor), BUY_SHARE_INCREMENT)
            if shares <= 0:
                continue
            scaled.append(
                ConsolidatedLeg(
                    leg.leg_id,
                    leg.side,
                    leg.ticker,
                    shares,
                    leg.estimated_unit_price_usd,
                    (),
                    tuple(item.leg_id for item in scaled if item.side == "SELL"),
                    1,
                    leg.group_ids,
                )
            )
    return tuple(scaled)


def _repair_and_validate(
    inputs: FinancialInputs,
    legs: tuple[ConsolidatedLeg, ...],
    deadline: float,
    mandatory_clearance_shares: tuple[tuple[str, Decimal], ...] = (),
    minimum_sell_shares: tuple[tuple[str, Decimal], ...] = (),
    harvest_buy_blockers: tuple[tuple[str, tuple[frozenset[str], ...]], ...] = (),
    trace: Samples | None = None,
) -> tuple[tuple[ConsolidatedLeg, ...] | None, CandidateValidation | None, int]:
    required_clearance = dict(mandatory_clearance_shares)
    attempts = 0
    minimums = dict(minimum_sell_shares)
    cash_assignment = resolve_cash(inputs.policy.allocation).assignment

    def with_dependencies(
        rows: tuple[ConsolidatedLeg, ...],
    ) -> tuple[ConsolidatedLeg, ...]:
        sell_ids = tuple(leg.leg_id for leg in rows if leg.side == "SELL")
        return tuple(
            replace(
                leg,
                depends_on_leg_ids=sell_ids if leg.side == "BUY" else (),
                sequence=1 if leg.side == "BUY" else 0,
            )
            for leg in rows
        )

    def check(
        rows: tuple[ConsolidatedLeg, ...],
        action: str,
        factor: Decimal,
        trigger: tuple[str, ...] = (),
    ) -> tuple[tuple[ConsolidatedLeg, ...], CandidateValidation]:
        nonlocal attempts
        filtered = with_dependencies(rows)
        validation = validate_candidate(inputs, filtered, deadline)
        if trace is not None:
            trace.add(
                {
                    "action": action,
                    "factor": str(factor),
                    "accepted": validation.accepted,
                    "reasons": bounded(validation.reasons, len(validation.reasons)),
                    "trigger": bounded(trigger, len(trigger)),
                }
                if trace.has_room
                else None
            )
        if harvest_buy_blockers and not validation.accepted and time.monotonic() < deadline:
            sold_ids = {lot.broker_lot_id for leg in rows for lot in leg.selected_lots}
            drop_buys = {
                ticker
                for ticker, blockers in harvest_buy_blockers
                if any(ids.isdisjoint(sold_ids) for ids in blockers)
            }
            fallback = tuple(
                leg for leg in filtered if leg.side != "BUY" or leg.ticker not in drop_buys
            )
            if fallback != filtered:
                attempts += 1
                fallback_validation = validate_candidate(inputs, fallback, deadline)
                if trace is not None:
                    trace.add(
                        {
                            "action": "drop_buy_missing_harvest_sale",
                            "accepted": fallback_validation.accepted,
                            "reasons": bounded(
                                fallback_validation.reasons, len(fallback_validation.reasons)
                            ),
                            "trigger": bounded(validation.reasons, len(validation.reasons)),
                        }
                        if trace.has_room
                        else None
                    )
                if fallback_validation.accepted:
                    return fallback, fallback_validation
        return filtered, validation

    factors = (Decimal(1), Decimal("0.75"), Decimal("0.5"), Decimal("0.25"))
    trigger: tuple[str, ...] = ()
    for factor in factors:
        if time.monotonic() >= deadline:
            return None, None, attempts
        attempts += 1
        candidate = legs if factor == 1 else _scaled_legs(legs, factor, mandatory_clearance_shares)
        candidate_clearance: dict[str, Fraction] = defaultdict(Fraction)
        for leg in candidate:
            if leg.side == "SELL":
                for allocation in leg.selected_lots:
                    candidate_clearance[allocation.broker_lot_id] += Fraction(allocation.shares)
        if any(
            candidate_clearance.get(lot_id, Fraction(0)) != Fraction(shares)
            for lot_id, shares in required_clearance.items()
        ):
            mismatch = ("mandatory_clearance_quantity_mismatch",)
            if trace is not None:
                trace.add(
                    {
                        "action": "scale",
                        "factor": str(factor),
                        "accepted": False,
                        "reasons": bounded(mismatch, len(mismatch)),
                        "trigger": bounded(trigger, len(trigger)),
                    }
                    if trace.has_room
                    else None
                )
            trigger = mismatch
            continue
        filtered, validation = check(
            candidate, "validate" if factor == 1 else "scale", factor, trigger
        )
        trigger = validation.reasons
        if validation.accepted:
            return filtered, validation, attempts
        if any(leg.side == "BUY" for leg in candidate) and (
            "accounting:insufficient_cash" in validation.reasons
            or (
                cash_assignment is not None
                and f"sleeve_drift_worsened:{cash_assignment.sleeve_key}" in validation.reasons
                and validation.evaluation is not None
            )
        ):
            position_mark_source = (
                inputs.uses_implied_position_marks or inputs.uses_etrade_planning_marks
            )
            if validation.evaluation is not None:
                cash_delta: Fraction | None = (
                    validation.evaluation.proposed_exact.cash_usd
                    - Fraction(inputs.account.cash_usd)
                )
            else:
                cash_delta = Fraction(inputs.account.cash_usd)
                for leg in candidate:
                    if time.monotonic() >= deadline:
                        return None, None, attempts
                    unit_price = (
                        planning_mark_fraction_from_inputs(inputs, leg.ticker)
                        if position_mark_source
                        else Fraction(leg.estimated_unit_price_usd)
                    )
                    if unit_price is None:
                        cash_delta = None
                        break
                    notional = Fraction(leg.shares) * unit_price
                    cash_delta += notional if leg.side == "SELL" else -notional
            if cash_delta is not None:
                increasing = cash_delta < 0
                remaining_cash = abs(cash_delta)
                adjustments: dict[str, Decimal] = {}
                lot_limits = (
                    (
                        {
                            effect.broker_lot_id: effect.shares_before
                            for effect in validation.evaluation.lot_effects
                        }
                        if validation.evaluation is not None
                        else {lot.broker_lot_id: lot.shares for lot in inputs.lots}
                    )
                    if increasing
                    else {}
                )
                if remaining_cash > 0:
                    for leg in candidate:
                        if time.monotonic() >= deadline:
                            return None, None, attempts
                        if leg.side != "SELL":
                            continue
                        unit_price = (
                            planning_mark_fraction_from_inputs(inputs, leg.ticker)
                            if position_mark_source
                            else Fraction(leg.estimated_unit_price_usd)
                        )
                        if unit_price is None or unit_price <= 0:
                            continue
                        for allocation in leg.selected_lots:
                            if time.monotonic() >= deadline:
                                return None, None, attempts
                            lot_id = allocation.broker_lot_id
                            if lot_id in required_clearance:
                                continue
                            available = (
                                exact_difference(lot_limits.get(lot_id, _ZERO), allocation.shares)
                                if increasing
                                else exact_difference(
                                    allocation.shares, minimums.get(lot_id, _ZERO)
                                )
                            )
                            if available <= 0:
                                continue
                            available_cash = Fraction(available) * unit_price
                            if available_cash <= remaining_cash:
                                adjustment = available
                                if increasing and Fraction(adjustment) > Fraction(
                                    _SOLVER_ROUNDING_TOLERANCE
                                ):
                                    continue
                                adjustments[lot_id] = adjustment
                                remaining_cash -= available_cash
                            else:
                                adjustment_exact = remaining_cash / unit_price
                                if not fraction_is_decimal_terminating(adjustment_exact):
                                    continue
                                adjustment = fraction_to_decimal(adjustment_exact)
                                if adjustment <= 0 or adjustment > available:
                                    continue
                                if increasing and Fraction(adjustment) > Fraction(
                                    _SOLVER_ROUNDING_TOLERANCE
                                ):
                                    continue
                                adjustments[lot_id] = adjustment
                                remaining_cash = Fraction(0)
                            if remaining_cash == 0:
                                break
                        if remaining_cash == 0:
                            break
                if adjustments and remaining_cash == 0:
                    reconciled: list[ConsolidatedLeg] = []
                    for leg in candidate:
                        if time.monotonic() >= deadline:
                            return None, None, attempts
                        if leg.side != "SELL":
                            reconciled.append(leg)
                            continue
                        allocations: list[LotAllocation] = []
                        for allocation in leg.selected_lots:
                            adjustment = adjustments.get(allocation.broker_lot_id, _ZERO)
                            shares = (
                                exact_sum((allocation.shares, adjustment))
                                if increasing
                                else exact_difference(allocation.shares, adjustment)
                            )
                            if shares > 0:
                                allocations.append(replace(allocation, shares=shares))
                        if allocations:
                            selected_lots = tuple(allocations)
                            reconciled.append(
                                replace(
                                    leg,
                                    shares=exact_sum(row.shares for row in selected_lots),
                                    selected_lots=selected_lots,
                                )
                            )
                    attempts += 1
                    if time.monotonic() >= deadline:
                        return None, None, attempts
                    reconciled_candidate, reconciled_validation = check(
                        tuple(reconciled),
                        "reconcile_cash_by_adjusting_sells",
                        factor,
                        validation.reasons,
                    )
                    if reconciled_validation.accepted:
                        return reconciled_candidate, reconciled_validation, attempts
    return None, None, attempts


def _package_versions() -> tuple[tuple[str, str], ...]:
    packages = ("cvxpy", "osqp", "clarabel")
    versions: list[tuple[str, str]] = []
    for package in packages:
        try:
            installed_version = version(package)
        except PackageNotFoundError:
            installed_version = "not-installed"
        versions.append((package, installed_version))
    return tuple(versions)


def _metadata(
    inputs: FinancialInputs,
    status: str,
    solver: str | None,
    solver_statuses: tuple[str, ...],
    started: float,
    screen_started: float,
    solve_started: float,
    regions_considered: int,
    regions_solved: int,
    region_complete: bool,
    screened_lots: int,
    selected_ids: tuple[str, ...],
    candidate_types: tuple[str, ...],
    objective: Decimal | None,
    baseline_objective: Decimal | None,
    tax_benefit: Decimal | None,
    trading_cost: Decimal | None,
    rounding_attempts: int,
    warnings: tuple[str, ...],
    group_priorities: tuple[TradeGroupPriority, ...] = (),
    solve_seconds: float = 0.0,
    repair_validate_rank_seconds: float = 0.0,
) -> OptimizerMetadata:
    solver_versions = _package_versions()
    metadata_finished = time.monotonic()
    return OptimizerMetadata(
        input_generation=inputs.source_generation,
        source_checksum=inputs.source_checksum,
        status=status,
        solver=solver,
        solver_statuses=solver_statuses,
        elapsed_seconds=max(0.0, metadata_finished - started),
        screening_seconds=max(0.0, solve_started - screen_started),
        solve_seconds=max(0.0, solve_seconds),
        tax_regions_considered=regions_considered,
        tax_regions_solved=regions_solved,
        tax_region_search_complete=region_complete,
        quantity_grid_search_complete=False,
        screened_lot_count=screened_lots,
        selected_lot_ids=selected_ids,
        candidate_types=candidate_types,
        objective_value=objective,
        baseline_objective_value=baseline_objective,
        estimated_tax_benefit_usd=tax_benefit,
        estimated_trading_cost_usd=trading_cost,
        rounding_attempts=rounding_attempts,
        warnings=tuple(dict.fromkeys((*warnings, _QUANTITY_GRID_SEARCH_INCOMPLETE))),
        implementation_version=OPTIMIZER_IMPLEMENTATION_VERSION,
        solver_versions=solver_versions,
        trade_group_priorities=group_priorities,
        repair_validate_rank_seconds=max(0.0, repair_validate_rank_seconds),
    )


def _trade_group_components(
    legs: tuple[ConsolidatedLeg, ...],
) -> tuple[tuple[tuple[str, ...], tuple[ConsolidatedLeg, ...]], ...]:
    group_ids_by_leg = {
        leg.leg_id: leg.group_ids or (f"{leg.side.lower()}:{leg.ticker}",) for leg in legs
    }
    roots = {group_id: group_id for ids in group_ids_by_leg.values() for group_id in ids}

    def find(group_id: str) -> str:
        root = roots[group_id]
        while root != roots[root]:
            roots[root] = roots[roots[root]]
            root = roots[root]
        roots[group_id] = root
        return root

    def union(left: str, right: str) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            roots[right_root] = left_root

    legs_by_id = {leg.leg_id: leg for leg in legs}
    for leg in legs:
        ids = group_ids_by_leg[leg.leg_id]
        for group_id in ids[1:]:
            union(ids[0], group_id)
        for dependency in leg.depends_on_leg_ids:
            parent = legs_by_id.get(dependency)
            if parent is not None:
                for group_id in group_ids_by_leg[parent.leg_id]:
                    union(ids[0], group_id)

    groups_by_root: dict[str, set[str]] = defaultdict(set)
    for group_id in roots:
        groups_by_root[find(group_id)].add(group_id)
    legs_by_root: dict[str, list[ConsolidatedLeg]] = defaultdict(list)
    for leg in legs:
        legs_by_root[find(group_ids_by_leg[leg.leg_id][0])].append(leg)
    components = sorted(groups_by_root.items(), key=lambda item: tuple(sorted(item[1])))
    return tuple(
        (tuple(sorted(group_ids)), tuple(legs_by_root[root])) for root, group_ids in components
    )


def _cohere_trade_group_legs(legs: tuple[ConsolidatedLeg, ...]) -> tuple[ConsolidatedLeg, ...]:
    canonical_id_by_leg: dict[str, str] = {}
    for member_ids, component_legs in _trade_group_components(legs):
        canonical_id = member_ids[0]
        for leg in component_legs:
            canonical_id_by_leg[leg.leg_id] = canonical_id
    return tuple(replace(leg, group_ids=(canonical_id_by_leg[leg.leg_id],)) for leg in legs)


def _group_priorities(
    inputs: FinancialInputs,
    screen: _Screen,
    baseline: CandidateValidation,
    legs: tuple[ConsolidatedLeg, ...],
    deadline: float,
) -> tuple[tuple[TradeGroupPriority, ...], tuple[str, ...]]:
    baseline_components_exact = dict(baseline.objective_components_exact)
    if not baseline_components_exact:
        baseline_components_exact = {
            key: Fraction(value) for key, value in baseline.objective_components
        }
    if not baseline_components_exact:
        return (), ("trade_group_priority_components_unavailable",)
    candidates_by_lot = {row.lot.broker_lot_id: row for row in screen.sales}
    ranked: list[tuple[Fraction | None, TradeGroupPriority]] = []
    warnings: list[str] = []
    components = _trade_group_components(legs)
    for group_ids, component_legs in components:
        canonical_group_id = group_ids[0]
        if time.monotonic() >= deadline:
            warnings.append("trade_group_priority_deadline_incomplete")
            score = None
            score_exact = None
            component_deltas: tuple[tuple[str, Decimal], ...] = ()
            rationale = ("Exact objective recomputation skipped at the shared deadline.",)
        else:
            validation = validate_candidate(inputs, component_legs, deadline)
            rationale_parts = [
                "Score is the exact no-trade objective minus the connected trade group's objective, recomputed from owner-validated inputs.",
                f"Connected legs: {', '.join(leg.leg_id for leg in component_legs)}.",
                f"Original member group IDs: {', '.join(group_ids)}.",
            ]
            group_types = sorted(
                {
                    candidate_type
                    for leg in component_legs
                    if leg.side == "SELL"
                    for allocation in leg.selected_lots
                    for candidate in (candidates_by_lot.get(allocation.broker_lot_id),)
                    if candidate is not None
                    for candidate_type in candidate.categories
                }
            )
            if group_types:
                rationale_parts.append(f"Configured candidate types: {', '.join(group_types)}.")
            buy_tickers = sorted({leg.ticker for leg in component_legs if leg.side == "BUY"})
            if buy_tickers:
                rationale_parts.append(
                    f"Funding and replacement BUYs included: {', '.join(buy_tickers)}."
                )
            if not validation.accepted:
                rationale_parts.append(
                    "Connected-group score is diagnostic, not executable: "
                    + ", ".join(validation.reasons)
                    + "."
                )
            if validation.objective_components_exact or validation.objective_components:
                group_components_exact = dict(validation.objective_components_exact)
                if not group_components_exact:
                    group_components_exact = {
                        key: Fraction(value) for key, value in validation.objective_components
                    }
                component_deltas_exact = tuple(
                    (key, baseline_value - group_components_exact.get(key, baseline_value))
                    for key, baseline_value in baseline_components_exact.items()
                )
                component_deltas = tuple(
                    (key, fraction_to_decimal(value)) for key, value in component_deltas_exact
                )
                score_exact = sum((value for _, value in component_deltas_exact), Fraction(0))
                score = fraction_to_decimal(score_exact)
            else:
                component_deltas = ()
                score = None
                score_exact = None
                rationale_parts.extend(
                    f"Connected group validation: {reason}." for reason in validation.reasons
                )
            rationale = tuple(rationale_parts)
        ranked.append(
            (
                score_exact,
                TradeGroupPriority(canonical_group_id, 0, score, component_deltas, rationale),
            )
        )
    ranked.sort(
        key=lambda item: (
            item[0] is None,
            -(item[0] or Fraction(0)),
            item[1].group_id,
        )
    )
    priorities = tuple(
        TradeGroupPriority(
            row.group_id, rank, row.priority_score, row.objective_components, row.rationale
        )
        for rank, (_score_exact, row) in enumerate(ranked, start=1)
    )
    return priorities, tuple(warnings)


def optimize_worker(request: OptimizerRequest, computation_deadline: float) -> OptimizerResult:
    """Run exact-tax-region relaxations and repair to 0.01-share BUYs and exact SELL quantities."""
    counts = ScreeningCounts()
    variants: list[dict[str, object]] = []
    settings = request.inputs.policy.settings
    evidence: dict[str, object] = {
        "version": 1,
        "mode": "initial" if request.sell_lot_ids is None else "subset",
        "caps": {
            "sell_tickers": settings.max_sell_tickers_per_batch,
            "sell_lots": settings.max_sell_lots_per_batch,
            "total_orders": settings.max_total_orders_per_batch,
        },
        "variants": variants,
        "screen_status": "not_started",
        "harvest_variant_search_truncated": None,
        "no_trade_objective": None,
        "winning_region": None,
    }
    result = _optimize(request, computation_deadline, counts, variants, evidence)
    evidence.update(
        {
            "worker_status": result.status,
            "screening": {**counts.payload(), "wash_blocks": counts.wash_blocks.payload()},
            "solver_versions": dict(result.metadata.solver_versions),
            "tax_region_search_complete": result.metadata.tax_region_search_complete,
            "quantity_grid_search_complete": result.metadata.quantity_grid_search_complete,
        }
    )
    if result.status not in {"ready", "no_trade"} and not result.legs:
        evidence["winning_region"] = None
        evidence.pop("winning_shortlist_final_counts", None)
    for variant in variants:
        if variant["status"] == "queued":
            variant["status"] = "not_solved"
        if result.status == "deadline_exceeded" and variant["status"] == "incumbent":
            variant["status"] = "incumbent_discarded_at_deadline"
    return replace(result, metadata=replace(result.metadata, decision_diagnostics=evidence))


def _optimize(
    request: OptimizerRequest,
    computation_deadline: float,
    counts: ScreeningCounts,
    variants: list[dict[str, object]],
    evidence: dict[str, object],
) -> OptimizerResult:
    started = time.monotonic()
    inputs = request.inputs
    config, config_errors = read_objective_policy(inputs)
    if config is None:
        meta = _metadata(
            inputs,
            "configuration_required",
            None,
            (),
            started,
            started,
            time.monotonic(),
            0,
            0,
            False,
            0,
            (),
            (),
            None,
            None,
            None,
            None,
            0,
            config_errors,
        )
        return OptimizerResult("configuration_required", (), meta)
    _, _, _, screening_errors = _read_screening_policy(inputs)
    if screening_errors:
        meta = _metadata(
            inputs,
            "configuration_required",
            None,
            (),
            started,
            started,
            time.monotonic(),
            0,
            0,
            False,
            0,
            (),
            (),
            None,
            None,
            None,
            None,
            0,
            screening_errors,
        )
        return OptimizerResult("configuration_required", (), meta)
    limits = _configured_limits(inputs)
    if limits is None:
        warnings = ("configuration_required:batch_limits_and_cash_policy",)
        meta = _metadata(
            inputs,
            "configuration_required",
            None,
            (),
            started,
            started,
            time.monotonic(),
            0,
            0,
            False,
            0,
            (),
            (),
            None,
            None,
            None,
            None,
            0,
            warnings,
        )
        return OptimizerResult("configuration_required", (), meta)
    target_errors = _validate_target_sums(inputs)
    if target_errors:
        meta = _metadata(
            inputs,
            "configuration_required",
            None,
            (),
            started,
            started,
            time.monotonic(),
            0,
            0,
            False,
            0,
            (),
            (),
            None,
            None,
            None,
            None,
            0,
            target_errors,
        )
        return OptimizerResult("configuration_required", (), meta)
    if time.monotonic() >= computation_deadline:
        meta = _metadata(
            inputs,
            "deadline_exceeded",
            None,
            (),
            started,
            started,
            time.monotonic(),
            0,
            0,
            False,
            0,
            (),
            (),
            None,
            None,
            None,
            None,
            0,
            ("computation_deadline_exceeded",),
        )
        return OptimizerResult("deadline_exceeded", (), meta)

    screen_started = time.monotonic()
    screens, screen_errors = _screen(
        request, config, computation_deadline, counts, variants, evidence
    )
    evidence["screen_status"] = "incomplete" if screen_errors else "complete"
    evidence["screen_reasons"] = bounded(screen_errors, len(screen_errors))
    variants_truncated = _HARVEST_VARIANTS_TRUNCATED in screen_errors
    evidence["harvest_variant_search_truncated"] = variants_truncated
    solve_started = time.monotonic()
    if not screens or solve_started >= computation_deadline:
        if solve_started >= computation_deadline or any(
            "deadline" in error for error in screen_errors
        ):
            status = "deadline_exceeded"
        elif variants_truncated:
            status = "search_incomplete"
        elif any(
            "configuration_required:" in error or "invalid_configuration:" in error
            for error in screen_errors
        ):
            status = "configuration_required"
        else:
            status = "infeasible"
        meta = _metadata(
            inputs,
            status,
            None,
            (),
            started,
            screen_started,
            solve_started,
            0,
            0,
            False,
            0,
            (),
            (),
            None,
            None,
            None,
            None,
            0,
            screen_errors,
        )
        return OptimizerResult(status, (), meta)
    screen = best_screen = screens[0]
    baseline_validation_started = time.monotonic()
    baseline_result = validate_candidate(inputs, (), computation_deadline)
    repair_validate_rank_seconds = max(0.0, time.monotonic() - baseline_validation_started)
    if (
        not baseline_result.accepted
        or baseline_result.objective_value is None
        or baseline_result.objective_value_exact is None
    ):
        if time.monotonic() >= computation_deadline:
            status = "deadline_exceeded"
        elif any(
            "configuration_required" in reason or "invalid_configuration" in reason
            for reason in baseline_result.reasons
        ):
            status = "configuration_required"
        else:
            status = "infeasible"
        meta = _metadata(
            inputs,
            status,
            None,
            (),
            started,
            screen_started,
            solve_started,
            0,
            0,
            False,
            screen.screened_lot_count,
            (),
            screen.candidate_types,
            None,
            None,
            None,
            None,
            0,
            (*screen.warnings, *screen_errors, *baseline_result.reasons),
            repair_validate_rank_seconds=repair_validate_rank_seconds,
        )
        return OptimizerResult(meta.status, (), meta)
    evidence["no_trade_objective"] = objective(baseline_result)
    baseline_objective = baseline_result.objective_value
    baseline_objective_exact = baseline_result.objective_value_exact
    profile = TaxProfile.from_policy_settings(inputs.policy.settings)
    if profile.tax_rates_complete:
        tax_regions = enumerate_tax_regions(profile) or ()
        region_list: tuple[TaxAffineRegion | None, ...] = tuple(tax_regions)
        region_search_needed = True
    else:
        region_list = (None,)
        region_search_needed = False
    solver_statuses: list[str] = []
    used_solvers: list[str] = []
    solved_regions = 0
    region_complete = True
    best_legs: tuple[ConsolidatedLeg, ...] = ()
    best_validation = baseline_result
    best_score = baseline_objective_exact
    best_selected: tuple[str, ...] = ()
    rounding_attempts = 0
    solve_seconds = 0.0
    region_count = len(screens) * len(region_list)
    variant_reserve = min(
        _DOWNSTREAM_TIME_RESERVE_SECONDS,
        (computation_deadline - started) * _DOWNSTREAM_TIME_RESERVE_FRACTION,
    )
    region_samples = {screen.diagnostic_variant: Samples(4) for screen in screens}
    variant_best: dict[int, Fraction] = {}
    region_statuses: dict[int, Counter[str]] = defaultdict(Counter)
    validated_regions: Counter[int] = Counter()
    for screen in screens:
        variants[screen.diagnostic_variant]["regions_planned"] = len(region_list)
    for index, (screen, region) in enumerate(product(screens, region_list)):
        remaining = computation_deadline - time.monotonic()
        # Keep the existing downstream reserve when starting another variant.
        if remaining <= 0 or (
            index and index % len(region_list) == 0 and remaining <= variant_reserve
        ):
            variants_truncated |= len(screens) > 1
            region_complete = False
            solver_statuses.append("deadline_exceeded")
            break
        variant = variants[screen.diagnostic_variant]
        sample = region_samples[screen.diagnostic_variant]
        region_row: dict[str, object] = {
            "variant_id": screen.diagnostic_variant,
            "region_index": index % len(region_list),
            "objective": None,
            "continuous_objective": None,
        }
        sample.add(region_row)
        variant["status"] = "attempted"
        variant["regions_attempted"] = sample.count
        continuous_stage_started = time.monotonic()
        try:
            problem, sell_vars, buy_vars = _model_region(request, screen, config, profile, region)
        except (ValueError, TypeError, ArithmeticError, cp.error.DCPError) as error:
            region_complete = False
            solver_statuses.append(f"model_error:{type(error).__name__}")
            region_statuses[screen.diagnostic_variant][solver_statuses[-1]] += 1
            region_row.update({"status": solver_statuses[-1], "decision": "model_failed"})
            solve_seconds += max(0.0, time.monotonic() - continuous_stage_started)
            continue
        solver_attempts: list[tuple[str, str]] = []
        solver, solver_status = _solve_problem(
            problem, computation_deadline, region_count - index, solver_attempts
        )
        region_row["solver_attempts"] = [list(attempt) for attempt in solver_attempts]
        region_statuses[screen.diagnostic_variant][solver_status] += 1
        solve_seconds += max(0.0, time.monotonic() - continuous_stage_started)
        solver_statuses.append(f"{solver or 'none'}:{solver_status}")
        model_value = (
            getattr(problem, "value", None)
            if solver_status in {cp.OPTIMAL, cp.OPTIMAL_INACCURATE}
            else None
        )
        region_row.update(
            {
                "solver": solver,
                "status": solver_status,
                "continuous_objective": str(model_value)
                if model_value is not None and math.isfinite(model_value)
                else None,
                "decision": "no_continuous_solution",
            }
        )
        if solver is None and "deadline" in solver_status:
            variants_truncated |= len(screens) > 1
            region_complete = False
            break
        if solver is not None:
            used_solvers.append(solver)
        if solver_status not in {cp.OPTIMAL, cp.OPTIMAL_INACCURATE}:
            if solver_status != cp.INFEASIBLE:
                region_complete = False
            else:
                solved_regions += 1
            continue
        solved_regions += 1
        repair_started = time.monotonic()
        mandatory_clearance_shares = dict(screen.mandatory_clearance_shares)
        requested_lot_ids = set(request.sell_lot_ids or ())
        sale_limits = tuple(
            max(
                mandatory_clearance_shares.get(candidate.lot.broker_lot_id, _ZERO),
                min(_SUBSET_MIN_SELL_SHARES, candidate.maximum_shares)
                if candidate.lot.broker_lot_id in requested_lot_ids
                else _ZERO,
            )
            for candidate in screen.sales
        )
        sale_values = tuple(
            max(
                mandatory_clearance_shares.get(candidate.lot.broker_lot_id, _ZERO),
                _decimal_solution(variable.value, candidate.maximum_shares, minimum_shares),
            )
            for variable, candidate, minimum_shares in zip(
                sell_vars, screen.sales, sale_limits, strict=True
            )
        )
        buy_values = tuple(
            _decimal_solution(
                variable.value, candidate.maximum_shares, increment=BUY_SHARE_INCREMENT
            )
            for variable, candidate in zip(buy_vars, screen.buys, strict=True)
        )
        snapped_sale_values = tuple(
            max(
                mandatory_clearance_shares.get(candidate.lot.broker_lot_id, _ZERO),
                _decimal_solution(
                    variable.value,
                    candidate.maximum_shares,
                    minimum_shares,
                    snap_tolerance=_SOLVER_ROUNDING_TOLERANCE,
                ),
            )
            for variable, candidate, minimum_shares in zip(
                sell_vars, screen.sales, sale_limits, strict=True
            )
        )
        snapped_buy_values = tuple(
            _decimal_solution(
                variable.value,
                candidate.maximum_shares,
                snap_tolerance=_SOLVER_ROUNDING_TOLERANCE,
                increment=BUY_SHARE_INCREMENT,
            )
            for variable, candidate in zip(buy_vars, screen.buys, strict=True)
        )
        candidates_to_try: list[tuple[tuple[Decimal, ...], tuple[Decimal, ...]]] = []
        if (snapped_sale_values, snapped_buy_values) != (sale_values, buy_values):
            candidates_to_try.append((snapped_sale_values, snapped_buy_values))
        candidates_to_try.append((sale_values, buy_values))
        snapped_removed_positive_sell = any(
            raw > _ZERO and snapped == _ZERO
            for raw, snapped in zip(sale_values, snapped_sale_values, strict=True)
        )
        minimum_sell_shares = tuple(
            (candidate.lot.broker_lot_id, minimum_shares)
            for candidate, minimum_shares in zip(screen.sales, sale_limits, strict=True)
        )
        repaired: tuple[ConsolidatedLeg, ...] | None = None
        validation: CandidateValidation | None = None
        repair_rows: list[dict[str, object]] = []
        region_row["repair"] = repair_rows
        region_row["solver_quantities"] = {
            "sell": bounded(
                {"lot_id": sale.lot.broker_lot_id, "shares": str(value)}
                for sale, var in zip(screen.sales, sell_vars, strict=True)
                if (value := var.value) is not None and value > 0
            ),
            "buy": bounded(
                {"ticker": buy.ticker, "shares": str(value)}
                for buy, var in zip(screen.buys, buy_vars, strict=True)
                if (value := var.value) is not None and value > 0
            ),
        }
        for try_index, (try_sales, try_buys) in enumerate(candidates_to_try):
            proposed = _canonical_legs(screen, try_sales, try_buys)
            repair_trace = Samples(8)
            repaired_try, validation_try, attempts = _repair_and_validate(
                inputs,
                proposed,
                computation_deadline,
                screen.mandatory_clearance_shares,
                minimum_sell_shares,
                screen.harvest_buy_blockers,
                repair_trace,
            )
            repair_row: dict[str, object] = {
                "input_mode": "snap_tolerance_then_buy_grid"
                if try_index == 0 and len(candidates_to_try) > 1
                else "clamp_then_buy_grid",
                "before": quantities(proposed),
                "after": quantities(repaired_try) if repaired_try is not None else None,
                "steps": repair_trace.payload(),
                "attempts": attempts,
            }
            repair_rows.append(repair_row)
            rounding_attempts += attempts
            if repaired_try is not None and request.sell_lot_ids is not None:
                actual_lot_ids = {
                    allocation.broker_lot_id
                    for leg in repaired_try
                    if leg.side == "SELL"
                    for allocation in leg.selected_lots
                }
                actual_lot_shares = {
                    allocation.broker_lot_id: allocation.shares
                    for leg in repaired_try
                    if leg.side == "SELL"
                    for allocation in leg.selected_lots
                }
                below_requested_minimum = any(
                    actual_lot_shares.get(candidate.lot.broker_lot_id, _ZERO) < minimum
                    for candidate, minimum in zip(screen.sales, sale_limits, strict=True)
                    if candidate.lot.broker_lot_id in requested_lot_ids
                )
                if actual_lot_ids != requested_lot_ids or below_requested_minimum:
                    repaired_try = None
                    validation_try = None
                    region_complete = False
                    solver_statuses.append("selected_lot_set_mismatch")
                    repair_row["rejection"] = "selected_lot_set_mismatch"
            if (
                repaired_try is not None
                and validation_try is not None
                and validation_try.accepted
                and validation_try.objective_value_exact is not None
                and (
                    validation is None
                    or validation.objective_value_exact is None
                    or validation_try.objective_value_exact < validation.objective_value_exact
                )
            ):
                repaired = repaired_try
                validation = validation_try
                region_row["best_repair_index"] = try_index
            if repaired_try is not None and attempts == 1 and not snapped_removed_positive_sell:
                break
        repair_validate_rank_seconds += max(0.0, time.monotonic() - repair_started)
        if (
            repaired is None
            or validation is None
            or not validation.accepted
            or validation.objective_value_exact is None
        ):
            region_row["decision"] = "repair_did_not_prove_feasibility"
            continue
        validated_regions[screen.diagnostic_variant] += 1
        region_row["objective"] = objective(validation)
        if (
            screen.diagnostic_variant not in variant_best
            or validation.objective_value_exact < variant_best[screen.diagnostic_variant]
        ):
            variant_best[screen.diagnostic_variant] = validation.objective_value_exact
            variant["best_feasible_objective"] = region_row["objective"]
        region_row["decision"] = (
            "did_not_beat_no_trade_with_margin"
            if validation.objective_value_exact
            >= baseline_objective_exact - Fraction(1, 10_000_000_000)
            else "did_not_displace_incumbent"
        )
        improvement_floor = best_score if len(screens) == 1 else baseline_objective_exact
        if (
            validation.objective_value_exact < improvement_floor - Fraction(1, 10_000_000_000)
            and validation.objective_value_exact < best_score
        ):
            previous = evidence["winning_region"]
            if isinstance(previous, dict):
                previous["decision"] = "superseded"
            region_row["decision"] = "incumbent"
            evidence["winning_region"] = region_row
            best_screen = screen
            best_legs = repaired
            best_validation = validation
            best_score = validation.objective_value_exact
            best_selected = tuple(
                sorted(
                    allocation.broker_lot_id
                    for leg in repaired
                    if leg.side == "SELL"
                    for allocation in leg.selected_lots
                )
            )

    if (
        len(screens) > 1
        and time.monotonic() >= computation_deadline
        and solved_regions < region_count
    ):
        variants_truncated = True
    evidence["harvest_variant_search_truncated"] = variants_truncated
    for variant_id, sample in region_samples.items():
        variant = variants[variant_id]
        variant["regions"] = sample.payload()
        variant["solver_status_counts"] = dict(region_statuses[variant_id])
        variant["validated_regions"] = validated_regions[variant_id]
        variant["regions_skipped"] = len(region_list) - sample.count
        best = variant_best.get(variant_id)
        if sample.count:
            variant["decision_reason"] = (
                "best_validated_improvement"
                if best_legs and variant_id == best_screen.diagnostic_variant
                else "no_validated_basket_observed"
                if best is None
                else "did_not_beat_no_trade_with_margin"
                if best >= baseline_objective_exact - Fraction(1, 10_000_000_000)
                else "did_not_displace_incumbent"
            )
            variant["status"] = (
                "incumbent"
                if best_legs and variant_id == best_screen.diagnostic_variant
                else "not_selected"
                if variant_id in variant_best
                else "no_validated_basket"
            )
    screen = best_screen
    warnings = list(screen.warnings)
    if variants_truncated:
        warnings.append(_HARVEST_VARIANTS_TRUNCATED)
    if not baseline_result.accepted:
        warnings.extend(baseline_result.reasons)
    if not profile.tax_rates_complete:
        warnings.append("tax_profile_incomplete_estimated_benefit_null")
    if not region_search_needed:
        warnings.append("tax_regions_not_enumerated_incomplete_rates")
    if not region_complete:
        warnings.append("tax_region_search_incomplete_deadline_or_solver")

    if not best_legs:
        observed_statuses = tuple(status.rsplit(":", 1)[-1] for status in solver_statuses)
        if time.monotonic() >= computation_deadline:
            status = "deadline_exceeded"
        elif variants_truncated or not region_complete:
            status = "search_incomplete"
        elif observed_statuses and all(value == cp.INFEASIBLE for value in observed_statuses):
            status = "infeasible"
        elif baseline_result.accepted:
            status = "no_trade"
        else:
            status = "search_incomplete"
        meta = _metadata(
            inputs,
            status,
            "+".join(sorted(set(used_solvers))) or None,
            tuple(solver_statuses),
            started,
            screen_started,
            solve_started,
            region_count if region_search_needed else 0,
            solved_regions,
            region_complete,
            screen.screened_lot_count,
            (),
            screen.candidate_types,
            baseline_objective,
            baseline_objective,
            None if not profile.tax_rates_complete else best_validation.estimated_tax_benefit_usd,
            best_validation.estimated_trading_cost_usd,
            rounding_attempts,
            tuple(warnings),
            solve_seconds=solve_seconds,
            repair_validate_rank_seconds=repair_validate_rank_seconds,
        )
        if (
            status == "no_trade"
            and request.sell_lot_ids is None
            and not any(row.sales or row.buys for row in screens)
        ):
            message = "No SELL lots or BUY candidates remained after screening the frozen inputs."
            if counts.wash_blocks.count:
                message += " Wash-sale checks excluded candidates."
            if ("clearance_lot_cap", "SELL", None, None) in counts.rows:
                message += " Some loss sales require more clearance lots than the batch allows."
            meta = replace(meta, no_trade_message=message)
        return OptimizerResult(status, (), meta)
    final_counts = ScreeningCounts()
    emitted_buys = {leg.ticker for leg in best_legs if leg.side == "BUY"}
    emitted_sales = set(best_selected)
    for sale in screen.sales:
        if time.monotonic() >= computation_deadline:
            break
        stage = (
            "selected" if sale.lot.broker_lot_id in emitted_sales else "shortlisted_not_selected"
        )
        final_counts.record(stage, "SELL", sale.lot.ticker.upper(), sale.sleeve, sale.categories)
    for buy in screen.buys:
        if time.monotonic() >= computation_deadline:
            break
        stage = "selected" if buy.ticker in emitted_buys else "shortlisted_not_selected"
        final_counts.record(stage, "BUY", buy.ticker, buy.sleeve_key[0], ("ranked_etf",))
    if time.monotonic() < computation_deadline:
        evidence["winning_shortlist_final_counts"] = final_counts.payload()
    group_priority_started = time.monotonic()
    group_priorities, group_priority_warnings = _group_priorities(
        inputs, screen, baseline_result, best_legs, computation_deadline
    )
    best_legs = _cohere_trade_group_legs(best_legs)
    repair_validate_rank_seconds += max(0.0, time.monotonic() - group_priority_started)
    warnings.extend(group_priority_warnings)

    if time.monotonic() >= computation_deadline and not variants_truncated:
        warnings.append("computation_deadline_exceeded")
        meta = _metadata(
            inputs,
            "deadline_exceeded",
            "+".join(sorted(set(used_solvers))) or None,
            tuple(solver_statuses),
            started,
            screen_started,
            solve_started,
            region_count if region_search_needed else 0,
            solved_regions,
            region_complete,
            screen.screened_lot_count,
            (),
            screen.candidate_types,
            None,
            baseline_objective,
            None,
            None,
            rounding_attempts,
            tuple(warnings),
            group_priorities,
            solve_seconds=solve_seconds,
            repair_validate_rank_seconds=repair_validate_rank_seconds,
        )
        return OptimizerResult("deadline_exceeded", (), meta)

    status = "search_incomplete" if variants_truncated else "ready"
    meta = _metadata(
        inputs,
        status,
        "+".join(sorted(set(used_solvers))) or None,
        tuple(solver_statuses),
        started,
        screen_started,
        solve_started,
        region_count if region_search_needed else 0,
        solved_regions,
        region_complete,
        screen.screened_lot_count,
        best_selected,
        screen.candidate_types,
        best_validation.objective_value,
        baseline_objective,
        best_validation.estimated_tax_benefit_usd,
        best_validation.estimated_trading_cost_usd,
        rounding_attempts,
        (*warnings, *best_validation.warnings),
        group_priorities,
        solve_seconds=solve_seconds,
        repair_validate_rank_seconds=repair_validate_rank_seconds,
    )
    if time.monotonic() >= computation_deadline and not variants_truncated:
        timeout_warnings = tuple(dict.fromkeys((*meta.warnings, "computation_deadline_exceeded")))
        meta = replace(
            meta,
            status="deadline_exceeded",
            elapsed_seconds=max(0.0, time.monotonic() - started),
            selected_lot_ids=(),
            objective_value=None,
            estimated_tax_benefit_usd=None,
            estimated_trading_cost_usd=None,
            warnings=timeout_warnings,
        )
        return OptimizerResult("deadline_exceeded", (), meta)
    return OptimizerResult(status, best_legs, meta, best_validation.wash_history_reviews)


def resolve_subset(
    request: OptimizerRequest,
    selected_sell_lot_ids: tuple[str, ...],
    deadline: float,
) -> OptimizerResult:
    """Fast Pass-2 re-solve restricted to the user-selected source lot IDs."""
    return optimize_worker(OptimizerRequest(request.inputs, tuple(selected_sell_lot_ids)), deadline)
