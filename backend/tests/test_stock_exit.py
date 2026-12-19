"""Tax-aware individual stock exits with advisory IVV concentration checks."""

import time
from dataclasses import replace
from decimal import Decimal

import pytest

from app.domain.allocation import AllocationSleeve, AllowedSecurity
from app.domain.financial_inputs import FinancialInputs
from app.optimizer.core import OptimizerRequest, optimize_worker, resolve_subset
from app.optimizer.validation import validate_candidate
from app.services.optimizer_review import allocation_review, validate_review
from tests.us_exposure_cases import alignment_inputs, conversion


def _full_exit(*positions: tuple[str, int], cash_pct: int = 0) -> FinancialInputs:
    inputs = alignment_inputs(positions)
    policy = inputs.policy
    us, cash = policy.allocation.sleeves
    allocation = replace(
        policy.allocation,
        sleeves=(
            replace(us, target_pct=Decimal(100 - cash_pct), drift_band_pp=Decimal(0)),
            replace(cash, target_pct=Decimal(cash_pct), drift_band_pp=Decimal(0)),
        ),
    )
    settings = replace(
        policy.settings, stock_exit="full", gain_budget_usd=None, max_incremental_tax_cost_usd=None
    )
    return replace(inputs, policy=replace(policy, allocation=allocation, settings=settings))


def test_fund_target_is_not_stock_exit_consent() -> None:
    inputs = alignment_inputs((("A", 100),))
    assert (
        "di_sale_deferred_stock_exit_not_enabled:A:A"
        in validate_candidate(inputs, conversion({"A": 100}, 100)).reasons
    )


@pytest.mark.parametrize("ticker", ["A", "B", "C"])
def test_missing_ivv_does_not_block_loss_gain_or_flat_exit(ticker: str) -> None:
    inputs = replace(_full_exit((ticker, 100)), exposures=(), exposure_cache=())
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    assert result.metadata.selected_lot_ids == (ticker,)
    assert any("IVV comparison unavailable" in warning for warning in result.metadata.warnings)
    assert validate_candidate(
        inputs, result.legs, loss_first_legs=result.metadata.loss_first_legs
    ).accepted


def test_shortlist_prefers_the_overweight_stock_at_equal_tax_cost() -> None:
    inputs = _full_exit(("A", 400), ("B", 600))
    inputs = replace(
        inputs,
        policy=replace(
            inputs.policy, settings=replace(inputs.policy.settings, max_sell_lots_per_batch=1)
        ),
        lots=tuple(replace(lot, adjusted_unit_basis_usd=Decimal(1)) for lot in inputs.lots),
    )
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    assert result.metadata.selected_lot_ids == ("B",)
    # The actual sale widens both gaps. Warn rather than cap or reject it.
    assert any("ticker" in w and "1 pp" in w for w in result.metadata.warnings)
    assert any("sector" in w and "2 pp" in w for w in result.metadata.warnings)


def test_sizing_respects_completion_fund_and_actual_buy_grid() -> None:
    inputs = _full_exit(("A", 40), ("B", 40), ("VB", 20))
    inputs = replace(
        inputs, lots=tuple(replace(lot, adjusted_unit_basis_usd=Decimal(1)) for lot in inputs.lots)
    )
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    assert result.metadata.selected_lot_ids == ("A", "B")
    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted
    assert validation.evaluation is not None
    assert validation.alignment is not None
    assert validation.evaluation.retired_usd == 80
    assert validation.alignment.proposed is None


def test_cash_shortfall_allows_two_stock_sales_without_a_buy() -> None:
    inputs = _full_exit(("A", 500), ("B", 1800), ("C", 1700), ("VB", 96000), cash_pct=4)
    settings = replace(inputs.policy.settings, max_total_orders_per_batch=2)
    inputs = replace(inputs, policy=replace(inputs.policy, settings=settings), exposure_cache=())

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert [(leg.side, leg.ticker) for leg in result.legs] == [("SELL", "A"), ("SELL", "C")]
    checked = validate_candidate(inputs, result.legs)
    assert checked.accepted
    assert checked.evaluation is not None
    assert checked.tax is not None
    assert checked.evaluation.retired_usd == 2200
    assert checked.evaluation.gross_gain_usd == 0
    assert checked.tax.incremental_tax_cost_exact_usd == -15


