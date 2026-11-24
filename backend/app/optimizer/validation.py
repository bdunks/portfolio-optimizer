"""Independent, Decimal-based owner validation for optimizer worker baskets.

The optimizer never supplies account totals, realized gains, wash-sale results, or objective values
trusted by this module. Every value is recomputed from the frozen FinancialInputs and canonical legs.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from app.domain.decimal_math import (
    exact_difference,
    exact_percent_product,
    exact_product,
    exact_sum,
    percentage,
)
from app.domain.exposure import (
    ExposureCoverage,
    aggregate_lookthrough_exposure,
    requires_lookthrough,
)
from app.domain.financial_inputs import FinancialInputs
from app.domain.portfolio_accounting import (
    BasketValidationError,
    ConsolidatedLeg,
    PortfolioEvaluation,
    evaluate_portfolio,
    mark_price_from_quote,
)
from app.domain.tax import TaxEvaluation, TaxProfile, evaluate_tax
from app.domain.wash import (
    ProposedBuy,
    ProposedLotSale,
    WashAssessmentDeadlineError,
    WashSaleAssessment,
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
_REQUIRED_DECIMAL_KEYS = _OBJECTIVE_WEIGHT_KEYS


@dataclass(frozen=True, slots=True)
class ObjectivePolicy:
    weights: tuple[tuple[str, Decimal], ...]

    def weight(self, name: str) -> Decimal:
        return dict(self.weights)[name]


@dataclass(frozen=True, slots=True)
class CandidateValidation:
    accepted: bool
    reasons: tuple[str, ...]
    warnings: tuple[str, ...]
    evaluation: PortfolioEvaluation | None
    tax: TaxEvaluation | None
    wash_assessments: tuple[WashSaleAssessment, ...]
    exposure_coverage: ExposureCoverage | None
    objective_value: Decimal | None
    estimated_tax_benefit_usd: Decimal | None
    estimated_trading_cost_usd: Decimal | None
    buy_wash_assessments: tuple[object, ...] = ()
    objective_components: tuple[tuple[str, Decimal], ...] = ()


def read_objective_policy(
    inputs: FinancialInputs,
) -> tuple[ObjectivePolicy | None, tuple[str, ...]]:
    """Read required objective/cost settings as exact Decimals, without adding policy defaults."""
    settings = inputs.policy.settings
    accessor = getattr(settings, "decimal", None)
    if not callable(accessor):
        accessor = getattr(settings, "get", None)
    if not callable(accessor):
        return None, ("configuration_required:typed_policy_settings_accessor",)
    values: dict[str, Decimal] = {}
    missing: list[str] = []
    invalid: list[str] = []
    for key in _REQUIRED_DECIMAL_KEYS:
        try:
            value = accessor(key)
        except KeyError, TypeError, ValueError, AttributeError:
            value = None
        if value is None:
            missing.append(key)
        elif not isinstance(value, Decimal) or not value.is_finite() or value < 0:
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


def _setting_decimal(
    inputs: FinancialInputs, key: str, default: Decimal | None = None
) -> Decimal | None:
    value = inputs.policy.settings.get(key, default)
    if value is None:
        return None
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError(f"invalid decimal policy setting: {key}")
    return value


def _setting_int(inputs: FinancialInputs, key: str) -> int | None:
    value = inputs.policy.settings.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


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
        elif security.tradable is not True:
            errors.append(f"security_not_tradable:{ticker}")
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
        elif (
            position.sync_generation != inputs.source_generation
            or position.as_of > inputs.account.as_of
        ):
            errors.append(f"frozen_position_stale:{ticker}")
        lots_by_id = {row.broker_lot_id: row for row in inputs.lots}
        for allocation in leg.selected_lots:
            lot = lots_by_id.get(allocation.broker_lot_id)
            if lot is None or lot.ticker.upper() != ticker:
                errors.append(f"frozen_lot_unavailable:{ticker}:{allocation.broker_lot_id}")
            elif (
                lot.sync_generation != inputs.source_generation or lot.as_of > inputs.account.as_of
            ):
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
) -> tuple[Decimal, Decimal, tuple[str, ...]]:
    targets = _target_rows(inputs, evaluation)
    current_values = dict(evaluation.current.sleeve_values_usd)
    proposed_values = dict(evaluation.proposed.sleeve_values_usd)
    total_before = evaluation.current.portfolio_total_usd
    total_after = evaluation.proposed.portfolio_total_usd
    if total_before <= 0 or total_after <= 0:
        return _ZERO, _ZERO, ("invalid_portfolio_total",)
    allocation_distance: list[Decimal] = []
    band_distance: list[Decimal] = []
    errors: list[str] = []
    for key, target, band in targets:
        current = percentage(current_values.get(key, _ZERO), total_before)
        proposed = percentage(proposed_values.get(key, _ZERO), total_after)
        proposed_distance = abs(proposed - target)
        normalized_distance = proposed_distance / _HUNDRED
        allocation_distance.append(exact_product(normalized_distance, normalized_distance))
        band_distance.append(max(_ZERO, proposed_distance - band) / _HUNDRED)
        lower_bound = min(current, target - band)
        upper_bound = max(current, target + band)
        if proposed < lower_bound or proposed > upper_bound:
            errors.append(f"sleeve_drift_worsened:{key}")

    us_sleeve = next(
        (row for row in inputs.policy.allocation.sleeves if row.direct_index_container), None
    )
    if us_sleeve is not None:
        proposed_us_value = proposed_values.get(us_sleeve.key, _ZERO)
        if proposed_us_value > _ZERO:
            proposed_etf_value = dict(evaluation.proposed.us_etf_values_usd).get(
                us_sleeve.key, _ZERO
            )
            target_etf_value = exact_percent_product(
                proposed_us_value, inputs.policy.allocation.us_etf_target_pct
            )
            mix_residual = (
                exact_difference(proposed_etf_value, target_etf_value) / proposed_us_value
            )
            allocation_distance.append(exact_product(mix_residual, mix_residual))
    return exact_sum(allocation_distance), exact_sum(band_distance), tuple(errors)


def _cash_and_limits(
    inputs: FinancialInputs,
    legs: Sequence[ConsolidatedLeg],
    evaluation: PortfolioEvaluation,
) -> tuple[list[str], Decimal]:
    reasons: list[str] = []
    sells = tuple(leg for leg in legs if leg.side == "SELL")
    buys = tuple(leg for leg in legs if leg.side == "BUY")
    max_tickers = _setting_int(inputs, "max_sell_tickers_per_batch")
    max_lots = _setting_int(inputs, "max_sell_lots_per_batch")
    max_orders = _setting_int(inputs, "max_total_orders_per_batch")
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

    if evaluation.proposed.cash_usd < 0:
        reasons.append("insufficient_cash")

    settled_available = inputs.account.settled_buying_power_usd
    order_by_sequence = sorted(legs, key=lambda leg: (leg.sequence, leg.leg_id))
    for leg in order_by_sequence:
        notional = exact_product(leg.shares, leg.estimated_unit_price_usd)
        if leg.side == "SELL":
            settled_available = exact_sum((settled_available, notional))
        else:
            settled_available = exact_difference(settled_available, notional)
        if settled_available < 0:
            reasons.append(f"settled_buying_power_exceeded:{leg.ticker}")
            break

    turnover = exact_sum(exact_product(leg.shares, leg.estimated_unit_price_usd) for leg in legs)
    try:
        turnover_pct = _setting_decimal(inputs, "max_batch_turnover_pct")
    except ValueError:
        turnover_pct = None
    if turnover_pct is None or turnover_pct < 0 or turnover_pct > _HUNDRED:
        reasons.append("invalid_max_batch_turnover_pct")
    elif evaluation.current.portfolio_total_usd <= 0 or turnover > exact_percent_product(
        evaluation.current.portfolio_total_usd, turnover_pct
    ):
        reasons.append("max_batch_turnover_exceeded")

    allowed = {
        row.ticker.upper() for row in inputs.policy.allocation.allowed_securities if row.enabled
    }
    for leg in buys:
        if leg.ticker.upper() not in allowed:
            reasons.append(f"buy_not_in_enabled_allowed_securities:{leg.ticker}")
        security = inputs.security_for(leg.ticker)
        if security is not None and not (
            security.identity.asset_type.upper() in {"ETF", "MUTUAL_FUND"}
            or security.identity.is_completion_etf
        ):
            reasons.append(f"buy_not_etf:{leg.ticker}")

    positive_st: list[Decimal] = []
    positive_lt: list[Decimal] = []
    for effect in evaluation.lot_effects:
        if effect.realized_pl_usd > 0:
            (positive_st if effect.term == "ST" else positive_lt).append(effect.realized_pl_usd)
    gross_st = exact_sum(positive_st)
    gross_lt = exact_sum(positive_lt)
    gross_gain = exact_sum((gross_st, gross_lt))
    for key, actual in (
        ("gain_budget_usd", gross_gain),
        ("st_gain_limit_usd", gross_st),
        ("lt_gain_limit_usd", gross_lt),
    ):
        try:
            limit = _setting_decimal(inputs, key)
        except ValueError:
            reasons.append(f"invalid_configuration:{key}")
            continue
        if limit is not None:
            if limit < 0:
                reasons.append(f"invalid_configuration:{key}")
            elif actual > limit:
                reasons.append(f"{key}_exceeded")

    tax_profile = TaxProfile.from_policy_settings(inputs.policy.settings)
    tax = evaluate_tax(tax_profile, evaluation.realized_st_usd, evaluation.realized_lt_usd)
    try:
        max_tax = _setting_decimal(inputs, "max_incremental_tax_cost_usd")
    except ValueError:
        reasons.append("invalid_configuration:max_incremental_tax_cost_usd")
        max_tax = None
    if tax.incremental_tax_cost_usd is None:
        if max_tax is not None and legs:
            reasons.append("tax_cost_unverifiable_with_incomplete_rates")
        if gross_gain > 0:
            reasons.append("positive_gain_unverifiable_with_incomplete_rates")
    elif max_tax is not None and tax.incremental_tax_cost_usd > max_tax:
        reasons.append("max_incremental_tax_cost_exceeded")

    return reasons, turnover


def _wash_validation(
    inputs: FinancialInputs,
    legs: Sequence[ConsolidatedLeg],
    evaluation: PortfolioEvaluation,
    deadline: float | None = None,
) -> tuple[list[str], tuple[WashSaleAssessment, ...], tuple[object, ...]]:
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
            )
        )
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
    sale_assessments = assess_wash_sales(inputs, tuple(sales), buys, deadline=deadline)
    reasons = [
        f"wash_sale_ineligible:{assessment.ticker}:{assessment.broker_lot_id}:{reason}"
        for assessment in sale_assessments
        if not assessment.eligible
        for reason in assessment.reasons
    ]
    buy_assessments: tuple[object, ...] = ()
    if buys:
        # The supplemental domain API is deliberately required; never infer historical realized
        # losses from transaction proceeds or silently accept an unchecked buy-only basket.
        from app.domain import wash as wash_module

        assess_buys = getattr(wash_module, "assess_proposed_buys", None)
        if not callable(assess_buys):
            reasons.append("buy_wash_validation_unavailable")
        else:
            buy_assessments = tuple(assess_buys(inputs, buys, tuple(sales)))
            for assessment in buy_assessments:
                if getattr(assessment, "eligible", False) is not True:
                    ticker = getattr(assessment, "ticker", "unknown")
                    assessment_reasons = getattr(assessment, "reasons", ())
                    if assessment_reasons:
                        reasons.extend(
                            f"buy_wash_sale_ineligible:{ticker}:{reason}"
                            for reason in assessment_reasons
                        )
                    else:
                        reasons.append(f"buy_wash_sale_ineligible:{ticker}")
    return reasons, sale_assessments, buy_assessments


def _exposure_validation(
    inputs: FinancialInputs,
    legs: Sequence[ConsolidatedLeg],
) -> tuple[list[str], ExposureCoverage | None]:
    needs_exposure = False
    for leg in legs:
        security = inputs.security_for(leg.ticker)
        if security is None or requires_lookthrough(
            inputs, leg.ticker, security.identity.asset_type
        ):
            needs_exposure = True
            break
    if not needs_exposure:
        return [], None
    try:
        aggregate = aggregate_lookthrough_exposure(inputs)
    except ValueError, TypeError, ArithmeticError:
        return ["exposure_coverage_unavailable"], None
    coverage = aggregate.coverage
    reasons: list[str] = []
    if coverage.complete is not True:
        reasons.append("incomplete_or_unknown_exposure_coverage")
    # Require each newly purchased non-equity security to have its own usable unit-notional
    # look-through, not just a complete aggregate for the holdings that happen to be present.
    for leg in legs:
        if leg.side != "BUY":
            continue
        security = inputs.security_for(leg.ticker)
        if security is None or not requires_lookthrough(
            inputs, leg.ticker, security.identity.asset_type
        ):
            continue
        try:
            candidate = aggregate_lookthrough_exposure(inputs, tickers=(leg.ticker,))
        except ValueError, TypeError, ArithmeticError:
            reasons.append(f"buy_exposure_unavailable:{leg.ticker}")
            continue
        if candidate.coverage.complete is not True or not candidate.values:
            reasons.append(f"buy_exposure_incomplete:{leg.ticker}")
    return reasons, coverage


def read_unit_sector_weights(
    inputs: FinancialInputs, ticker: str
) -> tuple[tuple[tuple[str, Decimal], ...] | None, str | None]:
    """Return unit-notional look-through sector weights for one ticker, or a fail-closed reason."""
    ticker_key = ticker.upper()
    unit_inputs = replace(
        inputs,
        positions=tuple(row for row in inputs.positions if row.ticker.upper() != ticker_key),
    )
    try:
        exposure = aggregate_lookthrough_exposure(
            unit_inputs, tickers=(ticker_key,), dimension="sector"
        )
    except ArithmeticError, TypeError, ValueError:
        return None, f"sector_exposure_unavailable:{ticker}"
    if exposure.coverage.complete is not True:
        return None, f"sector_exposure_incomplete:{ticker}"
    weights = tuple(
        sorted(
            (row.exposure_key, row.value_usd)
            for row in exposure.values
            if row.dimension == "sector" and row.value_usd != _ZERO
        )
    )
    if not weights or exact_sum(value for _, value in weights) != Decimal(1):
        return None, f"sector_exposure_not_fully_allocated:{ticker}"
    return weights, None


def read_itot_sector_targets(
    inputs: FinancialInputs,
) -> tuple[tuple[tuple[str, Decimal], ...] | None, Decimal | None, tuple[str, ...]]:
    """Derive ITOT look-through sector targets and tolerance when max_sector_drift_pp is set."""
    raw_drift = inputs.policy.settings.get("max_sector_drift_pp")
    if raw_drift is None:
        return None, None, ()
    if (
        not isinstance(raw_drift, Decimal)
        or not raw_drift.is_finite()
        or raw_drift < _ZERO
        or raw_drift > _HUNDRED
    ):
        return None, None, ("invalid_configuration:max_sector_drift_pp",)
    tolerance = raw_drift / _HUNDRED
    unit_itot_inputs = replace(
        inputs,
        positions=tuple(row for row in inputs.positions if row.ticker.upper() != "ITOT"),
    )
    try:
        itot_exposure = aggregate_lookthrough_exposure(
            unit_itot_inputs, tickers=("ITOT",), dimension="sector"
        )
    except ArithmeticError, TypeError, ValueError:
        return None, None, ("itot_sector_exposure_unavailable",)
    if itot_exposure.coverage.complete is not True:
        return None, None, ("itot_sector_exposure_unavailable",)
    sector_rows = [row for row in itot_exposure.values if row.dimension == "sector"]
    if not sector_rows:
        return None, None, ("itot_sector_exposure_unavailable",)
    targets: dict[str, Decimal] = {}
    for row in sector_rows:
        if not row.value_usd.is_finite() or row.value_usd < _ZERO:
            return None, None, ("itot_sector_exposure_unavailable",)
        targets[row.exposure_key] = exact_sum((targets.get(row.exposure_key, _ZERO), row.value_usd))
    if exact_sum(targets.values()) != Decimal(1):
        return None, None, ("itot_sector_exposure_unavailable",)
    return tuple(sorted(targets.items())), tolerance, ()


def _sector_band_errors(
    inputs: FinancialInputs,
    evaluation: PortfolioEvaluation,
    legs: Sequence[ConsolidatedLeg],
) -> list[str]:
    target_rows, tolerance, target_errors = read_itot_sector_targets(inputs)
    if target_errors:
        return list(target_errors)
    if target_rows is None or tolerance is None:
        return []
    target_by_sector = dict(target_rows)

    try:
        current_exposure = aggregate_lookthrough_exposure(inputs, dimension="sector")
    except ArithmeticError, TypeError, ValueError:
        return ["sector_exposure_incomplete_or_unknown"]
    if current_exposure.coverage.complete is not True:
        return ["sector_exposure_incomplete_or_unknown"]
    current_values = {
        row.exposure_key: row.value_usd
        for row in current_exposure.values
        if row.dimension == "sector"
    }
    current_invested = exact_sum(row.market_value_usd for row in evaluation.current.positions)
    if exact_sum(current_values.values()) != current_invested:
        return ["sector_exposure_not_fully_allocated"]

    current_positions = {row.ticker.upper(): row for row in evaluation.current.positions}
    proposed_positions = {row.ticker.upper(): row for row in evaluation.proposed.positions}
    sector_deltas: dict[str, Decimal] = {}
    reasons: list[str] = []
    for ticker in sorted({leg.ticker.upper() for leg in legs}):
        weights, error_reason = read_unit_sector_weights(inputs, ticker)
        if weights is None:
            reasons.append(error_reason or f"sector_exposure_unavailable:{ticker}")
            continue
        before = current_positions.get(ticker)
        after = proposed_positions.get(ticker)
        before_value = before.market_value_usd if before is not None else _ZERO
        after_value = after.market_value_usd if after is not None else _ZERO
        change = exact_difference(after_value, before_value)
        for sector_key, weight in weights:
            sector_deltas[sector_key] = exact_sum(
                (sector_deltas.get(sector_key, _ZERO), exact_product(change, weight))
            )

    if reasons:
        return reasons
    all_sectors = sorted(set(target_by_sector) | set(current_values) | set(sector_deltas))
    proposed_values = {
        key: exact_sum((current_values.get(key, _ZERO), sector_deltas.get(key, _ZERO)))
        for key in all_sectors
    }
    proposed_invested = exact_sum(row.market_value_usd for row in evaluation.proposed.positions)
    for sector_key in all_sectors:
        target = target_by_sector.get(sector_key, _ZERO)
        current_weight = (
            current_values.get(sector_key, _ZERO) / current_invested if current_invested else _ZERO
        )
        proposed_weight = (
            proposed_values.get(sector_key, _ZERO) / proposed_invested
            if proposed_invested
            else _ZERO
        )
        lower = min(current_weight, target - tolerance)
        upper = max(current_weight, target + tolerance)
        if proposed_weight < lower or proposed_weight > upper:
            reasons.append(f"sector_drift_worsened:{sector_key}")
    return reasons


def _objective(
    inputs: FinancialInputs,
    evaluation: PortfolioEvaluation,
    tax: TaxEvaluation,
    config: ObjectivePolicy,
) -> tuple[Decimal, tuple[str, ...], tuple[tuple[str, Decimal], ...]]:
    allocation_drift, band_slack, drift_reasons = _distance_sum(inputs, evaluation)
    portfolio_value = evaluation.current.portfolio_total_usd
    if portfolio_value <= 0:
        return _ZERO, ("invalid_portfolio_total",), ()
    tax_cost = tax.incremental_tax_cost_usd or _ZERO
    cleanup_count = (
        evaluation.position_count_before
        - evaluation.position_count_after
        + evaluation.lot_count_before
        - evaluation.lot_count_after
    )
    cleanup_denominator = max(1, evaluation.position_count_before + evaluation.lot_count_before)
    cleanup_reward = Decimal(cleanup_count) / Decimal(cleanup_denominator)
    components = (
        (
            "objective_band_weight",
            exact_product(config.weight("objective_band_weight"), band_slack),
        ),
        (
            "objective_allocation_weight",
            exact_product(config.weight("objective_allocation_weight"), allocation_drift),
        ),
        (
            "objective_tax_weight",
            exact_product(config.weight("objective_tax_weight"), tax_cost / portfolio_value),
        ),
        (
            "objective_cleanup_weight",
            exact_product(config.weight("objective_cleanup_weight"), cleanup_reward.copy_negate()),
        ),
    )
    return exact_sum(value for _, value in components), drift_reasons, components


def validate_candidate(
    inputs: FinancialInputs,
    legs: Sequence[ConsolidatedLeg],
    deadline: float | None = None,
) -> CandidateValidation:
    """Recompute and validate a basket using only owner-frozen input and Decimal domain logic."""
    if deadline is not None and time.monotonic() >= deadline:
        return CandidateValidation(
            False, ("validation_deadline_exceeded",), (), None, None, (), None, None, None, None
        )
    config, config_errors = read_objective_policy(inputs)
    if config is None:
        return CandidateValidation(False, config_errors, (), None, None, (), None, None, None, None)
    errors: list[str] = []
    warnings: list[str] = []
    normalized_legs = tuple(legs)
    errors.extend(_frozen_leg_input_errors(inputs, normalized_legs))
    for leg in normalized_legs:
        if leg.shares != leg.shares.to_integral_value():
            errors.append(f"fractional_{leg.side.lower()}_shares:{leg.ticker}")
        if leg.side == "SELL":
            for allocation in leg.selected_lots:
                if allocation.shares != allocation.shares.to_integral_value():
                    errors.append(f"fractional_sell_lot_shares:{allocation.broker_lot_id}")
    if deadline is not None and time.monotonic() >= deadline:
        errors.append("validation_deadline_exceeded")
    if errors:
        return CandidateValidation(
            False, tuple(errors), tuple(warnings), None, None, (), None, None, None, None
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
            None,
        )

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
            None,
        )
    limit_errors, _turnover = _cash_and_limits(inputs, normalized_legs, evaluation)
    errors.extend(limit_errors)
    if deadline is not None and time.monotonic() >= deadline:
        errors.append("validation_deadline_exceeded")
        return CandidateValidation(
            accepted=False,
            reasons=tuple(dict.fromkeys(errors)),
            warnings=tuple(dict.fromkeys(warnings)),
            evaluation=evaluation,
            tax=None,
            wash_assessments=(),
            exposure_coverage=None,
            objective_value=None,
            estimated_tax_benefit_usd=None,
            estimated_trading_cost_usd=None,
        )
    tax = evaluate_tax(
        TaxProfile.from_policy_settings(inputs.policy.settings),
        evaluation.realized_st_usd,
        evaluation.realized_lt_usd,
    )
    if deadline is not None and time.monotonic() >= deadline:
        errors.append("validation_deadline_exceeded")
        return CandidateValidation(
            accepted=False,
            reasons=tuple(dict.fromkeys(errors)),
            warnings=tuple(dict.fromkeys(warnings)),
            evaluation=evaluation,
            tax=tax,
            wash_assessments=(),
            exposure_coverage=None,
            objective_value=None,
            estimated_tax_benefit_usd=tax.estimated_tax_benefit_usd,
            estimated_trading_cost_usd=None,
        )
    try:
        wash_errors, wash_assessments, buy_wash_assessments = _wash_validation(
            inputs, normalized_legs, evaluation, deadline
        )
    except WashAssessmentDeadlineError:
        return CandidateValidation(
            accepted=False,
            reasons=tuple(dict.fromkeys((*errors, "validation_deadline_exceeded"))),
            warnings=tuple(dict.fromkeys(warnings)),
            evaluation=evaluation,
            tax=tax,
            wash_assessments=(),
            exposure_coverage=None,
            objective_value=None,
            estimated_tax_benefit_usd=None,
            estimated_trading_cost_usd=None,
            buy_wash_assessments=(),
        )
    errors.extend(wash_errors)

    if deadline is not None and time.monotonic() >= deadline:
        errors.append("validation_deadline_exceeded")
        return CandidateValidation(
            accepted=False,
            reasons=tuple(dict.fromkeys(errors)),
            warnings=tuple(dict.fromkeys(warnings)),
            evaluation=evaluation,
            tax=tax,
            wash_assessments=wash_assessments,
            exposure_coverage=None,
            objective_value=None,
            estimated_tax_benefit_usd=tax.estimated_tax_benefit_usd,
            estimated_trading_cost_usd=None,
            buy_wash_assessments=buy_wash_assessments,
        )
    exposure_errors, exposure_coverage = _exposure_validation(inputs, normalized_legs)
    errors.extend(exposure_errors)
    errors.extend(_sector_band_errors(inputs, evaluation, normalized_legs))
    if deadline is not None and time.monotonic() >= deadline:
        errors.append("validation_deadline_exceeded")
        return CandidateValidation(
            accepted=False,
            reasons=tuple(dict.fromkeys(errors)),
            warnings=tuple(dict.fromkeys(warnings)),
            evaluation=evaluation,
            tax=tax,
            wash_assessments=wash_assessments,
            exposure_coverage=exposure_coverage,
            objective_value=None,
            estimated_tax_benefit_usd=tax.estimated_tax_benefit_usd,
            estimated_trading_cost_usd=None,
            buy_wash_assessments=buy_wash_assessments,
        )
    objective_value, drift_errors, objective_components = _objective(
        inputs, evaluation, tax, config
    )
    errors.extend(drift_errors)
    if deadline is not None and time.monotonic() >= deadline:
        errors.append("validation_deadline_exceeded")
    if tax.estimated_tax_benefit_usd is None:
        warnings.append("tax_profile_incomplete_estimated_benefit_null")
    if exposure_coverage is not None:
        warnings.append("exposure_coverage_only_no_tracking_error_inferred")
    return CandidateValidation(
        accepted=not errors,
        reasons=tuple(dict.fromkeys(errors)),
        warnings=tuple(dict.fromkeys(warnings)),
        evaluation=evaluation,
        tax=tax,
        wash_assessments=wash_assessments,
        exposure_coverage=exposure_coverage,
        objective_value=objective_value,
        estimated_tax_benefit_usd=tax.estimated_tax_benefit_usd,
        estimated_trading_cost_usd=_ZERO,
        buy_wash_assessments=buy_wash_assessments,
        objective_components=objective_components,
    )
