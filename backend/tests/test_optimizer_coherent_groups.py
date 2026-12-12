from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import TypedDict, cast

import pytest
import pytest_asyncio
from sqlalchemy import Engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    Account,
    Base,
    OptimizerRun,
    Policy,
    Security,
)
from app.db.session import create_database_engine
from app.domain.allocation import (
    AllocationSleeve,
    AllowedSecurity,
    SecurityIdentity,
    SleeveAssignment,
)
from app.domain.financial_inputs import (
    FinancialInputs,
    LookThroughExposureInput,
    PositionInput,
    QuoteInput,
    SecurityInput,
)
from app.domain.portfolio_accounting import ConsolidatedLeg
from app.optimizer.core import (
    OPTIMIZER_IMPLEMENTATION_VERSION,
    OptimizerMetadata,
    OptimizerRequest,
    OptimizerResult,
    TradeGroupPriority,
)
from app.optimizer.runtime import BoundedValidationExecutor, ProcessSupervisor, WorkerResult
from app.optimizer.validation import validate_candidate
from app.schemas import (
    OptimizerRunInput,
    OptimizerSelectionInput,
)
from app.services import optimizer_service
from app.services.errors import AppError
from tests.optimizer_test_support import NOW, TRADE_DATE
from tests.optimizer_test_support import inputs as _base_inputs
from tests.optimizer_test_support import shared_funding_case as _shared_funding_case


class _PriorityMetric(TypedDict):
    core_group_id: str
    rank: int


class _OptimizerMetrics(TypedDict):
    selection_universe: dict[str, list[str]]
    trade_group_priorities: list[_PriorityMetric]


class _SelectedLot(TypedDict):
    broker_lot_id: str
    shares: str


class _LegDetails(TypedDict):
    core_group_ids: list[str]


class _RecommendationImpact(TypedDict):
    sell_proceeds_usd: str
    replacement_buy_cost_usd: str


class _RecommendationLeg(TypedDict):
    side: str
    ticker: str
    group_ids: list[str]
    selected_lots: list[_SelectedLot]
    leg_id: str
    dependencies: list[str]
    shares: str
    estimated_notional_usd: str
    details: _LegDetails


class _RecommendationGroup(TypedDict):
    group_id: str
    selected: bool
    dependencies: list[str]
    impact: _RecommendationImpact | None


class _Recommendations(TypedDict):
    groups: list[_RecommendationGroup]
    consolidated_legs: list[_RecommendationLeg]
    optimizer_metrics: _OptimizerMetrics


type _ReviewRuntime = tuple[ProcessSupervisor, BoundedValidationExecutor]


class _CandidateSupervisor:
    def __init__(self) -> None:
        self.candidates: dict[frozenset[str], OptimizerResult] = {}
        self.before_run: Callable[[OptimizerRequest], None] | None = None

    async def run(
        self, request: OptimizerRequest, _worker: object
    ) -> WorkerResult[OptimizerResult]:
        if self.before_run is not None:
            self.before_run(request)
        candidate = self.candidates[frozenset(request.sell_lot_ids or ())]
        now = time.monotonic()
        return WorkerResult(candidate, now + 30, now + 60)

    async def aclose(self) -> None:
        return None


def _candidate_supervisor(supervisor: ProcessSupervisor) -> _CandidateSupervisor:
    return cast(_CandidateSupervisor, supervisor)


def _set_candidates(
    supervisor: ProcessSupervisor,
    outcomes: Mapping[frozenset[str], optimizer_service.ValidatedOptimizerCandidate],
) -> None:
    _candidate_supervisor(supervisor).candidates = {
        selected_lots: outcome.candidate for selected_lots, outcome in outcomes.items()
    }


@pytest_asyncio.fixture
async def review_runtime() -> AsyncIterator[_ReviewRuntime]:
    supervisor = _CandidateSupervisor()
    validation_executor = BoundedValidationExecutor()
    try:
        yield cast(ProcessSupervisor, supervisor), validation_executor
    finally:
        await validation_executor.aclose()
        await supervisor.aclose()


def _recommendations(session: Session, run: OptimizerRun) -> _Recommendations:
    response = optimizer_service.real_run_recommendations(session, run)
    assert isinstance(response.get("groups"), list)
    assert isinstance(response.get("consolidated_legs"), list)
    assert isinstance(response.get("optimizer_metrics"), dict)
    return cast(_Recommendations, response)


