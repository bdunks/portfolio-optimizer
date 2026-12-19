from __future__ import annotations

import csv
import io
import json
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db.migrate import upgrade_database
from app.db.models import Account, OptimizerRun, Policy
from app.db.session import create_database_engine, make_session_factory
from app.domain.portfolio_accounting import ConsolidatedLeg, LotAllocation
from app.optimizer.core import OptimizerMetadata, OptimizerRequest, OptimizerResult, optimize_worker
from app.optimizer.diagnostics import DIAGNOSTICS_KEY
from app.optimizer.runtime import (
    DEFAULT_TIMEOUT_SECONDS,
    DEFAULT_VALIDATION_RESERVE_SECONDS,
    WorkerCapacityError,
    WorkerResult,
    WorkerTimeoutError,
)
from app.optimizer.validation import CandidateValidation
from app.services.exposure_cache import LocalCsvExposureConfig, refresh_exposure_cache
from app.services.sync import refresh_prices
from tests.etrade_snapshot_support import (
    HISTORY_END,
    HISTORY_START,
    NOW,
    adapter,
    http_responses,
    lot,
    position,
    quote,
    quote_response,
    response,
    transaction,
)
from tests.policy_fixture import activate_test_policy
from tests.test_support import AppFactory


class _InjectedOptimizerSupervisor:
    def __init__(
        self,
        outcome: Callable[[OptimizerRequest], OptimizerResult] | Exception,
        *,
        before_return: Callable[[OptimizerRequest], None] | None = None,
    ) -> None:
        self.outcome = outcome
        self.before_return = before_return

    async def run(
        self,
        worker_input: OptimizerRequest,
        worker: Callable[[OptimizerRequest, float], object],
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        validation_reserve_seconds: float = DEFAULT_VALIDATION_RESERVE_SECONDS,
    ) -> WorkerResult[OptimizerResult]:
        del worker, timeout_seconds, validation_reserve_seconds
        if self.before_return is not None:
            self.before_return(worker_input)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        deadline = time.monotonic() + DEFAULT_TIMEOUT_SECONDS
        return WorkerResult(self.outcome(worker_input), deadline - 2, deadline)


class _InjectedValidationExecutor:
    def __init__(self, outcome: CandidateValidation | Exception) -> None:
        self.outcome = outcome

    async def run(self, validator: Callable[..., object], *args: object, deadline: float) -> object:
        del validator, args, deadline
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome, None


def _candidate_result(request: OptimizerRequest, status: str) -> OptimizerResult:
    incomplete = status == "search_incomplete"
    metadata = OptimizerMetadata(
        input_generation=request.inputs.source_generation,
        source_checksum=request.inputs.source_checksum,
        status=status,
        solver=None,
        solver_statuses=("OSQP:solver_error",) if incomplete else (),
        elapsed_seconds=0.1,
        screening_seconds=0.02,
        solve_seconds=0.08,
        tax_regions_considered=2 if incomplete else 0,
        tax_regions_solved=1 if incomplete else 0,
        tax_region_search_complete=not incomplete,
        quantity_grid_search_complete=not incomplete,
        screened_lot_count=1 if incomplete else 0,
        selected_lot_ids=(),
        candidate_types=(),
        objective_value=None,
        baseline_objective_value=None,
        estimated_tax_benefit_usd=None,
        estimated_trading_cost_usd=None,
        rounding_attempts=0,
        warnings=("tax_region_search_incomplete_deadline_or_solver",) if incomplete else (),
    )
    return OptimizerResult(status, (), metadata)


def _app(
    app_factory: AppFactory,
    tmp_path: Path,
    name: str,
    *,
    transactions: tuple[dict[str, object], ...] = (),
    lots: tuple[dict[str, object], ...] | None = None,
    holding: str = "VTI",
) -> tuple[FastAPI, TestClient]:
    engine = create_database_engine(f"sqlite:///{tmp_path / name}")
    upgrade_database(engine)
    broker, _, _ = adapter(
        [
            *http_responses(
                position_rows=(position(holding),), lot_rows=lots, transaction_rows=transactions
            ),
            response(
                quote_response(
                    quote("ITOT", timestamp=int(NOW.timestamp())),
                    quote("VTI", timestamp=int(NOW.timestamp()), last=Decimal("100.25")),
                    *(
                        [quote(holding, timestamp=int(NOW.timestamp()), last=Decimal("100.25"))]
                        if holding != "VTI"
                        else []
                    ),
                )
            ),
        ],
        session_factory=make_session_factory(engine),
        history_start_date=HISTORY_START,
        history_end_date=HISTORY_END,
    )
    app = app_factory(engine=engine, broker=broker, seed_policy=True)
    client = TestClient(app, base_url="http://localhost")
    sync = client.post("/api/v1/portfolio/sync")
    assert sync.status_code == 200, sync.text
    activate_test_policy(client)
    return app, client


