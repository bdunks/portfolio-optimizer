"""Tax-aware individual stock exits with advisory IVV concentration checks."""

import csv
import io
import json
from dataclasses import replace
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import cast

import pytest
from sqlalchemy.orm import Session

from app.db.models import Account, Base, Policy, Security
from app.db.session import create_database_engine
from app.domain.allocation import AllocationSleeve, AllowedSecurity, SleeveAssignment
from app.domain.financial_inputs import FinancialInputs
from app.domain.portfolio_accounting import ConsolidatedLeg, LotAllocation
from app.optimizer.core import (
    OptimizerMetadata,
    OptimizerRequest,
    OptimizerResult,
    optimize_worker,
    resolve_subset,
)
from app.optimizer.runtime import BoundedValidationExecutor, ProcessSupervisor, StageReporter
from app.optimizer.validation import validate_basket, validate_candidate
from app.services.errors import AppError
from app.services.optimizer_review import allocation_review, validate_review
from app.services.optimizer_service import (
    PreparedOptimizerRun,
    ValidatedOptimizerCandidate,
    get_run,
    publish_optimizer_result,
    real_run_recommendations,
    run_validated_candidate,
)
from app.services.run_export import export_run
from tests.optimizer_test_support import frozen_run_payload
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
    result = optimize_worker(OptimizerRequest(inputs))
    assert result.metadata.selected_lot_ids == (ticker,)
    assert any("IVV comparison unavailable" in warning for warning in result.metadata.warnings)
    assert validate_candidate(
        inputs, result.legs, loss_first_legs=result.metadata.loss_first_legs
    ).accepted


def test_selected_stock_exit_widens_ivv_gaps_without_veto() -> None:
    inputs = _full_exit(("A", 400), ("B", 600))
    inputs = replace(
        inputs,
        lots=tuple(replace(lot, adjusted_unit_basis_usd=Decimal(1)) for lot in inputs.lots),
    )
    result = resolve_subset(OptimizerRequest(inputs), ("B",))
    assert result.metadata.selected_lot_ids == ("B",)
    # The actual sale widens both gaps. Warn rather than cap or reject it.
    assert any("ticker" in w and "1 pp" in w for w in result.metadata.warnings)
    assert any("sector" in w and "2 pp" in w for w in result.metadata.warnings)


def test_sizing_respects_completion_fund_and_actual_buy_grid() -> None:
    inputs = _full_exit(("A", 40), ("B", 40), ("VB", 20))
    inputs = replace(
        inputs, lots=tuple(replace(lot, adjusted_unit_basis_usd=Decimal(1)) for lot in inputs.lots)
    )
    result = optimize_worker(OptimizerRequest(inputs))
    assert result.metadata.selected_lot_ids == ("A", "B")
    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted
    assert validation.evaluation is not None
    assert validation.alignment is not None
    assert validation.evaluation.retired_usd == 80
    assert validation.alignment.proposed is None


def test_unused_gain_room_below_one_sell_increment_creates_no_order_or_group() -> None:
    inputs = _full_exit(("B", 2000), ("D", 1500), cash_pct=100)
    # Closing B leaves only enough gain room for 0.00012 shares of D.
    settings = replace(inputs.policy.settings, gain_budget_usd=Decimal("1000.00009"))
    inputs = replace(
        inputs,
        policy=replace(inputs.policy, settings=settings),
        lots=(inputs.lots[0], replace(inputs.lots[1], adjusted_unit_basis_usd=Decimal("0.25"))),
    )
    result = optimize_worker(OptimizerRequest(inputs))
    (sell,) = result.legs
    assert sell.selected_lots == (LotAllocation("B", Decimal(2000)),)
    assert (
        tuple(group.group_id for group in result.metadata.trade_group_priorities) == sell.group_ids
    )


def test_cash_shortfall_allows_two_stock_sales_without_a_buy() -> None:
    inputs = _full_exit(("A", 500), ("C", 1700), ("VB", 97800), cash_pct=4)
    inputs = replace(inputs, exposure_cache=())

    result = optimize_worker(OptimizerRequest(inputs))

    assert [(leg.side, leg.ticker) for leg in result.legs] == [("SELL", "A"), ("SELL", "C")]
    checked = validate_candidate(inputs, result.legs)
    assert checked.accepted
    assert checked.evaluation is not None
    assert checked.tax is not None
    assert checked.evaluation.retired_usd == 2200
    assert checked.evaluation.gross_gain_usd == 0
    assert checked.tax.incremental_tax_cost_exact_usd == -15