def _optimizer_metrics(payload: _Recommendations) -> _OptimizerMetrics:
    metrics = payload["optimizer_metrics"]
    assert isinstance(metrics, dict)
    return metrics


def _service_outcome(
    inputs: FinancialInputs,
    legs: tuple[ConsolidatedLeg, ...],
    *,
    core_group_id: str | None,
    status: str = "ready",
    trade_group_priorities: tuple[TradeGroupPriority, ...] | None = None,
    implementation_version: str = OPTIMIZER_IMPLEMENTATION_VERSION,
) -> optimizer_service.ValidatedOptimizerCandidate:
    priority_rows = trade_group_priorities or (
        (
            TradeGroupPriority(
                group_id=core_group_id,
                rank=1,
                priority_score=Decimal(1),
                objective_components=(),
                rationale=("coherent component",),
            ),
        )
        if core_group_id is not None
        else ()
    )
    metadata = OptimizerMetadata(
        input_generation=inputs.source_generation,
        source_checksum=inputs.source_checksum,
        status=status,
        solver="test-solver",
        solver_statuses=(),
        elapsed_seconds=0.01,
        screening_seconds=0.005,
        solve_seconds=0.005,
        tax_regions_considered=1,
        tax_regions_solved=1,
        tax_region_search_complete=True,
        quantity_grid_search_complete=True,
        screened_lot_count=len(inputs.lots),
        selected_lot_ids=tuple(
            allocation.broker_lot_id
            for leg in legs
            if leg.side == "SELL"
            for allocation in leg.selected_lots
        ),
        candidate_types=(),
        objective_value=None,
        baseline_objective_value=None,
        estimated_tax_benefit_usd=None,
        estimated_trading_cost_usd=None,
        rounding_attempts=0,
        warnings=(),
        implementation_version=implementation_version,
        trade_group_priorities=priority_rows,
    )
    candidate = OptimizerResult(status=status, legs=legs, metadata=metadata)
    validation = validate_candidate(inputs, legs)
    assert validation.accepted, validation.reasons
    return optimizer_service.ValidatedOptimizerCandidate(
        candidate, validation, time.monotonic() + 60, status
    )


async def _seed_real_writer_run(
    tmp_path: Path,
    inputs: FinancialInputs,
    outcome: optimizer_service.ValidatedOptimizerCandidate,
    monkeypatch: pytest.MonkeyPatch,
    supervisor: ProcessSupervisor,
    validation_executor: BoundedValidationExecutor,
) -> tuple[Engine, sessionmaker[Session], optimizer_service.PreparedOptimizerRun, str]:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'real-review-writer.db'}")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1

    now = datetime.now(UTC)
    prepared = optimizer_service.PreparedOptimizerRun(
        inputs=inputs,
        batch_settings={
            "max_sell_tickers_per_batch": 2,
            "max_sell_lots_per_batch": 2,
            "max_total_orders_per_batch": 3,
        },
        frozen_input_bundle={"mode": "real_optimizer", "lot_quantity_authority": "remainingQty"},
        input_fingerprint="real-review-writer-fingerprint",
        policy_revision_id="1",
        source_generation=inputs.source_generation,
        as_of=inputs.account.as_of,
        proposed_trade_date=inputs.proposed_trade_date,
    )
    with session_factory.begin() as session:
        session.add(Policy(id=1, saved_at=now))
        session.add(
            Account(
                id=inputs.account.local_account_id,
                broker_account_id_key="real-review-test-account",
                display_name="Real review test account",
                cash_usd=inputs.account.cash_usd,
                settled_buying_power_usd=inputs.account.settled_buying_power_usd,
                as_of=inputs.account.as_of,
            )
        )
        session.add_all(
            [
                Security(
                    id=index,
                    ticker=security.identity.ticker,
                    asset_type=security.identity.asset_type,
                )
                for index, security in enumerate(inputs.securities, start=1)
            ]
        )

    def prepared_again(
        _session: Session,
        _request: OptimizerRunInput,
        *,
        proposed_trade_date: date | None = None,
        batch_limits: Mapping[str, object] | None = None,
    ) -> optimizer_service.PreparedOptimizerRun:
        del proposed_trade_date, batch_limits
        return prepared

    def current_again(
        _session: Session,
        _prepared: optimizer_service.PreparedOptimizerRun,
        *,
        deadline: float | None = None,
    ) -> None:
        del deadline

    monkeypatch.setattr(optimizer_service, "prepare_optimizer_run", prepared_again)
    monkeypatch.setattr(optimizer_service, "assert_optimizer_run_current", current_again)
    _set_candidates(supervisor, {frozenset(): outcome})
    with session_factory() as session:
        run = await optimizer_service.create_production_run(
            session,
            OptimizerRunInput(proposed_trade_date=prepared.proposed_trade_date),
            supervisor,
            validation_executor,
            correlation_id="create-real-writer-test-run",
        )
    return engine, session_factory, prepared, run.id