def test_zero_cash_band_leaves_room_for_the_required_purchase() -> None:
    inputs = _full_exit(("A", 500), ("C", 1700))
    settings = replace(inputs.policy.settings, max_total_orders_per_batch=2)
    inputs = replace(inputs, policy=replace(inputs.policy, settings=settings))

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    assert [(leg.side, leg.ticker) for leg in result.legs] == [("SELL", "C"), ("BUY", "ITOT")]


def test_full_lot_wins_an_otherwise_identical_sale() -> None:
    inputs = replace(_full_exit(("C", 100), ("D", 200)), exposure_cache=())
    full = validate_candidate(inputs, conversion({"C": 100}, 100))
    partial = validate_candidate(inputs, conversion({"D": 100}, 100))
    assert full.accepted
    assert partial.accepted
    assert full.outcome_key < partial.outcome_key


def test_stock_proceeds_repair_another_sleeve_without_forcing_a_us_swap() -> None:
    inputs = _full_exit(("A", 1000))
    us, cash = inputs.policy.allocation.sleeves
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            replace(us, target_pct=Decimal(50)),
            cash,
            AllocationSleeve("bonds", target_pct=Decimal(50), drift_band_pp=Decimal(0)),
        ),
        allowed_securities=(
            AllowedSecurity("ITOT", "equity", 1),
            AllowedSecurity("ALT", "bonds", 1),
        ),
    )
    inputs = replace(inputs, policy=replace(inputs.policy, allocation=allocation))
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    assert {leg.ticker: leg.shares for leg in result.legs} == {"A": 1000, "ALT": 500, "ITOT": 500}
    checked = validate_candidate(inputs, result.legs)
    assert checked.accepted
    assert checked.evaluation is not None
    assert checked.evaluation.transition is not None
    assert checked.evaluation.transition.net_out_of_us_usd == 500


def test_gain_progress_and_caps_use_exact_owner_recomputed_amounts() -> None:
    inputs = _full_exit(("B", 2000))
    settings = replace(
        inputs.policy.settings,
        gain_budget_usd=Decimal(500),
        max_incremental_tax_cost_usd=Decimal(75),
    )
    inputs = replace(inputs, policy=replace(inputs.policy, settings=settings))
    at_limit = conversion({"B": 1000}, 1000)
    assert validate_candidate(inputs, at_limit).reasons == ("loss_first_comparison_unavailable",)
    assert validate_candidate(inputs, at_limit, loss_first_legs=()).accepted
    assert (
        "insufficient_additional_stock_retirement"
        in validate_candidate(inputs, conversion({"B": 999}, 999), loss_first_legs=()).reasons
    )
    assert set(
        validate_candidate(inputs, conversion({"B": 1001}, 1001), loss_first_legs=()).reasons
    ) == {"gain_budget_usd_exceeded", "max_incremental_tax_cost_exceeded"}


def test_joint_exit_finishes_small_balance_with_offset_and_exact_subset() -> None:
    inputs = _full_exit(("A", 100), ("B", 100))
    settings = replace(
        inputs.policy.settings, gain_budget_usd=Decimal(10), max_incremental_tax_cost_usd=Decimal(0)
    )
    inputs = replace(
        inputs,
        policy=replace(inputs.policy, settings=settings),
        lots=(inputs.lots[0], replace(inputs.lots[1], adjusted_unit_basis_usd=Decimal("0.9"))),
    )
    request = OptimizerRequest(inputs)
    result = resolve_subset(request, ("A", "B"), time.monotonic() + 10)
    assert result.metadata.selected_lot_ids == ("A", "B")
    assert result.metadata.loss_first_legs
    assert result.metadata.loss_first_legs[0].ticker == "A"
    validation = validate_candidate(
        inputs, result.legs, loss_first_legs=result.metadata.loss_first_legs
    )
    assert validation.accepted
    assert validation.evaluation is not None
    assert validation.tax is not None
    assert validation.evaluation.retired_usd == 200
    assert validation.evaluation.gross_gain_usd == 10
    assert validation.tax.incremental_tax_cost_exact_usd == 0
    assert not resolve_subset(request, ("B",), time.monotonic() + 10).legs


