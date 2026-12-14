from __future__ import annotations

import csv
import io
import json
import time
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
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
from app.domain.financial_inputs import (
    FinancialInputs,
)
from app.domain.portfolio_accounting import ConsolidatedLeg, LotAllocation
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
from app.services.run_export import export_run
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
    wash_history_reviews: list[dict[str, object]]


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
        frozen_input_bundle={**inputs.to_provenance(), "lot_quantity_authority": "remainingQty"},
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


@pytest.mark.asyncio
async def test_wash_review_uses_exact_sell_lots_and_shared_buy_funding_groups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, review_runtime: _ReviewRuntime
) -> None:
    supervisor, validation_executor = review_runtime
    inputs, (aapl, msft, buy) = _shared_funding_case()
    loss_lot, msft_lot = inputs.lots
    trade_date = inputs.proposed_trade_date
    start, end = trade_date - timedelta(days=25), trade_date - timedelta(days=3)
    inputs = replace(
        inputs,
        lots=(
            replace(loss_lot, shares=Decimal(8)),
            replace(loss_lot, broker_lot_id="second-loss", shares=Decimal(1)),
            replace(
                loss_lot,
                broker_lot_id="flat-lot",
                shares=Decimal(1),
                adjusted_unit_basis_usd=Decimal(100),
            ),
            replace(msft_lot, adjusted_unit_basis_usd=Decimal(100)),
        ),
        policy=replace(
            inputs.policy, settings=replace(inputs.policy.settings, max_sell_lots_per_batch=4)
        ),
        source_metadata=replace(
            inputs.source_metadata,
            transaction_history_start_date=start,
            transaction_history_end_date=end,
        ),
    )
    aapl = replace(
        aapl,
        shares=Decimal(3),
        selected_lots=(
            *aapl.selected_lots,
            LotAllocation("second-loss", Decimal(1)),
            LotAllocation("flat-lot", Decimal(1)),
        ),
    )
    # An extra membership has no funding SELL and must not inherit the BUY notice.
    buy = replace(buy, group_ids=(*buy.group_ids, "unrelated"))
    initial = _service_outcome(inputs, (aapl, msft, buy), core_group_id="sale:AAPL")
    engine, session_factory, _, run_id = await _seed_real_writer_run(
        tmp_path, inputs, initial, monkeypatch, supervisor, validation_executor
    )
    try:
        with session_factory() as session:
            run = session.get(OptimizerRun, run_id)
            assert run is not None
            saved = _recommendations(session, run)
            _, exported = export_run(session, run, "csv")
        aapl_leg, msft_leg, buy_leg = (
            next(leg for leg in saved["consolidated_legs"] if leg["ticker"] == ticker)
            for ticker in ("AAPL", "MSFT", "NEWETF")
        )
        aapl_id, msft_id = (leg["group_ids"][0] for leg in (aapl_leg, msft_leg))
        by_group = {group["group_id"]: group["wash_history_reviews"] for group in saved["groups"]}
        assert len(by_group) == 3
        assert all(
            not reviews for key, reviews in by_group.items() if key not in {aapl_id, msft_id}
        )
        (buy_notice,) = by_group[msft_id]
        assert buy_notice["leg_id"] == buy_leg["leg_id"]
        assert buy_notice["broker_lot_ids"] == []
        (sell_notice,) = [notice for notice in by_group[aapl_id] if notice != buy_notice]
        assert buy_notice in by_group[aapl_id]
        assert sell_notice["leg_id"] == aapl_leg["leg_id"]
        assert sell_notice["broker_lot_ids"] == ["loss-lot", "second-loss"]
        assert sell_notice["verified_interval"] == [start.isoformat(), end.isoformat()]
        assert sell_notice["missing_intervals"] == [
            [
                (trade_date - timedelta(days=30)).isoformat(),
                (start - timedelta(days=1)).isoformat(),
            ],
            [(end + timedelta(days=1)).isoformat(), trade_date.isoformat()],
        ]

        (buy_row,) = [row for row in csv.DictReader(io.StringIO(exported)) if row["side"] == "BUY"]
        csv_notices = json.loads(buy_row["wash_history_reviews_json"])
        assert sorted(csv_notices, key=lambda notice: notice["group_id"]) == [
            {**buy_notice, "group_id": group_id} for group_id in sorted((aapl_id, msft_id))
        ]

        subset = _service_outcome(inputs, (msft,), core_group_id="sale:MSFT")
        _set_candidates(supervisor, {frozenset({"msft-loss-lot"}): subset})
        with session_factory() as session:
            run = await optimizer_service.apply_real_selection(
                session,
                run_id,
                OptimizerSelectionInput(selected_group_ids=[msft_id]),
                supervisor,
                validation_executor,
                correlation_id="select-msft-only",
            )
            revised = _recommendations(session, run)
            assert [leg["leg_id"] for leg in revised["consolidated_legs"]] == [msft_leg["leg_id"]]
            assert all(not group["wash_history_reviews"] for group in revised["groups"])
    finally:
        engine.dispose()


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
    no_trade = _service_outcome(inputs, (), core_group_id=None, status="no_trade")
    engine, session_factory, _, run_id = await _seed_real_writer_run(
        tmp_path, inputs, full_outcome, monkeypatch, supervisor, validation_executor
    )
    _set_candidates(
        supervisor,
        {
            frozenset(): no_trade,
            frozenset({"loss-lot", "msft-loss-lot"}): full_outcome,
        },
    )

    seen_sell_lot_ids: list[tuple[str, ...] | None] = []
    _candidate_supervisor(supervisor).before_run = lambda request: seen_sell_lot_ids.append(
        request.sell_lot_ids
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
    assert seen_sell_lot_ids == [()]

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
            (group,) = before["groups"]
            assert group["wash_history_reviews"] == []
            _, exported = export_run(session, run, "json")
            (exported_group,) = json.loads(exported)["run"]["groups"]
            assert exported_group["group_id"] == group["group_id"]
            assert exported_group["wash_history_reviews"] == []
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