def _coherent_candidate_legs(
    legs: tuple[ConsolidatedLeg, ...],
) -> tuple[ConsolidatedLeg, ...]:
    sells = tuple(leg for leg in legs if leg.side == "SELL")
    buys = tuple(leg for leg in legs if leg.side == "BUY")
    group_id = "sale:AAPL"
    sell_legs = tuple(
        replace(leg, sequence=index, group_ids=(group_id,))
        for index, leg in enumerate(sells, start=1)
    )
    dependencies = tuple(leg.leg_id for leg in sell_legs)
    buy_legs = tuple(
        replace(
            leg,
            sequence=len(sell_legs) + index,
            depends_on_leg_ids=dependencies,
            group_ids=(group_id,),
        )
        for index, leg in enumerate(buys, start=1)
    )
    return (*sell_legs, *buy_legs)


@pytest.mark.asyncio
async def test_public_writer_preserves_group_identity_through_review_and_reselection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, review_runtime: _ReviewRuntime
) -> None:
    supervisor, validation_executor = review_runtime
    inputs, fixture_legs = _shared_funding_case()
    full_legs = _coherent_candidate_legs(fixture_legs)
    full_outcome = _service_outcome(inputs, full_legs, core_group_id="sale:AAPL")
    msft_sell = next(leg for leg in full_legs if leg.side == "SELL" and leg.ticker == "MSFT")
    shared_buy = next(leg for leg in full_legs if leg.side == "BUY")
    msft_only = (
        replace(msft_sell, sequence=1, group_ids=("sale:MSFT",)),
        replace(
            shared_buy,
            shares=Decimal(1),
            sequence=2,
            depends_on_leg_ids=(msft_sell.leg_id,),
            group_ids=("sale:MSFT",),
        ),
    )
    narrowed_outcome = _service_outcome(inputs, msft_only, core_group_id="sale:MSFT")
    no_trade = _service_outcome(inputs, (), core_group_id=None, status="no_trade")
    engine, session_factory, _, run_id = await _seed_real_writer_run(
        tmp_path, inputs, full_outcome, monkeypatch, supervisor, validation_executor
    )
    _set_candidates(
        supervisor,
        {
            frozenset(): no_trade,
            frozenset({"msft-loss-lot"}): narrowed_outcome,
            frozenset({"loss-lot", "msft-loss-lot"}): full_outcome,
        },
    )

    def assert_readback(*, selected: bool, expected_lots: set[str]) -> str:
        with session_factory() as session:
            run = session.get(OptimizerRun, run_id)
            assert run is not None
            response = _recommendations(session, run)
        groups = response["groups"]
        legs = response["consolidated_legs"]
        assert len(groups) == 1
        group = groups[0]
        group_id = group["group_id"]
        assert group["selected"] is selected
        assert {
            lot["broker_lot_id"] for leg in legs for lot in leg["selected_lots"]
        } == expected_lots
        assert all(leg["group_ids"] == [group_id] for leg in legs)
        if legs:
            sells = {leg["leg_id"] for leg in legs if leg["side"] == "SELL"}
            buy = next(leg for leg in legs if leg["side"] == "BUY")
            assert set(buy["dependencies"]) == sells
            assert set(group["dependencies"]) == sells
        return group_id

    initial_id = assert_readback(selected=True, expected_lots={"loss-lot", "msft-loss-lot"})

    with session_factory() as session:
        await optimizer_service.apply_real_selection(
            session,
            run_id,
            OptimizerSelectionInput(selected_group_ids=[]),
            supervisor,
            validation_executor,
            correlation_id="deselect-coherent-group",
        )
    assert assert_readback(selected=False, expected_lots=set()) == initial_id

    with session_factory() as session:
        await optimizer_service.apply_real_selection(
            session,
            run_id,
            OptimizerSelectionInput(selected_group_ids=[initial_id]),
            supervisor,
            validation_executor,
            correlation_id="reselect-original-group",
        )
    assert assert_readback(selected=True, expected_lots={"loss-lot", "msft-loss-lot"}) == initial_id
    engine.dispose()


