"""Freeze review evidence from independently checked baskets, never worker totals."""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

from app.domain.decimal_math import fraction_to_decimal_preserving_sign
from app.domain.financial_inputs import FinancialInputs
from app.domain.portfolio_accounting import (
    ConsolidatedLeg,
    ExactAccountSnapshot,
    planning_mark_fraction_from_inputs,
)
from app.optimizer.core import OptimizerResult
from app.optimizer.validation import CandidateValidation, validate_candidate
from app.services.errors import AppError


def validate_review(
    inputs: FinancialInputs,
    legs: tuple[ConsolidatedLeg, ...],
    cash_legs: tuple[ConsolidatedLeg, ...] | None,
    *,
    deadline: float,
) -> tuple[CandidateValidation, CandidateValidation | None]:
    """Check both baskets within the same killable owner-validation job."""
    chosen = validate_candidate(inputs, legs, deadline)
    if (
        not chosen.accepted
        or not isinstance(cash_legs, tuple)
        or not all(isinstance(leg, ConsolidatedLeg) and leg.side == "BUY" for leg in cash_legs)
    ):
        return chosen, None
    cash = chosen if cash_legs == legs else validate_candidate(inputs, cash_legs, deadline)
    return chosen, cash if cash.accepted else None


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


def allocation_review(
    inputs: FinancialInputs,
    candidate: OptimizerResult,
    chosen: CandidateValidation,
    cash_only: CandidateValidation | None,
    *,
    selection: bool,
) -> dict[str, object]:
    evaluation = chosen.evaluation
    assert evaluation is not None
    before, after = evaluation.current_exact, evaluation.proposed_exact
    sleeves = inputs.policy.allocation.sleeves
    drift: dict[str, dict[str, str]] = {}

    def scenario(
        state: ExactAccountSnapshot,
        orders: int,
        lots: int,
        benefit: Decimal | None,
        *,
        include_sleeves: bool = False,
    ) -> dict[str, object]:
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
            "lots": lots,
        }

    benefit = chosen.estimated_tax_benefit_usd
    cash = None
    if cash_only is not None and cash_only.evaluation is not None:
        cash = scenario(
            cash_only.evaluation.proposed_exact,
            len(candidate.metadata.cash_only_legs or ()),
            0,
            cash_only.estimated_tax_benefit_usd,
        )
    if selection and not evaluation.lot_effects:
        decision = "No SELL groups selected. Only available cash can fund BUYs."
    elif selection:
        decision = "Recalculated for the selected SELL lots. This is not a fresh comparison."
    elif not candidate.legs:
        decision = "No validated alternative in this search improved on holding."
    elif not evaluation.lot_effects:
        decision = "Use available cash to reduce underweights without selling."
    elif cash_only is None:
        decision = (
            "Harvest qualifying fund losses. A validated cash-only comparison is unavailable."
        )
    elif chosen.outcome_key[0] < cash_only.outcome_key[0]:
        decision = "The harvest basket reduces total drift outside the bands more than cash alone."
    elif (
        chosen.outcome_key[0] == cash_only.outcome_key[0]
        and chosen.outcome_key[1] < cash_only.outcome_key[1]
    ):
        decision = (
            "At the same total band gap as cash alone, harvesting improves modeled tax benefit."
        )
    else:
        decision = "Harvest qualifying fund losses with positive marginal tax value."

    us = next((s.key for s in sleeves if s.direct_index_container), None)
    net_out = (
        dict(before.sleeve_values_usd)[us] - dict(after.sleeve_values_usd)[us]
        if us is not None
        else None
    )
    return {
        "decision": decision,
        "protection": candidate.metadata.protection_message,
        "no_trade": scenario(before, 0, 0, Decimal(0) if benefit is not None else None),
        "cash_only": cash,
        "proposed": scenario(
            after,
            len(candidate.legs),
            evaluation.selected_lots_count,
            benefit,
            include_sleeves=True,
        ),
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
        "net_out_of_us_usd": _usd(net_out) if net_out is not None else None,
        "harvest_values_usd": {ticker: _usd(value) for ticker, value in chosen.harvest_values_usd},
    }
