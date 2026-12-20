from __future__ import annotations

import csv
import io
import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import TypedDict, cast
from uuid import uuid4

import pytest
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
    OptimizerResult,
    TradeGroupPriority,
)
from app.optimizer.validation import validate_candidate
from app.schemas import (
    OptimizerMode,
    OptimizerSelectionInput,
)
from app.services import optimizer_service
from app.services.errors import AppError
from app.services.run_export import export_run
from tests.optimizer_test_support import shared_funding_case as _shared_funding_case


class _PriorityMetric(TypedDict):
    core_group_id: str
    rank: int


class _AllocationReview(TypedDict):
    decision: str
    cash_only: dict[str, object] | None
    harvest_values_usd: dict[str, str]


class _OptimizerMetrics(TypedDict):
    allocation_review: _AllocationReview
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
    return optimizer_service.ValidatedOptimizerCandidate(candidate, validation, status)


def _seed_real_writer_run(
    tmp_path: Path,
    inputs: FinancialInputs,
    outcome: optimizer_service.ValidatedOptimizerCandidate,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Engine, sessionmaker[Session], optimizer_service.PreparedOptimizerRun, str]:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'real-review-writer.db'}")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1

    now = datetime.now(UTC)
    batch_settings: dict[str, int | str | None] = {
        "mode": "orders_20",
        "order_limit": 20,
        "max_sell_tickers_per_batch": 2,
        "max_sell_lots_per_batch": 2,
        "max_total_orders_per_batch": 3,
    }
    input_fingerprint = "real-review-writer-fingerprint"
    frozen_input_bundle = {
        **inputs.to_provenance(),
        "lot_quantity_authority": optimizer_service.LOT_QUANTITY_AUTHORITY,
        "batch_settings": batch_settings,
        "input_fingerprint": input_fingerprint,
    }
    prepared = optimizer_service.PreparedOptimizerRun(
        inputs=inputs,
        batch_settings=batch_settings,
        mode="orders_20",
        frozen_input_bundle=frozen_input_bundle,
        input_fingerprint=input_fingerprint,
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
        _mode: OptimizerMode,
        _trade_date: date | None,
    ) -> optimizer_service.PreparedOptimizerRun:
        return prepared

    monkeypatch.setattr(optimizer_service, "prepare_optimizer_run", prepared_again)
    with session_factory.begin() as session:
        run = optimizer_service.publish_optimizer_result(
            session,
            prepared,
            outcome,
            selection=None,
            correlation_id="create-real-writer-test-run",
        )
    return engine, session_factory, prepared, run.id


def _prepare_selection(
    session: Session,
    run_id: str,
    groups: list[str],
) -> optimizer_service.PreparedSelection:
    run = optimizer_service.get_run(session, run_id)
    return optimizer_service.prepare_selection(
        session,
        run_id,
        OptimizerSelectionInput(
            request_id=uuid4(),
            basket_revision=optimizer_service.basket_revision(run),
            selected_group_ids=groups,
        ),
    )


def _publish_selection(
    session: Session,
    selection: optimizer_service.PreparedSelection,
    outcome: optimizer_service.ValidatedOptimizerCandidate,
) -> OptimizerRun:
    optimizer_service.assert_selection_result(selection, outcome)
    return optimizer_service.publish_optimizer_result(
        session,
        selection.state.prepared,
        outcome,
        selection=selection,
        correlation_id="selection-test",
    )


