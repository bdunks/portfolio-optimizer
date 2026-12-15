"""Exact-rational and Decimal owner validation for optimizer worker baskets.

The optimizer never supplies account totals, realized gains, wash-sale results, or objective values
trusted by this module. Every value is recomputed from the frozen FinancialInputs and canonical legs.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from app.domain.decimal_math import (
    BUY_SHARE_INCREMENT,
    exact_sum,
    fraction_to_decimal,
    fraction_to_decimal_preserving_sign,
)
from app.domain.financial_inputs import FinancialInputs
from app.domain.portfolio_accounting import (
    BasketValidationError,
    ConsolidatedLeg,
    PortfolioEvaluation,
    evaluate_portfolio,
    mark_price_from_quote,
    planning_mark_fraction_from_inputs,
)
from app.domain.tax import TaxEvaluation, TaxProfile, evaluate_tax
from app.domain.wash import (
    BuyWashSaleAssessment,
    ProposedBuy,
    ProposedLotSale,
    WashAssessmentDeadlineError,
    WashHistoryReview,
    WashSaleAssessment,
    assess_proposed_buys,
    assess_wash_sales,
)

_ZERO = Decimal(0)
_HUNDRED = Decimal(100)
_OBJECTIVE_WEIGHT_KEYS = (
    "objective_band_weight",
    "objective_allocation_weight",
    "objective_tax_weight",
    "objective_cleanup_weight",
)


@dataclass(frozen=True, slots=True)
class ObjectivePolicy:
    weights: tuple[tuple[str, Decimal], ...]

    def weight(self, name: str) -> Decimal:
        return dict(self.weights)[name]


@dataclass(frozen=True, slots=True)
class WashHistoryReviewEvidence:
    """A selected action requiring review; group ownership comes from the final leg."""

    leg_id: str
    ticker: str
    broker_lot_id: str | None  # None for a BUY.
    history: WashHistoryReview


@dataclass(frozen=True, slots=True)
class CandidateValidation:
    accepted: bool
    reasons: tuple[str, ...]
    warnings: tuple[str, ...]
    evaluation: PortfolioEvaluation | None
    tax: TaxEvaluation | None
    wash_assessments: tuple[WashSaleAssessment, ...]
    objective_value: Decimal | None
    estimated_tax_benefit_usd: Decimal | None
    estimated_trading_cost_usd: Decimal | None
    buy_wash_assessments: tuple[BuyWashSaleAssessment, ...] = ()
    objective_components: tuple[tuple[str, Decimal], ...] = ()
    objective_value_exact: Fraction | None = None
    objective_components_exact: tuple[tuple[str, Fraction], ...] = ()
    wash_history_reviews: tuple[WashHistoryReviewEvidence, ...] = ()


def read_objective_policy(
    inputs: FinancialInputs,
) -> tuple[ObjectivePolicy | None, tuple[str, ...]]:
    """Read required objective/cost settings as exact Decimals, without adding policy defaults."""
    settings = inputs.policy.settings
    configured = (
        ("objective_band_weight", settings.objective_band_weight),
        ("objective_allocation_weight", settings.objective_allocation_weight),
        ("objective_tax_weight", settings.objective_tax_weight),
        ("objective_cleanup_weight", settings.objective_cleanup_weight),
    )
    values: dict[str, Decimal] = {}
    missing: list[str] = []
    invalid: list[str] = []
    for key, value in configured:
        if value is None:
            missing.append(key)
        elif not value.is_finite() or value < 0:
            invalid.append(key)
        else:
            values[key] = value
    if missing or invalid:
        reasons = (
            *(f"configuration_required:{key}" for key in missing),
            *(f"invalid_configuration:{key}" for key in invalid),
        )
        return None, reasons
    weight_sum = exact_sum(values[key] for key in _OBJECTIVE_WEIGHT_KEYS)
    if weight_sum <= 0:
        return None, ("configuration_required:positive_objective_weight_sum",)
    normalized = tuple((key, values[key] / weight_sum) for key in _OBJECTIVE_WEIGHT_KEYS)
    return ObjectivePolicy(normalized), ()


def _frozen_leg_input_errors(
    inputs: FinancialInputs,
    legs: Sequence[ConsolidatedLeg],
) -> list[str]:
    errors: list[str] = []
    if inputs.source_metadata.sync_complete is not True:
        errors.append("source_sync_incomplete_or_unknown")
    for leg in legs:
        ticker = leg.ticker.upper()
        security = inputs.security_for(leg.ticker)
        if security is None:
            errors.append(f"frozen_security_unavailable:{ticker}")
        elif leg.side == "BUY" and security.identity.asset_type.upper() == "UNCLASSIFIED":
            errors.append(f"unclassified_buy_candidate:{ticker}")
        elif security.tradable is not True:
            errors.append(f"security_not_tradable:{ticker}")
        if inputs.uses_etrade_candidate_marks:
            mark_exact = planning_mark_fraction_from_inputs(inputs, leg.ticker)
            mark = (
                fraction_to_decimal_preserving_sign(mark_exact) if mark_exact is not None else None
            )
            if mark is None:
                errors.append(f"frozen_planning_mark_unavailable:{ticker}")
                continue
            if leg.estimated_unit_price_usd != mark:
                errors.append(f"execution_price_not_frozen_planning_mark_derivation:{ticker}")
        elif inputs.uses_implied_position_marks:
            mark_exact = planning_mark_fraction_from_inputs(inputs, leg.ticker)
            mark = (
                fraction_to_decimal_preserving_sign(mark_exact) if mark_exact is not None else None
            )
            if mark is None:
                errors.append(f"frozen_position_mark_unavailable:{ticker}")
                continue
            if leg.estimated_unit_price_usd != mark:
                errors.append(f"execution_price_not_frozen_position_mark_derivation:{ticker}")
        else:
            quote = inputs.quote_for(leg.ticker)
            if quote is None:
                errors.append(f"frozen_quote_unavailable:{ticker}")
                continue
            try:
                quote_current = (
                    quote.quality.lower() == "good"
                    and quote.sync_generation == inputs.source_generation
                    and quote.as_of <= inputs.account.as_of
                )
            except AttributeError, TypeError, ValueError:
                quote_current = False
            if not quote_current:
                errors.append(f"frozen_quote_stale_or_unusable:{ticker}")
                continue
            mark = mark_price_from_quote(quote)
            if mark is None:
                errors.append(f"frozen_quote_price_unusable:{ticker}")
                continue
            if leg.estimated_unit_price_usd != mark:
                errors.append(f"execution_price_not_frozen_quote_derivation:{ticker}")
        if leg.side != "SELL":
            continue
        position = next((row for row in inputs.positions if row.ticker.upper() == ticker), None)
        if position is None:
            errors.append(f"frozen_position_unavailable:{ticker}")
        elif not inputs.holding_row_is_current(position):
            errors.append(f"frozen_position_stale:{ticker}")
        lots_by_id = {row.broker_lot_id: row for row in inputs.lots}
        for allocation in leg.selected_lots:
            lot = lots_by_id.get(allocation.broker_lot_id)
            if lot is None or lot.ticker.upper() != ticker:
                errors.append(f"frozen_lot_unavailable:{ticker}:{allocation.broker_lot_id}")
            elif not inputs.holding_row_is_current(lot):
                errors.append(f"frozen_lot_stale:{ticker}:{allocation.broker_lot_id}")
    return errors


def _target_rows(
    inputs: FinancialInputs,
    evaluation: PortfolioEvaluation,
) -> tuple[tuple[str, Decimal, Decimal], ...]:
    sleeves = {row.key: row for row in inputs.policy.allocation.sleeves}
    return tuple(
        (
            row.sleeve_key,
            row.target_whole_portfolio_pct,
            sleeves[row.sleeve_key].drift_band_pp or _ZERO,
        )
        for row in evaluation.allocation.target.sleeves
    )


def _distance_sum(
    inputs: FinancialInputs,
    evaluation: PortfolioEvaluation,
) -> tuple[Fraction, Fraction, tuple[str, ...]]:
    targets = _target_rows(inputs, evaluation)
    current_values = dict(evaluation.current_exact.sleeve_values_usd)
    proposed_values = dict(evaluation.proposed_exact.sleeve_values_usd)
    total_before = evaluation.current_exact.portfolio_total_usd
    total_after = evaluation.proposed_exact.portfolio_total_usd
    if total_before <= 0 or total_after <= 0:
        return Fraction(0), Fraction(0), ("invalid_portfolio_total",)
    allocation_distance: list[Fraction] = []
    band_distance: list[Fraction] = []
    errors: list[str] = []
    hundred = Fraction(100)
    for key, target, band in targets:
        current = hundred * current_values.get(key, Fraction(0)) / total_before
        proposed = hundred * proposed_values.get(key, Fraction(0)) / total_after
        target_exact = Fraction(target)
        band_exact = Fraction(band)
        proposed_distance = abs(proposed - target_exact)
        allocation_distance.append((proposed_distance / hundred) ** 2)
        band_distance.append(max(Fraction(0), proposed_distance - band_exact) / hundred)
        lower_bound = min(current, target_exact - band_exact)
        upper_bound = max(current, target_exact + band_exact)
        if proposed < lower_bound or proposed > upper_bound:
            errors.append(f"sleeve_drift_worsened:{key}")

    us_sleeve = next(
        (row for row in inputs.policy.allocation.sleeves if row.direct_index_container), None
    )
    if us_sleeve is not None:
        proposed_us_value = proposed_values.get(us_sleeve.key, Fraction(0))
        if proposed_us_value > 0:
            proposed_etf_value = dict(evaluation.proposed_exact.us_etf_values_usd).get(
                us_sleeve.key, Fraction(0)
            )
            target_etf_value = (
                proposed_us_value * Fraction(inputs.policy.allocation.us_etf_target_pct) / hundred
            )
            mix_residual = (proposed_etf_value - target_etf_value) / proposed_us_value
            allocation_distance.append(mix_residual**2)
    return (
        sum(allocation_distance, Fraction(0)),
        sum(band_distance, Fraction(0)),
        tuple(errors),
    )


def _cash_and_limits(
    inputs: FinancialInputs,
    legs: Sequence[ConsolidatedLeg],
    evaluation: PortfolioEvaluation,
    tax: TaxEvaluation,
) -> list[str]:
    reasons: list[str] = []
    sells = tuple(leg for leg in legs if leg.side == "SELL")
    buys = tuple(leg for leg in legs if leg.side == "BUY")
    settings = inputs.policy.settings
    max_tickers = settings.max_sell_tickers_per_batch
    max_lots = settings.max_sell_lots_per_batch
    max_orders = settings.max_total_orders_per_batch
    if max_tickers is None or max_tickers <= 0:
        reasons.append("configuration_required:max_sell_tickers_per_batch")
    if max_lots is None or max_lots <= 0:
        reasons.append("configuration_required:max_sell_lots_per_batch")
    if max_orders is None or max_orders <= 0:
        reasons.append("configuration_required:max_total_orders_per_batch")
    if max_tickers is not None and len(sells) > max_tickers:
        reasons.append("max_sell_tickers_exceeded")
    sell_lot_count = sum(len(leg.selected_lots) for leg in sells)
    if max_lots is not None and sell_lot_count > max_lots:
        reasons.append("max_sell_lots_exceeded")
    if max_orders is not None and len(legs) > max_orders:
        reasons.append("max_total_orders_exceeded")

    if evaluation.proposed_exact.cash_usd < 0:
        reasons.append("insufficient_cash")

    settled_available = Fraction(inputs.account.settled_buying_power_usd)
    order_by_sequence = sorted(legs, key=lambda leg: (leg.sequence, leg.leg_id))
    for leg in order_by_sequence:
        mark = planning_mark_fraction_from_inputs(inputs, leg.ticker)
        if mark is None:
            reasons.append(f"frozen_planning_mark_unavailable:{leg.ticker}")
            break
        notional = Fraction(leg.shares) * mark
        if leg.side == "SELL":
            settled_available += notional
        else:
            settled_available -= notional
        if settled_available < 0:
            reasons.append(f"settled_buying_power_exceeded:{leg.ticker}")
            break

    allowed = {row.ticker.upper() for row in inputs.policy.allocation.allowed_securities}
    for leg in buys:
        if leg.ticker.upper() not in allowed:
            reasons.append(f"buy_not_in_enabled_allowed_securities:{leg.ticker}")
        security = inputs.security_for(leg.ticker)
        if security is not None and not (
            security.identity.asset_type.upper() in {"ETF", "MUTUAL_FUND"}
            or security.identity.is_completion_etf
        ):
            reasons.append(f"buy_not_etf:{leg.ticker}")

    positive_gains = [
        effect.realized_pl_exact_usd
        if effect.realized_pl_exact_usd is not None
        else Fraction(effect.realized_pl_usd)
        for effect in evaluation.lot_effects
        if (
            effect.realized_pl_exact_usd
            if effect.realized_pl_exact_usd is not None
            else Fraction(effect.realized_pl_usd)
        )
        > 0
    ]
    gross_gain = sum(positive_gains, Fraction(0))

    gain_budget = settings.gain_budget_usd
    if gain_budget is not None:
        if not gain_budget.is_finite() or gain_budget < 0:
            reasons.append("invalid_configuration:gain_budget_usd")
        elif gross_gain > Fraction(gain_budget):
            reasons.append("gain_budget_usd_exceeded")
    max_tax = settings.max_incremental_tax_cost_usd
    if max_tax is not None and not max_tax.is_finite():
        reasons.append("invalid_configuration:max_incremental_tax_cost_usd")
        max_tax = None
    if tax.incremental_tax_cost_usd is None:
        if max_tax is not None and legs:
            reasons.append("tax_cost_unverifiable_with_incomplete_rates")
        if gross_gain > 0:
            reasons.append("positive_gain_unverifiable_with_incomplete_rates")
    elif max_tax is not None and (
        tax.incremental_tax_cost_exact_usd
        if tax.incremental_tax_cost_exact_usd is not None
        else Fraction(tax.incremental_tax_cost_usd)
    ) > Fraction(max_tax):
        reasons.append("max_incremental_tax_cost_exceeded")
    return reasons


def _proposed_sales_from_evaluation(
    inputs: FinancialInputs,
    legs: Sequence[ConsolidatedLeg],
    evaluation: PortfolioEvaluation,
) -> tuple[ProposedLotSale, ...]:
    sales: list[ProposedLotSale] = []
    group_by_lot = {
        allocation.broker_lot_id: (leg, allocation)
        for leg in legs
        if leg.side == "SELL"
        for allocation in leg.selected_lots
    }
    for effect in evaluation.lot_effects:
        leg, allocation = group_by_lot[effect.broker_lot_id]
        sales.append(
            ProposedLotSale(
                ticker=effect.ticker,
                broker_lot_id=effect.broker_lot_id,
                shares=allocation.shares,
                realized_pl_usd=effect.realized_pl_usd,
                trade_group_id=(leg.group_ids[0] if leg.group_ids else f"sale:{effect.ticker}"),
                sale_date=inputs.proposed_trade_date,
                realized_pl_exact_usd=effect.realized_pl_exact_usd,
            )
        )
    return tuple(sales)


def _wash_validation(
    inputs: FinancialInputs,
    legs: Sequence[ConsolidatedLeg],
    sales: tuple[ProposedLotSale, ...],
    deadline: float | None,
) -> tuple[list[str], tuple[WashSaleAssessment, ...], tuple[BuyWashSaleAssessment, ...]]:
    buys = tuple(
        ProposedBuy(
            ticker=leg.ticker,
            shares=leg.shares,
            trade_group_id=(leg.group_ids[0] if leg.group_ids else f"buy:{leg.ticker}"),
            buy_date=inputs.proposed_trade_date,
        )
        for leg in legs
        if leg.side == "BUY"
    )
    sale_assessments = assess_wash_sales(inputs, sales, buys, deadline=deadline)
    reasons = [
        f"wash_sale_ineligible:{assessment.ticker}:{assessment.broker_lot_id}:{reason}"
        for assessment in sale_assessments
        for reason in assessment.blocking_reasons
    ]
    buy_assessments = assess_proposed_buys(inputs, buys, sales) if buys else ()
    reasons.extend(
        f"buy_wash_sale_ineligible:{assessment.ticker}:{reason}"
        for assessment in buy_assessments
        for reason in assessment.blocking_reasons
    )
    return reasons, sale_assessments, buy_assessments


def _buy_preference_errors(
    inputs: FinancialInputs,
    legs: Sequence[ConsolidatedLeg],
    evaluation: PortfolioEvaluation,
    sales: tuple[ProposedLotSale, ...],
    deadline: float | None,
) -> list[str]:
    allocation = inputs.policy.allocation
    sleeve_by_ticker = {row.ticker.upper(): row.sleeve_key for row in allocation.allowed_securities}
    buys_by_sleeve: dict[str, set[str]] = {}
    for leg in legs:
        ticker = leg.ticker.upper()
        if leg.side == "BUY" and ticker in sleeve_by_ticker:
            buys_by_sleeve.setdefault(sleeve_by_ticker[ticker], set()).add(ticker)

    errors: list[str] = []
    harvests: dict[str, str] = {}
    if sales:
        direct_index_sleeves = {
            sleeve.key for sleeve in allocation.sleeves if sleeve.direct_index_container
        }
        assignments = {row.ticker.upper(): row.assignment for row in inputs.positions}
        funds = {
            row.identity.ticker.upper()
            for row in inputs.securities
            if row.identity.asset_type.upper() in {"ETF", "MUTUAL_FUND"}
            or row.identity.is_completion_etf
        }
        targets = {key: (target, band) for key, target, band in _target_rows(inputs, evaluation)}
        total = evaluation.current_exact.portfolio_total_usd
        values = dict(evaluation.current_exact.sleeve_values_usd)
        etf_values = dict(evaluation.current_exact.us_etf_values_usd)
        for sale in sales:
            if deadline is not None and time.monotonic() >= deadline:
                raise WashAssessmentDeadlineError("ETF preference validation deadline exceeded")
            ticker = sale.ticker.upper()
            realized = sale.realized_pl_exact_usd
            if realized is None:
                realized = Fraction(sale.realized_pl_usd)
            if ticker not in funds or realized >= 0:
                continue
            assignment = assignments[ticker]
            if assignment is None:
                errors.append(f"etf_tlh_replacement_unavailable:{ticker}")
                continue
            key = assignment.sleeve_key
            target, band = targets[key]
            sleeve_value = values.get(key, Fraction(0))
            # Without a separate cleanup reason, an ETF loss sale is a harvest.
            if target == 0 or sleeve_value * 100 > total * (Fraction(target) + Fraction(band)):
                continue
            if (
                key in direct_index_sleeves
                and assignment.us_bucket == "direct_index"
                and (
                    (sleeve_value - etf_values.get(key, Fraction(0))) * 100
                    > sleeve_value * (100 - Fraction(allocation.us_etf_target_pct))
                )
            ):
                continue
            harvests[ticker] = key

    needed_sleeves = buys_by_sleeve.keys() | set(harvests.values())
    preferred_by_sleeve: dict[str, str] = {}
    if needed_sleeves:
        # Rank the saved list, not the set that happens to have usable security inputs or marks.
        for row in sorted(
            allocation.allowed_securities, key=lambda row: (row.priority, row.ticker.upper())
        ):
            if deadline is not None and time.monotonic() >= deadline:
                raise WashAssessmentDeadlineError("ETF preference validation deadline exceeded")
            if row.sleeve_key not in needed_sleeves:
                continue
            ticker = row.ticker.upper()
            probe = ProposedBuy(
                ticker, BUY_SHARE_INCREMENT, f"rank:{ticker}", inputs.proposed_trade_date
            )
            (assessment,) = assess_proposed_buys(inputs, (probe,), sales)
            if assessment.planning_eligible:
                preferred_by_sleeve[row.sleeve_key] = ticker
                needed_sleeves.remove(row.sleeve_key)
                if not needed_sleeves:
                    break

    for key, tickers in buys_by_sleeve.items():
        preferred = preferred_by_sleeve.get(key)
        if len(tickers) > 1:
            errors.append(f"multiple_buy_tickers_in_sleeve:{key}")
        elif preferred is not None and preferred not in tickers:
            errors.append(
                f"buy_not_highest_ranked_eligible:{key}:{next(iter(tickers))}:{preferred}"
            )
    for ticker, key in harvests.items():
        # The actual loss already excludes the harvested fund from wash eligibility.
        preferred = preferred_by_sleeve.get(key)
        if preferred is None:
            errors.append(f"etf_tlh_replacement_unavailable:{ticker}")
        elif preferred not in buys_by_sleeve.get(key, ()):
            errors.append(f"etf_tlh_replacement_missing:{ticker}:{preferred}")
    return errors


def _objective(
    inputs: FinancialInputs,
    evaluation: PortfolioEvaluation,
    tax: TaxEvaluation,
    config: ObjectivePolicy,
) -> tuple[
    Fraction,
    Decimal,
    tuple[str, ...],
    tuple[tuple[str, Decimal], ...],
    tuple[tuple[str, Fraction], ...],
]:
    allocation_drift, band_slack, drift_reasons = _distance_sum(inputs, evaluation)
    portfolio_value = evaluation.current_exact.portfolio_total_usd
    if portfolio_value <= 0:
        return Fraction(0), _ZERO, ("invalid_portfolio_total",), (), ()
    tax_cost_exact = (
        tax.incremental_tax_cost_exact_usd
        if tax.incremental_tax_cost_exact_usd is not None
        else Fraction(tax.incremental_tax_cost_usd or _ZERO)
    )
    cleanup_count = (
        evaluation.position_count_before
        - evaluation.position_count_after
        + evaluation.lot_count_before
        - evaluation.lot_count_after
    )
    cleanup_denominator = max(1, evaluation.position_count_before + evaluation.lot_count_before)
    components_exact = (
        (
            "objective_band_weight",
            Fraction(config.weight("objective_band_weight")) * Fraction(band_slack),
        ),
        (
            "objective_allocation_weight",
            Fraction(config.weight("objective_allocation_weight")) * Fraction(allocation_drift),
        ),
        (
            "objective_tax_weight",
            Fraction(config.weight("objective_tax_weight"))
            * tax_cost_exact
            / Fraction(portfolio_value),
        ),
        (
            "objective_cleanup_weight",
            -Fraction(config.weight("objective_cleanup_weight"))
            * Fraction(cleanup_count, cleanup_denominator),
        ),
    )
    objective_exact = sum((value for _, value in components_exact), Fraction(0))
    reported_components = tuple(
        (key, fraction_to_decimal(value)) for key, value in components_exact
    )
    return (
        objective_exact,
        fraction_to_decimal(objective_exact),
        drift_reasons,
        reported_components,
        components_exact,
    )


def _selected_wash_history_reviews(
    legs: Sequence[ConsolidatedLeg],
    sales: tuple[WashSaleAssessment, ...],
    buys: tuple[BuyWashSaleAssessment, ...],
) -> tuple[WashHistoryReviewEvidence, ...]:
    leg_ids = {(leg.side, leg.ticker.strip().upper()): leg.leg_id for leg in legs}
    return (
        *(
            WashHistoryReviewEvidence(
                leg_ids["SELL", sale.ticker.strip()], sale.ticker, sale.broker_lot_id, history
            )
            for sale in sales
            if (history := sale.history_review) is not None
        ),
        *(
            WashHistoryReviewEvidence(leg_ids["BUY", buy.ticker.strip()], buy.ticker, None, history)
            for buy in buys
            if (history := buy.history_review) is not None
        ),
    )


def validate_candidate(
    inputs: FinancialInputs,
    legs: Sequence[ConsolidatedLeg],
    deadline: float | None = None,
) -> CandidateValidation:
    """Recompute exact planning feasibility and selected-action wash reviews from frozen inputs."""
    if deadline is not None and time.monotonic() >= deadline:
        return CandidateValidation(
            False, ("validation_deadline_exceeded",), (), None, None, (), None, None, None
        )
    config, config_errors = read_objective_policy(inputs)
    if config is None:
        return CandidateValidation(False, config_errors, (), None, None, (), None, None, None)
    errors: list[str] = []
    warnings: list[str] = []
    normalized_legs = tuple(legs)
    errors.extend(_frozen_leg_input_errors(inputs, normalized_legs))
    if deadline is not None and time.monotonic() >= deadline:
        errors.append("validation_deadline_exceeded")
    if errors:
        return CandidateValidation(
            False, tuple(errors), tuple(warnings), None, None, (), None, None, None
        )
    try:
        evaluation = evaluate_portfolio(inputs, normalized_legs)
    except BasketValidationError as error:
        return CandidateValidation(
            False,
            (f"accounting:{error.code}",),
            tuple(warnings),
            None,
            None,
            (),
            None,
            None,
            None,
        )

    if any(
        effect.realized_pl_exact_usd is not None
        and Fraction(effect.realized_pl_usd) != effect.realized_pl_exact_usd
        for effect in evaluation.lot_effects
    ):
        warnings.append("nonterminating_lot_realized_pl_reported_to_12_decimal_places")
    if deadline is not None and time.monotonic() >= deadline:
        return CandidateValidation(
            False,
            ("validation_deadline_exceeded",),
            (),
            evaluation,
            None,
            (),
            None,
            None,
            None,
        )
    validation_tax_profile = TaxProfile.from_policy_settings(inputs.policy.settings)
    realized_st_exact = evaluation.realized_st_exact_usd
    realized_lt_exact = evaluation.realized_lt_exact_usd
    realized_st_for_tax: Decimal | Fraction = (
        evaluation.realized_st_usd
        if realized_st_exact is None or Fraction(evaluation.realized_st_usd) == realized_st_exact
        else realized_st_exact
    )
    realized_lt_for_tax: Decimal | Fraction = (
        evaluation.realized_lt_usd
        if realized_lt_exact is None or Fraction(evaluation.realized_lt_usd) == realized_lt_exact
        else realized_lt_exact
    )
    tax = evaluate_tax(validation_tax_profile, realized_st_for_tax, realized_lt_for_tax)
    limit_errors = _cash_and_limits(inputs, normalized_legs, evaluation, tax)
    errors.extend(limit_errors)
    if deadline is not None and time.monotonic() >= deadline:
        errors.append("validation_deadline_exceeded")
        return CandidateValidation(
            accepted=False,
            reasons=tuple(dict.fromkeys(errors)),
            warnings=tuple(dict.fromkeys(warnings)),
            evaluation=evaluation,
            tax=tax,
            wash_assessments=(),
            objective_value=None,
            estimated_tax_benefit_usd=tax.estimated_tax_benefit_usd,
            estimated_trading_cost_usd=None,
        )
    try:
        sales = _proposed_sales_from_evaluation(inputs, normalized_legs, evaluation)
        wash_errors, wash_assessments, buy_wash_assessments = _wash_validation(
            inputs, normalized_legs, sales, deadline
        )
        errors.extend(wash_errors)
        errors.extend(_buy_preference_errors(inputs, normalized_legs, evaluation, sales, deadline))
    except WashAssessmentDeadlineError:
        return CandidateValidation(
            accepted=False,
            reasons=tuple(dict.fromkeys((*errors, "validation_deadline_exceeded"))),
            warnings=tuple(dict.fromkeys(warnings)),
            evaluation=evaluation,
            tax=tax,
            wash_assessments=(),
            objective_value=None,
            estimated_tax_benefit_usd=None,
            estimated_trading_cost_usd=None,
            buy_wash_assessments=(),
        )

    if deadline is not None and time.monotonic() >= deadline:
        errors.append("validation_deadline_exceeded")
        return CandidateValidation(
            accepted=False,
            reasons=tuple(dict.fromkeys(errors)),
            warnings=tuple(dict.fromkeys(warnings)),
            evaluation=evaluation,
            tax=tax,
            wash_assessments=wash_assessments,
            objective_value=None,
            estimated_tax_benefit_usd=tax.estimated_tax_benefit_usd,
            estimated_trading_cost_usd=None,
            buy_wash_assessments=buy_wash_assessments,
        )
    (
        objective_value_exact,
        objective_value,
        drift_errors,
        objective_components,
        objective_components_exact,
    ) = _objective(inputs, evaluation, tax, config)
    errors.extend(drift_errors)
    wash_history_reviews = (
        _selected_wash_history_reviews(normalized_legs, wash_assessments, buy_wash_assessments)
        if not errors
        else ()
    )
    if deadline is not None and time.monotonic() >= deadline:
        errors.append("validation_deadline_exceeded")
    if tax.estimated_tax_benefit_usd is None:
        warnings.append("tax_profile_incomplete_estimated_benefit_null")
    return CandidateValidation(
        accepted=not errors,
        reasons=tuple(dict.fromkeys(errors)),
        warnings=tuple(dict.fromkeys(warnings)),
        evaluation=evaluation,
        tax=tax,
        wash_assessments=wash_assessments,
        objective_value=objective_value,
        estimated_tax_benefit_usd=tax.estimated_tax_benefit_usd,
        estimated_trading_cost_usd=_ZERO,
        buy_wash_assessments=buy_wash_assessments,
        objective_components=objective_components,
        objective_value_exact=objective_value_exact,
        objective_components_exact=objective_components_exact,
        wash_history_reviews=wash_history_reviews if not errors else (),
    )