@pytest.mark.asyncio
async def test_previous_quantity_semantics_remain_readable_but_cannot_be_re_solved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, review_runtime: _ReviewRuntime
) -> None:
    supervisor, validation_executor = review_runtime
    inputs, fixture_legs = _shared_funding_case()
    old_outcome = _service_outcome(
        inputs,
        _coherent_candidate_legs(fixture_legs),
        core_group_id="sale:AAPL",
        implementation_version="t-0045-core-v1",
    )
    engine, session_factory, _, run_id = await _seed_real_writer_run(
        tmp_path, inputs, old_outcome, monkeypatch, supervisor, validation_executor
    )
    try:
        with session_factory() as session:
            run = session.get(OptimizerRun, run_id)
            assert run is not None
            before = _recommendations(session, run)
            fingerprint = run.input_fingerprint
            assert run.solver_version == "t-0045-core-v1"

        with pytest.raises(AppError) as failure, session_factory() as session:
            await optimizer_service.apply_real_selection(
                session,
                run_id,
                OptimizerSelectionInput(
                    selected_group_ids=[
                        group["group_id"] for group in before["groups"] if group["selected"]
                    ]
                ),
                supervisor,
                validation_executor,
                correlation_id="reject-previous-quantity-semantics",
            )
        assert failure.value.code == "legacy_optimizer_run_requires_fresh_run"

        with session_factory() as session:
            run = session.get(OptimizerRun, run_id)
            assert run is not None
            assert _recommendations(session, run) == before
            assert run.input_fingerprint == fingerprint
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_public_writer_rejects_an_intervening_basket_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, review_runtime: _ReviewRuntime
) -> None:
    supervisor, validation_executor = review_runtime
    inputs, fixture_legs = _shared_funding_case()
    full_outcome = _service_outcome(
        inputs, _coherent_candidate_legs(fixture_legs), core_group_id="sale:AAPL"
    )
    engine, session_factory, _, run_id = await _seed_real_writer_run(
        tmp_path, inputs, full_outcome, monkeypatch, supervisor, validation_executor
    )
    _set_candidates(supervisor, {frozenset({"loss-lot", "msft-loss-lot"}): full_outcome})
    with session_factory() as session:
        run = session.get(OptimizerRun, run_id)
        assert run is not None
        before = _recommendations(session, run)
        before_revision = run.metrics["basket_revision"]

    raced = False

    def publish_competing_revision(_request: OptimizerRequest) -> None:
        nonlocal raced
        with session_factory.begin() as competing_session:
            competing_run = competing_session.get(OptimizerRun, run_id)
            assert competing_run is not None
            metrics = dict(competing_run.metrics)
            metrics["basket_revision"] += 1
            competing_run.metrics = metrics
        raced = True

    _candidate_supervisor(supervisor).before_run = publish_competing_revision
    with pytest.raises(AppError) as stale_error, session_factory() as session:
        await optimizer_service.apply_real_selection(
            session,
            run_id,
            OptimizerSelectionInput(
                selected_group_ids=[
                    group["group_id"] for group in before["groups"] if group["selected"]
                ]
            ),
            supervisor,
            validation_executor,
            correlation_id="public-writer-cas-race",
        )
    _candidate_supervisor(supervisor).before_run = None
    assert raced
    assert stale_error.value.code == "stale_optimizer_basket"
    with session_factory() as session:
        run = session.get(OptimizerRun, run_id)
        assert run is not None
        after = _recommendations(session, run)
        assert run.metrics["basket_revision"] == before_revision + 1
        assert after["consolidated_legs"] == before["consolidated_legs"]
        assert after["groups"] == before["groups"]
    engine.dispose()