@pytest.mark.parametrize("full", [False, True], ids=["orders-20", "full-portfolio"])
def test_review_counts_consolidated_legs_and_considers_opportunity_beyond_first_twenty(
    full: bool,
) -> None:
    positions = tuple((f"STOCK{i:02d}", 1) for i in range(20))
    inputs = _full_exit(*positions, ("ZLARGE", 30), ("VB", 20))
    settings = replace(
        inputs.policy.settings,
    )
    large = next(lot for lot in inputs.lots if lot.ticker == "ZLARGE")
    inputs = replace(
        inputs,
        policy=replace(inputs.policy, settings=settings),
        lots=(
            *tuple(lot for lot in inputs.lots if lot != large),
            replace(large, shares=Decimal(15)),
            replace(large, broker_lot_id="large-second", shares=Decimal(15)),
        ),
    )
    request = OptimizerRequest(inputs, mode="full_portfolio") if full else OptimizerRequest(inputs)
    result = optimize_worker(request)
    assert len(result.legs) == (22 if full else 20)
    assert "VB" not in {leg.ticker for leg in result.legs}
    large_sale = next(leg for leg in result.legs if leg.ticker == "ZLARGE")
    assert {lot.broker_lot_id: lot.shares for lot in large_sale.selected_lots} == {
        "ZLARGE": Decimal(15),
        "large-second": Decimal(15),
    }
    buys = [leg for leg in result.legs if leg.side == "BUY"]
    assert [leg.ticker for leg in buys] == ["ITOT"]
    assert len(buys[0].depends_on_leg_ids) == len(result.legs) - 1
    funded = result.metadata.funded_no_gain_legs
    assert funded is not None
    assert any(leg.ticker == "ZLARGE" and leg.side == "SELL" for leg in funded)
    assert [leg.ticker for leg in funded if leg.side == "BUY"] == ["ITOT"]
    assert validate_candidate(inputs, result.legs, mode=request.mode).accepted
    if full:
        assert validate_candidate(inputs, result.legs).reasons == ("max_total_orders_exceeded",)
        assert len(resolve_subset(request, result.metadata.selected_lot_ids).legs) == 22
        capped_selection = resolve_subset(
            OptimizerRequest(inputs), result.metadata.selected_lot_ids
        )
        assert capped_selection.metadata.fixed_scope_proof == "selected_subset_exceeds_order_limit"
        assert not capped_selection.legs


def test_funded_buy_room_serves_the_sleeve_with_selected_sales() -> None:
    names = tuple((f"S{i:02d}", 10) for i in range(20))
    inputs = _full_exit(*names, ("ALT", 200))
    equity, cash = inputs.policy.allocation.sleeves
    inputs = replace(
        inputs,
        positions=tuple(
            replace(position, assignment=SleeveAssignment("bonds"))
            if position.ticker == "ALT"
            else position
            for position in inputs.positions
        ),
        policy=replace(
            inputs.policy,
            allocation=replace(
                inputs.policy.allocation,
                sleeves=(
                    replace(equity, target_pct=Decimal(50)),
                    cash,
                    AllocationSleeve("bonds", target_pct=Decimal(50), drift_band_pp=Decimal(0)),
                ),
                allowed_securities=(
                    AllowedSecurity("ITOT", "equity", 1),
                    AllowedSecurity("ALT", "bonds", 1),
                ),
            ),
        ),
    )
    result = optimize_worker(OptimizerRequest(inputs))
    funded = result.metadata.funded_no_gain_legs
    assert funded is not None
    assert len(funded) <= 20
    assert [leg.ticker for leg in funded if leg.side == "BUY"] == ["ITOT"]
    checked = validate_candidate(inputs, funded)
    assert checked.accepted
    assert checked.evaluation is not None
    assert checked.evaluation.retired_usd > 0
    assert result.legs


