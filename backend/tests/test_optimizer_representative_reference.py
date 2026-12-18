from __future__ import annotations

import random
import time
from dataclasses import replace
from decimal import Decimal

from app.domain.allocation import AllocationSleeve, SleeveAssignment
from app.domain.financial_inputs import FinancialInputs
from app.domain.portfolio_accounting import ConsolidatedLeg, LotAllocation
from app.optimizer.validation import validate_candidate
from tests.optimizer_quality_cases import build_small_quality_case
from tests.optimizer_representative_reference import (
    _build_pool,
    _random_basket,
    search_representative_best_known,
)
from tests.optimizer_test_support import fund_inputs


def _multi_lot_incumbent() -> tuple[ConsolidatedLeg, ...]:
    return (
        ConsolidatedLeg(
            leg_id="sell:FUND",
            side="SELL",
            ticker="FUND",
            shares=Decimal(2),
            estimated_unit_price_usd=Decimal(100),
            selected_lots=(
                LotAllocation("loss-lot", Decimal(1)),
                LotAllocation("second", Decimal(1)),
            ),
            sequence=0,
            group_ids=("sale:FUND",),
        ),
    )


def _coupled_trade_inputs() -> FinancialInputs:
    inputs = build_small_quality_case("sector-lookthrough", 20261120).inputs
    positions = tuple(
        replace(
            row,
            shares=Decimal(7) if row.ticker == "EQ1" else Decimal(3),
            market_value_usd=Decimal(70) if row.ticker == "EQ1" else Decimal(30),
        )
        for row in inputs.positions
    )
    lots = (
        replace(inputs.lots[0], shares=Decimal(3)),
        replace(inputs.lots[1], shares=Decimal(4)),
        replace(inputs.lots[2], shares=Decimal(3), adjusted_unit_basis_usd=Decimal(15)),
    )

    sleeves = tuple(
        AllocationSleeve(
            sleeve.key,
            direct_index_container=sleeve.direct_index_container,
            cash_sleeve=sleeve.cash_sleeve,
            display_name=sleeve.display_name,
            sort_order=sleeve.sort_order,
            target_pct=Decimal(0) if sleeve.cash_sleeve else Decimal(100),
            drift_band_pp=Decimal(0),
        )
        for sleeve in inputs.policy.allocation.sleeves
    )
    return replace(
        inputs,
        account=replace(
            inputs.account,
            cash_usd=Decimal(0),
            settled_buying_power_usd=Decimal(0),
        ),
        policy=replace(
            inputs.policy,
            allocation=replace(
                inputs.policy.allocation,
                sleeves=sleeves,
                allowed_securities=tuple(
                    replace(row, priority=0 if row.ticker == "ETF_B" else 1)
                    for row in inputs.policy.allocation.allowed_securities
                ),
            ),
        ),
        positions=(
            positions[0],
            replace(positions[1], asset_type="ETF", assignment=SleeveAssignment("equity", "etf")),
        ),
        securities=tuple(
            replace(row, identity=replace(row.identity, asset_type="ETF"))
            if row.identity.ticker == "EQ2"
            else row
            for row in inputs.securities
        ),
        lots=lots,
    )


def test_reference_consolidates_multiple_lots_and_charges_one_sell_fee() -> None:
    inputs = build_small_quality_case("fee-consolidation", 20261113).inputs
    result = search_representative_best_known(
        inputs, (), seed=7, max_candidate_count=12, time_limit_seconds=5
    )

    example = next(row for row in result.candidate_trace if row.source == "multi_lot_sell")
    assert result.pool_complete
    assert example.validation_completed
    assert len(example.legs) == 1
    sell = example.legs[0]
    assert sell.side == "SELL"
    assert sell.ticker == "EQ1"
    assert sell.shares == Decimal(2)
    assert tuple(row.broker_lot_id for row in sell.selected_lots) == ("EQ1-L1", "EQ1-L2")
    assert example.estimated_trading_cost_usd == Decimal(0)


def test_seeded_search_finds_funded_coupled_trade_when_isolated_legs_fail() -> None:
    inputs = _coupled_trade_inputs()
    result = search_representative_best_known(
        inputs, (), seed=0, max_candidate_count=120, time_limit_seconds=8
    )

    coupled = next(row for row in result.candidate_trace if row.source == "coupled")
    assert coupled.validation_completed
    assert coupled.feasible
    sell = next(leg for leg in coupled.legs if leg.side == "SELL")
    buy = next(leg for leg in coupled.legs if leg.side == "BUY")
    assert sell.ticker == "EQ2"
    assert buy.ticker == "ETF_B"
    assert buy.depends_on_leg_ids == (sell.leg_id,)
    assert validate_candidate(inputs, (sell,)).accepted is False

    isolated_buy = replace(buy, depends_on_leg_ids=(), sequence=0)
    assert validate_candidate(inputs, (isolated_buy,)).accepted is False
    assert validate_candidate(inputs, coupled.legs).accepted