@pytest.mark.asyncio
async def test_public_writer_rolls_back_after_post_flush_transaction_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, review_runtime: _ReviewRuntime
) -> None:
    supervisor, validation_executor = review_runtime
    inputs, fixture_legs = _shared_funding_case()
    full_outcome = _service_outcome(
        inputs, _coherent_candidate_legs(fixture_legs), core_group_id="sale:AAPL"
    )
    engine, session_factory, _, run_id = await _seed_real_writer_run(
        tmp_path, inputs, full_outcome, monkeypatch, supervisor, validation_executor
    )
    _set_candidates(supervisor, {frozenset({"loss-lot", "msft-loss-lot"}): full_outcome})
    with session_factory() as session:
        run = session.get(OptimizerRun, run_id)
        assert run is not None
        before_result = _recommendations(session, run)
        before_metrics = dict(run.metrics)

    injected = False

    def fail_after_flush(session: Session, _flush_context: object) -> None:
        nonlocal injected
        if not injected and session.get_bind() is engine:
            injected = True
            raise RuntimeError("injected post-flush transaction failure")

    event.listen(Session, "after_flush_postexec", fail_after_flush)
    try:
        with (
            pytest.raises(RuntimeError, match="injected post-flush transaction failure"),
            session_factory() as session,
        ):
            await optimizer_service.apply_real_selection(
                session,
                run_id,
                OptimizerSelectionInput(
                    selected_group_ids=[
                        group["group_id"] for group in before_result["groups"] if group["selected"]
                    ]
                ),
                supervisor,
                validation_executor,
                correlation_id="public-writer-post-flush-rollback",
            )
    finally:
        event.remove(Session, "after_flush_postexec", fail_after_flush)

    assert injected
    with session_factory() as session:
        run = session.get(OptimizerRun, run_id)
        assert run is not None
        assert _recommendations(session, run) == before_result
        assert run.metrics == before_metrics
    engine.dispose()