def test_gain_limit_preserves_full_exit_and_refunds_buy_after_rounding() -> None:
    inputs = _full_exit(("B", 3000))
    allocation = inputs.policy.allocation
    allocation = replace(
        allocation,
        sleeves=tuple(replace(s, drift_band_pp=Decimal(1)) for s in allocation.sleeves),
    )
    settings = replace(inputs.policy.settings, gain_budget_usd=Decimal("617.2839"))
    lot = inputs.lots[0]
    inputs = replace(
        inputs,
        policy=replace(inputs.policy, settings=settings, allocation=allocation),
        lots=(
            replace(
                lot,
                broker_lot_id="loss",
                shares=Decimal("500.122"),
                adjusted_unit_basis_usd=Decimal("1.1"),
            ),
            replace(lot, shares=Decimal("2499.878")),
        ),
    )
    result = optimize_worker(OptimizerRequest(inputs))

    sell, buy = result.legs
    assert sell.selected_lots == (
        LotAllocation("B", Decimal("1234.567")),
        LotAllocation("loss", Decimal("500.122")),
    )
    assert sell.shares == Decimal("1734.689")
    assert buy.shares == Decimal("1734.68")
    checked = validate_candidate(
        inputs, result.legs, loss_first_legs=result.metadata.loss_first_legs
    )
    assert checked.accepted
    assert checked.evaluation is not None
    assert checked.evaluation.gross_gain_usd == Decimal("617.2835")
    assert checked.evaluation.proposed.cash_usd == Decimal("0.009")


def test_cash_neutral_swap_uses_closest_joint_grid_instead_of_halving_exit() -> None:
    inputs = _full_exit(("C", 10))
    shares = Decimal("10.007")
    inputs = replace(
        inputs,
        lots=(replace(inputs.lots[0], shares=shares, adjusted_unit_basis_usd=Decimal(3)),),
        positions=(replace(inputs.positions[0], shares=shares, market_value_usd=shares * 3),),
        quotes=tuple(
            replace(quote, bid_usd=Decimal(3), ask_usd=Decimal(3)) if quote.ticker == "C" else quote
            for quote in inputs.quotes
        ),
    )
    result = optimize_worker(OptimizerRequest(inputs))
    # Each SELL step funds $0.003, each BUY step costs $0.01. Cash must stay at zero.
    assert [(leg.ticker, leg.shares) for leg in result.legs] == [("C", 10), ("ITOT", 30)]
    assert validate_candidate(inputs, result.legs).accepted


def test_owner_rejects_off_grid_lot_allocations_even_when_order_is_on_grid() -> None:
    inputs = _full_exit(("A", 10), cash_pct=100)
    lot = replace(inputs.lots[0], shares=Decimal(5))
    inputs = replace(inputs, lots=(lot, replace(lot, broker_lot_id="second")))
    sell = replace(
        conversion({"A": 5}, 0)[0],
        selected_lots=(
            LotAllocation("A", Decimal("4.9999")),
            LotAllocation("second", Decimal("0.0001")),
        ),
    )
    assert validate_candidate(inputs, (sell,)).reasons == ("sell_lot_quantity_off_grid",)
    historical = validate_basket(inputs, (sell,), frozen_solver_version="m-020-phase-c-search")
    assert historical.accepted
    assert historical.evaluation is not None
    assert {
        effect.broker_lot_id: effect.shares_sold for effect in historical.evaluation.lot_effects
    } == {allocation.broker_lot_id: allocation.shares for allocation in sell.selected_lots}


def test_equal_stock_lots_use_one_full_exit_instead_of_two_partial_sales() -> None:
    inputs = _full_exit(("B", 2000), cash_pct=100)
    lot = replace(inputs.lots[0], shares=Decimal(1000))
    settings = replace(inputs.policy.settings, gain_budget_usd=Decimal(500))
    inputs = replace(
        inputs,
        policy=replace(inputs.policy, settings=settings),
        lots=(lot, replace(lot, broker_lot_id="second")),
    )
    result = optimize_worker(OptimizerRequest(inputs))
    (sell,) = result.legs
    (allocation,) = sell.selected_lots
    assert allocation.shares == sell.shares == lot.shares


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
    result = optimize_worker(OptimizerRequest(inputs))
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
    result = resolve_subset(request, ("A", "B"))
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
    assert not resolve_subset(request, ("B",)).legs


