from __future__ import annotations

import asyncio
import csv
import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from functools import partial
from pathlib import Path
from threading import Event
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Connection, event, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.migrate import upgrade_database
from app.db.models import Account, OptimizerOperation, OptimizerRun, Policy, SyncState
from app.db.session import create_database_engine, make_session_factory
from app.domain.financial_inputs import FinancialInputs
from app.domain.portfolio_accounting import ConsolidatedLeg, LotAllocation
from app.optimizer.core import OptimizerMetadata, OptimizerRequest, OptimizerResult, optimize_worker
from app.optimizer.diagnostics import DIAGNOSTICS_KEY
from app.optimizer.runtime import StageReporter
from app.optimizer.validation import ReviewValidation
from app.schemas import OptimizerMode, OptimizerOperationResponse, OptimizerRunInput
from app.services.exposure_cache import LocalCsvExposureConfig, refresh_exposure_cache
from app.services.optimizer_operations import (
    OptimizerOperations,
    Preparation,
    PreparationResult,
    PreparationWorker,
    SearchWorker,
    Validator,
    prepare_operation,
)
from app.services.optimizer_review import validate_review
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
from tests.optimizer_operation_support import (
    OPERATIONS,
    RUNS,
    confirmed_basket,
    start_fresh,
    start_selection,
    terminal_operation,
)
from tests.optimizer_process_gate import ProcessGate, gate_worker
from tests.policy_fixture import activate_test_policy
from tests.test_support import AppFactory


