from __future__ import annotations

import asyncio
import csv
import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta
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
from app.db.models import (
    Account,
    BrokerTransaction,
    ManagedTransition,
    OptimizerOperation,
    OptimizerRun,
    Policy,
    RecommendationLeg,
    RecommendationSelectedLot,
    SyncState,
)
from app.db.session import create_database_engine, make_session_factory
from app.domain.financial_inputs import FinancialInputs
from app.domain.portfolio_accounting import ConsolidatedLeg, LotAllocation
from app.domain.trade_dates import current_eastern_trade_date
from app.domain.transition import LOCKED_POLICY_FIELDS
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
from app.services.sync import refresh_prices, sync_portfolio
from tests.etrade_snapshot_support import (
    BALANCE_AS_OF_MS,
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
    sync_result,
    terminal_operation,
)
from tests.optimizer_process_gate import ProcessGate, gate_worker
from tests.policy_fixture import activate_test_policy
from tests.published_plan_support import TRANSITION, PlanTemplates
from tests.published_plan_support import open_transition as _open_transition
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
    holding_shares: Decimal = Decimal(1),
    snapshot_at: datetime | None = None,
    worker: SearchWorker = optimize_worker,
    validator: Validator | None = None,
    prepare: PreparationWorker | None = None,
) -> tuple[FastAPI, TestClient]:
    engine = create_database_engine(f"sqlite:///{tmp_path / name}")
    upgrade_database(engine)
    clock = snapshot_at or NOW
    history_end = clock.date()
    broker, _, _ = adapter(
        [
            *http_responses(
                position_rows=(position(holding, shares=holding_shares),),
                lot_rows=lots,
                transaction_rows=transactions,
                balance_source=int(clock.timestamp()) * 1000 if snapshot_at else BALANCE_AS_OF_MS,
            ),
            response(
                quote_response(
                    quote("ITOT", timestamp=int(clock.timestamp())),
                    quote("VTI", timestamp=int(clock.timestamp()), last=Decimal("100.25")),
                    *(
                        [quote(holding, timestamp=int(clock.timestamp()), last=Decimal("100.25"))]
                        if holding != "VTI"
                        else []
                    ),
                )
            ),
        ],
        session_factory=make_session_factory(engine),
        history_start_date=history_end - (HISTORY_END - HISTORY_START),
        history_end_date=history_end,
        clock=lambda: clock,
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
    sync_portfolio(app.state.runtime.session_factory, broker, correlation_id="setup")
    activate_test_policy(client)
    return app, client


def _fresh(client: TestClient, *, trade_date: date = HISTORY_END) -> Response:
    return confirmed_basket(client, start_fresh(client, trade_date))


def test_transition_lifecycle_locks_policy_without_mutating_saved_facts(
    app_factory: AppFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, client = _app(app_factory, tmp_path, "transition-lifecycle.sqlite3")
    try:
        with client:
            first = client.get(TRANSITION).json()
            assert (first["status"], first["revision"]) == ("not_started", 0)
            prior = client.get("/api/v1/policy")
            facts = prior.json()["policy"]["settings"]
            changed = prior.json()["policy"]
            changed["settings"].update(
                ytd_realized_st_usd="123",
                lt_loss_carryforward_usd="2",
                short_term_tax_rate="0.31",
                target_retained_net_loss_usd="4000",
            )
            wrong_year = client.post(
                f"{TRANSITION}/start",
                json={
                    "expected_revision": 0,
                    "reviewed_policy_save_token": prior.headers["ETag"].strip('"'),
                    "reviewed_tax_year": current_eastern_trade_date().year - 1,
                },
            )
            assert wrong_year.status_code == 409
            response = _open_transition(client)
            assert response.status_code == 200, response.text
            opened = response.json()
            assert opened["tax_facts_locked"]
            assert (
                opened["provisional"]["budget"]["opening"]["tax"]["ytd_realized_st_usd"]
                == facts["ytd_realized_st_usd"]
            )
            assert _open_transition(client, opened["revision"]).status_code == 409
            paused = client.post(
                f"{TRANSITION}/lifecycle/pause", json={"expected_revision": opened["revision"]}
            ).json()
            assert paused["status"] == "paused"
            assert (
                client.put("/api/v1/policy", json=changed).json()["code"]
                == "transition_tax_facts_locked"
            )
            assert client.get("/api/v1/policy").json() == prior.json()
            activate_test_policy(
                client,
                candidate_ticker="ITOT",
                replacement_ticker="VTI",
                allocation_targets=("80", "20"),
            )
            assert client.get("/api/v1/policy").json()["policy"]["sleeves"][0]["etfs"] == [
                "ITOT",
                "VTI",
            ]
            assert (
                client.post(
                    f"{TRANSITION}/lifecycle/finish", json={"expected_revision": opened["revision"]}
                ).json()["code"]
                == "stale_transition_revision"
            )
            resumed = client.post(
                f"{TRANSITION}/lifecycle/resume", json={"expected_revision": paused["revision"]}
            ).json()
            assert resumed["provisional"] == opened["provisional"]
            wrong_trade_year = current_eastern_trade_date().replace(
                month=1, day=1, year=current_eastern_trade_date().year + 1
            )
            blocked = start_fresh(client, wrong_trade_year)
            assert blocked.status_code == 409
            assert blocked.json()["details"]["reason"] == "tax_year_changed"
            with monkeypatch.context() as clock:
                clock.setattr(
                    "app.services.managed_transition.current_eastern_trade_date",
                    lambda: wrong_trade_year,
                )
                rollover = client.get(TRANSITION).json()
                assert rollover["planning_block_reason"] == "tax_year_changed"
                assert rollover["tax_facts_locked"]
                assert rollover["revision"] == resumed["revision"]
                assert (
                    start_fresh(client, current_eastern_trade_date()).json()["details"]["reason"]
                    == "tax_year_changed"
                )
            finished = client.post(
                f"{TRANSITION}/lifecycle/finish", json={"expected_revision": resumed["revision"]}
            ).json()
            assert finished["status"] == "finished"
            assert not finished["tax_facts_locked"]
            assert client.put("/api/v1/policy", json=changed).status_code == 200
            restarted = _open_transition(client, finished["revision"]).json()
            assert (
                restarted["provisional"]["budget"]["transition_id"]
                != opened["provisional"]["budget"]["transition_id"]
            )
            assert (
                restarted["provisional"]["budget"]["opening"]["tax"]["ytd_realized_st_usd"] == "123"
            )
    finally:
        app.state.runtime.engine.dispose()


def test_frozen_transition_budget_survives_planning_pause_sync_and_activity_reset(
    app_factory: AppFactory,
    tmp_path: Path,
) -> None:
    prior_buy = transaction(ticker="VTI", trade_date=HISTORY_END - timedelta(days=7))
    app, client = _app(app_factory, tmp_path, "provisional.sqlite3", transactions=(prior_buy,))
    sessions = app.state.runtime.session_factory
    actual_policy = client.get("/api/v1/policy").json()["policy"]["settings"]
    try:
        # Seed the counted estimates as opening test data; D3 has no usage-write API.
        with sessions.begin() as session:
            session.add(
                ManagedTransition(
                    account_id=1,
                    transition_id=str(uuid4()),
                    revision=5,
                    status="active",
                    tax_year=current_eastern_trade_date().year,
                    started_at=NOW,
                    updated_at=NOW,
                    opening={
                        "tax": {
                            **{field: actual_policy[field] for field in LOCKED_POLICY_FIELDS},
                            "ordinary_deduction_usd": "3000",
                            "retained_loss_discount": "0.5",
                        },
                        "gain_budget_usd": "100",
                        "max_incremental_tax_cost_usd": "100",
                        "source_generation": 1,
                        "direct_stock_value_usd": "0",
                    },
                    counted={
                        "gross_gain_usd": "1/3",
                        "realized_st_usd": "-1/3",
                        "realized_lt_usd": "1/6",
                    },
                )
            )
        with client:
            before = client.get(TRANSITION).json()
            assert before["provisional"]["remaining_gain_budget_usd"] == "299/3"
            assert before["provisional"]["counted_cumulative_tax_usd"] == "-1/20"
            for mode in ("orders_20", "full_portfolio"):
                planned = confirmed_basket(
                    client, client.post(RUNS, json={"request_id": str(uuid4()), "mode": mode})
                )
                assert planned.status_code == 200, planned.text
                basket = planned.json()
                assert (
                    basket["orders_count"] > 0
                )  # Publishing a nonempty basket still counts nothing.
                context = basket["frozen_display_context"]
                assert context["transition_revision"] == before["revision"]
                assert context["provisional_transition"] == before["provisional"]
                assert client.get(TRANSITION).json() == before
            selected = confirmed_basket(client, start_selection(client, basket, []))
            assert selected.status_code == 200, selected.text
            basket = selected.json()
            pause = client.post(
                f"{TRANSITION}/lifecycle/pause", json={"expected_revision": before["revision"]}
            ).json()
            stale = start_selection(client, basket, [])
            assert stale.status_code == 409
            assert stale.json()["code"] == "stale_optimizer_input"
            path = f"{RUNS}/{basket['run_id']}/export?basket_revision={basket['basket_revision']}"
            assert client.get(path).json()["run"] == basket
            csv_export = list(csv.DictReader(io.StringIO(client.get(f"{path}&format=csv").text)))
            assert (
                json.loads(csv_export[0]["frozen_display_context_json"])
                == basket["frozen_display_context"]
            )
        with client:
            assert client.get(TRANSITION).json() == pause
            resumed = client.post(
                f"{TRANSITION}/lifecycle/resume", json={"expected_revision": pause["revision"]}
            ).json()
            reader, _, _ = adapter(
                [
                    *http_responses(
                        position_rows=(position("VTI"),), transaction_rows=(prior_buy,)
                    ),
                    response(
                        quote_response(
                            quote("VTI", timestamp=int(NOW.timestamp()), last=Decimal("100.25")),
                        )
                    ),
                ],
                session_factory=sessions,
                history_start_date=HISTORY_START,
                history_end_date=HISTORY_END,
            )
            app.state.runtime.broker = reader
            sync_result(client)
            assert client.delete("/api/v1/activity").status_code == 204
            assert client.get(TRANSITION).json() == resumed
            assert resumed["provisional"] == before["provisional"]
            assert client.get("/api/v1/policy").json()["policy"]["settings"] == actual_policy
            with sessions() as session:
                assert session.scalar(select(func.count()).select_from(BrokerTransaction)) == 1
            finished = client.post(
                f"{TRANSITION}/lifecycle/finish", json={"expected_revision": resumed["revision"]}
            ).json()
            assert finished["provisional"] == before["provisional"]
            new = _open_transition(client, finished["revision"]).json()
            assert new["provisional"]["remaining_gain_budget_usd"] == "100"
            assert new["provisional"]["counted_cumulative_tax_usd"] == "0"
    finally:
        app.state.runtime.engine.dispose()


def _mixed_partial_stock_basket(
    request: OptimizerRequest, _report: StageReporter
) -> OptimizerResult:
    raw = _candidate_result(request, "ready")
    return replace(
        raw,
        legs=(
            ConsolidatedLeg(
                "sell:AAPL",
                "SELL",
                "AAPL",
                Decimal(11),
                Decimal("100.25"),
                (LotAllocation("gain-lt", Decimal(10)), LotAllocation("loss-st", Decimal(1))),
                group_ids=("stock:AAPL",),
            ),
            ConsolidatedLeg(
                "buy:ITOT",
                "BUY",
                "ITOT",
                Decimal("110.06"),
                Decimal("10.02"),
                depends_on_leg_ids=("sell:AAPL",),
                sequence=1,
                group_ids=("stock:AAPL",),
            ),
        ),
    )


def _mixed_estimate_app(
    app_factory: AppFactory,
    tmp_path: Path,
    *,
    worker: SearchWorker = _mixed_partial_stock_basket,
) -> tuple[FastAPI, TestClient, datetime]:
    clock = NOW.replace(year=current_eastern_trade_date().year, month=1, day=1, hour=5)
    app, client = _app(
        app_factory,
        tmp_path,
        "transition-preview.sqlite3",
        holding="AAPL",
        holding_shares=Decimal(24),
        snapshot_at=clock,
        worker=worker,
        lots=(
            lot(
                lot_id="gain-lt",
                shares=Decimal(12),
                total_cost=Decimal(1202),
                acquired_ms=int((clock - timedelta(days=540)).timestamp()) * 1000,
            ),
            lot(
                lot_id="loss-st",
                shares=Decimal(12),
                total_cost=Decimal(1210),
                acquired_ms=int((clock - timedelta(days=180)).timestamp()) * 1000,
            ),
        ),
    )
    activate_test_policy(client, candidate_ticker="ITOT", replacement_ticker="VTI")
    policy = client.get("/api/v1/policy").json()["policy"]
    policy["settings"].update(stock_exit="full", ytd_realized_st_usd="-2999.9")
    assert client.put("/api/v1/policy", json=policy).status_code == 200
    return app, client, clock


def test_transition_estimate_uses_whole_exact_basket_after_price_refresh_and_sync(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, client, clock = _mixed_estimate_app(app_factory, tmp_path)
    sessions = app.state.runtime.session_factory
    with client:
        policy = client.get("/api/v1/policy").json()["policy"]
        # Seed prior estimates to isolate the read-only preview calculation.
        with sessions.begin() as session:
            session.add(
                ManagedTransition(
                    account_id=1,
                    transition_id=str(uuid4()),
                    revision=5,
                    status="active",
                    tax_year=clock.year,
                    started_at=clock,
                    updated_at=clock,
                    opening={
                        "tax": {
                            **{field: policy["settings"][field] for field in LOCKED_POLICY_FIELDS},
                            "ordinary_deduction_usd": "3000",
                            "retained_loss_discount": "0.5",
                        },
                        "gain_budget_usd": "2",
                        "max_incremental_tax_cost_usd": "1",
                        "source_generation": 1,
                        "direct_stock_value_usd": "2406",
                    },
                    counted={
                        "gross_gain_usd": "1/3",
                        "realized_st_usd": "-1/3",
                        "realized_lt_usd": "1/6",
                    },
                )
            )
        opened = client.get(TRANSITION).json()
        planned = _fresh(client, trade_date=clock.date())
        assert planned.status_code == 200, planned.text
        basket = planned.json()
        payload = {
            "run_id": basket["run_id"],
            "basket_revision": basket["basket_revision"],
            "transition_id": opened["provisional"]["budget"]["transition_id"],
            "expected_transition_revision": opened["revision"],
        }
        preview_path = f"{TRANSITION}/estimate-preview"
        preview = client.post(preview_path, json=payload)
        assert preview.status_code == 200, preview.text
        estimate = preview.json()
        assert estimate["order_count"] == 2
        assert estimate["fits_current_limits"] is True
        assert [
            (
                row["broker_lot_id"],
                row["shares"],
                row["term"],
                row["unit_price_usd"],
                row["allocated_basis_usd"],
                row["realized_pl_usd"],
                row["positive_gain_usd"],
            )
            for row in estimate["sell_lots"]
        ] == [
            ("gain-lt", "10", "LT", "401/4", "3005/3", "5/6", "5/6"),
            ("loss-st", "1", "ST", "401/4", "605/6", "-7/12", "0"),
        ]
        assert estimate["proposed"] == {
            "gross_gain_usd": "5/6",
            "realized_st_usd": "-7/12",
            "realized_lt_usd": "5/6",
        }
        before, after = estimate["before"], estimate["projected_after"]
        assert before == opened["provisional"]
        assert after["budget"]["counted"] == {
            "gross_gain_usd": "7/6",
            "realized_st_usd": "-11/12",
            "realized_lt_usd": "1",
        }
        assert (before["remaining_gain_budget_usd"], after["remaining_gain_budget_usd"]) == (
            "5/3",
            "5/6",
        )
        assert before["counted_cumulative_tax_usd"] == "-3/100"
        assert estimate["incremental_tax_cost_usd"] == "11/200"
        assert after["counted_cumulative_tax_usd"] == "1/40"
        assert (before["remaining_cumulative_tax_usd"], after["remaining_cumulative_tax_usd"]) == (
            "103/100",
            "39/40",
        )

        failed_reader, _, _ = adapter([response({}, status=500)], session_factory=sessions)
        app.state.runtime.broker = failed_reader
        sync_result(client, failed=True)
        assert client.post(preview_path, json=payload).json() == estimate
        changed_quote = quote("AAPL", timestamp=int(clock.timestamp()), last=Decimal("250.00"))
        reader, transport, _ = adapter(
            [response(quote_response(changed_quote))], session_factory=sessions
        )
        app.state.runtime.broker = reader
        assert client.post("/api/v1/portfolio/refresh-prices").status_code == 200
        quote_calls = len(transport.calls)
        assert client.post(preview_path, json=payload).json() == estimate
        assert len(transport.calls) == quote_calls

        # The new publication replaces the original lots; no lookup or trade inference is needed.
        reader, transport, _ = adapter(
            [
                *http_responses(
                    position_rows=(position("AAPL"),), balance_source=int(clock.timestamp()) * 1000
                ),
                response(
                    quote_response(
                        changed_quote,
                        quote("ITOT", timestamp=int(clock.timestamp())),
                        quote("VTI", timestamp=int(clock.timestamp())),
                    )
                ),
            ],
            session_factory=sessions,
            history_start_date=clock.date() - (HISTORY_END - HISTORY_START),
            history_end_date=clock.date(),
            clock=lambda: clock,
        )
        app.state.runtime.broker = reader
        sync_result(client)
        calls_after_sync = len(transport.calls)
        activity_after_sync = client.get("/api/v1/activity").json()
        assert client.post(preview_path, json=payload).json() == estimate
        assert len(transport.calls) == calls_after_sync
        assert client.get(TRANSITION).json() == opened
        assert client.get("/api/v1/activity").json() == activity_after_sync
        assert client.get("/api/v1/policy").json()["policy"] == policy
        assert start_selection(client, basket, []).json()["code"] == "stale_run_source"
        assert (
            client.get(
                f"{RUNS}/{basket['run_id']}/export?basket_revision={basket['basket_revision']}"
            ).json()["run"]
            == basket
        )

        # A policy edit does not reprice the evidence or consume anything; current caps are independent.
        policy["settings"].update(gain_budget_usd="0", max_incremental_tax_cost_usd="0.04")
        assert client.put("/api/v1/policy", json=policy).status_code == 200
        tightened = client.post(preview_path, json=payload).json()
        assert tightened["sell_lots"] == estimate["sell_lots"]
        assert tightened["before"]["effective_gain_cap_usd"] == "0"
        assert tightened["before"]["remaining_gain_budget_usd"] == "0"
        assert tightened["projected_after"]["remaining_cumulative_tax_usd"] == "3/200"
        assert tightened["fits_current_limits"] is False
    app.state.runtime.engine.dispose()


def _advance_preview_input(client: TestClient, trade_date: date) -> dict[str, object]:
    started = _open_transition(client)
    assert started.is_success, started.text
    opened = started.json()
    planned = _fresh(client, trade_date=trade_date)
    assert planned.is_success, planned.text
    basket = planned.json()
    return {
        "run_id": basket["run_id"],
        "basket_revision": basket["basket_revision"],
        "transition_id": opened["provisional"]["budget"]["transition_id"],
        "expected_transition_revision": opened["revision"],
    }


def _sync_for_advance(app: FastAPI, client: TestClient, clock: datetime) -> None:
    timestamp = int(clock.timestamp())
    app.state.runtime.broker, _, _ = adapter(
        [
            *http_responses(
                position_rows=(position("AAPL", shares=Decimal(12)),),
                lot_rows=(
                    lot(
                        lot_id="gain-next",
                        shares=Decimal(12),
                        total_cost=Decimal(1202),
                        acquired_ms=int((clock - timedelta(days=540)).timestamp()) * 1000,
                    ),
                ),
                balance_source=timestamp * 1000,
            ),
            response(
                quote_response(
                    quote("AAPL", timestamp=timestamp, last=Decimal("100.25")),
                    quote("ITOT", timestamp=timestamp),
                    quote("VTI", timestamp=timestamp),
                )
            ),
        ],
        session_factory=app.state.runtime.session_factory,
        history_start_date=clock.date() - (HISTORY_END - HISTORY_START),
        history_end_date=clock.date(),
        clock=lambda: clock,
    )
    sync_result(client)


def test_transition_confirmation_without_sync_requires_current_review_and_is_atomic(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app, client, clock = _mixed_estimate_app(app_factory, tmp_path)
    engine = app.state.runtime.engine
    path = f"{TRANSITION}/estimate-confirmation"
    preview_path = f"{TRANSITION}/estimate-preview"

    def fail_advance_write(
        _conn: Connection,
        _cursor: object,
        statement: str,
        parameters: tuple[object, ...],
        _context: object,
        _executemany: bool,
    ) -> None:
        if statement.startswith("UPDATE managed_transition SET"):
            raise OperationalError(
                statement, parameters, RuntimeError("synthetic failed advance write")
            )

    try:
        with client:
            preview_input = _advance_preview_input(client, clock.date())
            preview = client.post(preview_path, json=preview_input).json()
            prior = client.get(TRANSITION).json()
            payload = {
                **preview_input,
                "reviewed_policy_save_token": preview["policy_save_token"],
            }
            assert client.get(TRANSITION).json() == prior
            assert (
                client.post(path, json={**payload, "transition_id": str(uuid4())}).status_code
                == 409
            )
            assert client.post(path, json={**payload, "basket_revision": 2}).status_code == 409
            assert client.post(path, json={**payload, "gross_gain_usd": "0"}).status_code == 422

            policy = client.get("/api/v1/policy").json()["policy"]
            policy["settings"].update(gain_budget_usd="0", max_incremental_tax_cost_usd="0")
            assert client.put("/api/v1/policy", json=policy).is_success
            assert (
                client.post(path, json=payload).json()["code"] == "stale_transition_estimate_policy"
            )
            reviewed = client.post(preview_path, json=preview_input).json()
            payload["reviewed_policy_save_token"] = reviewed["policy_save_token"]
            prior = client.get(TRANSITION).json()
            activity = client.get("/api/v1/activity").json()
            event.listen(engine, "after_cursor_execute", fail_advance_write)
            try:
                with pytest.raises(OperationalError, match="synthetic failed advance write"):
                    client.post(path, json=payload)
            finally:
                event.remove(engine, "after_cursor_execute", fail_advance_write)
            assert client.get(TRANSITION).json() == prior
            assert client.get("/api/v1/activity").json() == activity

            counted = client.post(path, json=payload)
            assert counted.is_success, counted.text
            assert counted.json() == {
                "transition_revision": prior["revision"] + 1,
                "provisional": reviewed["projected_after"],
                "counted_basket_fits_current_limits": False,
            }
            assert counted.json()["provisional"]["budget"]["counted"] == {
                "gross_gain_usd": "5/6",
                "realized_st_usd": "-7/12",
                "realized_lt_usd": "5/6",
            }
    finally:
        engine.dispose()


def _advance_race_worker(
    gate_address: str, request: OptimizerRequest, report: StageReporter
) -> OptimizerResult:
    if request.inputs.source_generation == 1:
        return _mixed_partial_stock_basket(request, report)
    result = optimize_worker(request, report)
    if request.mode == "full_portfolio" and request.inputs.transition_revision == 1:
        gate_worker(gate_address, None)
    return result


def test_transition_confirmation_counts_once_and_fences_real_planning(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    gate = ProcessGate[None](tmp_path / "advance.sock")
    app, client, clock = _mixed_estimate_app(
        app_factory, tmp_path, worker=partial(_advance_race_worker, gate.address)
    )
    path = f"{TRANSITION}/estimate-confirmation"
    try:
        with client:
            policy = client.get("/api/v1/policy").json()["policy"]
            policy["settings"]["gain_budget_usd"] = "1.5"
            assert client.put("/api/v1/policy", json=policy).is_success
            preview_input = _advance_preview_input(client, clock.date())
            _sync_for_advance(app, client, clock)
            estimate = client.post(f"{TRANSITION}/estimate-preview", json=preview_input).json()
            payload = {
                **preview_input,
                "reviewed_policy_save_token": estimate["policy_save_token"],
            }

            uncharged = _fresh(client, trade_date=clock.date())
            assert uncharged.is_success, uncharged.text
            assert [
                lot["broker_lot_id"]
                for leg in uncharged.json()["consolidated_legs"]
                for lot in leg["selected_lots"]
            ] == ["gain-next"]
            run_id = preview_input["run_id"]
            revision = preview_input["basket_revision"]
            export = f"{RUNS}/{run_id}/export?basket_revision={revision}"
            reviewed_basket = client.get(export).json()["run"]
            portfolio, lots, wash = (
                client.get(f"/api/v1/{endpoint}").json()
                for endpoint in ("portfolio", "lots", "wash-sales")
            )
            activity_total = client.get("/api/v1/activity").json()["total"]
            pending = client.post(
                RUNS,
                json={
                    "request_id": str(uuid4()),
                    "mode": "full_portfolio",
                    "proposed_trade_date": str(clock.date()),
                },
            )
            assert pending.status_code == 202, pending.text
            gate.entered()
            try:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    replies = [pool.submit(client.post, path, json=payload) for _ in range(2)]
                    winner, stale = sorted(
                        (reply.result() for reply in replies), key=lambda r: r.status_code
                    )
                assert winner.is_success, winner.text
                assert stale.status_code == 409
                assert stale.json()["code"] == "stale_transition_revision"
                assert winner.json()["provisional"] == estimate["projected_after"]
                assert winner.json()["counted_basket_fits_current_limits"] is True
            finally:
                gate.release()
            terminal = terminal_operation(client, pending)
            assert terminal["status"] == "stale"
            assert terminal["result_run_id"] is None
            assert client.get("/api/v1/activity").json()["total"] == activity_total + 1
            assert (
                start_selection(client, uncharged.json(), []).json()["code"]
                == "stale_optimizer_input"
            )
            rebound = client.post(
                path,
                json={
                    **payload,
                    "expected_transition_revision": winner.json()["transition_revision"],
                },
            )
            assert rebound.status_code == 409
            assert rebound.json()["code"] == "invalid_transition_estimate_evidence"
            assert client.get(export).json()["run"] == reviewed_basket
            assert (
                client.get(f"{RUNS}/{run_id}/recommendations?basket_revision={revision}").json()
                == reviewed_basket
            )
            assert client.get("/api/v1/policy").json()["policy"] == policy
            assert client.get("/api/v1/portfolio").json() == portfolio
            assert client.get("/api/v1/lots").json() == lots
            assert client.get("/api/v1/wash-sales").json() == wash

            planned = _fresh(client, trade_date=clock.date())
            assert planned.is_success, planned.text
            assert planned.json()["lots_sold_count"] == 0
            context = planned.json()["frozen_display_context"]
            assert context["transition_revision"] == winner.json()["transition_revision"]
            assert context["provisional_transition"]["remaining_gain_budget_usd"] == "2/3"
            assert context["provisional_transition"] == winner.json()["provisional"]
            persisted = client.get(TRANSITION).json()
            assert client.delete("/api/v1/activity").status_code == 204
            assert client.get(export).status_code == 404
    finally:
        app.state.runtime.engine.dispose()
        gate.close()

    restarted_app = app_factory(database_url=f"sqlite:///{tmp_path / 'transition-preview.sqlite3'}")
    with TestClient(restarted_app, base_url="http://localhost") as restarted:
        assert restarted.post(path, json=payload).json()["code"] == "stale_transition_revision"
        assert restarted.get(TRANSITION).json() == persisted


def test_transition_estimate_guards_basket_and_transition_revisions(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    recent_buy = transaction(ticker="VTI", trade_date=HISTORY_END - timedelta(days=7))
    app, client = _app(
        app_factory, tmp_path, "estimate-revisions.sqlite3", transactions=(recent_buy,)
    )
    with client:
        policy = client.get("/api/v1/policy").json()["policy"]
        policy["settings"].update(
            short_term_tax_rate=None,
            long_term_tax_rate=None,
            gain_budget_usd="0",
            max_incremental_tax_cost_usd=None,
        )
        assert client.put("/api/v1/policy", json=policy).status_code == 200
        standalone = confirmed_basket(
            client, client.post(RUNS, json={"request_id": str(uuid4())})
        ).json()
        opened = _open_transition(client).json()
        basket = confirmed_basket(
            client, client.post(RUNS, json={"request_id": str(uuid4())})
        ).json()
        assert basket["orders_count"] > 0
        path = f"{TRANSITION}/estimate-preview"
        payload = {
            "run_id": basket["run_id"],
            "basket_revision": basket["basket_revision"],
            "transition_id": opened["provisional"]["budget"]["transition_id"],
            "expected_transition_revision": opened["revision"],
        }
        unavailable_tax = client.post(path, json=payload)
        assert unavailable_tax.status_code == 200, unavailable_tax.text
        estimate = unavailable_tax.json()
        assert estimate["sell_lots"] == []
        assert estimate["order_count"] == basket["orders_count"]
        assert estimate["before"]["remaining_gain_budget_usd"] == "0"
        assert estimate["before"]["effective_cumulative_tax_cap_usd"] is None
        assert estimate["incremental_tax_cost_usd"] is None
        assert estimate["projected_after"]["counted_cumulative_tax_usd"] is None
        assert estimate["fits_current_limits"] is True

        for overrides in (
            {"basket_revision": True},
            {"checked_lots": list[str]()},
            {"proposed": dict[str, str]()},
        ):
            assert client.post(path, json={**payload, **overrides}).status_code == 422
        for overrides, code in (
            ({"transition_id": str(uuid4())}, "invalid_transition_estimate_evidence"),
            ({"expected_transition_revision": opened["revision"] + 1}, "stale_transition_revision"),
            (
                {"run_id": standalone["run_id"], "basket_revision": standalone["basket_revision"]},
                "stale_run_source",
            ),
        ):
            rejected = client.post(path, json={**payload, **overrides})
            assert rejected.status_code == 409
            assert rejected.json()["code"] == code
        selected = confirmed_basket(client, start_selection(client, basket, [])).json()
        assert client.post(path, json=payload).json()["code"] == "stale_optimizer_basket"
        payload["basket_revision"] = selected["basket_revision"]
        assert client.post(path, json=payload).status_code == 200
        # An old completed operation cannot vouch for the latest rows even if the run claims its revision.
        with app.state.runtime.session_factory.begin() as session:
            run = session.get(OptimizerRun, basket["run_id"])
            assert run is not None
            run.metrics = {**run.metrics, "basket_revision": basket["basket_revision"]}
        superseded = client.post(
            path, json={**payload, "basket_revision": basket["basket_revision"]}
        )
        assert superseded.status_code == 409
        assert superseded.json()["code"] == "stale_run_source"
        with app.state.runtime.session_factory.begin() as session:
            run = session.get(OptimizerRun, basket["run_id"])
            assert run is not None
            run.metrics = {**run.metrics, "basket_revision": selected["basket_revision"]}
        paused = client.post(
            f"{TRANSITION}/lifecycle/pause", json={"expected_revision": opened["revision"]}
        ).json()
        assert client.post(path, json=payload).status_code == 409
        resumed = client.post(
            f"{TRANSITION}/lifecycle/resume", json={"expected_revision": paused["revision"]}
        ).json()
        assert (
            client.post(
                path, json={**payload, "expected_transition_revision": resumed["revision"]}
            ).status_code
            == 409
        )
    app.state.runtime.engine.dispose()


@pytest.mark.parametrize("invalid_evidence", ["account", "frozen_bundle", "leg"])
def test_transition_estimate_rejects_contradictory_saved_evidence(
    app_factory: AppFactory, tmp_path: Path, plan_templates: PlanTemplates, invalid_evidence: str
) -> None:
    path = tmp_path / "invalid-estimate.sqlite3"
    plan = plan_templates.copy_to(
        path, "invalid-estimate", lambda folder: _app(app_factory, folder, path.name)
    )
    opened, basket = plan.transition, plan.basket
    app = app_factory(database_url=f"sqlite:///{path}")
    with TestClient(app, base_url="http://localhost") as client:
        # No public write can forge these contradictions. Alter only this synthetic fixture.
        with app.state.runtime.session_factory.begin() as session:
            if invalid_evidence == "account":
                account = session.get(Account, 1)
                assert account is not None
                account.broker_account_id_key = "different-synthetic-account"
            elif invalid_evidence == "frozen_bundle":
                run = session.get(OptimizerRun, basket["run_id"])
                assert run is not None
                run.frozen_input_bundle = {**run.frozen_input_bundle, "source_checksum": "invalid"}
            else:
                leg = session.get(RecommendationLeg, basket["consolidated_legs"][0]["leg_id"])
                assert leg is not None
                leg.estimated_unit_price_usd += Decimal(1)
        result = client.post(
            f"{TRANSITION}/estimate-preview",
            json={
                "run_id": basket["run_id"],
                "basket_revision": basket["basket_revision"],
                "transition_id": opened["provisional"]["budget"]["transition_id"],
                "expected_transition_revision": opened["revision"],
            },
        )
        assert result.status_code == 409
        assert result.json()["code"] == "stale_run_source"
    app.state.runtime.engine.dispose()


@pytest.mark.parametrize(
    "corruption", ["comparison", "allocations", "allocation_review", "missing_proof"]
)
def test_transition_estimate_cannot_borrow_gain_approval(
    app_factory: AppFactory, tmp_path: Path, plan_templates: PlanTemplates, corruption: str
) -> None:
    def build(folder: Path) -> tuple[FastAPI, TestClient]:
        app, client, _ = _mixed_estimate_app(app_factory, folder)
        return app, client

    path = tmp_path / "transition-preview.sqlite3"
    plan = plan_templates.copy_to(
        path, "gain-estimate", build, trade_date=date(current_eastern_trade_date().year, 1, 1)
    )
    opened, basket, operation_id = plan.transition, plan.basket, plan.operation_id
    app = app_factory(database_url=f"sqlite:///{path}")
    with TestClient(app, base_url="http://localhost") as client:
        status = client.get(f"{OPERATIONS}/{operation_id}").json()
        payload = {
            "run_id": basket["run_id"],
            "basket_revision": basket["basket_revision"],
            "transition_id": opened["provisional"]["budget"]["transition_id"],
            "expected_transition_revision": opened["revision"],
        }
        path = f"{TRANSITION}/estimate-preview"
        preview = client.post(path, json=payload)
        assert preview.status_code == 200, preview.text
        assert preview.json()["proposed"]["gross_gain_usd"] == "5/6"
        with app.state.runtime.session_factory.begin() as session:
            operation = session.get(OptimizerOperation, operation_id)
            assert operation is not None
            if corruption == "comparison":
                old_details = operation.details
                assert old_details["comparisons"]["loss_first"] == "validated"
                operation.details = {
                    **old_details,
                    "comparisons": {**old_details["comparisons"], "loss_first": "rejected"},
                }
            elif corruption == "allocation_review":
                run = session.get(OptimizerRun, basket["run_id"])
                assert run is not None
                run.metrics = {
                    key: value for key, value in run.metrics.items() if key != "allocation_review"
                }
            elif corruption == "missing_proof":
                operation.details = status["details"]  # Simulate the legacy operation shape.
            else:
                leg_id = next(
                    leg["leg_id"] for leg in basket["consolidated_legs"] if leg["side"] == "SELL"
                )
                lots = {
                    row.broker_lot_id: row
                    for row in session.scalars(
                        select(RecommendationSelectedLot).where(
                            RecommendationSelectedLot.leg_id == leg_id
                        )
                    )
                }
                # Same 11-share order and rounded per-lot P/L, different exact frozen allocation.
                lots["gain-lt"].shares = Decimal("10.0000000000003")
                lots["loss-st"].shares = Decimal("0.9999999999997")
        result = client.post(path, json=payload)
        assert result.status_code == 409
        assert result.json()["code"] == "stale_run_source"
        review = client.get(
            f"{RUNS}/{basket['run_id']}/recommendations?basket_revision={basket['basket_revision']}"
        )
        assert review.status_code == 200
        assert (
            client.get(
                f"{RUNS}/{basket['run_id']}/export?basket_revision={basket['basket_revision']}"
            ).status_code
            == 200
        )
    app.state.runtime.engine.dispose()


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


def test_order_review_resolves_a_frozen_buy_even_after_a_new_run(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    today = current_eastern_trade_date()
    clock = datetime.combine(today, NOW.timetz())
    app, client = _app(
        app_factory, tmp_path, "order-review.sqlite3", holding="AAA", snapshot_at=clock
    )
    with client:
        activate_test_policy(client, allocation_targets=("100", "0"))
        assert _open_transition(client).status_code == 200
        run = _fresh(client, trade_date=today).json()
        (buy,) = run["consolidated_legs"]
        url = f"/api/v1/orders/{buy['leg_id']}/review"
        identity = {"run_id": run["run_id"], "basket_revision": run["basket_revision"]}
        response = client.post(url, json=identity)
        assert response.status_code == 200, response.text
        assert response.json() == {
            **identity,
            "side": "BUY",
            "lots": [],
            "estimated_gain_usd": None,
            "leg_id": buy["leg_id"],
            "ticker": "VTI",
            "shares": buy["shares"],
            "estimated_unit_price_usd": buy["estimated_unit_price_usd"],
            "estimated_notional_usd": buy["estimated_notional_usd"],
            "quote_as_of": clock.isoformat().replace("+00:00", "Z"),
            "quote_status": "REALTIME",
            "proposed_trade_date": str(today),
            "cash_usd": "1234.567890123456789",
            "settled_buying_power_usd": "987.654321098765432",
        }
        assert client.post(url, json={**identity, "shares": "1"}).status_code == 422
        assert client.post("/api/v1/orders/missing/review", json=identity).status_code == 404
        stale = {**identity, "basket_revision": run["basket_revision"] + 1}
        assert client.post(url, json=stale).status_code == 409
        newer = _fresh(client, trade_date=today)
        assert newer.status_code == 200, newer.text
        assert newer.json()["run_id"] != run["run_id"]
        assert client.post(url, json=identity).json() == response.json()
    app.state.runtime.engine.dispose()


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("unsealed", "stale_run_source"),
        ("counted", "stale_optimizer_input"),
        ("policy", "stale_optimizer_input"),
        ("prices", "stale_optimizer_input"),
    ],
)
def test_frozen_ticket_review_does_not_bypass_preview_checks(
    app_factory: AppFactory, tmp_path: Path, case: str, code: str
) -> None:
    today = current_eastern_trade_date()
    clock = datetime.combine(today, NOW.timetz())
    app, client = _app(
        app_factory,
        tmp_path,
        "blocked-buy.sqlite3",
        holding="AAA",
        snapshot_at=clock,
    )
    with client:
        activate_test_policy(client, allocation_targets=("100", "0"))
        opened = _open_transition(client).json() if case != "unsealed" else None
        run = _fresh(client, trade_date=today).json()
        (buy,) = run["consolidated_legs"]
        identity = {"run_id": run["run_id"], "basket_revision": run["basket_revision"]}
        if case == "prices":
            changed = quote("AAA", timestamp=int(clock.timestamp()), last=Decimal("200.00"))
            app.state.runtime.broker, _, _ = adapter(
                [response(quote_response(changed))],
                session_factory=app.state.runtime.session_factory,
            )
            assert client.post("/api/v1/portfolio/refresh-prices").is_success
        if case == "policy":
            policy = client.get("/api/v1/policy").json()["policy"]
            policy["settings"].update(gain_budget_usd="0")
            assert client.put("/api/v1/policy", json=policy).is_success
        if case == "counted":
            assert opened is not None
            counted = client.post(
                f"{TRANSITION}/estimate-confirmation",
                json={
                    **identity,
                    "transition_id": opened["provisional"]["budget"]["transition_id"],
                    "expected_transition_revision": opened["revision"],
                    "reviewed_policy_save_token": run["policy_revision_id"],
                },
            )
            assert counted.is_success, counted.text
        result = client.post(f"/api/v1/orders/{buy['leg_id']}/review", json=identity)
        if case == "unsealed":
            assert result.status_code == 409, result.text
            assert result.json()["code"] == "order_budget_missing"
        else:
            assert result.is_success, result.text
            assert result.json()["shares"] == buy["shares"]
            assert result.json()["estimated_notional_usd"] == buy["estimated_notional_usd"]

        preview = client.post(f"/api/v1/orders/{buy['leg_id']}/preview", json=identity)
        assert preview.status_code == 409, preview.text
        assert preview.json()["code"] == code
    app.state.runtime.engine.dispose()


def test_order_review_resolves_exact_sale_but_rejects_sale_dependent_buy(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    today = current_eastern_trade_date()
    app, client, _ = _mixed_estimate_app(app_factory, tmp_path)
    with client:
        assert _open_transition(client).is_success
        run = _fresh(client, trade_date=today).json()
        sell, buy = run["consolidated_legs"]
        assert buy["dependencies"] == [sell["leg_id"]]
        identity = {"run_id": run["run_id"], "basket_revision": run["basket_revision"]}
        result = client.post(f"/api/v1/orders/{sell['leg_id']}/review", json=identity)
        assert result.status_code == 200, result.text
        ticket = result.json()
        assert ticket["side"] == "SELL"
        assert Decimal(ticket["estimated_gain_usd"]) == Decimal("0.25")
        assert {lot["lot_id"]: Decimal(lot["shares"]) for lot in ticket["lots"]} == {
            "gain-lt": 10,
            "loss-st": 1,
        }
        result = client.post(f"/api/v1/orders/{buy['leg_id']}/review", json=identity)
        assert result.status_code == 409, result.text
        assert result.json()["code"] == "unsupported_order"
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
            replacement_ticker="ITOT",
            allocation_targets=("100", "0"),
        )
        before_events = client.get("/api/v1/activity").json()["total"]
        operation = terminal_operation(client, start_fresh(client, HISTORY_END))
        assert operation["status"] == "completed"
        assert operation["outcome"] == "validated_with_omissions"
        assert operation["basket_revision"] is not None
        assert client.get("/api/v1/activity").json()["total"] == before_events + 1
        initial = client.get(
            f"{RUNS}/{operation['result_run_id']}/recommendations",
            params={"basket_revision": operation["basket_revision"]},
        )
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


@pytest.mark.parametrize("changed_inputs", [False, True])
def test_saved_plan_adjustment_publishes_a_separate_cash_only_basket(
    app_factory: AppFactory, tmp_path: Path, changed_inputs: bool
) -> None:
    today = current_eastern_trade_date()
    app, client = _app(
        app_factory,
        tmp_path,
        "saved-adjustment.sqlite3",
        snapshot_at=datetime.combine(today, NOW.timetz()),
    )
    with client:
        activate_test_policy(client, replacement_ticker="ITOT", allocation_targets=("100", "0"))
        opened = _open_transition(client).json()
        original = _fresh(client, trade_date=today).json()
        assert any(leg["side"] == "SELL" for leg in original["consolidated_legs"])
        newer = _fresh(client, trade_date=today).json()
        assert newer["run_id"] != original["run_id"]
        if changed_inputs:
            policy = client.get("/api/v1/policy").json()["policy"]
            policy["settings"]["gain_budget_usd"] = "0"
            assert client.put("/api/v1/policy", json=policy).is_success
            for action, revision in (
                ("pause", opened["revision"]),
                ("resume", opened["revision"] + 1),
            ):
                assert client.post(
                    f"{TRANSITION}/lifecycle/{action}", json={"expected_revision": revision}
                ).is_success

        path = f"{RUNS}/{original['run_id']}"
        payload: dict[str, object] = {
            "request_id": str(uuid4()),
            "basket_revision": original["basket_revision"],
            "selected_group_ids": [],
            "save_as_new": True,
        }
        adjusted = confirmed_basket(client, client.post(f"{path}/selection", json=payload)).json()
        assert adjusted["run_id"] not in {original["run_id"], newer["run_id"]}
        assert adjusted["basket_revision"] == 1
        assert adjusted["input_fingerprint"] == original["input_fingerprint"]
        assert adjusted["frozen_display_context"]["transition_revision"] == opened["revision"]
        assert (
            client.get(
                f"{path}/recommendations", params={"basket_revision": original["basket_revision"]}
            ).json()
            == original
        )
        (buy,) = adjusted["consolidated_legs"]
        assert (buy["side"], buy["ticker"], buy["dependencies"]) == ("BUY", "VTI", [])
        identity = {"run_id": adjusted["run_id"], "basket_revision": adjusted["basket_revision"]}
        assert client.post(f"/api/v1/orders/{buy['leg_id']}/review", json=identity).is_success
        budget = client.post(
            f"{TRANSITION}/estimate-preview",
            json={
                **identity,
                "transition_id": opened["provisional"]["budget"]["transition_id"],
                "expected_transition_revision": opened["revision"],
            },
        )
        if changed_inputs:
            assert budget.json()["code"] == "stale_transition_revision"
        else:
            assert budget.is_success, budget.text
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


@pytest.mark.parametrize(
    "changed_input", ["policy", "prices", "exposures", "generation", "transition"]
)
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
            elif changed_input == "transition":
                opened = _open_transition(client)
                assert opened.status_code == 200, opened.text
                finished = client.post(
                    f"{TRANSITION}/lifecycle/finish",
                    json={"expected_revision": opened.json()["revision"]},
                )
                assert finished.status_code == 200, finished.text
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
                qualified = [
                    row["lots"]
                    for row in evidence["screening"]["counts"]
                    if row["stage"] == "qualified"
                    and row["side"] == "SELL"
                    and row["sleeve"] is None
                ]
                assert qualified == [4]
                basket = reopened.json()
                selected_lots = sum(
                    len(leg["selected_lots"]) for leg in basket["consolidated_legs"]
                )
                assert 0 < basket["lots_sold_count"] == selected_lots <= 4
                assert evidence["winning_region"] is not None
    app.state.runtime.engine.dispose()


def test_optimizer_http_explains_fully_excluded_run_without_publishing_lot_diagnostics(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    lot_count = 13
    recent = HISTORY_END - timedelta(days=7)
    app, client = _app(
        app_factory,
        tmp_path,
        "optimizer-excluded.sqlite3",
        holding_shares=Decimal("0.004") * lot_count,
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
    if scenario in {"infeasible", "ready"}:
        raw = _proposed_wash_basket(request, report)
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
        metadata=replace(raw.metadata, comparisons=(("no_trade", "validated"),)),
    )


@pytest.mark.parametrize("scenario", ["infeasible", "ready", "missing_omission"])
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


def test_empty_database_without_worker_does_not_seed_or_allow_starts(tmp_path: Path) -> None:
    from app.dependencies import AppOverrides
    from app.main import create_app

    app = create_app(
        AppOverrides(
            database_url=f"sqlite:///{tmp_path / 'empty-production.sqlite3'}", phase_c_worker=None
        )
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