def test_optimizer_http_capacity_rejection_and_validation_timeout_persist_truthfully(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, client = _app(app_factory, tmp_path, "optimizer-worker-outcomes.sqlite3")
    with client:
        app.state.runtime.optimizer_supervisor = _InjectedOptimizerSupervisor(
            WorkerCapacityError("optimizer worker capacity full")
        )
        capacity = client.post("/api/v1/optimizer/runs", json={})
        assert capacity.status_code == 503, capacity.text
        assert capacity.json()["code"] == "optimizer_capacity_exceeded"
        with app.state.runtime.session_factory() as session:
            assert session.scalar(select(func.count()).select_from(OptimizerRun)) == 0

        app.state.runtime.optimizer_supervisor = _InjectedOptimizerSupervisor(
            lambda request: _candidate_result(request, "no_trade")
        )
        app.state.runtime.optimizer_validation_executor = _InjectedValidationExecutor(
            CandidateValidation(
                accepted=False,
                reasons=("source_sync_incomplete_or_unknown",),
                warnings=(),
                evaluation=None,
                tax=None,
                wash_assessments=(),
                objective_value=None,
                estimated_tax_benefit_usd=None,
                estimated_trading_cost_usd=None,
            )
        )
        rejected = client.post("/api/v1/optimizer/runs", json={})
        assert rejected.status_code == 422
        assert rejected.json()["code"] == "optimizer_candidate_rejected"
        assert "source_sync_incomplete_or_unknown" in rejected.json()["details"]["reasons"]
        with app.state.runtime.session_factory() as session:
            assert session.scalar(select(func.count()).select_from(OptimizerRun)) == 0

        app.state.runtime.optimizer_supervisor = _InjectedOptimizerSupervisor(
            lambda request: _candidate_result(request, "no_trade")
        )
        app.state.runtime.optimizer_validation_executor = _InjectedValidationExecutor(
            WorkerTimeoutError("owner validation deadline")
        )
        timeout = client.post("/api/v1/optimizer/runs", json={})
        assert timeout.status_code == 504
        assert timeout.json()["code"] == "optimizer_timeout"
        run_id = timeout.json()["details"]["run_id"]
        recommendations = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations").json()
        assert recommendations["status"] == "timeout"
        activity_events = client.get("/api/v1/activity").json()["items"]
        assert any(event["details"].get("run_id") == run_id for event in activity_events)
        assert recommendations["groups"] == []
        assert recommendations["consolidated_legs"] == []
        assert recommendations["optimizer_metrics"]["orders_count"] == 0
        assert DIAGNOSTICS_KEY not in recommendations["optimizer_metrics"]
        with app.state.runtime.session_factory() as session:
            run = session.get(OptimizerRun, run_id)
            assert run is not None
            evidence = run.metrics[DIAGNOSTICS_KEY]
            assert evidence["worker_status"] == "unavailable"
            assert evidence["final_objective"] is None
            assert evidence["variants"] is None
            assert run.status == "TIMEOUT"
    app.state.runtime.engine.dispose()


def test_optimizer_http_persists_wash_notices_for_reopen_and_export(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, client = _app(
        app_factory,
        tmp_path,
        "optimizer-wash-review.sqlite3",
        lots=(
            lot(lot_id="synthetic-loss", shares=Decimal("0.5"), total_cost=Decimal(100)),
            lot(lot_id="synthetic-gain", shares=Decimal("0.5"), total_cost=Decimal(40)),
        ),
    )
    trade_date = HISTORY_END + timedelta(days=7)

    def proposed_basket(request: OptimizerRequest) -> OptimizerResult:
        return replace(
            _candidate_result(request, "ready"),
            legs=(
                ConsolidatedLeg(
                    "sell:VTI",
                    "SELL",
                    "VTI",
                    Decimal("0.5") if request.sell_lot_ids is None else Decimal(1),
                    Decimal("100.25"),
                    (LotAllocation("synthetic-loss", Decimal("0.5")),)
                    if request.sell_lot_ids is None
                    else (
                        LotAllocation("synthetic-loss", Decimal("0.5")),
                        LotAllocation("synthetic-gain", Decimal("0.5")),
                    ),
                    sequence=0,
                    group_ids=("sale:VTI",),
                ),
                ConsolidatedLeg(
                    "buy:ITOT",
                    "BUY",
                    "ITOT",
                    Decimal("5.10"),
                    Decimal("10.02"),
                    depends_on_leg_ids=("sell:VTI",),
                    sequence=1,
                    group_ids=("sale:VTI",),
                ),
            ),
        )

    with client:
        activate_test_policy(client, replacement_ticker="ITOT")
        app.state.runtime.optimizer_supervisor = _InjectedOptimizerSupervisor(proposed_basket)
        created = client.post(
            "/api/v1/optimizer/runs", json={"proposed_trade_date": trade_date.isoformat()}
        )
        assert created.status_code == 201, created.text
        basket = created.json()
        metrics = basket["optimizer_metrics"]
        review = metrics["allocation_review"]
        assert review["cash_only"] is None
        assert Decimal(review["sale_proceeds_usd"]) == Decimal("50.125")
        assert (
            Decimal(review["harvest_values_usd"]["VTI"])
            == Decimal(basket["estimated_tax_benefit_usd"])
            > 0
        )
        sell, buy = basket["consolidated_legs"]
        assert buy["dependencies"] == [sell["leg_id"]]
        assert "Required replacement" in buy["details"]["purpose"]
        sales_by_lot = {
            assessment["broker_lot_id"]: assessment
            for assessment in metrics["sale_wash_assessments"]
        }
        loss_assessment = sales_by_lot["synthetic-loss"]
        assert {
            key: loss_assessment[key]
            for key in (
                "ticker",
                "broker_lot_id",
                "trade_group_id",
                "planning_eligible",
                "blocking_reasons",
                "manual_review_required",
                "review_reasons",
                "conflicting_transaction_keys",
                "no_buy_through",
                "next_eligible_purchase_date",
            )
        } == {
            "ticker": "VTI",
            "broker_lot_id": "synthetic-loss",
            "trade_group_id": "sale:VTI",
            "planning_eligible": True,
            "blocking_reasons": [],
            "manual_review_required": True,
            "review_reasons": ["incomplete_acquisition_history"],
            "conflicting_transaction_keys": [],
            "no_buy_through": (trade_date + timedelta(days=30)).isoformat(),
            "next_eligible_purchase_date": (trade_date + timedelta(days=31)).isoformat(),
        }
        assert "synthetic-gain" not in sales_by_lot
        (buy_assessment,) = metrics["buy_wash_assessments"]
        assert {
            key: buy_assessment[key]
            for key in (
                "ticker",
                "trade_group_id",
                "planning_eligible",
                "blocking_reasons",
                "manual_review_required",
                "review_reasons",
                "conflicting_transaction_keys",
                "no_buy_through",
                "next_eligible_purchase_date",
            )
        } == {
            "ticker": "ITOT",
            "trade_group_id": "sale:VTI",
            "planning_eligible": True,
            "blocking_reasons": [],
            "manual_review_required": True,
            "review_reasons": ["incomplete_executed_loss_history"],
            "conflicting_transaction_keys": [],
            "no_buy_through": None,
            "next_eligible_purchase_date": None,
        }
        assert "eligible" not in loss_assessment
        assert "reasons" not in loss_assessment
        assert "eligible" not in buy_assessment
        assert "reasons" not in buy_assessment
        path = f"/api/v1/optimizer/runs/{basket['run_id']}"
        (group,) = basket["groups"]
        assert group["impact"]["wash_status"] == "manual_review"
        notices = {notice["side"]: notice for notice in group["wash_history_reviews"]}
        assert set(notices) == {"BUY", "SELL"}
        for side, reason, ticker, instruction in (
            ("BUY", "incomplete_executed_loss_history", "ITOT", "executed loss sales"),
            ("SELL", "incomplete_acquisition_history", "VTI", "acquisitions"),
        ):
            notice = notices[side]
            assert notice["reason"] == reason
            assert notice["ticker"] == ticker
            assert notice["proposed_trade_date"] == trade_date.isoformat()
            assert notice["verified_interval"] == [
                HISTORY_START.isoformat(),
                HISTORY_END.isoformat(),
            ]
            assert notice["missing_intervals"] == [
                [(HISTORY_END + timedelta(days=1)).isoformat(), trade_date.isoformat()]
            ]
            assert instruction in notice["verification_instruction"]
            assert reason not in basket["warnings"]

        failed = client.post(f"{path}/selection", json={"selected_group_ids": [group["group_id"]]})
        assert failed.status_code == 422, failed.text
        assert failed.json()["code"] == "optimizer_candidate_rejected"
        assert "protected_etf_lot:VTI:synthetic-gain" in failed.json()["details"]["reasons"]
        wash_sales = client.get("/api/v1/wash-sales")
        assert wash_sales.status_code == 200, wash_sales.text
        (restriction,) = wash_sales.json()["proposed_restrictions"]
        assert restriction["ticker"] == "VTI"
        assert restriction["loss_sale_date"] == trade_date.isoformat()
        assert (
            restriction["next_eligible_purchase_date"]
            == (trade_date + timedelta(days=31)).isoformat()
        )
        complete = client.post(
            "/api/v1/optimizer/runs", json={"proposed_trade_date": HISTORY_END.isoformat()}
        )
        assert complete.status_code == 201, complete.text
        complete_metrics = complete.json()["optimizer_metrics"]
        complete_sales = {
            assessment["broker_lot_id"]: assessment
            for assessment in complete_metrics["sale_wash_assessments"]
        }
        complete_loss = complete_sales["synthetic-loss"]
        (complete_buy,) = complete_metrics["buy_wash_assessments"]
        for assessment in (complete_loss, complete_buy):
            assert assessment["planning_eligible"] is True
            assert assessment["blocking_reasons"] == []
            assert assessment["manual_review_required"] is False
            assert assessment["review_reasons"] == []

    with client:
        reopened = client.get(f"{path}/recommendations")
        assert reopened.json() == basket
        exported = client.get(f"{path}/export?format=json")
        exported_json = exported.json()
        assert exported_json["run"]["groups"] == basket["groups"]
        assert exported_json["metadata"]["optimizer_metrics"] == metrics
        assert exported_json["run"]["optimizer_metrics"] == metrics
        csv_export = client.get(f"{path}/export?format=csv")
        assert csv_export.is_success
        rows = list(csv.DictReader(io.StringIO(csv_export.text)))
        assert len(rows) == 3
        assert rows[0]["wash_history_reviews_json"] == ""
        assert json.loads(rows[0]["optimizer_metrics_json"]) == metrics
        trades = {(row["side"], row["broker_lot_id"]): row for row in rows[1:]}
        for side, lot_id in (("SELL", "synthetic-loss"), ("BUY", "")):
            row = trades[side, lot_id]
            assert json.loads(row["wash_history_reviews_json"]) == [
                {**notices[side], "group_id": group["group_id"]}
            ]
            assert row["leg_id"] == notices[side]["leg_id"]
    app.state.runtime.engine.dispose()


def test_cash_only_review_explains_stock_hold_and_remaining_band_need(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, client = _app(app_factory, tmp_path, "cash-only.sqlite3", holding="AAA")
    with client:
        activate_test_policy(client, allocation_targets=("100", "0"))
        created = client.post(
            "/api/v1/optimizer/runs", json={"proposed_trade_date": HISTORY_END.isoformat()}
        )
        assert created.status_code == 201, created.text
        run = created.json()
        assert run["actionable"] is False
        assert any("Individual stocks are on hold" in w for w in run["warnings"])
        (buy,) = run["consolidated_legs"]
        assert (buy["side"], buy["ticker"], buy["dependencies"]) == ("BUY", "VTI", [])
        assert buy["details"]["purpose"] == "Fund an underweight sleeve"
        review = run["optimizer_metrics"]["allocation_review"]
        assert review["cash_only"] == review["proposed"]
        frozen = run["frozen_display_context"]["settings"]
        assert frozen["stock_exit"] == "hold"
        assert review["loss_first"] is None
        assert review["versus_loss_first"] is None
        assert review["proposed"]["ticker_gap_pp"] is None
        assert "without selling" in review["decision"]
        assert review["sale_proceeds_usd"] == "0"
        assert Decimal(review["buy_cost_usd"]) == Decimal(buy["estimated_notional_usd"])
        assert Decimal(review["net_out_of_us_usd"]) == -Decimal(buy["estimated_notional_usd"])
        transition = run["portfolio_effects"]["us_transition"]
        assert transition["net_out_of_us_usd"] == review["net_out_of_us_usd"]
        assert transition["stock_exit"] == {
            "opening_usd": "100.25",
            "remaining_usd": "100.25",
            "retired_usd": "0",
            "retired_pct": "0",
            "already_exited": False,
            "exited_tickers": [],
        }
        total = Decimal("1234.567890123456789") + Decimal("100.25")
        assert Decimal(review["denominator_usd"]) == total
        need = total * Decimal("0.9") - Decimal("100.25")
        assert Decimal(review["no_trade"]["cash_needed_usd"]) == need
        need -= Decimal(buy["estimated_notional_usd"])
        assert need > 0
        assert Decimal(review["proposed"]["cash_needed_usd"]) == need
        assert Decimal(review["sleeves"]["equity"]["outside_band_usd"]) == -need
        assert Decimal(review["sleeves"]["cash"]["outside_band_usd"]) == need
        assert client.get(f"/api/v1/optimizer/runs/{run['run_id']}/recommendations").json() == run
    app.state.runtime.engine.dispose()


def test_optimizer_http_publishes_validated_incumbent_with_incomplete_search_evidence(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, client = _app(app_factory, tmp_path, "optimizer-incumbent.sqlite3")

    def truncated(request: OptimizerRequest) -> OptimizerResult:
        result = optimize_worker(request, time.monotonic() + 5)
        assert result.status == "ready", result.metadata
        return replace(
            result,
            status="search_incomplete",
            metadata=replace(
                result.metadata,
                status="search_incomplete",
                warnings=(*result.metadata.warnings, "etf_harvest_variants_truncated"),
            ),
        )

    with client:
        activate_test_policy(
            client,
            allocation_weight="1",
            tax_weight="0",
            replacement_ticker="ITOT",
            allocation_targets=("100", "0"),
        )
        app.state.runtime.optimizer_supervisor = _InjectedOptimizerSupervisor(truncated)
        initial = client.post(
            "/api/v1/optimizer/runs", json={"proposed_trade_date": HISTORY_END.isoformat()}
        )
        assert initial.status_code == 201, initial.text
        run_id = initial.json()["run_id"]
        saved = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations").json()
        assert saved["status"] == "complete"
        assert saved["consolidated_legs"]
        assert saved["optimizer_metrics"]["optimizer_status"] == "search_incomplete"
        review = saved["optimizer_metrics"]["allocation_review"]
        assert review["cash_only"]["orders"] == 1
        assert review["cash_only"]["lots"] == 0
        assert review["proposed"]["lots"] == 1, review
        assert Decimal(review["cash_only"]["tax_benefit_usd"]) == 0
        assert Decimal(review["proposed"]["tax_benefit_usd"]) > 0
        assert saved["optimizer_metrics"]["search_evidence"]["feasibility_proven"] is True
        assert "etf_harvest_variants_truncated" in saved["optimizer_metrics"]["warnings"]
        assert "etf_harvest_variants_truncated" in initial.json()["warnings"]
        assert saved["warnings"] == initial.json()["warnings"]
    app.state.runtime.engine.dispose()


def test_cash_only_recalculation_keeps_sell_groups_restorable(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, client = _app(app_factory, tmp_path, "cash-review.sqlite3")
    with client:
        activate_test_policy(client, replacement_ticker="ITOT", allocation_targets=("100", "0"))
        created = client.post(
            "/api/v1/optimizer/runs", json={"proposed_trade_date": HISTORY_END.isoformat()}
        )
        assert created.status_code == 201, created.text
        run = created.json()
        (original,) = run["groups"]
        path = f"/api/v1/optimizer/runs/{run['run_id']}/selection"
        for _ in range(2):
            cleared = client.post(path, json={"selected_group_ids": []})
            assert cleared.status_code == 200, cleared.text
            basket = cleared.json()
            (buy,) = basket["consolidated_legs"]
            assert (buy["side"], buy["ticker"], buy["dependencies"]) == ("BUY", "VTI", [])
            assert basket["optimizer_metrics"]["allocation_review"]["cash_only"] is None
            assert [g["group_id"] for g in basket["groups"] if not g["selected"]] == [
                original["group_id"]
            ]

        restored = client.post(path, json={"selected_group_ids": [original["group_id"]]})
        assert restored.status_code == 200, restored.text
        (group,) = restored.json()["groups"]
        assert group["group_id"] == original["group_id"]
        assert group["selected"]
        assert [(leg["side"], leg["ticker"]) for leg in restored.json()["consolidated_legs"]] == [
            ("SELL", "VTI"),
            ("BUY", "ITOT"),
        ]
    app.state.runtime.engine.dispose()


def test_optimizer_http_selection_search_incomplete_preserves_recommendations(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, client = _app(app_factory, tmp_path, "optimizer-selection-incomplete.sqlite3")
    with client:
        app.state.runtime.optimizer_supervisor = _InjectedOptimizerSupervisor(
            lambda request: _candidate_result(request, "no_trade")
        )
        initial = client.post("/api/v1/optimizer/runs", json={})
        assert initial.status_code == 201
        run_id = initial.json()["run_id"]
        before = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations").json()
        with app.state.runtime.session_factory() as session:
            saved_run = session.get(OptimizerRun, run_id)
            assert saved_run is not None
            assert DIAGNOSTICS_KEY not in saved_run.metrics
        assert before["status"] == "complete"

        app.state.runtime.optimizer_supervisor = _InjectedOptimizerSupervisor(
            lambda request: _candidate_result(request, "search_incomplete")
        )
        selection = client.post(
            f"/api/v1/optimizer/runs/{run_id}/selection",
            json={"selected_group_ids": []},
        )
        assert selection.status_code == 422, selection.text
        assert selection.json()["code"] == "optimizer_subset_rejected"
        assert selection.json()["details"]["basket_unchanged"] is True
        assert selection.json()["details"]["warnings"] == [
            "tax_region_search_incomplete_deadline_or_solver",
            "search_incomplete_no_feasibility_claim",
        ]
        assert client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations").json() == before
    app.state.runtime.engine.dispose()


def _publish_weights(app: FastAPI, tmp_path: Path) -> None:
    path = tmp_path / "weights.csv"
    path.write_text(
        f"ticker,as_of_date,dimension,exposure_key,weight\nITOT,{NOW.date()},security,AAA,1\n"
    )
    refresh_exposure_cache(
        app.state.runtime.session_factory, [LocalCsvExposureConfig("ITOT", path)], clock=lambda: NOW
    )


def test_republished_weights_require_a_new_run_without_changing_history(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, client = _app(app_factory, tmp_path, "republished.sqlite3")
    with client:
        _publish_weights(app, tmp_path)
        app.state.runtime.optimizer_supervisor = _InjectedOptimizerSupervisor(
            lambda request: _candidate_result(request, "no_trade")
        )
        created = client.post("/api/v1/optimizer/runs", json={})
        assert created.status_code == 201, created.text
        path = f"/api/v1/optimizer/runs/{created.json()['run_id']}"
        saved = client.get(f"{path}/recommendations").json()
        _publish_weights(app, tmp_path)
        response = client.post(f"{path}/selection", json={"selected_group_ids": []})
        assert response.status_code == 409
        assert response.json()["code"] == "stale_optimizer_input"
        assert client.get(f"{path}/recommendations").json() == saved
    app.state.runtime.engine.dispose()


@pytest.mark.parametrize("changed_input", ["policy", "prices", "exposures"])
def test_optimizer_http_stale_initial_run_is_not_published(
    app_factory: AppFactory, tmp_path: Path, changed_input: str
) -> None:
    app, client = _app(app_factory, tmp_path, "optimizer-stale-input.sqlite3")

    if changed_input == "exposures":
        _publish_weights(app, tmp_path)
    with client:
        app.state.runtime.optimizer_supervisor = _InjectedOptimizerSupervisor(
            lambda request: _candidate_result(request, "search_incomplete")
        )
        incomplete = client.post("/api/v1/optimizer/runs", json={})
        assert incomplete.status_code == 201
        incomplete_run_id = incomplete.json()["run_id"]
        saved = client.get(f"/api/v1/optimizer/runs/{incomplete_run_id}/recommendations").json()
        assert saved["status"] == "failed"
        assert saved["groups"] == []
        assert saved["consolidated_legs"] == []
        assert saved["optimizer_metrics"]["tax_region_search_complete"] is False
        assert saved["optimizer_metrics"]["quantity_grid_search_complete"] is False

        def change_input(_request: OptimizerRequest) -> None:
            if changed_input == "exposures":
                # Even identical effective dates and weights are a new publication.
                _publish_weights(app, tmp_path)
                return
            if changed_input == "prices":
                factory = app.state.runtime.session_factory
                reader, _, _ = adapter(
                    [response(quote_response(quote("VTI", timestamp=int(NOW.timestamp()))))],
                    session_factory=factory,
                    history_start_date=HISTORY_START,
                    history_end_date=HISTORY_END,
                )
                refresh_prices(factory, reader)
                return
            with app.state.runtime.session_factory.begin() as session:
                policy = session.get(Policy, 1)
                assert policy is not None
                policy.save_token = str(uuid4())

        app.state.runtime.optimizer_supervisor = _InjectedOptimizerSupervisor(
            lambda request: _candidate_result(request, "search_incomplete"),
            before_return=change_input,
        )
        stale = client.post("/api/v1/optimizer/runs", json={})
        assert stale.status_code == 409
        assert stale.json()["code"] == "stale_optimizer_input"
        with app.state.runtime.session_factory() as session:
            assert session.scalar(select(func.count()).select_from(OptimizerRun)) == 1
        assert (
            client.get(f"/api/v1/optimizer/runs/{incomplete_run_id}/recommendations").json()
            == saved
        )
    app.state.runtime.engine.dispose()


@pytest.mark.parametrize("recent_acquisition", [False, True], ids=["tight-cap", "wash-conflict"])
def test_optimizer_diagnostics_persist_privately_and_distinguish_wash_from_capacity(
    app_factory: AppFactory,
    tmp_path: Path,
    recent_acquisition: bool,
) -> None:
    app, client = _app(
        app_factory,
        tmp_path,
        "optimizer-diagnostics.sqlite3",
        transactions=(transaction(ticker="VTI", trade_date=HISTORY_END - timedelta(days=7)),)
        if recent_acquisition
        else (),
        lots=tuple(
            lot(lot_id=f"synthetic-{i}", shares=Decimal("0.25"), total_cost=Decimal(cost))
            for i, cost in enumerate((60, 45, 40, 35))
        ),
    )
    with client:
        activate_test_policy(
            client,
            replacement_ticker="ITOT",
            allocation_weight="1",
            tax_weight="0",
            allocation_targets=("100", "0"),
        )
        created = client.post(
            "/api/v1/optimizer/runs", json={"proposed_trade_date": HISTORY_END.isoformat()}
        )
        assert created.status_code == 201, created.text
        run_id = created.json()["run_id"]
    with client:
        reopened = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations")
        assert reopened.json() == created.json()
        activity_events = client.get("/api/v1/activity").json()["items"]
        assert any(
            event["event_type"] == "production_optimizer_run"
            and event["details"].get("run_id") == run_id
            for event in activity_events
        )
        for payload in (
            created,
            reopened,
            *(
                client.get(f"/api/v1/optimizer/runs/{run_id}/export?format={fmt}")
                for fmt in ("json", "csv")
            ),
        ):
            assert payload.is_success
            assert DIAGNOSTICS_KEY not in payload.text
        with app.state.runtime.session_factory() as session:
            run = session.get(OptimizerRun, run_id)
            assert run is not None
            evidence = run.metrics[DIAGNOSTICS_KEY]
            assert evidence["version"] == 1
            assert evidence["application_git_revision"]
            assert evidence["solver_versions"] == run.metrics["solver_versions"]
            blocks = evidence["screening"]["wash_blocks"]
            assert evidence["final_minus_no_trade_exact"] is not None
            lot_cap_pruned = any(
                variant.get("sell_pass", {})
                .get("pruned_units", {})
                .get("sell_lot_cap", {})
                .get("count", 0)
                for variant in evidence["variants"]
            )
            if recent_acquisition:
                assert blocks["count"] > 0
                assert any(
                    row["side"] == "SELL" and row["ticker"] == "VTI" for row in blocks["rows"]
                )
                assert not lot_cap_pruned
            else:
                assert blocks["count"] == 0
                assert lot_cap_pruned
                assert evidence["winning_region"] is not None
    app.state.runtime.engine.dispose()


def test_optimizer_http_explains_fully_excluded_run_without_publishing_lot_diagnostics(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    lot_count = 250
    recent = HISTORY_END - timedelta(days=7)
    app, client = _app(
        app_factory,
        tmp_path,
        "optimizer-excluded.sqlite3",
        lots=tuple(
            lot(lot_id=f"excluded-{i}", shares=Decimal("0.004"), total_cost=Decimal(1))
            for i in range(lot_count)
        ),
        transactions=(
            transaction(ticker="VTI", trade_date=recent),
            {
                **transaction(ticker="VTI", trade_date=recent, transaction_type="Sold"),
                "transactionId": "blocked-buy",
                "amount": Decimal("10.25"),
            },
        ),
    )
    with client:
        created = client.post(
            "/api/v1/optimizer/runs", json={"proposed_trade_date": HISTORY_END.isoformat()}
        )
        assert created.status_code == 201, created.text
        run = created.json()
        assert run["optimizer_metrics"]["optimizer_status"] == "no_trade"
        review = run["optimizer_metrics"]["allocation_review"]
        assert review["proposed"]["orders"] == 0
        assert review["cash_only"] == review["no_trade"]
        assert run["groups"] == run["consolidated_legs"] == []
        assert "No SELL lots or BUY candidates remained" in run["no_trade_reason"]["message"]
        assert "Wash-sale checks" in run["no_trade_reason"]["message"]
        assert "wash_sale_ineligible:" not in created.text
        assert "excluded-" not in created.text
        reopened = client.get(f"/api/v1/optimizer/runs/{run['run_id']}/recommendations")
        assert reopened.json() == run

    with app.state.runtime.session_factory() as session:
        saved = session.get(OptimizerRun, run["run_id"])
        assert saved is not None
        assert saved.warnings == run["warnings"]
        assert saved.metrics["warnings"] == run["optimizer_metrics"]["warnings"]
        blocks = saved.metrics[DIAGNOSTICS_KEY]["screening"]["wash_blocks"]
        assert blocks["count"] == lot_count + 1
        assert 0 < len(blocks["rows"]) < lot_count
        assert blocks["omitted"] == blocks["count"] - len(blocks["rows"])
    app.state.runtime.engine.dispose()


def test_empty_production_database_does_not_seed_portfolio_or_policy(tmp_path: Path) -> None:
    from app.dependencies import AppOverrides
    from app.main import create_app

    app = create_app(
        AppOverrides(database_url=f"sqlite:///{tmp_path / 'empty-production.sqlite3'}")
    )
    try:
        with TestClient(app, base_url="http://localhost") as client:
            health = client.get("/health")
            assert health.status_code == 200
            portfolio = client.get("/api/v1/portfolio")
            assert portfolio.status_code == 200
            assert portfolio.json()["status"] == "not_synced"
            policy = client.get("/api/v1/policy")
            assert policy.status_code == 200
            assert policy.json()["policy"] is None
            failed_run = client.post("/api/v1/optimizer/runs", json={})
            assert failed_run.status_code == 409
            assert failed_run.json()["code"] == "account_not_found"
        with app.state.runtime.session_factory() as session:
            assert session.get(Account, 1) is None
            assert session.scalar(select(Policy.id).limit(1)) is None
    finally:
        app.state.runtime.engine.dispose()