def test_deselecting_a_gain_keeps_independent_losses_in_the_comparison() -> None:
    inputs = _full_exit(("A", 1500), ("B", 200), ("C", 1000), cash_pct=100)
    settings = replace(
        inputs.policy.settings,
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
    original = optimize_worker(request)
    assert original.metadata.selected_lot_ids == ("A", "B", "C", "recent")
    # B's loss needs its appreciated clearance. Without C the extra exit is $200, not $1,700.
    subset = resolve_subset(request, ("A", "B", "recent"))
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
    result = optimize_worker(OptimizerRequest(inputs))
    if gain_cap == "499.50":
        # A $1,499 basket would add just $999. Don't spend the available gain budget.
        assert result.metadata.selected_lot_ids == ("loss",)
        return
    review_validation = validate_review(
        inputs,
        result.legs,
        result.metadata.cash_only_legs,
        result.metadata.loss_first_legs,
        result.metadata.funded_no_gain_legs,
    )
    chosen, cash = review_validation.chosen, review_validation.cash_only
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


def _comparison_worker(
    case: str, request: OptimizerRequest, _report: StageReporter
) -> OptimizerResult:
    def coherent(sells: dict[str, int], buy: int) -> tuple[ConsolidatedLeg, ...]:
        return tuple(replace(leg, group_ids=("sale:A",)) for leg in conversion(sells, buy))

    joint = coherent({"A": 800, "B": 1000}, 1800)
    ordinary = coherent({"A": 800}, 800)
    funded = coherent({"A": 800, "C": 500}, 1300)
    if case == "bad_funded_links":
        funded = (*funded[:-1], replace(funded[-1], depends_on_leg_ids=("A",)))
    if case == "bad_primary_links":
        joint = (*joint[:-1], replace(joint[-1], depends_on_leg_ids=("A",)))
    comparisons = (("no_trade", "validated"), ("cash_only", "validated"))
    if case == "required_missing":
        ordinary = None
        comparisons = (*comparisons, ("loss_first", "omitted"))
    elif case == "required_absent":
        funded, ordinary = ordinary, ()
    else:
        comparisons = (*comparisons, ("loss_first", "validated"))
    if case == "optional_missing":
        funded = None
    if funded is not None:
        comparisons = (*comparisons, ("funded_no_gain", "validated"))
    status = "ready" if ordinary is not None else "search_incomplete"
    return OptimizerResult(
        status,
        joint,
        OptimizerMetadata(
            input_generation=request.inputs.source_generation,
            source_checksum=request.inputs.source_checksum,
            status=status,
            solver=None,
            solver_statuses=(),
            tax_regions_considered=0,
            tax_regions_solved=0,
            tax_region_search_complete=True,
            quantity_grid_search_complete=False,
            screened_lot_count=3,
            selected_lot_ids=("A", "B"),
            candidate_types=("stock_exit",),
            objective_value=Decimal(-999999),  # Worker scores cannot override exact outcomes.
            baseline_objective_value=None,
            estimated_tax_benefit_usd=None,
            estimated_trading_cost_usd=None,
            rounding_attempts=0,
            warnings=(),
            cash_only_legs=(),
            loss_first_legs=ordinary,
            funded_no_gain_legs=funded,
            comparisons=comparisons,
        ),
    )


@pytest.mark.parametrize(
    "case",
    [
        "stronger_funded",
        "required_missing",
        "required_absent",
        "optional_missing",
        "bad_funded_links",
        "bad_primary_links",
    ],
)
@pytest.mark.asyncio
async def test_owner_keeps_the_best_eligible_basket_when_comparison_evidence_changes_gain_permission(
    case: str,
    tmp_path: Path,
) -> None:
    inputs = _full_exit(("A", 800), ("B", 1500), ("C", 500))
    supervisor = ProcessSupervisor()
    validator = BoundedValidationExecutor()
    try:
        pending = run_validated_candidate(
            inputs,
            supervisor,
            mode="orders_20",
            worker=partial(_comparison_worker, case),
            on_stage=lambda _: None,
            validation_executor=validator,
        )
        if case == "bad_primary_links":
            with pytest.raises(AppError) as rejected:
                await pending
            assert rejected.value.details == {
                "reasons": ["noncanonical_pooled_funding_dependencies"],
                "basket_unchanged": True,
            }
            return
        result = await pending
    finally:
        await supervisor.aclose()
        await validator.aclose()

    assert result.status == "ready"
    assert result.validation is not None
    assert result.validation.accepted
    assert result.validation.evaluation is not None
    meta = result.candidate.metadata
    assert meta.objective_value == result.validation.objective_value != Decimal(-999999)
    if case in {"optional_missing", "bad_funded_links"}:
        assert meta.selected_lot_ids == ("A", "B")
        assert result.candidate.legs[-1].depends_on_leg_ids == ("A", "B")
        assert dict(meta.comparisons)["funded_no_gain"] == "omitted"
        assert meta.status == "search_incomplete"
        return
    if case == "required_absent":
        assert dict(meta.comparisons)["loss_first"] == "omitted"
        assert meta.selected_lot_ids == ("A",)
        assert result.validation.evaluation.gross_gain_usd == 0
        assert "gain_candidate_not_selected:loss_first_comparison_unavailable" in meta.warnings
        return
    assert result.candidate.legs[-1].depends_on_leg_ids == ("A", "C")
    assert meta.selected_lot_ids == ("A", "C")
    assert meta.loss_first_source == "funded_no_gain"
    assert result.validation.evaluation.retired_usd == 1300
    assert result.validation.evaluation.gross_gain_usd == 0
    rejection = (
        "loss_first_comparison_unavailable"
        if case == "required_missing"
        else "insufficient_additional_stock_retirement"
    )
    assert f"gain_candidate_not_selected:{rejection}" in meta.warnings
    if case == "stronger_funded":
        _assert_fallback_publication(tmp_path, inputs, result)


def _assert_fallback_publication(
    tmp_path: Path,
    inputs: FinancialInputs,
    outcome: ValidatedOptimizerCandidate,
) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'funded-fallback.sqlite3'}")
    batch: dict[str, int | str | None] = {"mode": "orders_20", "order_limit": 20}
    inputs = replace(inputs, transition_revision=0)
    bundle, fingerprint = frozen_run_payload(inputs, batch)
    prepared = PreparedOptimizerRun(
        inputs=inputs,
        batch_settings=batch,
        mode="orders_20",
        frozen_input_bundle=bundle,
        input_fingerprint=fingerprint,
        policy_revision_id=inputs.policy.revision_id,
        source_generation=inputs.source_generation,
        as_of=inputs.account.as_of,
        proposed_trade_date=inputs.proposed_trade_date,
    )
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as session, session.begin():
            session.add(Policy(id=1, saved_at=inputs.account.as_of))
            session.add(
                Account(
                    id=inputs.account.local_account_id,
                    broker_account_id_key="synthetic-fallback",
                    display_name="Synthetic fallback",
                    cash_usd=inputs.account.cash_usd,
                    settled_buying_power_usd=inputs.account.settled_buying_power_usd,
                    as_of=inputs.account.as_of,
                )
            )
            session.add_all(
                Security(ticker=row.identity.ticker, asset_type=row.identity.asset_type)
                for row in inputs.securities
            )
            session.flush()
            run = publish_optimizer_result(
                session,
                prepared,
                outcome,
                selection=None,
                correlation_id="funded-fallback",
            )
            run_id = run.id
        with Session(engine) as session:
            run = get_run(session, run_id)
            saved = real_run_recommendations(session, run)
            legs = cast(list[dict[str, object]], saved["consolidated_legs"])
            by_ticker = {leg["ticker"]: leg for leg in legs}
            assert set(by_ticker) == {"A", "C", "ITOT"}
            assert set(cast(list[str], by_ticker["ITOT"]["dependencies"])) == {
                by_ticker["A"]["leg_id"],
                by_ticker["C"]["leg_id"],
            }
            assert (
                by_ticker["A"]["group_ids"]
                == by_ticker["C"]["group_ids"]
                == by_ticker["ITOT"]["group_ids"]
            )
            metrics = json.loads(export_run(session, run, "json")[1])["run"]["optimizer_metrics"]
            assert metrics == saved["optimizer_metrics"]
            review = metrics["allocation_review"]
            assert review["loss_first_source"] == "funded_no_gain"
            assert review["funded_no_gain"] == review["loss_first"]
            assert review["proposed"]["retired_usd"] == "1300"
            assert review["proposed"]["gross_gain_usd"] == "0"
            assert metrics["selected_lot_ids"] == ["A", "C"]
            assert metrics["warnings"] == saved["warnings"]
            assert (
                "gain_candidate_not_selected:insufficient_additional_stock_retirement"
                in metrics["warnings"]
            )
            csv_rows = csv.DictReader(io.StringIO(export_run(session, run, "csv")[1]))
            assert json.loads(next(csv_rows)["optimizer_metrics_json"]) == metrics
            exported_buys = [row for row in csv_rows if row["side"] == "BUY"]
            assert [json.loads(row["dependencies"]) for row in exported_buys] == [
                by_ticker["ITOT"]["dependencies"]
            ]
    finally:
        engine.dispose()


def test_fixed_gain_selection_still_compares_to_deploying_cash() -> None:
    inputs = _full_exit(("B", 100))
    inputs = replace(
        inputs,
        account=replace(inputs.account, cash_usd=Decimal(25), settled_buying_power_usd=Decimal(25)),
    )
    result = resolve_subset(OptimizerRequest(inputs), ("B",))
    assert result.metadata.selected_lot_ids == ("B",)
    assert result.metadata.loss_first_legs is not None
    assert [(leg.ticker, leg.shares) for leg in result.metadata.loss_first_legs] == [("ITOT", 25)]