def test_wash_review_uses_exact_sell_lots_and_shared_buy_funding_groups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs, (fund, other, buy) = _shared_funding_case()
    loss_lot, other_lot = inputs.lots
    trade_date = inputs.proposed_trade_date
    start, end = trade_date - timedelta(days=25), trade_date - timedelta(days=3)
    inputs = replace(
        inputs,
        lots=(
            replace(loss_lot, shares=Decimal(8)),
            replace(loss_lot, broker_lot_id="second-loss", shares=Decimal(1)),
            other_lot,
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
    fund = replace(
        fund,
        shares=Decimal(2),
        selected_lots=(
            *fund.selected_lots,
            LotAllocation("second-loss", Decimal(1)),
        ),
    )
    # An extra membership has no funding SELL and must not inherit the BUY notice.
    buy = replace(buy, shares=Decimal(3), group_ids=(*buy.group_ids, "unrelated"))
    initial = _service_outcome(inputs, (fund, other, buy), core_group_id="sale:FUND")
    engine, session_factory, _, run_id = _seed_real_writer_run(
        tmp_path, inputs, initial, monkeypatch
    )
    try:
        with session_factory() as session:
            run = session.get(OptimizerRun, run_id)
            assert run is not None
            saved = _recommendations(session, run)
            _, exported = export_run(session, run, "csv")
        fund_leg, other_leg, buy_leg = (
            next(leg for leg in saved["consolidated_legs"] if leg["ticker"] == ticker)
            for ticker in ("FUND", "SECOND", "NEWETF")
        )
        fund_id, other_id = (leg["group_ids"][0] for leg in (fund_leg, other_leg))
        by_group = {group["group_id"]: group["wash_history_reviews"] for group in saved["groups"]}
        assert len(by_group) == 3
        assert all(
            not reviews for key, reviews in by_group.items() if key not in {fund_id, other_id}
        )
        (buy_notice,) = [n for n in by_group[other_id] if n["side"] == "BUY"]
        assert buy_notice["leg_id"] == buy_leg["leg_id"]
        assert buy_notice["broker_lot_ids"] == []
        (sell_notice,) = [notice for notice in by_group[fund_id] if notice != buy_notice]
        assert buy_notice in by_group[fund_id]
        assert sell_notice["leg_id"] == fund_leg["leg_id"]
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
            {**buy_notice, "group_id": group_id} for group_id in sorted((fund_id, other_id))
        ]

        resized = replace(
            buy, shares=Decimal(1), depends_on_leg_ids=(other.leg_id,), group_ids=other.group_ids
        )
        subset = _service_outcome(inputs, (other, resized), core_group_id="sale:SECOND")
        with session_factory.begin() as session:
            selection = _prepare_selection(session, run_id, [other_id])
            assert selection.lot_ids == ("second-loss-lot",)
            run = _publish_selection(session, selection, subset)
            revised = _recommendations(session, run)
            assert {leg["ticker"] for leg in revised["consolidated_legs"]} == {"SECOND", "NEWETF"}
            review = revised["optimizer_metrics"]["allocation_review"]
            assert review["cash_only"] is None
            assert "not a fresh comparison" in review["decision"]
            assert set(review["harvest_values_usd"]) == {"SECOND"}
            assert {
                n["ticker"] for group in revised["groups"] for n in group["wash_history_reviews"]
            } == {"SECOND", "NEWETF"}
    finally:
        engine.dispose()


def _coherent_candidate_legs(
    legs: tuple[ConsolidatedLeg, ...],
) -> tuple[ConsolidatedLeg, ...]:
    sells = tuple(leg for leg in legs if leg.side == "SELL")
    buys = tuple(leg for leg in legs if leg.side == "BUY")
    group_id = "sale:FUND"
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


def test_public_writer_preserves_group_identity_through_review_and_reselection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs, fixture_legs = _shared_funding_case()
    full_legs = _coherent_candidate_legs(fixture_legs)
    full_outcome = _service_outcome(inputs, full_legs, core_group_id="sale:FUND")
    no_trade = _service_outcome(inputs, (), core_group_id=None, status="no_trade")
    engine, session_factory, _, run_id = _seed_real_writer_run(
        tmp_path, inputs, full_outcome, monkeypatch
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

    initial_id = assert_readback(selected=True, expected_lots={"loss-lot", "second-loss-lot"})

    with session_factory.begin() as session:
        selection = _prepare_selection(session, run_id, [])
        assert selection.lot_ids == ()
        _publish_selection(session, selection, no_trade)
    assert assert_readback(selected=False, expected_lots=set()) == initial_id

    with session_factory.begin() as session:
        selection = _prepare_selection(session, run_id, [initial_id])
        _publish_selection(session, selection, full_outcome)
    assert (
        assert_readback(selected=True, expected_lots={"loss-lot", "second-loss-lot"}) == initial_id
    )
    engine.dispose()


def test_public_writer_rejects_an_intervening_basket_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs, fixture_legs = _shared_funding_case()
    full_outcome = _service_outcome(
        inputs, _coherent_candidate_legs(fixture_legs), core_group_id="sale:FUND"
    )
    engine, session_factory, _, run_id = _seed_real_writer_run(
        tmp_path, inputs, full_outcome, monkeypatch
    )
    with session_factory() as session:
        run = session.get(OptimizerRun, run_id)
        assert run is not None
        before = _recommendations(session, run)
        before_revision = run.metrics["basket_revision"]

    with session_factory() as session:
        selection = _prepare_selection(
            session, run_id, [group["group_id"] for group in before["groups"] if group["selected"]]
        )
    with session_factory.begin() as session:
        run = optimizer_service.get_run(session, run_id)
        run.metrics = {**run.metrics, "basket_revision": before_revision + 1}

    with pytest.raises(AppError) as stale_error, session_factory.begin() as session:
        _publish_selection(session, selection, full_outcome)
    assert stale_error.value.code == "stale_optimizer_basket"
    with session_factory() as session:
        run = session.get(OptimizerRun, run_id)
        assert run is not None
        after = _recommendations(session, run)
        assert run.metrics["basket_revision"] == before_revision + 1
        assert after["consolidated_legs"] == before["consolidated_legs"]
        assert after["groups"] == before["groups"]
    engine.dispose()


def test_public_writer_rolls_back_after_post_flush_transaction_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs, fixture_legs = _shared_funding_case()
    full_outcome = _service_outcome(
        inputs, _coherent_candidate_legs(fixture_legs), core_group_id="sale:FUND"
    )
    engine, session_factory, _, run_id = _seed_real_writer_run(
        tmp_path, inputs, full_outcome, monkeypatch
    )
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
        with session_factory() as session:
            selection = _prepare_selection(
                session,
                run_id,
                [group["group_id"] for group in before_result["groups"] if group["selected"]],
            )
        with (
            pytest.raises(RuntimeError, match="injected post-flush transaction failure"),
            session_factory.begin() as session,
        ):
            _publish_selection(session, selection, full_outcome)
    finally:
        event.remove(Session, "after_flush_postexec", fail_after_flush)

    assert injected
    with session_factory() as session:
        run = session.get(OptimizerRun, run_id)
        assert run is not None
        assert _recommendations(session, run) == before_result
        assert run.metrics == before_metrics
    engine.dispose()