def _candidate_result(request: OptimizerRequest, status: str) -> OptimizerResult:
    incomplete = status == "search_incomplete"
    metadata = OptimizerMetadata(
        input_generation=request.inputs.source_generation,
        source_checksum=request.inputs.source_checksum,
        status=status,
        solver=None,
        solver_statuses=("OSQP:solver_error",) if incomplete else (),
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
        warnings=("tax_region_search_incomplete_solver",) if incomplete else (),
        comparisons=(("no_trade", "omitted"),)
        if incomplete
        else (
            (
                ("no_trade", "validated"),
                ("cash_only", "validated"),
                ("loss_first", "validated"),
                ("funded_no_gain", "validated"),
            )
            if request.sell_lot_ids is None
            else (
                ("no_trade", "validated"),
                ("loss_first" if request.sell_lot_ids else "cash_only", "validated"),
            )
        ),
        cash_only_legs=() if not incomplete and request.sell_lot_ids is None else None,
        loss_first_legs=() if not incomplete and request.sell_lot_ids != () else None,
        funded_no_gain_legs=() if not incomplete and request.sell_lot_ids is None else None,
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
    worker: SearchWorker = optimize_worker,
    validator: Validator | None = None,
    prepare: PreparationWorker | None = None,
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
    app = app_factory(
        engine=engine,
        broker=broker,
        seed_policy=True,
        phase_c_worker=worker,
        phase_c_validator=validator,
        phase_c_prepare=prepare,
    )
    client = TestClient(app, base_url="http://localhost")
    sync = client.post("/api/v1/portfolio/sync")
    assert sync.status_code == 200, sync.text
    activate_test_policy(client)
    return app, client


def _fresh(client: TestClient, *, trade_date: date = HISTORY_END) -> Response:
    return confirmed_basket(client, start_fresh(client, trade_date))


def _no_trade(request: OptimizerRequest, _report: StageReporter) -> OptimizerResult:
    return _candidate_result(request, "no_trade")


def _no_trade_missing_cash(request: OptimizerRequest, report: StageReporter) -> OptimizerResult:
    raw = _no_trade(request, report)
    return replace(
        raw,
        metadata=replace(
            raw.metadata,
            cash_only_legs=None,
            comparisons=tuple(row for row in raw.metadata.comparisons if row[0] != "cash_only"),
        ),
    )


def test_missing_cash_comparison_cannot_publish_no_improvement(
    app_factory: AppFactory,
    tmp_path: Path,
) -> None:
    app, client = _app(app_factory, tmp_path, "missing-cash.sqlite3", worker=_no_trade_missing_cash)
    try:
        with client:
            activity = client.get("/api/v1/activity").json()
            result = terminal_operation(client, start_fresh(client, HISTORY_END))
            assert result["status"] == "completed"
            assert result["outcome"] == "inconclusive"
            assert result["result_run_id"] is None
            assert result["basket_revision"] is None
            assert "scheduled_comparisons_incomplete" in result["details"]["warnings"]
            assert client.get("/api/v1/activity").json() == activity
            with app.state.runtime.session_factory() as session:
                assert session.scalar(select(func.count()).select_from(OptimizerRun)) == 0
    finally:
        app.state.runtime.engine.dispose()


def _incomplete_selection(request: OptimizerRequest, _report: StageReporter) -> OptimizerResult:
    return _candidate_result(
        request, "no_trade" if request.sell_lot_ids is None else "search_incomplete"
    )


def _controlled_worker(
    address: str, request: OptimizerRequest, report: StageReporter
) -> OptimizerResult:
    if request.inputs.proposed_trade_date == HISTORY_END:
        report("sizing")
        gate_worker(address, (os.getpid(), request.sell_lot_ids, request.mode))
    return _no_trade(request, report)


def _proposed_wash_basket(request: OptimizerRequest, _report: StageReporter) -> OptimizerResult:
    raw = _candidate_result(request, "ready")
    if request.sell_lot_ids is None:
        raw = replace(
            raw,
            metadata=replace(
                raw.metadata,
                cash_only_legs=None,
                comparisons=tuple(
                    (name, "rejected" if name == "cash_only" else state)
                    for name, state in raw.metadata.comparisons
                ),
            ),
        )
    return replace(
        raw,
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


def test_optimizer_http_persists_wash_notices_for_reopen_and_export(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, client = _app(
        app_factory,
        tmp_path,
        "optimizer-wash-review.sqlite3",
        worker=_proposed_wash_basket,
        lots=(
            lot(lot_id="synthetic-loss", shares=Decimal("0.5"), total_cost=Decimal(100)),
            lot(lot_id="synthetic-gain", shares=Decimal("0.5"), total_cost=Decimal(40)),
        ),
    )
    trade_date = HISTORY_END + timedelta(days=7)

    with client:
        activate_test_policy(client, replacement_ticker="ITOT")
        created = _fresh(client, trade_date=trade_date)
        assert created.status_code == 200, created.text
        basket = created.json()
        metrics = basket["optimizer_metrics"]
        review = metrics["allocation_review"]
        assert review["cash_only"] is None
        assert metrics["comparisons"]["cash_only"] == "rejected"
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

        failed = terminal_operation(client, start_selection(client, basket, [group["group_id"]]))
        assert failed["status"] == "failed"
        assert failed["reason"] == "optimizer_candidate_rejected"
        assert "protected_etf_lot:VTI:synthetic-gain" in failed["details"]["reasons"]
        wash_sales = client.get("/api/v1/wash-sales")
        assert wash_sales.status_code == 200, wash_sales.text
        (restriction,) = wash_sales.json()["proposed_restrictions"]
        assert restriction["ticker"] == "VTI"
        assert restriction["loss_sale_date"] == trade_date.isoformat()
        assert (
            restriction["next_eligible_purchase_date"]
            == (trade_date + timedelta(days=31)).isoformat()
        )
        complete = _fresh(client)
        assert complete.status_code == 200, complete.text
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
        exported = client.get(
            f"{path}/export?format=json", params={"basket_revision": basket["basket_revision"]}
        )
        exported_json = exported.json()
        assert exported_json["run"]["groups"] == basket["groups"]
        assert exported_json["metadata"]["optimizer_metrics"] == metrics
        assert exported_json["run"]["optimizer_metrics"] == metrics
        csv_export = client.get(
            f"{path}/export", params={"format": "csv", "basket_revision": basket["basket_revision"]}
        )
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
        created = _fresh(client)
        assert created.status_code == 200, created.text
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


def _truncated(request: OptimizerRequest, report: StageReporter) -> OptimizerResult:
    result = optimize_worker(request, report)
    assert result.status == "ready", result.metadata
    return replace(
        result,
        status="search_incomplete",
        metadata=replace(
            result.metadata,
            status="search_incomplete",
            warnings=(*result.metadata.warnings, "etf_harvest_variants_truncated"),
            comparisons=(*result.metadata.comparisons, ("synthetic_truncation", "omitted")),
        ),
    )


def test_optimizer_http_publishes_validated_incumbent_with_incomplete_search_evidence(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, client = _app(app_factory, tmp_path, "optimizer-incumbent.sqlite3", worker=_truncated)

    with client:
        activate_test_policy(
            client,
            allocation_weight="1",
            tax_weight="0",
            replacement_ticker="ITOT",
            allocation_targets=("100", "0"),
        )
        initial = _fresh(client)
        assert initial.status_code == 200, initial.text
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
        created = _fresh(client)
        assert created.status_code == 200, created.text
        run = created.json()
        (original,) = run["groups"]
        basket = run
        for _ in range(2):
            basket = confirmed_basket(client, start_selection(client, basket, [])).json()
            (buy,) = basket["consolidated_legs"]
            assert (buy["side"], buy["ticker"], buy["dependencies"]) == ("BUY", "VTI", [])
            assert basket["optimizer_metrics"]["allocation_review"]["cash_only"] is None
            assert [g["group_id"] for g in basket["groups"] if not g["selected"]] == [
                original["group_id"]
            ]

        restored = confirmed_basket(client, start_selection(client, basket, [original["group_id"]]))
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
    app, client = _app(
        app_factory,
        tmp_path,
        "optimizer-selection-incomplete.sqlite3",
        worker=_incomplete_selection,
    )
    with client:
        before = _fresh(client).json()
        failed = terminal_operation(client, start_selection(client, before, []))
        assert failed["status"] == "completed"
        assert failed["outcome"] == "inconclusive"
        assert failed["details"]["warnings"] == ["tax_region_search_incomplete_solver"]
        assert client.get(f"{RUNS}/{before['run_id']}/recommendations").json() == before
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
    app, client = _app(app_factory, tmp_path, "republished.sqlite3", worker=_no_trade)
    with client:
        _publish_weights(app, tmp_path)
        created = _fresh(client)
        assert created.status_code == 200, created.text
        path = f"/api/v1/optimizer/runs/{created.json()['run_id']}"
        saved = client.get(f"{path}/recommendations").json()
        _publish_weights(app, tmp_path)
        stale = terminal_operation(client, start_selection(client, saved, []))
        assert stale["status"] == "stale"
        assert stale["reason"] == "stale_optimizer_input"
        assert client.get(f"{path}/recommendations").json() == saved
    app.state.runtime.engine.dispose()


@pytest.mark.parametrize("changed_input", ["policy", "prices", "exposures", "generation"])
def test_optimizer_http_stale_initial_run_is_not_published(
    app_factory: AppFactory, tmp_path: Path, changed_input: str
) -> None:
    gate = ProcessGate[tuple[int, list[str] | None, str]](tmp_path / "optimizer.sock")
    app, client = _app(
        app_factory, tmp_path, "stale.sqlite3", worker=partial(_controlled_worker, gate.address)
    )
    try:
        with client:
            if changed_input == "exposures":
                _publish_weights(app, tmp_path)
            saved = _fresh(client, trade_date=HISTORY_END + timedelta(days=1)).json()
            started = client.post(
                RUNS, json={"request_id": str(uuid4()), "proposed_trade_date": str(HISTORY_END)}
            )
            assert started.status_code == 202
            gate.entered()
            factory = app.state.runtime.session_factory
            if changed_input == "exposures":
                _publish_weights(app, tmp_path)
            elif changed_input == "prices":
                reader, _, _ = adapter(
                    [response(quote_response(quote("VTI", timestamp=int(NOW.timestamp()))))],
                    session_factory=factory,
                    history_start_date=HISTORY_START,
                    history_end_date=HISTORY_END,
                )
                refresh_prices(factory, reader)
            else:
                with factory.begin() as session:
                    session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
                    if changed_input == "generation":
                        state = session.get(SyncState, 1)
                        assert state is not None
                        state.current_generation += 1
                    else:
                        policy = session.get(Policy, 1)
                        assert policy is not None
                        policy.save_token = str(uuid4())
            gate.release()
            operation = terminal_operation(client, started)
            assert operation["status"] == "stale"
            assert operation["reason"] == "stale_optimizer_input"
            assert operation["result_run_id"] is None
            assert client.get(f"{RUNS}/{saved['run_id']}/recommendations").json() == saved
            with factory() as session:
                assert session.scalar(select(func.count()).select_from(OptimizerRun)) == 1
    finally:
        app.state.runtime.engine.dispose()
        gate.close()


@pytest.mark.parametrize(
    "recent_acquisition", [False, True], ids=["eligible-lots", "wash-conflict"]
)
def test_optimizer_diagnostics_persist_privately_and_report_actual_mode_and_wash(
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
        created = _fresh(client)
        assert created.status_code == 200, created.text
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
                client.get(
                    f"/api/v1/optimizer/runs/{run_id}/export",
                    params={"format": fmt, "basket_revision": created.json()["basket_revision"]},
                )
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
            assert evidence["caps"] == {"sell_tickers": None, "sell_lots": None, "total_orders": 20}
            if recent_acquisition:
                assert blocks["count"] > 0
                assert any(
                    row["side"] == "SELL" and row["ticker"] == "VTI" for row in blocks["rows"]
                )
                assert reopened.json()["lots_sold_count"] == 0
            else:
                assert blocks["count"] == 0
                assert reopened.json()["lots_sold_count"] == 4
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
        created = _fresh(client)
        assert created.status_code == 200, created.text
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


def test_cancel_and_lost_response_reconnect_preserve_confirmed_basket(
    app_factory: AppFactory,
    tmp_path: Path,
) -> None:
    gate = ProcessGate[tuple[int, list[str] | None, str]](tmp_path / "optimizer.sock")
    app, client = _app(
        app_factory, tmp_path, "cancel.sqlite3", worker=partial(_controlled_worker, gate.address)
    )
    try:
        with client:
            prior = _fresh(client, trade_date=HISTORY_END + timedelta(days=1)).json()
            payload = {
                "request_id": str(uuid4()),
                "proposed_trade_date": str(HISTORY_END),
                "mode": "full_portfolio",
            }
            accepted = client.post(RUNS, json=payload)
            assert accepted.status_code == 202
            pid, lot_ids, mode = gate.entered()
            assert lot_ids is None
            assert mode == "full_portfolio"
            active = client.get(f"{OPERATIONS}/active").json()["operation"]
            assert active["operation_id"] == payload["request_id"]
            assert active["proposed_trade_date"] == str(HISTORY_END)
            assert client.post(RUNS, json=payload).json() == accepted.json()
            busy = client.post(RUNS, json={"request_id": str(uuid4())})
            assert busy.status_code == 409
            assert busy.json()["details"]["operation_id"] == payload["request_id"]
            cancel = f"{accepted.json()['status_url']}/cancel"
            assert client.post(cancel).json()["status"] == "stopping"
            assert client.post(cancel).json()["status"] in {"stopping", "cancelled"}
            cancelled = terminal_operation(client, accepted)
            assert cancelled["status"] == "cancelled"
            assert cancelled["result_run_id"] is None
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
            assert client.get(f"{RUNS}/{prior['run_id']}/recommendations").json() == prior
            assert client.post(cancel).json() == cancelled
            assert client.get(f"{OPERATIONS}/active").json()["operation"] is None
            assert _fresh(client, trade_date=HISTORY_END + timedelta(days=1)).is_success
    finally:
        app.state.runtime.engine.dispose()
        gate.close()


def test_selection_retry_after_commit_and_revision_guarded_reads(
    app_factory: AppFactory,
    tmp_path: Path,
) -> None:
    app, client = _app(app_factory, tmp_path, "revision.sqlite3", worker=_no_trade)
    try:
        with client:
            first = confirmed_basket(
                client,
                client.post(
                    RUNS,
                    json={
                        "request_id": str(uuid4()),
                        "mode": "full_portfolio",
                        "proposed_trade_date": str(HISTORY_END),
                    },
                ),
            ).json()
            run_path = f"{RUNS}/{first['run_id']}"
            payload: dict[str, object] = {
                "request_id": str(uuid4()),
                "selected_group_ids": [],
                "basket_revision": first["basket_revision"],
            }
            accepted = client.post(f"{run_path}/selection", json=payload)
            terminal = terminal_operation(client, accepted)
            assert terminal["result_run_id"] == first["run_id"]
            assert terminal["basket_revision"] == first["basket_revision"] + 1
            assert client.post(f"{run_path}/selection", json=payload).json() == accepted.json()
            assert client.post(f"{accepted.json()['status_url']}/cancel").json() == terminal
            conflict = client.post(
                f"{run_path}/selection", json={**payload, "selected_group_ids": ["different"]}
            )
            assert conflict.status_code == 409
            assert conflict.json()["code"] == "optimizer_request_conflict"
            stale = client.post(
                f"{run_path}/selection", json={**payload, "request_id": str(uuid4())}
            )
            assert stale.status_code == 409
            assert stale.json()["code"] == "stale_optimizer_basket"
            for path in ("recommendations", "export"):
                stale_read = client.get(
                    f"{run_path}/{path}", params={"basket_revision": first["basket_revision"]}
                )
                assert stale_read.status_code == 409
            saved = client.get(
                f"{run_path}/export", params={"basket_revision": terminal["basket_revision"]}
            ).json()
            assert (
                saved["metadata"]["basket_revision"]
                == saved["run"]["basket_revision"]
                == terminal["basket_revision"]
            )
            assert saved["metadata"]["mode"] == saved["run"]["mode"] == "full_portfolio"
            assert saved["run"]["batch_settings"] == {"mode": "full_portfolio", "order_limit": None}
            for key in (
                "proposed_trade_date",
                "input_fingerprint",
                "source_checksum",
                "policy_revision_id",
            ):
                assert saved["run"][key] == first[key]
    finally:
        app.state.runtime.engine.dispose()


def test_export_keeps_one_snapshot_when_selection_publishes_during_read(
    app_factory: AppFactory,
    tmp_path: Path,
) -> None:
    app, client = _app(app_factory, tmp_path, "export-snapshot.sqlite3")
    engine = app.state.runtime.engine
    reading, resume = Event(), Event()

    def pause_after_run_select(
        _connection: Connection,
        _cursor: object,
        statement: str,
        _params: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        if (
            not reading.is_set()
            and " from optimizer_run " in f" {' '.join(statement.lower().split())} "
        ):
            reading.set()
            resume.wait()

    try:
        with client:
            activate_test_policy(client, replacement_ticker="ITOT", allocation_targets=("100", "0"))
            original = _fresh(client).json()
            assert any(leg["side"] == "SELL" for leg in original["consolidated_legs"])
            path = f"{RUNS}/{original['run_id']}/export"
            event.listen(engine, "after_cursor_execute", pause_after_run_select)
            try:
                with ThreadPoolExecutor(max_workers=1) as executor:
                    exporting = executor.submit(
                        client.get,
                        path,
                        params={
                            "basket_revision": original["basket_revision"],
                        },
                    )
                    exporting.add_done_callback(lambda _: reading.set())
                    try:
                        reading.wait()
                        assert not exporting.done(), (
                            "export must load the guarded run before the write"
                        )
                        selected = confirmed_basket(
                            client, start_selection(client, original, [])
                        ).json()
                    finally:
                        resume.set()
                    response = exporting.result()
            finally:
                event.remove(engine, "after_cursor_execute", pause_after_run_select)
            assert selected["basket_revision"] == original["basket_revision"] + 1
            assert all(leg["side"] == "BUY" for leg in selected["consolidated_legs"])
            assert response.is_success
            assert response.json()["run"] == original
    finally:
        engine.dispose()


def test_activity_reset_fences_active_work_and_forgets_request_ids(
    app_factory: AppFactory,
    tmp_path: Path,
) -> None:
    gate = ProcessGate[tuple[int, list[str] | None, str]](tmp_path / "optimizer.sock")
    app, client = _app(
        app_factory, tmp_path, "reset.sqlite3", worker=partial(_controlled_worker, gate.address)
    )
    try:
        with client:
            prior = _fresh(client, trade_date=HISTORY_END + timedelta(days=1)).json()
            accepted = client.post(
                RUNS, json={"request_id": str(uuid4()), "proposed_trade_date": str(HISTORY_END)}
            )
            assert accepted.status_code == 202
            pid, _, _ = gate.entered()
            assert client.delete("/api/v1/activity").status_code == 204
            assert client.get(accepted.json()["status_url"]).status_code == 404
            assert client.get(f"{RUNS}/{prior['run_id']}/recommendations").status_code == 404
            assert client.get("/api/v1/activity").json()["total"] == 0
            assert client.get("/api/v1/portfolio").json()["status"] == "ready"
            # Start is rejected while reaping, or accepted only after that child is gone.
            while True:
                next_start = client.post(
                    RUNS,
                    json={
                        "request_id": str(uuid4()),
                        "proposed_trade_date": str(HISTORY_END + timedelta(days=1)),
                    },
                )
                if next_start.status_code == 202:
                    break
                assert next_start.json()["code"] == "optimizer_operation_busy"
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
            assert terminal_operation(client, next_start)["status"] == "completed"
            assert client.get(accepted.json()["status_url"]).status_code == 404
    finally:
        app.state.runtime.engine.dispose()
        gate.close()


def test_startup_marks_durable_unfinished_operation_interrupted(tmp_path: Path) -> None:
    from app.dependencies import AppOverrides
    from app.main import create_app

    engine = create_database_engine(f"sqlite:///{tmp_path / 'recovery.sqlite3'}")
    upgrade_database(engine)
    operation_id = str(uuid4())
    with make_session_factory(engine).begin() as session:
        session.add(
            OptimizerOperation(
                id=operation_id,
                request={"kind": "fresh"},
                status="active",
                stage="validating",
                mode="orders_20",
                proposed_trade_date=HISTORY_END,
                source_fingerprint="synthetic-frozen-source",
                correlation_id=str(uuid4()),
            )
        )
    try:
        with TestClient(
            create_app(AppOverrides(engine=engine)), base_url="http://localhost"
        ) as client:
            interrupted = client.get(f"{OPERATIONS}/{operation_id}").json()
            assert interrupted["status"] == "failed"
            assert interrupted["reason"] == "interrupted"
            assert interrupted["result_run_id"] is None
            assert client.get(f"{OPERATIONS}/active").json()["operation"] is None
            assert client.get("/api/v1/activity").json()["total"] == 0
    finally:
        engine.dispose()


def _pause_validation(
    address: str,
    inputs: FinancialInputs,
    legs: tuple[ConsolidatedLeg, ...],
    cash: tuple[ConsolidatedLeg, ...] | None,
    loss_first: tuple[ConsolidatedLeg, ...] | None,
    funded: tuple[ConsolidatedLeg, ...] | None,
    mode: OptimizerMode,
    sell_lot_ids: tuple[str, ...] | None,
) -> ReviewValidation:
    if inputs.proposed_trade_date == HISTORY_END:
        gate_worker(address, os.getpid())
    return validate_review(inputs, legs, cash, loss_first, funded, mode, sell_lot_ids)


def _pause_preparation(address: str, pin: Preparation, report: StageReporter) -> PreparationResult:
    if pin.trade_date == HISTORY_END:
        gate_worker(address, os.getpid())
    return prepare_operation(pin, report)


@pytest.mark.parametrize("shutdown", [False, True])
def test_owner_stops_independent_validation_without_publishing(
    app_factory: AppFactory,
    tmp_path: Path,
    shutdown: bool,
) -> None:
    gate = ProcessGate(tmp_path / "validate.sock")
    app, client = _app(
        app_factory,
        tmp_path,
        "validate.sqlite3",
        worker=_no_trade,
        validator=partial(_pause_validation, gate.address),
    )
    try:
        with client:
            confirmed = _fresh(client, trade_date=HISTORY_END + timedelta(days=1)).json()
            started = start_fresh(client, HISTORY_END)
            assert started.status_code == 202
            pid = gate.entered()
            assert client.get(started.json()["status_url"]).json()["stage"] == "validating"
            if not shutdown:
                with app.state.runtime.engine.connect() as writer:
                    writer.execution_options(sqlite_begin_mode="IMMEDIATE")
                    with writer.begin():
                        assert (
                            client.post(started.json()["status_url"] + "/cancel").json()["status"]
                            == "stopping"
                        )
                terminal = terminal_operation(client, started)
                assert terminal["status"] == "cancelled"
                assert terminal["result_run_id"] is None
                assert (
                    client.get(f"{RUNS}/{confirmed['run_id']}/recommendations").json() == confirmed
                )
                assert _fresh(client, trade_date=HISTORY_END + timedelta(days=1)).is_success
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        if shutdown:
            with client:
                terminal = client.get(started.json()["status_url"]).json()
                assert terminal["status"] == "failed"
                assert terminal["reason"] == "interrupted"
                assert terminal["result_run_id"] is None
                assert (
                    client.get(f"{RUNS}/{confirmed['run_id']}/recommendations").json() == confirmed
                )
                assert _fresh(client, trade_date=HISTORY_END + timedelta(days=1)).is_success
        with app.state.runtime.session_factory() as session:
            assert session.scalar(select(func.count()).select_from(OptimizerRun)) == 2
    finally:
        app.state.runtime.engine.dispose()
        gate.close()


def test_lost_post_can_be_cancelled_between_reservation_commit_and_installation(
    app_factory: AppFactory,
    tmp_path: Path,
) -> None:
    gate = ProcessGate(tmp_path / "admission.sock")
    app, client = _app(
        app_factory,
        tmp_path,
        "admission.sqlite3",
        worker=partial(_controlled_worker, gate.address),
    )
    request_id = uuid4()
    path = f"{OPERATIONS}/{request_id}"
    committed, release = Event(), Event()

    def before_commit(session: Session) -> None:
        if any(
            isinstance(row, OptimizerOperation) and row.id == str(request_id) for row in session.new
        ):
            session.info["test_reservation_commit"] = True

    def after_commit(session: Session) -> None:
        if session.info.pop("test_reservation_commit", False):
            committed.set()
            release.wait()

    async def lose_ack_and_reconnect() -> None:
        owner: OptimizerOperations = app.state.runtime.optimizer_operations
        start = asyncio.create_task(
            owner.start(
                OptimizerRunInput(request_id=request_id, proposed_trade_date=HISTORY_END),
                correlation_id="synthetic-lost-ack",
            )
        )
        await asyncio.to_thread(committed.wait)
        start.cancel()
        with pytest.raises(asyncio.CancelledError):
            await start
        assert owner.active() is None  # The row is durable, but the owner is not installed.
        observing, cancelling = asyncio.Event(), asyncio.Event()

        async def observe() -> OptimizerOperationResponse:
            observing.set()
            return await owner.status(str(request_id))

        async def cancel() -> OptimizerOperationResponse:
            cancelling.set()
            return await owner.cancel(str(request_id))

        status = asyncio.create_task(observe())
        stop = asyncio.create_task(cancel())
        try:
            await observing.wait()
            await cancelling.wait()
            assert not status.done()
            assert not stop.done()
        finally:
            release.set()
        assert (await stop).status in {"stopping", "cancelled"}
        assert (await status).operation_id == request_id

    event.listen(Session, "before_commit", before_commit)
    event.listen(Session, "after_commit", after_commit)
    try:
        with client:
            assert client.get(path).status_code == 404
            assert client.portal is not None
            client.portal.call(lose_ack_and_reconnect)
            settled = terminal_operation(client, Response(202, json={"status_url": path}))
            assert settled["status"] == "cancelled"
            assert settled["result_run_id"] is None
    finally:
        release.set()
        event.remove(Session, "before_commit", before_commit)
        event.remove(Session, "after_commit", after_commit)
        app.state.runtime.engine.dispose()
        gate.close()


def test_acceptance_precedes_preparation_and_blocks_another_database_owner(
    app_factory: AppFactory,
    tmp_path: Path,
) -> None:
    gate = ProcessGate(tmp_path / "prepare.sock")
    app, client = _app(
        app_factory,
        tmp_path,
        "prepare.sqlite3",
        worker=_no_trade,
        prepare=partial(_pause_preparation, gate.address),
    )
    try:
        with client:
            started = start_fresh(client, HISTORY_END)
            assert started.status_code == 202
            pid = gate.entered()
            path = started.json()["status_url"]
            assert client.get(path).json()["stage"] == "preparing"
            duplicate_backend = app_factory(
                database_url=f"sqlite:///{tmp_path / 'prepare.sqlite3'}"
            )
            with (
                pytest.raises(RuntimeError, match="Another backend already owns"),
                TestClient(duplicate_backend),
            ):
                pytest.fail("A second backend was admitted")
            assert client.get(path).json()["status"] == "active"
            assert client.post(f"{path}/cancel").json()["status"] == "stopping"
            assert terminal_operation(client, started)["status"] == "cancelled"
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
            assert client.get(f"{OPERATIONS}/active").json()["operation"] is None
    finally:
        app.state.runtime.engine.dispose()
        gate.close()


@pytest.mark.parametrize("winner", ["cancel", "commit", "rollback", "reset"])
def test_publication_boundary_atomicity(
    app_factory: AppFactory, tmp_path: Path, winner: str
) -> None:
    app, client = _app(app_factory, tmp_path, "publish.sqlite3", worker=_no_trade)
    reached = Event()
    release = Event()
    request_id = str(uuid4())

    def see_basket_writes(session: Session, _flush_context: object, _instances: object) -> None:
        if not any(
            isinstance(row, OptimizerOperation)
            and row.id == request_id
            and row.status == "completed"
            for row in session.dirty
        ):
            return
        if winner == "commit":
            session.info["test_optimizer_commit"] = True
        elif winner == "rollback":
            # The candidate writer's flushes already occurred in this transaction.
            raise RuntimeError("synthetic failure after basket writes")
        else:
            reached.set()
            release.wait()

    def see_committed_result(session: Session) -> None:
        if session.info.pop("test_optimizer_commit", False):
            reached.set()
            release.wait()

    event.listen(Session, "before_flush", see_basket_writes)
    event.listen(Session, "after_commit", see_committed_result)
    try:
        with client:
            prior = _fresh(client).json()
            run_path = f"{RUNS}/{prior['run_id']}"
            before_events = client.get("/api/v1/activity").json()["total"]
            started = client.post(
                f"{run_path}/selection",
                json={
                    "request_id": request_id,
                    "basket_revision": prior["basket_revision"],
                    "selected_group_ids": [],
                },
            )
            assert started.status_code == 202
            operation_path = started.json()["status_url"]
            if winner != "rollback":
                reached.wait()
            try:
                if winner == "reset":
                    with ThreadPoolExecutor(max_workers=1) as executor:
                        deleting = executor.submit(client.delete, "/api/v1/activity")
                        try:
                            while client.get(operation_path).json()["status"] != "stopping":
                                pass
                        finally:
                            release.set()
                        assert deleting.result().status_code == 204
                    assert client.get(operation_path).status_code == 404
                    assert client.get(f"{run_path}/recommendations").status_code == 404
                    assert client.get("/api/v1/activity").json()["total"] == 0
                    return
                if winner in ("commit", "cancel"):
                    assert client.post(operation_path + "/cancel").json()["status"] == (
                        "completed" if winner == "commit" else "stopping"
                    )
            finally:
                release.set()
            settled = terminal_operation(client, started)
            basket = client.get(f"{run_path}/recommendations").json()
            if winner == "commit":
                assert settled["status"] == "completed"
                assert settled["basket_revision"] == prior["basket_revision"] + 1
                assert basket["basket_revision"] == settled["basket_revision"]
                assert client.get("/api/v1/activity").json()["total"] == before_events + 1
            else:
                assert settled["status"] == ("cancelled" if winner == "cancel" else "failed")
                assert settled["result_run_id"] is None
                assert basket == prior
                assert client.get("/api/v1/activity").json()["total"] == before_events
            assert _fresh(client).is_success
    finally:
        release.set()
        event.remove(Session, "before_flush", see_basket_writes)
        event.remove(Session, "after_commit", see_committed_result)
        app.state.runtime.engine.dispose()


def _otherwise_valid_extra_sell(
    request: OptimizerRequest, report: StageReporter
) -> OptimizerResult:
    basket = _proposed_wash_basket(replace(request, sell_lot_ids=None), report)
    return replace(_candidate_result(request, "ready"), legs=basket.legs)


def test_owner_rejects_otherwise_valid_extra_sell_in_explicit_empty_selection(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, client = _app(
        app_factory,
        tmp_path,
        "extra-sell.sqlite3",
        worker=_otherwise_valid_extra_sell,
        lots=(
            lot(lot_id="synthetic-loss", shares=Decimal("0.5"), total_cost=Decimal(100)),
            lot(lot_id="synthetic-gain", shares=Decimal("0.5"), total_cost=Decimal(40)),
        ),
    )
    try:
        with client:
            activate_test_policy(client, replacement_ticker="ITOT")
            prior = _fresh(client).json()
            assert any(leg["side"] == "SELL" for leg in prior["consolidated_legs"])
            attempt = terminal_operation(client, start_selection(client, prior, []))
            assert attempt["status"] == "failed"
            assert attempt["reason"] == "optimizer_subset_rejected"
            assert attempt["details"]["selection_errors"] == ["sell_lot_ids_do_not_match_selection"]
            assert client.get(f"{RUNS}/{prior['run_id']}/recommendations").json() == prior
    finally:
        app.state.runtime.engine.dispose()


def _reported_infeasible(request: OptimizerRequest, _report: StageReporter) -> OptimizerResult:
    if request.sell_lot_ids is None:
        return _candidate_result(request, "no_trade")
    raw = _candidate_result(request, "infeasible")
    return replace(
        raw,
        metadata=replace(
            raw.metadata,
            tax_regions_considered=1,
            tax_regions_solved=1,
            solver_statuses=("OSQP:infeasible",),
            comparisons=(("screened_region", "omitted"),),
        ),
    )


def _candidate_with_evidence(
    scenario: str, request: OptimizerRequest, report: StageReporter
) -> OptimizerResult:
    if request.inputs.proposed_trade_date != HISTORY_END:
        return _no_trade(request, report)
    if scenario in {"infeasible", "ready", "no_trade"}:
        raw = (
            _no_trade(request, report)
            if scenario == "no_trade"
            else _proposed_wash_basket(request, report)
        )
        if scenario == "infeasible":
            return replace(
                raw, status="infeasible", metadata=replace(raw.metadata, status="infeasible")
            )
        return replace(
            raw, metadata=replace(raw.metadata, tax_regions_considered=2, tax_regions_solved=1)
        )
    raw = _candidate_result(request, "search_incomplete")
    return replace(
        raw,
        legs=_proposed_wash_basket(request, report).legs,
        metadata=replace(raw.metadata, comparisons=(("no_trade", "validated"),))
        if scenario == "missing_omission"
        else raw.metadata,
    )


@pytest.mark.parametrize(
    "scenario", ["infeasible", "ready", "no_trade", "missing_omission", "partial"]
)
def test_owner_requires_consistent_raw_candidate_evidence(
    app_factory: AppFactory,
    tmp_path: Path,
    scenario: str,
) -> None:
    app, client = _app(
        app_factory,
        tmp_path,
        "raw-evidence.sqlite3",
        worker=partial(_candidate_with_evidence, scenario),
        lots=(
            lot(lot_id="synthetic-loss", shares=Decimal("0.5"), total_cost=Decimal(100)),
            lot(lot_id="synthetic-gain", shares=Decimal("0.5"), total_cost=Decimal(40)),
        ),
    )
    try:
        with client:
            activate_test_policy(client, replacement_ticker="ITOT")
            prior = _fresh(client, trade_date=HISTORY_END + timedelta(days=1)).json()
            before_events = client.get("/api/v1/activity").json()["total"]
            result = terminal_operation(client, start_fresh(client, HISTORY_END))
            if scenario == "partial":
                assert result["status"] == "completed"
                assert result["outcome"] == "validated_with_omissions"
                assert result["basket_revision"] is not None
                assert client.get("/api/v1/activity").json()["total"] == before_events + 1
                return
            assert result["status"] == "failed"
            assert result["reason"] == "optimizer_core_contract_error"
            assert result["result_run_id"] is None
            assert result["basket_revision"] is None
            assert client.get(f"{RUNS}/{prior['run_id']}/recommendations").json() == prior
            assert client.get("/api/v1/activity").json()["total"] == before_events
            with app.state.runtime.session_factory() as session:
                assert session.scalar(select(func.count()).select_from(OptimizerRun)) == 1
    finally:
        app.state.runtime.engine.dispose()


def test_owner_treats_missing_scope_proof_as_inconclusive(
    app_factory: AppFactory,
    tmp_path: Path,
) -> None:
    app, client = _app(app_factory, tmp_path, "proof.sqlite3", worker=_reported_infeasible)
    try:
        with client:
            prior = _fresh(client).json()
            result = terminal_operation(client, start_selection(client, prior, []))
            assert result["status"] == "completed"
            assert result["outcome"] == "inconclusive"
            assert result["result_run_id"] is None
            assert client.get(f"{RUNS}/{prior['run_id']}/recommendations").json() == prior
    finally:
        app.state.runtime.engine.dispose()


def test_terminal_write_failure_keeps_a_reconcilable_owner(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    gate = ProcessGate(tmp_path / "failure.sock")
    app, client = _app(
        app_factory,
        tmp_path,
        "terminal.sqlite3",
        worker=_no_trade,
        validator=partial(_pause_validation, gate.address),
    )
    engine = app.state.runtime.engine
    attempts = 0

    def fail_once(
        _conn: Connection,
        _cursor: object,
        statement: str,
        parameters: tuple[object, ...],
        _context: object,
        _executemany: bool,
    ) -> None:
        nonlocal attempts
        if statement.startswith("UPDATE optimizer_operation SET"):
            attempts += 1
            if attempts == 1:
                raise OperationalError(
                    statement, parameters, RuntimeError("synthetic failed terminal write")
                )

    try:
        with client:
            started = start_fresh(client, HISTORY_END)
            assert started.status_code == 202
            pid = gate.entered()
            event.listen(engine, "before_cursor_execute", fail_once)
            try:
                assert (
                    client.post(started.json()["status_url"] + "/cancel").json()["status"]
                    == "stopping"
                )
                terminal = terminal_operation(client, started)
                assert terminal["status"] == "cancelled"
                assert terminal["result_run_id"] is None
                assert attempts == 1
                with pytest.raises(ProcessLookupError):
                    os.kill(pid, 0)
                assert _fresh(client, trade_date=HISTORY_END + timedelta(days=1)).is_success
                assert attempts >= 2
                assert client.get(started.json()["status_url"]).json() == terminal
            finally:
                event.remove(engine, "before_cursor_execute", fail_once)
    finally:
        engine.dispose()
        gate.close()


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
            failed_run = client.post(RUNS, json={"request_id": str(uuid4())})
            assert failed_run.status_code == 503
            assert failed_run.json()["code"] == "optimizer_starts_unavailable"
            assert client.get(f"{OPERATIONS}/active").json() == {
                "starts_available": False,
                "operation": None,
            }
            selection = client.post(
                f"{RUNS}/not-a-run/selection",
                json={
                    "request_id": str(uuid4()),
                    "basket_revision": 1,
                    "selected_group_ids": [],
                },
            )
            assert selection.status_code == 503
        with app.state.runtime.session_factory() as session:
            assert session.get(Account, 1) is None
            assert session.scalar(select(Policy.id).limit(1)) is None
    finally:
        app.state.runtime.engine.dispose()