def test_deselecting_a_gain_keeps_independent_losses_in_the_comparison() -> None:
    inputs = _full_exit(("A", 1500), ("B", 200), ("C", 1000), cash_pct=100)
    settings = replace(
        inputs.policy.settings,
        max_sell_tickers_per_batch=3,
        max_sell_lots_per_batch=4,
        max_total_orders_per_batch=4,
    )
    a, b, c = inputs.lots
    inputs = replace(
        inputs,
        policy=replace(inputs.policy, settings=settings),
        lots=(
            a,
            replace(b, shares=Decimal(100), adjusted_unit_basis_usd=Decimal("1.1")),
            replace(
                b,
                shares=Decimal(100),
                broker_lot_id="recent",
                acquired_date=inputs.proposed_trade_date,
            ),
            replace(c, adjusted_unit_basis_usd=Decimal("0.95")),
        ),
    )
    request = OptimizerRequest(inputs)
    original = optimize_worker(request, time.monotonic() + 10)
    assert original.metadata.selected_lot_ids == ("A", "B", "C", "recent")
    # B's loss needs its appreciated clearance. Without C the extra exit is $200, not $1,700.
    subset = resolve_subset(request, ("A", "B", "recent"), time.monotonic() + 10)
    assert not subset.legs
    assert subset.metadata.loss_first_legs
    assert [(leg.ticker, leg.shares) for leg in subset.metadata.loss_first_legs] == [("A", 1500)]


@pytest.mark.parametrize("gain_cap", ["499.50", "500"])
def test_default_compares_against_actual_loss_first_not_zero(gain_cap: str) -> None:
    inputs = _full_exit(("B", 3000))
    settings = replace(inputs.policy.settings, gain_budget_usd=Decimal(gain_cap))
    lot = inputs.lots[0]
    inputs = replace(
        inputs,
        policy=replace(inputs.policy, settings=settings),
        lots=(
            replace(
                lot,
                broker_lot_id="loss",
                shares=Decimal(500),
                adjusted_unit_basis_usd=Decimal("1.1"),
            ),
            replace(lot, broker_lot_id="gain", shares=Decimal(2500)),
        ),
    )
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    if gain_cap == "499.50":
        # A $1,499 basket would add just $999. Don't spend the available gain budget.
        assert result.metadata.selected_lot_ids == ("loss",)
        return
    chosen, cash = validate_review(
        inputs,
        result.legs,
        result.metadata.cash_only_legs,
        result.metadata.loss_first_legs,
        deadline=time.monotonic() + 10,
    )
    assert chosen.accepted
    review = allocation_review(inputs, result, chosen, cash, selection=False)
    assert review["versus_loss_first"] == {
        "extra_retired_usd": "1000",
        "extra_tax_usd": "82.5",
    }
    assert review["gains_matched_by_basket_losses_usd"] == "50"
    baseline, proposed = review["loss_first"], review["proposed"]
    assert isinstance(baseline, dict)
    assert isinstance(proposed, dict)
    assert (baseline["retired_usd"], baseline["orders"], baseline["lots"]) == ("500", 2, 1)
    assert (proposed["gross_gain_usd"], proposed["orders"], proposed["lots"]) == ("500", 2, 2)
    assert proposed["direct_usd"] == "1500"


def test_tight_lot_cap_still_compares_the_cheaper_meaningful_exit() -> None:
    inputs = _full_exit(("B", 3025))
    lot = inputs.lots[0]
    settings = replace(inputs.policy.settings, max_sell_lots_per_batch=1)
    inputs = replace(
        inputs,
        policy=replace(inputs.policy, settings=settings),
        lots=tuple(
            replace(
                lot,
                broker_lot_id=name,
                shares=Decimal(shares),
                adjusted_unit_basis_usd=Decimal(basis),
            )
            for name, shares, basis in (
                ("small-loss", 25, "1.10"),
                ("a-costly", 1500, "0.80"),
                ("b-cheap", 1500, "0.95"),
            )
        ),
    )
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    assert result.metadata.selected_lot_ids == ("b-cheap",)
    assert result.metadata.loss_first_legs
    assert result.metadata.loss_first_legs[0].shares == 25


def test_fixed_gain_selection_still_compares_to_deploying_cash() -> None:
    inputs = _full_exit(("B", 100))
    inputs = replace(
        inputs,
        account=replace(inputs.account, cash_usd=Decimal(25), settled_buying_power_usd=Decimal(25)),
    )
    result = resolve_subset(OptimizerRequest(inputs), ("B",), time.monotonic() + 10)
    assert result.metadata.selected_lot_ids == ("B",)
    assert result.metadata.loss_first_legs is not None
    assert [(leg.ticker, leg.shares) for leg in result.metadata.loss_first_legs] == [("ITOT", 25)]
