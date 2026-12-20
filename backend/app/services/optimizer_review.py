"""Freeze review evidence from independently checked baskets, never worker totals."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

from app.domain.decimal_math import fraction_to_decimal_preserving_sign
from app.domain.financial_inputs import FinancialInputs
from app.domain.portfolio_accounting import (
    ConsolidatedLeg,
    planning_mark_fraction_from_inputs,
)
from app.optimizer.core import OptimizerResult
from app.optimizer.validation import (
    CandidateValidation,
    ReviewValidation,
    gain_progress_error,
    validate_basket,
)
from app.schemas import OptimizerMode
from app.services.errors import AppError


def validate_review(
    inputs: FinancialInputs,
    legs: tuple[ConsolidatedLeg, ...],
    cash_legs: tuple[ConsolidatedLeg, ...] | None,
    loss_first_legs: tuple[ConsolidatedLeg, ...] | None = None,
    funded_legs: tuple[ConsolidatedLeg, ...] | None = None,
    mode: OptimizerMode = "orders_20",
    sell_lot_ids: tuple[str, ...] | None = None,
) -> ReviewValidation:
    """Recompute actual baskets, including the publishable fresh no-gain fallback."""

    def check_basket(rows: tuple[ConsolidatedLeg, ...]) -> CandidateValidation:
        result = validate_basket(inputs, rows, mode=mode)
        if not result.accepted:
            return result
        sells = tuple(leg for leg in rows if leg.side == "SELL")
        if any(
            set(buy.depends_on_leg_ids)
            != {
                sell.leg_id
                for sell in sells
                if (sell.sequence, sell.leg_id) < (buy.sequence, buy.leg_id)
            }
            for buy in rows
            if buy.side == "BUY"
        ):
            return replace(
                result,
                accepted=False,
                reasons=("noncanonical_pooled_funding_dependencies",),
                wash_history_reviews=(),
            )
        return result

    primary = check_basket(legs)
    checked = {legs: primary}
    fresh = sell_lot_ids is None
    selected = set(sell_lot_ids or ())
    stocks = {row.ticker.upper() for row in inputs.positions if row.asset_type == "EQUITY"}
    evidence: list[tuple[str, bool]] = []
    alternatives: list[tuple[str, tuple[ConsolidatedLeg, ...], CandidateValidation]] = []
    cash = None
    funded = None
    required = False
    for name, comparison in (
        ("loss_first", loss_first_legs),
        ("funded_no_gain", funded_legs if fresh else None),
        ("cash_only", cash_legs if fresh else None),
        ("no_trade", ()),
    ):
        if comparison is None:
            continue
        scoped = all(
            leg.side == "BUY"
            or (
                name != "cash_only"
                and (name != "funded_no_gain" or leg.ticker.upper() in stocks)
                and (fresh or all(lot.broker_lot_id in selected for lot in leg.selected_lots))
            )
            for leg in comparison
        )
        result = checked.get(comparison) if scoped else None
        if scoped and result is None:
            result = checked[comparison] = check_basket(comparison)
        eligible = bool(
            result
            and result.accepted
            and result.evaluation
            and not result.evaluation.gross_gain_usd
        )
        evidence.append((name, eligible))
        if eligible and result is not None:
            if name == "no_trade" and not fresh:
                continue  # Holding is evidence, not a substitute for a fixed selection.
            alternatives.append((name, comparison, result))
            if name == "cash_only":
                cash = result
            elif name == "funded_no_gain":
                funded = result
            elif name == "loss_first":
                required = True

    if fresh and primary.accepted and primary.evaluation and not primary.evaluation.gross_gain_usd:
        alternatives.append(("proposed_no_gain", legs, primary))
    strongest = min(alternatives, key=lambda entry: entry[2].outcome_key, default=None)
    source, baseline_legs, baseline = strongest if strongest is not None else (None, None, None)
    chosen = primary
    error = None
    if primary.accepted and primary.evaluation is not None:
        error = gain_progress_error(inputs, primary.evaluation, baseline if required else None)
        if (
            fresh
            and strongest is not None
            and (error or strongest[2].outcome_key < primary.outcome_key)
        ):
            _, legs, chosen = strongest
        elif error:
            chosen = replace(primary, accepted=False, reasons=(error,), wash_history_reviews=())
        if baseline is not None and inputs.policy.settings.stock_exit == "full":
            chosen = replace(chosen, loss_first=baseline)
    if inputs.policy.settings.stock_exit != "full":
        source, baseline_legs = None, None
    return ReviewValidation(
        chosen, legs, cash, baseline_legs, source, tuple(evidence), funded, primary.warnings, error
    )


def exact_notional(inputs: FinancialInputs, leg: ConsolidatedLeg) -> Fraction:
    mark = planning_mark_fraction_from_inputs(inputs, leg.ticker)
    if mark is None:
        raise AppError(
            "optimizer_core_contract_error",
            "Optimizer owner-validated planning mark is missing for a recommendation leg",
            status_code=502,
        )
    return Fraction(leg.shares) * mark


def _usd(value: Fraction) -> str:
    return str(fraction_to_decimal_preserving_sign(value))


def _pct(value: Fraction | None) -> str | None:
    return str(fraction_to_decimal_preserving_sign(value * 100)) if value is not None else None


def allocation_review(
    inputs: FinancialInputs,
    candidate: OptimizerResult,
    chosen: CandidateValidation,
    cash_only: CandidateValidation | None,
    *,
    funded_no_gain: CandidateValidation | None = None,
    selection: bool,
) -> dict[str, object]:
    evaluation = chosen.evaluation
    assert evaluation is not None
    before, after = evaluation.current_exact, evaluation.proposed_exact
    loss_first = chosen.loss_first
    sleeves = inputs.policy.allocation.sleeves
    drift: dict[str, dict[str, str]] = {}

    def scenario(
        result: CandidateValidation | None,
        orders: int,
        *,
        opening: bool = False,
        include_sleeves: bool = False,
    ) -> dict[str, object] | None:
        if result is None or result.evaluation is None:
            return None
        portfolio = result.evaluation
        state = before if opening else portfolio.proposed_exact
        alignment = result.alignment
        gaps = (alignment.opening if opening else alignment.proposed) if alignment else None
        ticker = gaps.largest_ticker if gaps else None
        sector = gaps.largest_sector if gaps else None
        progress = portfolio.transition.stock_exit if portfolio.transition else None
        benefit = result.estimated_tax_benefit_usd
        if opening and benefit is not None:
            benefit = Decimal(0)
        values = dict(state.sleeve_values_usd)
        total = state.portfolio_total_usd
        shortage = excess = Fraction(0)
        for sleeve in sleeves:
            delta = values[sleeve.key] - total * Fraction(sleeve.target_pct or 0) / 100
            band = total * Fraction(sleeve.drift_band_pp or 0) / 100
            below = max(Fraction(0), -delta - band)
            above = max(Fraction(0), delta - band)
            shortage += below
            excess += above
            if include_sleeves:
                drift[sleeve.key] = {
                    "drift_usd": _usd(delta),
                    "outside_band_usd": _usd(above - below),
                }
        return {
            "cash_after_usd": _usd(state.cash_usd),
            "band_gap_usd": _usd(shortage + excess),
            "cash_needed_usd": _usd(shortage),
            "tax_benefit_usd": _usd(Fraction(benefit)) if benefit is not None else None,
            "orders": orders,
            "lots": 0 if opening else portfolio.selected_lots_count,
            "retired_usd": _usd(Fraction() if opening else portfolio.retired_usd),
            "gross_gain_usd": _usd(Fraction() if opening else portfolio.gross_gain_usd),
            "direct_usd": _usd(progress.opening_usd if opening else progress.remaining_usd)
            if progress
            else None,
            "largest_ticker": ticker,
            "ticker_gap_pp": _pct(gaps.tickers[ticker]) if gaps and ticker else None,
            "largest_sector": sector,
            "sector_gap_pp": _pct(gaps.sectors[sector]) if gaps and sector else None,
            "unclassified_usd": _usd(gaps.unclassified_usd) if gaps else None,
        }

    benefit = chosen.estimated_tax_benefit_usd
    difference = None
    if evaluation.gross_gain_usd and loss_first and loss_first.evaluation:
        other = loss_first.evaluation
        cost = chosen.tax.incremental_tax_cost_exact_usd if chosen.tax else None
        prior = loss_first.tax.incremental_tax_cost_exact_usd if loss_first.tax else None
        difference = {
            "extra_retired_usd": _usd(evaluation.retired_usd - other.retired_usd),
            "extra_tax_usd": _usd(cost - prior) if cost is not None and prior is not None else None,
        }
    if selection and not evaluation.lot_effects:
        decision = "No SELL groups selected. Only available cash can fund BUYs."
    elif selection:
        decision = "Recalculated for the selected SELL lots. This is not a fresh comparison."
    elif not candidate.legs:
        decision = "No validated alternative in this search improved on holding."
    elif not evaluation.lot_effects:
        decision = "Use available cash to reduce underweights without selling."
    elif evaluation.gross_gain_usd:
        decision = "Including gains retires more individual stocks than the loss-first alternative."
    elif evaluation.retired_usd:
        decision = "Reduce individual stock exposure without realizing gains."
    elif cash_only is None:
        decision = (
            "Harvest qualifying fund losses. A validated cash-only comparison is unavailable."
        )
    elif chosen.outcome_key[0] < cash_only.outcome_key[0]:
        decision = "The harvest basket reduces total drift outside the bands more than cash alone."
    elif (
        chosen.outcome_key[0] == cash_only.outcome_key[0]
        and benefit is not None
        and cash_only.estimated_tax_benefit_usd is not None
        and benefit > cash_only.estimated_tax_benefit_usd
    ):
        decision = (
            "At the same total band gap as cash alone, harvesting improves modeled tax benefit."
        )
    else:
        decision = "Harvest qualifying fund losses with positive marginal tax value."

    transition = evaluation.transition
    # Same-basket loss offsets are distinct from YTD/carryforward netting and from gross cap use.
    losses = sum(
        (
            -effect.realized_pl_exact_usd
            for effect in evaluation.lot_effects
            if effect.realized_pl_exact_usd is not None and effect.realized_pl_exact_usd < 0
        ),
        Fraction(),
    )
    return {
        "decision": decision,
        "protection": candidate.metadata.protection_message,
        "stock_exit": inputs.policy.settings.stock_exit,
        "ivv_as_of_date": chosen.alignment.as_of_date.isoformat() if chosen.alignment else None,
        "no_trade": scenario(chosen, 0, opening=True),
        "cash_only": scenario(cash_only, len(candidate.metadata.cash_only_legs or ())),
        "funded_no_gain": scenario(
            funded_no_gain, len(candidate.metadata.funded_no_gain_legs or ())
        ),
        "loss_first": scenario(loss_first, len(candidate.metadata.loss_first_legs or ())),
        "loss_first_source": candidate.metadata.loss_first_source,
        "proposed": scenario(chosen, len(candidate.legs), include_sleeves=True),
        "versus_loss_first": difference,
        "gains_matched_by_basket_losses_usd": _usd(min(evaluation.gross_gain_usd, losses)),
        "denominator_usd": _usd(after.portfolio_total_usd),
        "sleeves": drift,
        "settled_buying_power_usd": str(inputs.account.settled_buying_power_usd),
        "sale_proceeds_usd": str(evaluation.sell_proceeds_usd),
        "buy_cost_usd": _usd(
            sum(
                (exact_notional(inputs, leg) for leg in candidate.legs if leg.side == "BUY"),
                Fraction(0),
            )
        ),
        "net_out_of_us_usd": _usd(transition.net_out_of_us_usd) if transition else None,
        "harvest_values_usd": {ticker: _usd(value) for ticker, value in chosen.harvest_values_usd},
    }