def test_coupled_sample_funding_uses_cash_settled_min_plus_sampled_proceeds() -> None:
    inputs = _coupled_trade_inputs()
    settings = replace(
        inputs.policy.settings,
        max_sell_tickers_per_batch=1,
        max_sell_lots_per_batch=1,
        max_total_orders_per_batch=2,
    )
    sale_price = Decimal(100)
    inputs = replace(
        inputs,
        account=replace(
            inputs.account,
            cash_usd=Decimal(0),
            settled_buying_power_usd=Decimal(100),
        ),
        positions=(replace(inputs.positions[0], shares=Decimal(2), market_value_usd=Decimal(200)),),
        lots=tuple(replace(lot, shares=Decimal(1)) for lot in inputs.lots if lot.ticker == "EQ1"),
        quotes=tuple(
            replace(quote, bid_usd=sale_price, ask_usd=sale_price, last_usd=sale_price)
            if quote.ticker in {"EQ1", "ETF_A", "ETF_B"}
            else quote
            for quote in inputs.quotes
        ),
        policy=replace(
            inputs.policy,
            settings=settings,
        ),
    )

    deadline = time.monotonic() + 10
    built = _build_pool(inputs, deadline)
    assert built.pool.starting_buying_power == Decimal(0)
    assert len(built.pool.sells) == 2
    assert all(option.price == sale_price for option in built.pool.sells)
    assert all(option.max_shares == 2 for option in built.pool.buys)
    assert built.objective_policy is not None

    candidate = _random_basket(
        "coupled", built.pool, built.objective_policy, random.Random(0), deadline
    )
    assert candidate is not None
    sell = next(leg for leg in candidate if leg.side == "SELL")
    buy = next(leg for leg in candidate if leg.side == "BUY")
    assert sell.shares == Decimal(1)
    assert buy.shares == Decimal(1)


def test_incumbent_is_revalidated_and_kept_when_search_budget_stops() -> None:
    inputs = fund_inputs(retired=True)
    lot = replace(inputs.lots[0], shares=Decimal(1))
    inputs = replace(inputs, lots=(lot, replace(lot, broker_lot_id="second")))
    incumbent = _multi_lot_incumbent()
    direct = validate_candidate(inputs, incumbent)
    baseline = validate_candidate(inputs, ())
    assert direct.accepted
    assert direct.objective_value is not None
    assert baseline.accepted
    assert baseline.objective_value is not None
    assert direct.objective_value < baseline.objective_value

    result = search_representative_best_known(
        inputs, incumbent, seed=3, max_candidate_count=2, time_limit_seconds=5
    )
    assert result.incumbent_assessment.validation_completed
    assert result.incumbent_assessment.feasible
    assert result.incumbent_assessment.legs == incumbent
    assert result.no_trade_assessment.feasible
    assert result.best_known is not None
    assert result.best_known.legs == incumbent
    assert result.candidate_proposal_count == 2
    assert result.validation_attempt_count == 2
    assert result.stop_reason == "candidate_budget"
    assert not result.search_complete
    assert not result.global_optimality_proven


def test_tiny_deadline_is_reported_including_metadata_and_validation_counts() -> None:
    inputs = build_small_quality_case("fee-consolidation", 20261115).inputs
    result = search_representative_best_known(
        inputs, (), seed=4, max_candidate_count=20, time_limit_seconds=1e-300
    )

    assert result.stop_reason == "deadline"
    assert result.candidate_proposal_count == 1
    assert result.validation_attempt_count == 0
    assert result.pool_scan_count == 0
    assert not result.pool_complete
    assert not result.no_trade_assessment.validation_completed
    assert not result.metadata_within_time_budget
    assert not result.search_complete
    assert not result.global_optimality_proven


def test_seed_repeats_candidates_and_cutoffs_are_counted_truthfully() -> None:
    inputs = build_small_quality_case("tiny-replacement-buy", 20261116).inputs
    first = search_representative_best_known(
        inputs, (), seed=19, max_candidate_count=10, time_limit_seconds=5
    )
    second = search_representative_best_known(
        inputs, (), seed=19, max_candidate_count=10, time_limit_seconds=5
    )

    assert first.seed == second.seed == 19
    assert first.input_checksum == second.input_checksum
    assert first.candidate_trace == second.candidate_trace
    assert first.generation_mode_attempts == second.generation_mode_attempts
    assert first.candidate_proposal_count == second.candidate_proposal_count == 10
    assert first.validation_attempt_count <= first.candidate_proposal_count
    assert first.unique_candidate_count <= first.candidate_proposal_count
    assert first.stop_reason == second.stop_reason == "candidate_budget"
    assert not first.search_complete
    assert not first.global_optimality_proven
