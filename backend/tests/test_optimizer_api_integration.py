from __future__ import annotations

import asyncio
import csv
import io
import json
import os
import time
from collections.abc import Callable
from datetime import date
from decimal import Decimal, localcontext
from multiprocessing.process import BaseProcess
from pathlib import Path
from typing import TypeVar

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.broker.fake import FakeBroker
from app.db.models import (
    Account,
    CurrentPosition,
    OptimizerRun,
    Policy,
    RecommendationGroup,
    RecommendationLeg,
    RecommendationSelectedLot,
)
from app.main import create_app
from app.optimizer.core import OptimizerRequest
from app.optimizer.runtime import ProcessSupervisor, WorkerResult
from app.optimizer.validation import validate_candidate
from app.schemas import OptimizerRunInput
from app.services import optimizer_service
from app.services.optimizer_service import BoundedValidationExecutor
from tests.optimizer_fixture import (
    OLD_LOT_ID,
    RECENT_LOT_ID,
    SOURCE_AS_OF,
    TRADE_DATE,
    activate_test_policy,
    fee_adjusted_snapshot,
)
from tests.test_support import AppFactory

InputT = TypeVar("InputT")
ResultT = TypeVar("ResultT")


def hanging_optimizer_worker(request: OptimizerRequest, deadline: float) -> object:
    del request, deadline
    marker = os.environ.get("OPTIMIZER_TEST_HANG_MARKER")
    if marker is not None:
        Path(marker).write_text("started", encoding="utf-8")
    while True:
        time.sleep(0.01)


def _decimal(value: object) -> Decimal:
    return Decimal(str(value))


