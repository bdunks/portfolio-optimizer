"""Offline t-0205 measurement; see docs/optimizer_candidate_starvation.md."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pprint import pprint

from app.domain.allocation import (
    AllocationPolicy,
    AllocationSleeve,
    AllowedSecurity,
    SecurityIdentity,
    SleeveAssignment,
)
from app.domain.financial_inputs import (
    AccountInput,
    FinancialInputs,
    InputSourceMetadata,
    LotInput,
    PolicyInput,
    PolicySettings,
    PositionInput,
    QuoteInput,
    SecurityInput,
    TransactionInput,
)
from app.optimizer.core import OptimizerRequest, optimize_worker
from app.optimizer.runtime import ProcessSupervisor
from app.optimizer.validation import CandidateValidation, validate_candidate
from tests.optimizer_quality_reference import (
    BuyTickerBound,
    CandidateUniverse,
    SellLotBound,
    enumerate_small_case,
)


def _frozen_case() -> FinancialInputs:
    as_of = datetime(2026, 12, 1, 16, tzinfo=UTC)
    trade_date = as_of.date()
    source = "SYNTHETIC_TEST"
    holdings = (
        ("MUNI", "ETF", SleeveAssignment("municipal"), 4),
        ("DI_A", "EQUITY", SleeveAssignment("us", "direct_index"), 1),
        ("DI_B", "EQUITY", SleeveAssignment("us", "direct_index"), 1),
    )
    inputs = FinancialInputs(
        account=AccountInput(
            1,
            "synthetic-t-0205",
            "Synthetic t-0205",
            "BROKERAGE",
            "taxable",
            source,
            as_of,
            Decimal(40),
            Decimal(40),
        ),
        source_generation=1,
        proposed_trade_date=trade_date,
        policy=PolicyInput(
            revision_id="t-0205-synthetic-policy-v1",
            allocation=AllocationPolicy(
                sleeves=(
                    AllocationSleeve("municipal", target_pct=Decimal(0), drift_band_pp=Decimal(0)),
                    AllocationSleeve(
                        "us",
                        direct_index_container=True,
                        target_pct=Decimal(60),
                        drift_band_pp=Decimal(0),
                    ),
                    AllocationSleeve(
                        "cash", cash_sleeve=True, target_pct=Decimal(40), drift_band_pp=Decimal(30)
                    ),
                ),
                allowed_securities=(
                    AllowedSecurity("MUNI", "municipal", 0),
                    AllowedSecurity("US_ETF", "us", 0),
                ),
            ),
            settings=PolicySettings(
                short_term_tax_rate=Decimal("0.30"),
                long_term_tax_rate=Decimal("0.15"),
                ytd_realized_lt_usd=Decimal(-5),
                min_tlh_loss_pct=Decimal(10),
                min_tlh_loss_usd=Decimal(1),
                gain_budget_usd=Decimal(0),
                max_incremental_tax_cost_usd=Decimal(100),
                max_sell_tickers_per_batch=2,
                max_sell_lots_per_batch=2,
                max_total_orders_per_batch=3,
                objective_band_weight=Decimal("0.15"),
                objective_allocation_weight=Decimal("0.10"),
                objective_tax_weight=Decimal("0.15"),
                objective_cleanup_weight=Decimal("0.60"),
            ),
            revision_number=1,
            status="ACTIVE",
        ),
        securities=(
            *(SecurityInput(SecurityIdentity(ticker, kind)) for ticker, kind, _, _ in holdings),
            SecurityInput(SecurityIdentity("US_ETF", "ETF")),
        ),
        positions=tuple(
            PositionInput(
                ticker, kind, False, Decimal(count), 1, as_of, Decimal(10 * count), assignment
            )
            for ticker, kind, assignment, count in holdings
        ),
        lots=tuple(
            LotInput(
                ticker,
                f"{ticker}-{index}",
                trade_date - timedelta(days=400),
                Decimal(1),
                Decimal(15),
                None,
                source,
                as_of,
                False,
                (),
                1,
                broker_total_cost_usd=Decimal(15),
            )
            for ticker, _, _, count in holdings
            for index in range(1, count + 1)
        ),
        quotes=tuple(
            QuoteInput(ticker, Decimal(10), Decimal(10), Decimal(10), source, as_of, "good", 1)
            for ticker in ("MUNI", "DI_A", "DI_B", "US_ETF")
        ),
        # A prior municipal trim blocks repurchase, not further loss sales or the US ETF.
        transactions=(
            TransactionInput(
                "synthetic-muni-prior-sale",
                "MUNI",
                "SELL",
                as_of - timedelta(days=7),
                trade_date - timedelta(days=7),
                Decimal(1),
                Decimal(10),
                False,
                "MUNI-closed",
                source,
                Decimal(-5),
            ),
        ),
        source_metadata=InputSourceMetadata(
            sync_complete=True,
            sync_started_at=as_of,
            sync_completed_at=as_of,
            transaction_history_complete=True,
            transaction_history_start_date=trade_date - timedelta(days=30),
            transaction_history_end_date=trade_date,
        ),
    )
    payload = json.dumps(inputs.to_provenance(), sort_keys=True, separators=(",", ":"))
    return replace(inputs, source_checksum=hashlib.sha256(payload.encode()).hexdigest())


def _print_owner(label: str, validation: CandidateValidation) -> None:
    assert validation.accepted, validation.reasons
    assert validation.objective_value_exact is not None
    assert validation.evaluation is not None
    assert validation.tax is not None
    assert not validation.wash_history_reviews
    pprint(
        {
            "case": label,
            "score": validation.objective_value_exact,
            "weighted_components": dict(validation.objective_components_exact),
            "post_trade": validation.evaluation.proposed_exact,
            "incremental_tax": validation.tax.incremental_tax_cost_exact_usd,
            "tax_benefit": validation.estimated_tax_benefit_usd,
            "trading_cost": validation.estimated_trading_cost_usd,
        }
    )


def test_cross_sleeve_starvation() -> None:
    inputs = _frozen_case()
    muni_only = ("MUNI-1", "MUNI-2")
    mixed = ("DI_A-1", "MUNI-1")

    async def measure() -> None:
        supervisor = ProcessSupervisor(max_workers=1)
        try:
            for ids in (None, muni_only, mixed):
                finished = await supervisor.run(OptimizerRequest(inputs, ids), optimize_worker)
                result = finished.value
                assert result.status == "ready", result.metadata.warnings
                assert result.metadata.source_checksum == inputs.source_checksum
                print(
                    "WORKER",
                    ids,
                    result.metadata.implementation_version,
                    result.metadata.source_checksum,
                    result.metadata.elapsed_seconds,
                    result.metadata.solver,
                    result.metadata.tax_region_search_complete,
                    result.metadata.quantity_grid_search_complete,
                    result.metadata.warnings,
                    result.legs,
                )
                owner = validate_candidate(inputs, result.legs, deadline=finished.overall_deadline)
                _print_owner(f"worker {ids}", owner)
                assert owner.objective_value == result.metadata.objective_value
                if ids is None:
                    pprint(result.metadata.decision_diagnostics)
        finally:
            await supervisor.aclose()

    asyncio.run(measure())
    universe = CandidateUniverse(
        sells=tuple(SellLotBound(lot.ticker, lot.broker_lot_id, 1) for lot in inputs.lots),
        buys=(BuyTickerBound("US_ETF", 6),),
    )
    reference = enumerate_small_case(inputs, universe, max_assignments=448, time_limit_seconds=5)
    print(
        "REFERENCE",
        reference.complete,
        reference.stop_reason,
        reference.theoretical_assignment_count,
        reference.assignments_examined,
        reference.canonical_baskets_examined,
        reference.feasible_basket_count,
        reference.elapsed_seconds,
    )
    baseline = reference.incumbent
    assert not baseline.legs
    assert baseline.feasible
    _print_owner("no trade", baseline.validation)
    best = reference.exact_optimum
    assert best is not None
    print("REFERENCE BEST", best.legs)
    _print_owner("whole-share optimum", best.validation)

    # Hold the BUY and gross proceeds fixed so the support swap is the only basket change.
    fixed_scores = []
    for lot_ids in (muni_only, mixed):
        (candidate,) = (
            row
            for row in reference.candidates
            if tuple(lot.broker_lot_id for leg in row.legs for lot in leg.selected_lots) == lot_ids
            and any(leg.side == "BUY" and leg.shares == Decimal(4) for leg in row.legs)
        )
        assert candidate.feasible
        print("FIXED", candidate.legs)
        _print_owner(f"fixed {lot_ids} + 4 US_ETF", candidate.validation)
        score = candidate.validation.objective_value_exact
        assert score is not None
        fixed_scores.append(score)
    # Verify the economic comparison, not that production must continue missing the better support.
    assert fixed_scores[1] < fixed_scores[0]
    best_score = best.validation.objective_value_exact
    assert best_score is not None
    assert best_score <= fixed_scores[1]
    muni_scores = []
    for row in reference.candidates:
        if row.feasible:
            score = row.validation.objective_value_exact
            assert score is not None
            assert score >= best_score
            if all(lot.broker_lot_id in muni_only for leg in row.legs for lot in leg.selected_lots):
                muni_scores.append(score)
    assert min(muni_scores) == fixed_scores[0]
    print("REFERENCE MUNI-1/2 ONLY", len(muni_scores), min(muni_scores))
