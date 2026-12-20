from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

import pytest

from app.domain.financial_inputs import FinancialInputs, financial_inputs_from_provenance
from app.domain.portfolio_accounting import ConsolidatedLeg, LotAllocation
from app.domain.transition import (
    ZERO_PROVISIONAL_TOTALS,
    OpeningTaxFacts,
    ProvisionalTotals,
    TransitionBudget,
    TransitionOpening,
)
from app.optimizer.core import OptimizerRequest, optimize_worker
from app.optimizer.validation import validate_basket
from app.schemas import OptimizerMode
from app.services.optimizer_review import validate_review
from tests.optimizer_test_support import inputs as optimizer_inputs


def _scenario(
    *,
    opening_gain: Decimal | None = None,
    current_gain: Decimal | None = None,
    opening_tax: Decimal | None = None,
    current_tax: Decimal | None = None,
    counted: ProvisionalTotals = ZERO_PROVISIONAL_TOTALS,
    ytd_st: Decimal = Decimal(0),
    st_carry: Decimal = Decimal(0),
    complete_rates: bool = True,
) -> FinancialInputs:
    base = optimizer_inputs()
    settings = replace(
        base.policy.settings,
        stock_exit="full",
        gain_budget_usd=current_gain,
        max_incremental_tax_cost_usd=current_tax,
        ytd_realized_st_usd=ytd_st,
        st_loss_carryforward_usd=st_carry,
        long_term_tax_rate=Decimal("0.15") if complete_rates else None,
    )
    return replace(
        base,
        policy=replace(base.policy, settings=settings),
        transition_revision=2,
        transition_budget=TransitionBudget(
            transition_id="synthetic-transition",
            tax_year=base.proposed_trade_date.year,
            opening=TransitionOpening(
                tax=OpeningTaxFacts(
                    short_term_tax_rate=settings.short_term_tax_rate,
                    long_term_tax_rate=settings.long_term_tax_rate,
                    st_loss_carryforward_usd=st_carry,
                    lt_loss_carryforward_usd=Decimal(0),
                    ytd_realized_st_usd=ytd_st,
                    ytd_realized_lt_usd=Decimal(0),
                    target_retained_net_loss_usd=settings.target_retained_net_loss_usd,
                    ordinary_deduction_usd=Decimal(3000),
                    retained_loss_discount=Decimal("0.5"),
                ),
                gain_budget_usd=opening_gain,
                max_incremental_tax_cost_usd=opening_tax,
                source_generation=1,
                direct_stock_value_usd=Decimal(1000),
            ),
            counted=counted,
        ),
    )


def _sell(*allocations: LotAllocation) -> tuple[ConsolidatedLeg, ...]:
    return (
        ConsolidatedLeg(
            "sell:AAPL",
            "SELL",
            "AAPL",
            sum((row.shares for row in allocations), Decimal(0)),
            Decimal(100),
            allocations,
            (),
            0,
            ("sale:AAPL",),
        ),
    )


@pytest.mark.parametrize(
    ("opening", "current", "rejected"),
    [
        (None, None, False),
        ("100", None, True),
        (None, "100", True),
        ("110", "1000", False),
        ("0", None, True),
        ("1000", "0", True),
    ],
)
def test_shared_gain_uses_tighter_limit_and_counts_positive_lots_without_netting(
    opening: str | None,
    current: str | None,
    rejected: bool,
) -> None:
    base = _scenario(
        opening_gain=Decimal(opening) if opening is not None else None,
        current_gain=Decimal(current) if current is not None else None,
        counted=replace(ZERO_PROVISIONAL_TOTALS, gross_gain_usd=Fraction(20)),
    )
    inputs = replace(
        base,
        lots=(
            replace(base.lots[0], shares=Decimal(1), adjusted_unit_basis_usd=Decimal(10)),
            replace(
                base.lots[0],
                broker_lot_id="offset",
                shares=Decimal(9),
                adjusted_unit_basis_usd=Decimal(190),
            ),
        ),
    )
    decision = validate_basket(
        inputs, _sell(LotAllocation("loss-lot", Decimal(1)), LotAllocation("offset", Decimal(1)))
    )
    assert decision.evaluation is not None
    assert decision.tax is not None
    assert decision.evaluation.gross_gain_usd == 90
    assert decision.tax.incremental_tax_cost_exact_usd == 0
    assert ("transition_gain_budget_exceeded" in decision.reasons) is rejected
    assert decision.accepted is not rejected, decision.reasons