def _to_eight_places(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.00000001"))


def test_real_optimizer_http_pipeline_persists_fee_adjusted_reviewed_lots_and_reopens(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    database_path = tmp_path / "native-api-integration.sqlite3"
    database_url = f"sqlite:///{database_path}"
    snapshot = fee_adjusted_snapshot()
    broker = FakeBroker(snapshot)
    app = app_factory(database_url=database_url, broker=broker, seed_demo_data=True)

    with TestClient(app, base_url="http://localhost") as client:
        assert isinstance(app.state.optimizer_supervisor, ProcessSupervisor)
        assert isinstance(app.state.optimizer_validation_executor, BoundedValidationExecutor)
        policy_revision_id = activate_test_policy(client)
        portfolio = client.get("/api/v1/portfolio").json()
        assert "active_policy_revision_id" not in portfolio

        create_response = client.post(
            "/api/v1/optimizer/runs",
            json={"proposed_trade_date": TRADE_DATE.isoformat()},
        )
        assert create_response.status_code == 201, create_response.text
        initial = create_response.json()
        run_id = initial["run_id"]
        assert initial["status"] == "complete", initial["optimizer_metrics"]
        assert initial["frozen_display_context"]["policy_revision_id"] == policy_revision_id
        assert initial["frozen_display_context"]["revision_number"] is None
        display_context = initial["frozen_display_context"]
        assert display_context["available"] is True
        assert display_context["source"] == "frozen_input_bundle"
        saved_policy = client.get("/api/v1/policy").json()["policy"]
        assert saved_policy is not None
        assert (
            display_context["settings"]["us_etf_target_pct"]
            == saved_policy["settings"]["us_etf_target_pct"]
        )
        display_sleeve = display_context["sleeves"][0]
        saved_sleeve = saved_policy["sleeves"][0]
        assert display_sleeve["sleeve_key"] == saved_sleeve["sleeve_key"]
        assert (
            display_sleeve["is_direct_index_container"] is saved_sleeve["is_direct_index_container"]
        )
        assert display_sleeve["is_cash_sleeve"] is saved_sleeve["is_cash_sleeve"]

        assert "demo" not in initial
        assert initial["solver_version"] != "DEMO"
        assert initial["proposed_trade_date"] == TRADE_DATE.isoformat()
        assert initial["policy_revision_id"] == policy_revision_id
        assert initial["constraints_satisfied"] is True
        assert initial["orders_count"] == 2

        effects = initial["portfolio_effects"]
        assert effects is not None
        assert set(effects) == {"allocation", "us_transition"}
        transition = effects["us_transition"]
        assert transition["proposed_basket"] is not None
        assert set(transition["current"]) == {
            "us_sleeve_value_usd",
            "us_sleeve_whole_portfolio_pct",
            "etf_value_usd",
            "etf_pct",
            "direct_index_value_usd",
            "direct_index_pct",
        }
        assert set(transition["target"]) == {
            "us_sleeve_whole_portfolio_pct",
            "etf_pct",
            "direct_index_pct",
        }
        wash_sales = client.get("/api/v1/wash-sales").json()
        assert wash_sales["proposed_restrictions"] == [
            {
                "run_id": run_id,
                "ticker": "AAPL",
                "trigger": "proposed_loss_sale",
                "loss_sale_date": TRADE_DATE.isoformat(),
                "source": "Optimizer recommendation; not an executed trade",
                "next_eligible_purchase_date": date(2026, 12, 16).isoformat(),
                "validation": "not_live_validated",
            }
        ]
        legs = initial["consolidated_legs"]
        sells = [leg for leg in legs if leg["side"] == "SELL"]
        buys = [leg for leg in legs if leg["side"] == "BUY"]
        assert len(sells) == len(buys) == 1
        sell, buy = sells[0], buys[0]
        assert sell["ticker"] == "AAPL"
        assert buy["ticker"] == "VTI"
        assert buy["dependencies"] == [sell["leg_id"]]
        assert all(
            _decimal(leg["shares"]).to_integral_value() == _decimal(leg["shares"]) for leg in legs
        )
        assert sell["estimated_unit_price_usd"] == "100"
        assert buy["estimated_unit_price_usd"] == "200"

        selected_lots = {lot["broker_lot_id"]: lot for lot in sell["selected_lots"]}
        assert set(selected_lots) == {OLD_LOT_ID, RECENT_LOT_ID}
        old_shares = _decimal(selected_lots[OLD_LOT_ID]["shares"])
        recent_shares = _decimal(selected_lots[RECENT_LOT_ID]["shares"])
        assert old_shares > 0
        assert old_shares <= Decimal(10)
        assert old_shares.to_integral_value() == old_shares
        assert recent_shares == Decimal(1)
        assert selected_lots[OLD_LOT_ID]["st_lt"] == "LT"
        assert selected_lots[RECENT_LOT_ID]["st_lt"] == "ST"

        with localcontext() as context:
            context.prec = 100
            expected_old_realized = (Decimal(100) - Decimal(110)) * old_shares
            expected_recent_realized = (Decimal(100) - Decimal(95)) * recent_shares
            expected_net_realized = expected_old_realized + expected_recent_realized
        assert _to_eight_places(
            _decimal(selected_lots[OLD_LOT_ID]["realized_pl_usd"])
        ) == _to_eight_places(expected_old_realized)
        assert _to_eight_places(
            _decimal(selected_lots[RECENT_LOT_ID]["realized_pl_usd"])
        ) == _to_eight_places(expected_recent_realized)
        persisted_net_realized = sum(
            (_decimal(lot["realized_pl_usd"]) for lot in selected_lots.values()), Decimal(0)
        )
        assert _to_eight_places(persisted_net_realized) == _to_eight_places(expected_net_realized)
        assert _to_eight_places(_decimal(sell["net_lt_realized_usd"])) == _to_eight_places(
            expected_old_realized
        )
        assert _to_eight_places(_decimal(sell["net_st_realized_usd"])) == _to_eight_places(
            expected_recent_realized
        )
        assert _to_eight_places(_decimal(initial["estimated_realized_lt_usd"])) == _to_eight_places(
            expected_old_realized
        )
        assert _to_eight_places(_decimal(initial["estimated_realized_st_usd"])) == _to_eight_places(
            expected_recent_realized
        )

        sell_notional = _decimal(sell["shares"]) * _decimal(sell["estimated_unit_price_usd"])
        buy_notional = _decimal(buy["shares"]) * _decimal(buy["estimated_unit_price_usd"])
        portfolio_market_value = sum(
            (position.market_value_usd for position in snapshot.positions), Decimal(0)
        )
        assert sell_notional + buy_notional > portfolio_market_value * Decimal("0.05")
        expected_cash_after = _decimal(initial["cash_before_usd"]) + sell_notional - buy_notional
        assert _decimal(initial["cash_after_usd"]) == expected_cash_after
        assert _decimal(initial["optimizer_metrics"]["estimated_trading_cost_usd"]) == Decimal(0)

        with app.state.session_factory() as session:
            saved_run = session.get(OptimizerRun, run_id)
            assert saved_run is not None
            assert saved_run.policy_revision_id == policy_revision_id
            assert saved_run.source_generation == initial["source_generation"]
            assert saved_run.input_fingerprint == initial["input_fingerprint"]
            assert saved_run.as_of == SOURCE_AS_OF
            assert saved_run.proposed_trade_date == TRADE_DATE
            provenance = saved_run.frozen_input_bundle
            assert "mode" not in provenance
            assert provenance["proposed_trade_date"] == TRADE_DATE.isoformat()
            assert provenance["input_fingerprint"] == saved_run.input_fingerprint
            assert provenance["source_generation"] == saved_run.source_generation
            assert provenance["source_checksum"] == initial["source_checksum"]
            source_metadata = provenance["source_metadata"]
            assert source_metadata["transaction_history_complete"] is True
            assert source_metadata["transaction_history_start_date"] == "2025-09-01"
            assert source_metadata["transaction_history_end_date"] == TRADE_DATE.isoformat()
            assert source_metadata["lookthrough_complete"] is True
            policy_provenance = provenance["policy"]
            assert policy_provenance["revision_id"] == policy_revision_id
            allocation_provenance = policy_provenance["allocation"]
            assert (
                allocation_provenance["us_etf_target_pct"]
                == saved_policy["settings"]["us_etf_target_pct"]
            )
            assert "us_etf_target_pct" not in policy_provenance["settings"]
            assert policy_provenance["settings"]["gain_budget_usd"] == "100"
            assert policy_provenance["settings"]["short_term_tax_rate"] == "0.3"
            assert {lot["broker_lot_id"] for lot in provenance["lots"]} == {
                OLD_LOT_ID,
                RECENT_LOT_ID,
            }
            recomputed = optimizer_service.prepare_optimizer_run(
                session,
                OptimizerRunInput(proposed_trade_date=TRADE_DATE),
                proposed_trade_date=TRADE_DATE,
            )
            assert recomputed.input_fingerprint == saved_run.input_fingerprint
            assert recomputed.input_fingerprint == initial["input_fingerprint"]
            assert recomputed.frozen_input_bundle["source_checksum"] == initial["source_checksum"]

        recommendations_response = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations")
        assert recommendations_response.status_code == 200, recommendations_response.text
        assert recommendations_response.json()["input_fingerprint"] == initial["input_fingerprint"]
        assert recommendations_response.json()["consolidated_legs"] == legs

        # A positive recent lot and positive leg-level ST total must not hide the
        # selected historical loss lot in a mixed-lot SELL.
        with app.state.session_factory() as session:
            recent_lot = session.scalar(
                select(RecommendationSelectedLot).where(
                    RecommendationSelectedLot.leg_id == sell["leg_id"],
                    RecommendationSelectedLot.broker_lot_id == RECENT_LOT_ID,
                )
            )
            sell_leg = session.get(RecommendationLeg, sell["leg_id"])
            assert recent_lot is not None
            assert sell_leg is not None
            original_recent_realized = recent_lot.realized_pl_usd
            original_net_st_realized = sell_leg.net_st_realized_usd
            try:
                recent_lot.realized_pl_usd = Decimal(10_000)
                sell_leg.net_st_realized_usd = Decimal(10_000)
                session.commit()
                mixed_lot_wash = client.get("/api/v1/wash-sales").json()
                assert [
                    restriction["ticker"] for restriction in mixed_lot_wash["proposed_restrictions"]
                ] == ["AAPL"]
            finally:
                recent_lot.realized_pl_usd = original_recent_realized
                sell_leg.net_st_realized_usd = original_net_st_realized
                session.commit()

        empty_response = client.post(
            f"/api/v1/optimizer/runs/{run_id}/selection",
            json={"selected_group_ids": [], "selected_sell_lots": {}},
        )
        assert empty_response.status_code == 200, empty_response.text
        empty_basket = empty_response.json()
        assert not any(group["selected"] for group in empty_basket["groups"])
        empty_effects = empty_basket["portfolio_effects"]
        assert empty_effects is not None
        assert empty_effects["us_transition"]["proposed_basket"] is None
        assert all(leg["shares"] == "0" for leg in empty_basket["consolidated_legs"])
        assert client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations").json() == empty_basket
        assert client.get("/api/v1/wash-sales").json()["proposed_restrictions"] == []
        intent_response = client.post(
            f"/api/v1/optimizer/runs/{run_id}/lot-review-intent",
            json={
                "source_generation": initial["source_generation"],
                "broker_lot_ids": [OLD_LOT_ID, RECENT_LOT_ID],
            },
        )
        assert intent_response.status_code == 200, intent_response.text
        confirmed = intent_response.json()
        confirmed_sell = next(
            leg for leg in confirmed["consolidated_legs"] if leg["side"] == "SELL"
        )
        confirmed_buy = next(leg for leg in confirmed["consolidated_legs"] if leg["side"] == "BUY")
        assert confirmed["status"] == "complete"
        assert confirmed["constraints_satisfied"] is True
        assert confirmed["orders_count"] == 2
        assert all(
            _decimal(leg["shares"]).to_integral_value() == _decimal(leg["shares"])
            for leg in confirmed["consolidated_legs"]
        )
        assert all(lot["selected"] for lot in confirmed_sell["selected_lots"])
        assert any(group["selected"] for group in confirmed["groups"])
        assert _decimal(confirmed["optimizer_metrics"]["estimated_trading_cost_usd"]) == Decimal(0)
        confirmed_cash = (
            _decimal(confirmed["cash_before_usd"])
            + _decimal(confirmed_sell["shares"])
            * _decimal(confirmed_sell["estimated_unit_price_usd"])
            - _decimal(confirmed_buy["shares"])
            * _decimal(confirmed_buy["estimated_unit_price_usd"])
        )
        assert _decimal(confirmed["cash_after_usd"]) == confirmed_cash
        assert {lot["broker_lot_id"] for lot in confirmed_sell["selected_lots"]} == {
            OLD_LOT_ID,
            RECENT_LOT_ID,
        }
        assert confirmed_buy["dependencies"] == [confirmed_sell["leg_id"]]
        confirmed_recommendations = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations")
        assert confirmed_recommendations.status_code == 200, confirmed_recommendations.text
        assert confirmed_recommendations.json() == confirmed
        restored_wash_sales = client.get("/api/v1/wash-sales").json()["proposed_restrictions"]
        assert [restriction["ticker"] for restriction in restored_wash_sales] == ["AAPL"]
        assert restored_wash_sales[0]["run_id"] == run_id
        assert restored_wash_sales[0]["loss_sale_date"] == TRADE_DATE.isoformat()

        json_export = client.get(f"/api/v1/optimizer/runs/{run_id}/export?format=json")
        assert json_export.status_code == 200, json_export.text
        exported_document = json_export.json()
        assert set(exported_document) == {"metadata", "run"}
        assert exported_document["metadata"]["run_id"] == run_id
        assert "mode" not in exported_document["metadata"]
        assert "demo" not in exported_document["metadata"]
        assert exported_document["run"]["groups"] == confirmed["groups"]
        assert exported_document["run"]["consolidated_legs"] == confirmed["consolidated_legs"]
        assert set(exported_document["metadata"]) == {
            "run_id",
            "policy_revision_id",
            "source_generation",
            "as_of",
            "proposed_trade_date",
            "solver_version",
            "actionable",
            "input_fingerprint",
            "source_checksum",
            "warnings",
            "frozen_display_context",
            "optimizer_metrics",
        }

        csv_export = client.get(f"/api/v1/optimizer/runs/{run_id}/export?format=csv")
        assert csv_export.status_code == 200, csv_export.text
        csv_rows = list(csv.DictReader(io.StringIO(csv_export.text)))
        assert csv_rows
        assert "mode" not in csv_rows[0]
        assert "demo" not in csv_rows[0]
        metadata_row = csv_rows[0]
        assert metadata_row["record_type"] == "metadata"
        assert metadata_row["proposed_trade_date"] == confirmed["proposed_trade_date"]
        for field in (
            "orders_count",
            "lots_sold_count",
            "positions_exited_count",
            "estimated_realized_st_usd",
            "estimated_realized_lt_usd",
            "cash_before_usd",
            "cash_after_usd",
        ):
            assert metadata_row[field] == str(confirmed[field])
        assert metadata_row["portfolio_effects_json"] == json.dumps(
            confirmed["portfolio_effects"], sort_keys=True, separators=(",", ":")
        )
        assert (
            json.loads(metadata_row["frozen_display_context_json"])
            == confirmed["frozen_display_context"]
        )
        json_legs = {leg["leg_id"]: leg for leg in confirmed["consolidated_legs"]}
        csv_leg_ids = {row["leg_id"] for row in csv_rows[1:] if row["leg_id"]}
        assert csv_leg_ids == set(json_legs)
        assert len(json_legs) == confirmed["orders_count"]
        for leg_id, leg in json_legs.items():
            leg_rows = [row for row in csv_rows[1:] if row["leg_id"] == leg_id]
            assert {row["shares"] for row in leg_rows} == {leg["shares"]}
            assert {row["estimated_notional_usd"] for row in leg_rows} == {
                leg["estimated_notional_usd"]
            }
            assert {tuple(json.loads(row["dependencies"])) for row in leg_rows} == {
                tuple(leg["dependencies"])
            }
            assert {tuple(json.loads(row["group_ids"])) for row in leg_rows} == {
                tuple(leg["group_ids"])
            }
            if leg["side"] == "SELL":
                csv_lots = {row["broker_lot_id"]: row for row in leg_rows if row["broker_lot_id"]}
                expected_lots = {lot["broker_lot_id"]: lot for lot in leg["selected_lots"]}
                assert set(csv_lots) == set(expected_lots)
                for lot_id, lot in expected_lots.items():
                    assert csv_lots[lot_id]["lot_shares"] == lot["shares"]
                    assert csv_lots[lot_id]["acquired_date"] == lot["acquired_date"]
                    assert csv_lots[lot_id]["adjusted_basis_usd"] == lot["adjusted_basis_usd"]
                    assert csv_lots[lot_id]["st_lt"] == lot["st_lt"]
                    assert csv_lots[lot_id]["realized_pl_usd"] == lot["realized_pl_usd"]
                    assert csv_lots[lot_id]["lot_selected"] == str(lot["selected"])
        assert {row["broker_lot_id"] for row in csv_rows if row["broker_lot_id"]} == {
            OLD_LOT_ID,
            RECENT_LOT_ID,
        }
        assert broker.fetch_count == 1
        assert not hasattr(broker, "preview_order")
        # Saved policy replacement detaches historical run presentation and makes it stale as current.
        policy = client.get("/api/v1/policy").json()["policy"]
        assert policy is not None
        changed_policy = dict(policy)
        changed_policy["settings"] = dict(policy["settings"])
        changed_policy["settings"]["gain_budget_usd"] = "777"
        us_sleeve = next(
            sleeve for sleeve in changed_policy["sleeves"] if sleeve["is_direct_index_container"]
        )
        prior_us_candidates = list(us_sleeve["etfs"])
        synthetic_candidate = "ZZZZ"
        assert synthetic_candidate not in prior_us_candidates
        us_sleeve["etfs"].append(synthetic_candidate)
        frozen_allowed_securities = confirmed["frozen_display_context"]["allowed_securities"]
        replacement = client.put("/api/v1/policy", json=changed_policy)
        assert replacement.status_code == 200, replacement.text
        frozen_after_save = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations").json()
        assert frozen_after_save["policy_revision_id"] == policy_revision_id
        assert frozen_after_save["frozen_display_context"] == confirmed["frozen_display_context"]
        assert (
            frozen_after_save["frozen_display_context"]["allowed_securities"]
            == frozen_allowed_securities
        )
        updated_policy = client.get("/api/v1/policy").json()["policy"]
        assert updated_policy is not None
        updated_us_sleeve = next(
            sleeve for sleeve in updated_policy["sleeves"] if sleeve["is_direct_index_container"]
        )
        assert updated_us_sleeve["etfs"] == [*prior_us_candidates, synthetic_candidate]
        assert frozen_after_save == confirmed
        assert client.get("/api/v1/wash-sales").json()["proposed_restrictions"] == []
        assert not hasattr(broker, "submit_approved_order")

    reopened_app = app_factory(
        database_url=database_url, broker=FakeBroker(snapshot), seed_demo_data=False
    )
    with TestClient(reopened_app, base_url="http://localhost") as reopened_client:
        reopened_recommendations = reopened_client.get(
            f"/api/v1/optimizer/runs/{run_id}/recommendations"
        )
        assert reopened_recommendations.status_code == 200, reopened_recommendations.text
        reopened = reopened_recommendations.json()
        assert reopened == confirmed
        assert reopened["portfolio_effects"]["us_transition"]["proposed_basket"] is not None
        assert reopened["policy_revision_id"] == policy_revision_id
        assert reopened["source_generation"] == initial["source_generation"]
        assert reopened["input_fingerprint"] == initial["input_fingerprint"]
        assert reopened["proposed_trade_date"] == TRADE_DATE.isoformat()
        assert reopened_app.state.broker.fetch_count == 0


def test_empty_production_database_does_not_seed_fake_portfolio_or_policy(tmp_path: Path) -> None:
    app = create_app(database_url=f"sqlite:///{tmp_path / 'empty-production.sqlite3'}")
    try:
        with TestClient(app, base_url="http://localhost") as client:
            health = client.get("/health")
            assert health.status_code == 200
            portfolio = client.get("/api/v1/portfolio")
            assert portfolio.status_code == 200
            assert portfolio.json()["status"] == "not_synced"
            assert "demo" not in portfolio.json()
            policy = client.get("/api/v1/policy")
            assert policy.status_code == 200
            assert policy.json()["policy"] is None
            failed_run = client.post("/api/v1/optimizer/runs", json={})
            assert failed_run.status_code == 409
            assert failed_run.json()["code"] == "account_not_found"
        with app.state.session_factory() as session:
            assert session.get(Account, 1) is None
            assert session.scalar(select(Policy.id).limit(1)) is None
    finally:
        app.state.engine.dispose()


def test_real_optimizer_http_hang_persists_timeout_and_reaps_spawned_worker(
    app_factory: AppFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "forced-hang.sqlite3"
    marker_path = tmp_path / "worker-started"
    monkeypatch.setenv("OPTIMIZER_TEST_HANG_MARKER", str(marker_path))
    broker = FakeBroker(FakeBroker.demo_snapshot())
    app = app_factory(database_url=f"sqlite:///{database_path}", broker=broker, seed_demo_data=True)
    supervisor = app.state.optimizer_supervisor
    assert isinstance(supervisor, ProcessSupervisor)

    monkeypatch.setattr(
        optimizer_service,
        "_core_contract",
        lambda: (OptimizerRequest, hanging_optimizer_worker, validate_candidate),
    )

    original_run = supervisor.run
    observed_processes: list[object] = []

    async def bounded_real_run(
        worker_input: InputT,
        worker: Callable[[InputT, float], ResultT],
        *,
        timeout_seconds: float = 3.0,
        validation_reserve_seconds: float = 0.2,
    ) -> WorkerResult[ResultT]:
        task = asyncio.create_task(
            original_run(
                worker_input,
                worker,
                timeout_seconds=3.0,
                validation_reserve_seconds=0.2,
            )
        )
        for _ in range(200):
            if supervisor._active:
                observed_processes.extend(supervisor._active)
                break
            await asyncio.sleep(0.005)
        try:
            return await task
        finally:
            if not observed_processes:
                observed_processes.extend(supervisor._active)

    monkeypatch.setattr(supervisor, "run", bounded_real_run)
    reaped: list[tuple[bool, int | None]] = []
    original_stop_and_reap = ProcessSupervisor._stop_and_reap

    def record_reap(process: BaseProcess) -> None:
        original_stop_and_reap(process)
        reaped.append((process.is_alive(), process.exitcode))

    monkeypatch.setattr(ProcessSupervisor, "_stop_and_reap", staticmethod(record_reap))

    with TestClient(app, base_url="http://localhost") as client:
        response = client.post("/api/v1/optimizer/runs", json={})
        assert response.status_code == 504, response.text
        body = response.json()
        assert body["code"] == "optimizer_timeout"
        run_id = body["details"]["run_id"]
        assert run_id

        assert marker_path.read_text(encoding="utf-8") == "started"
        assert len(observed_processes) == 1
        assert len(reaped) == 1
        assert reaped[0][0] is False
        assert reaped[0][1] is not None
        assert supervisor.active_workers == 0

        recommendations = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations")
        assert recommendations.status_code == 200, recommendations.text
        assert recommendations.json()["status"] == "timeout"
        assert recommendations.json()["groups"] == []
        assert recommendations.json()["consolidated_legs"] == []
        with app.state.session_factory() as session:
            saved_run = session.get(OptimizerRun, run_id)
            assert saved_run is not None
            assert saved_run.status == "TIMEOUT"
            assert session.query(RecommendationGroup).filter_by(run_id=run_id).count() == 0
            assert (
                session.query(RecommendationLeg)
                .filter(
                    RecommendationLeg.group_id.in_(
                        session.query(RecommendationGroup.id).filter_by(run_id=run_id)
                    )
                )
                .count()
                == 0
            )
        assert broker.fetch_count == 1


def test_persisted_lot_quantity_mismatch_fails_optimizer_closed(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app = app_factory(
        database_url=f"sqlite:///{tmp_path / 'persisted-lot-mismatch.sqlite3'}",
        broker=FakeBroker(),
        seed_demo_data=True,
    )
    with TestClient(app, base_url="http://localhost") as client:
        activate_test_policy(client)
        with app.state.session_factory.begin() as session:
            position = session.scalar(select(CurrentPosition))
            assert position is not None
            position.shares += Decimal("0.25")
        status = client.get("/api/v1/lots").json()["cache"]
        assert status["freshness"] == "stale"
        assert status["quantity_coverage_complete"] is False
        rejected = client.post("/api/v1/optimizer/runs", json={})
        assert rejected.status_code == 422, rejected.text
        assert rejected.json()["code"] == "incomplete_lots"
    app.state.engine.dispose()