@pytest.mark.asyncio
async def test_service_subset_review_enforces_strict_etf_preference_and_empty_subset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _DirectWorkerSupervisor:
        def __init__(self) -> None:
            self.seen_sell_lot_ids: list[tuple[str, ...] | None] = []

        async def run(
            self,
            request: OptimizerRequest,
            worker: Callable[[OptimizerRequest, float], OptimizerResult],
        ) -> WorkerResult[OptimizerResult]:
            self.seen_sell_lot_ids.append(request.sell_lot_ids)
            now = time.monotonic()
            result = worker(request, now + 30)
            return WorkerResult(result, now + 30, now + 60)

        async def aclose(self) -> None:
            return None

    base = _base_inputs()
    _equity, cash = base.policy.allocation.sleeves
    allocation = replace(
        base.policy.allocation,
        sleeves=(
            AllocationSleeve("alpha", target_pct=Decimal(45), drift_band_pp=Decimal(20)),
            AllocationSleeve("beta", target_pct=Decimal(45), drift_band_pp=Decimal(20)),
            replace(cash, target_pct=Decimal(10), drift_band_pp=Decimal(20)),
        ),
        allowed_securities=(
            AllowedSecurity("A1", "alpha", 0),
            AllowedSecurity("B1", "beta", 1),
            AllowedSecurity("B2", "beta", 2),
        ),
    )
    settings = replace(
        base.policy.settings,
        objective_band_weight=Decimal(0),
        objective_allocation_weight=Decimal(1),
        objective_tax_weight=Decimal(1),
        objective_cleanup_weight=Decimal(0),
        max_sell_tickers_per_batch=1,
        max_sell_lots_per_batch=1,
        max_total_orders_per_batch=2,
    )
    inputs = replace(
        base,
        account=replace(base.account, cash_usd=Decimal(600), settled_buying_power_usd=Decimal(600)),
        policy=replace(base.policy, allocation=allocation, settings=settings),
        securities=(
            SecurityInput(SecurityIdentity("A1", "ETF")),
            SecurityInput(SecurityIdentity("B1", "ETF")),
            SecurityInput(SecurityIdentity("B2", "ETF")),
        ),
        positions=(
            PositionInput(
                "A1", "ETF", False, Decimal(9), 1, NOW, Decimal(900), SleeveAssignment("alpha")
            ),
            PositionInput(
                "B1", "ETF", False, Decimal(5), 1, NOW, Decimal(500), SleeveAssignment("beta")
            ),
        ),
        lots=(
            replace(
                base.lots[0],
                ticker="B1",
                broker_lot_id="b1-loss-lot",
                shares=Decimal(5),
                adjusted_unit_basis_usd=Decimal(110),
            ),
        ),
        quotes=(
            QuoteInput("A1", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
            QuoteInput("B1", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
            QuoteInput("B2", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
        ),
        exposures=(
            LookThroughExposureInput("A1", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput("A1", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput("B1", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput("B1", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput("B2", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput("B2", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
        ),
    )

    direct_supervisor = _DirectWorkerSupervisor()
    supervisor = cast(ProcessSupervisor, direct_supervisor)
    validation_executor = BoundedValidationExecutor()
    engine = create_database_engine(f"sqlite:///{tmp_path / 'subset-preference.db'}")
    try:
        Base.metadata.create_all(engine)
        session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
        now = datetime.now(UTC)
        prepared = optimizer_service.PreparedOptimizerRun(
            inputs=inputs,
            batch_settings={
                "max_sell_tickers_per_batch": 1,
                "max_sell_lots_per_batch": 1,
                "max_total_orders_per_batch": 2,
            },
            frozen_input_bundle={
                "mode": "real_optimizer",
                "lot_quantity_authority": "remainingQty",
            },
            input_fingerprint="subset-preference-fingerprint",
            policy_revision_id="1",
            source_generation=inputs.source_generation,
            as_of=inputs.account.as_of,
            proposed_trade_date=inputs.proposed_trade_date,
        )
        with session_factory.begin() as session:
            session.add(Policy(id=1, saved_at=now))
            session.add(
                Account(
                    id=inputs.account.local_account_id,
                    broker_account_id_key="subset-preference-account",
                    display_name="Subset preference account",
                    cash_usd=inputs.account.cash_usd,
                    settled_buying_power_usd=inputs.account.settled_buying_power_usd,
                    as_of=inputs.account.as_of,
                )
            )
            session.add_all(
                [
                    Security(
                        id=index,
                        ticker=security.identity.ticker,
                        asset_type=security.identity.asset_type,
                    )
                    for index, security in enumerate(inputs.securities, start=1)
                ]
            )

        def prepared_again(
            _session: Session,
            _request: OptimizerRunInput,
            *,
            proposed_trade_date: date | None = None,
            batch_limits: Mapping[str, object] | None = None,
        ) -> optimizer_service.PreparedOptimizerRun:
            del proposed_trade_date, batch_limits
            return prepared

        def current_again(
            _session: Session,
            _prepared: optimizer_service.PreparedOptimizerRun,
            *,
            deadline: float | None = None,
        ) -> None:
            del deadline

        monkeypatch.setattr(optimizer_service, "prepare_optimizer_run", prepared_again)
        monkeypatch.setattr(optimizer_service, "assert_optimizer_run_current", current_again)

        with session_factory() as session:
            run = await optimizer_service.create_production_run(
                session,
                OptimizerRunInput(proposed_trade_date=prepared.proposed_trade_date),
                supervisor,
                validation_executor,
                correlation_id="initial-harvest-run",
            )
            initial_rec = _recommendations(session, run)

        assert [
            leg["ticker"] for leg in initial_rec["consolidated_legs"] if leg["side"] == "BUY"
        ] == ["B2"]
        assert len(initial_rec["groups"]) == 1
        harvest_group_id = initial_rec["groups"][0]["group_id"]

        # Deselecting all groups passes explicit empty SELL subset () -> buy-only preferred ETF.
        with session_factory() as session:
            await optimizer_service.apply_real_selection(
                session,
                run.id,
                OptimizerSelectionInput(selected_group_ids=[]),
                supervisor,
                validation_executor,
                correlation_id="empty-subset-review",
            )
            run_empty = session.get(OptimizerRun, run.id)
            assert run_empty is not None
            empty_rec = _recommendations(session, run_empty)

        assert not any(leg["side"] == "SELL" for leg in empty_rec["consolidated_legs"])
        assert [
            leg["ticker"] for leg in empty_rec["consolidated_legs"] if leg["side"] == "BUY"
        ] == ["B1"]

        # Re-selecting the harvest group reproduces the ranked replacement (B2).
        with session_factory() as session:
            await optimizer_service.apply_real_selection(
                session,
                run.id,
                OptimizerSelectionInput(selected_group_ids=[harvest_group_id]),
                supervisor,
                validation_executor,
                correlation_id="reselect-harvest-group",
            )
            run_reselected = session.get(OptimizerRun, run.id)
            assert run_reselected is not None
            reselected_rec = _recommendations(session, run_reselected)

        assert [
            leg["ticker"] for leg in reselected_rec["consolidated_legs"] if leg["side"] == "SELL"
        ] == ["B1"]
        assert [
            leg["ticker"] for leg in reselected_rec["consolidated_legs"] if leg["side"] == "BUY"
        ] == ["B2"]
        assert direct_supervisor.seen_sell_lot_ids == [None, (), ("b1-loss-lot",)]
    finally:
        await validation_executor.aclose()
        await direct_supervisor.aclose()
        engine.dispose()