@pytest.mark.parametrize(
    ("counted_st", "opening_cap", "current_cap", "rejection"),
    [
        (100, 50, None, "transition_cumulative_tax_cost_exceeded"),
        (100, 500, 50, "transition_cumulative_tax_cost_exceeded"),
        (-1000, 0, 20, "max_incremental_tax_cost_exceeded"),
        (-1000, 0, None, None),
    ],
)
def test_cumulative_and_incremental_tax_caps_are_independent(
    counted_st: int,
    opening_cap: int,
    current_cap: int | None,
    rejection: str | None,
) -> None:
    base = _scenario(
        opening_tax=Decimal(opening_cap),
        current_tax=Decimal(current_cap) if current_cap is not None else None,
        counted=replace(ZERO_PROVISIONAL_TOTALS, realized_st_usd=Fraction(counted_st)),
    )
    inputs = replace(base, lots=(replace(base.lots[0], adjusted_unit_basis_usd=Decimal(10)),))
    result = validate_basket(inputs, _sell(LotAllocation("loss-lot", Decimal(1))))
    assert result.tax is not None
    assert result.tax.incremental_tax_cost_exact_usd == 27
    assert result.reasons == ((rejection,) if rejection is not None else ())


def test_signed_st_lt_carry_uses_the_opening_deduction_once() -> None:
    base = _scenario(
        opening_tax=Decimal(0),
        counted=replace(
            ZERO_PROVISIONAL_TOTALS, realized_st_usd=Fraction(40), realized_lt_usd=Fraction(-30)
        ),
        ytd_st=Decimal(-2900),
        st_carry=Decimal(100),
    )
    basket = _sell(LotAllocation("loss-lot", Decimal(2)))
    assert validate_basket(base, ()).reasons == ("transition_cumulative_tax_cost_exceeded",)
    decision = validate_basket(base, basket)
    assert decision.accepted, decision.reasons
    assert decision.tax is not None
    assert (decision.tax.baseline_st_net_usd, decision.tax.baseline_lt_net_usd) == (
        Decimal(-2960),
        Decimal(-30),
    )
    assert decision.tax.incremental_tax_cost_exact_usd == -3
    result = optimize_worker(OptimizerRequest(base))
    assert result.legs
    assert validate_basket(base, result.legs).accepted
    assert ("no_trade", "rejected") in result.metadata.comparisons


def test_planning_does_not_round_recurring_counted_gains_or_tax_into_headroom() -> None:
    base = _scenario(
        opening_gain=Decimal("90.333333333333"),
        opening_tax=Decimal("27.09999999999999"),
        counted=replace(
            ZERO_PROVISIONAL_TOTALS, gross_gain_usd=Fraction(1, 3), realized_st_usd=Fraction(1, 3)
        ),
    )
    inputs = replace(base, lots=(replace(base.lots[0], adjusted_unit_basis_usd=Decimal(10)),))
    inputs = financial_inputs_from_provenance(inputs.to_provenance())
    result = validate_basket(inputs, _sell(LotAllocation("loss-lot", Decimal(1))))
    assert result.reasons == (
        "transition_gain_budget_exceeded",
        "transition_cumulative_tax_cost_exceeded",
    )
    assert result.tax is not None
    assert result.tax.incremental_tax_cost_exact_usd == 27


@pytest.mark.parametrize("mode", ["orders_20", "full_portfolio"])
def test_both_modes_and_fixed_intents_use_shared_allowances_for_comparisons(
    mode: OptimizerMode,
) -> None:
    base = _scenario(
        opening_gain=Decimal(15),
        counted=replace(ZERO_PROVISIONAL_TOTALS, gross_gain_usd=Fraction(15)),
    )
    inputs = replace(
        base,
        lots=(
            replace(base.lots[0], shares=Decimal(1), adjusted_unit_basis_usd=Decimal(10)),
            replace(base.lots[0], broker_lot_id="loss", shares=Decimal(9)),
        ),
    )
    gain = _sell(LotAllocation("loss-lot", Decimal(1)))
    loss = _sell(LotAllocation("loss", Decimal(1)))
    fresh = optimize_worker(OptimizerRequest(inputs, mode=mode))
    assert fresh.metadata.selected_lot_ids == ("loss",)
    assert all(lot.broker_lot_id == "loss" for leg in fresh.legs for lot in leg.selected_lots)
    for intent in (None, ("loss-lot",)):
        checked = validate_review(inputs, gain, (), gain, loss, mode=mode, sell_lot_ids=intent)
        assert not checked.chosen.accepted
        assert checked.chosen.reasons == ("transition_gain_budget_exceeded",)
        assert ("loss_first", False) in checked.comparisons


def test_unavailable_tax_cannot_justify_buys_under_the_shared_tax_cap() -> None:
    inputs = _scenario(opening_tax=Decimal(0), complete_rates=False)
    inputs = replace(
        inputs,
        account=replace(
            inputs.account, cash_usd=Decimal(100), settled_buying_power_usd=Decimal(100)
        ),
    )
    buy = ConsolidatedLeg(
        "buy:NEWETF", "BUY", "NEWETF", Decimal("0.01"), Decimal(100), (), (), 0, ("buy:NEWETF",)
    )
    result = validate_basket(inputs, (buy,))
    assert "transition_tax_cost_unverifiable_with_incomplete_rates" in result.reasons
    assert result.tax is not None
    assert result.tax.incremental_tax_cost_exact_usd is None
