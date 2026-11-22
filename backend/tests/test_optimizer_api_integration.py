from __future__ import annotations

import asyncio
import csv
import io
import json
import os
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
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
    OptimizerRun,
    PolicyRevision,
    RecommendationGroup,
    RecommendationLeg,
    RecommendationSelectedLot,
)
from app.main import create_app
from app.optimizer.core import OptimizerRequest
from app.optimizer.runtime import ProcessSupervisor, WorkerResult
from app.optimizer.validation import validate_candidate
from app.schemas import BrokerSnapshot, ExposureInput
from app.services import optimizer_service
from app.services.optimizer_service import BoundedValidationExecutor
from tests.test_support import AppFactory

TRADE_DATE = date(2026, 11, 15)
SOURCE_AS_OF = datetime(2026, 11, 15, 20, 0, tzinfo=UTC)
OLD_LOT_ID = "AAPL-OLD-001"
RECENT_LOT_ID = "AAPL-RECENT-001"

InputT = TypeVar("InputT")
ResultT = TypeVar("ResultT")


def hanging_optimizer_worker(request: OptimizerRequest, deadline: float) -> object:
    del request, deadline
    marker = os.environ.get("OPTIMIZER_TEST_HANG_MARKER")
    if marker is not None:
        Path(marker).write_text("started", encoding="utf-8")
    while True:
        time.sleep(0.01)


def _fee_adjusted_snapshot() -> BrokerSnapshot:
    template = FakeBroker.demo_snapshot()
    aapl_position = next(position for position in template.positions if position.ticker == "AAPL")
    aapl_lot = next(lot for lot in template.lots if lot.ticker == "AAPL")
    aapl_quote = next(quote for quote in template.quotes if quote.ticker == "AAPL")
    vti_quote = next(quote for quote in template.quotes if quote.ticker == "VTI")
    old_purchase = next(
        transaction for transaction in template.transactions if transaction.ticker == "AAPL"
    )

    old_lot = aapl_lot.model_copy(
        update={
            "broker_lot_id": OLD_LOT_ID,
            "acquired_date": date(2025, 9, 1),
            "shares": Decimal(10),
            "available_shares": Decimal(10),
            "adjusted_unit_basis_usd": Decimal(110),
            "as_of": SOURCE_AS_OF,
        }
    )
    recent_lot = aapl_lot.model_copy(
        update={
            "broker_lot_id": RECENT_LOT_ID,
            "acquired_date": date(2026, 11, 5),
            "shares": Decimal(1),
            "available_shares": Decimal(1),
            "adjusted_unit_basis_usd": Decimal(95),
            "as_of": SOURCE_AS_OF,
        }
    )
    old_transaction = old_purchase.model_copy(
        update={
            "broker_transaction_key": "INTEGRATION-AAPL-OLD",
            "transaction_time": datetime(2025, 9, 1, 15, 0, tzinfo=UTC),
            "trade_date": date(2025, 9, 1),
            "shares": Decimal(10),
            "amount_usd": Decimal(1100),
            "broker_lot_id": OLD_LOT_ID,
        }
    )
    recent_transaction = old_purchase.model_copy(
        update={
            "broker_transaction_key": "INTEGRATION-AAPL-RECENT",
            "transaction_time": datetime(2026, 11, 5, 15, 0, tzinfo=UTC),
            "trade_date": date(2026, 11, 5),
            "shares": Decimal(1),
            "amount_usd": Decimal(95),
            "broker_lot_id": RECENT_LOT_ID,
        }
    )
    return template.model_copy(
        update={
            "as_of": SOURCE_AS_OF,
            "coverage": template.coverage.model_copy(
                update={
                    "lookthrough": True,
                    "transaction_history_start_date": date(2025, 9, 1),
                    "transaction_history_end_date": SOURCE_AS_OF.date(),
                }
            ),
            "exposures": [
                ExposureInput(
                    ticker="AAPL",
                    dimension="sector",
                    exposure_key="TEST",
                    weight=Decimal(1),
                    provider="manual_csv",
                    as_of_date=SOURCE_AS_OF.date(),
                ),
                ExposureInput(
                    ticker="VTI",
                    dimension="security",
                    exposure_key="US_MARKET",
                    weight=Decimal(1),
                    provider="manual_csv",
                    as_of_date=SOURCE_AS_OF.date(),
                ),
                ExposureInput(
                    ticker="VTI",
                    dimension="sector",
                    exposure_key="TEST",
                    weight=Decimal(1),
                    provider="manual_csv",
                    as_of_date=SOURCE_AS_OF.date(),
                ),
            ],
            "cash_usd": Decimal(0),
            "settled_buying_power_usd": Decimal(0),
            "positions": [
                aapl_position.model_copy(
                    update={
                        "shares": Decimal(11),
                        "market_value_usd": Decimal(1100),
                        "as_of": SOURCE_AS_OF,
                    }
                )
            ],
            "lots": [old_lot, recent_lot],
            "quotes": [
                aapl_quote.model_copy(
                    update={
                        "bid_usd": Decimal(100),
                        "ask_usd": Decimal(100),
                        "last_usd": Decimal(100),
                        "as_of": SOURCE_AS_OF,
                    }
                ),
                vti_quote.model_copy(
                    update={
                        "bid_usd": Decimal(200),
                        "ask_usd": Decimal(200),
                        "last_usd": Decimal(200),
                        "as_of": SOURCE_AS_OF,
                    }
                ),
            ],
            "transactions": [old_transaction, recent_transaction],
        }
    )


def _activate_test_policy(client: TestClient) -> str:
    policy_response = client.get("/api/v1/policy")
    assert policy_response.status_code == 200, policy_response.text
    active = policy_response.json()["active"]
    settings = dict(active["settings"])
    settings.update(
        {
            "short_term_tax_rate": "0.30",
            "long_term_tax_rate": "0.15",
            "min_tlh_loss_pct": "0",
            "min_tlh_loss_usd": "0",
            "gain_budget_usd": "100",
            "max_incremental_tax_cost_usd": "100",
            "st_gain_limit_usd": "100",
            "lt_gain_limit_usd": "100",
            "max_sell_tickers_per_batch": 1,
            "max_sell_lots_per_batch": 2,
            "max_total_orders_per_batch": 2,
            "max_batch_turnover_pct": "100",
            "max_sector_drift_pp": None,
            "objective_band_weight": "0",
            "objective_allocation_weight": "0",
            "objective_tax_weight": "1",
            "objective_cleanup_weight": "0",
        }
    )
    draft_response = client.post(
        "/api/v1/policy/drafts",
        json={
            "source_revision_id": active["id"],
            "settings": settings,
            "sleeves": [
                {
                    "sleeve_key": "equity",
                    "display_name": "Synthetic equities",
                    "sort_order": 0,
                    "parent_sleeve_key": None,
                    "target_pct": "90",
                    "drift_band_pp": "10",
                    "is_direct_index_container": True,
                    "is_direct_index_sleeve": False,
                    "is_transition_destination": False,
                    "is_cash_sleeve": False,
                    "enabled": True,
                },
                {
                    "sleeve_key": "cash",
                    "display_name": "Synthetic cash",
                    "sort_order": 1,
                    "parent_sleeve_key": None,
                    "target_pct": "10",
                    "drift_band_pp": "10",
                    "is_direct_index_container": False,
                    "is_direct_index_sleeve": False,
                    "is_transition_destination": False,
                    "is_cash_sleeve": True,
                    "enabled": True,
                },
            ],
            "allowed_securities": [
                {
                    "ticker": "VTI",
                    "sleeve_key": "equity",
                    "sub_sleeve_key": None,
                    "priority": 1,
                    "enabled": True,
                }
            ],
            "overrides": [],
            "reassignments": {"direct_indexing": "equity"},
        },
    )
    assert draft_response.status_code == 201, draft_response.text
    revision_id = draft_response.json()["id"]
    activation_response = client.post(f"/api/v1/policy/{revision_id}/activate")
    assert activation_response.status_code == 200, activation_response.text
    return revision_id


def _decimal(value: object) -> Decimal:
    return Decimal(str(value))


def _to_eight_places(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.00000001"))


def test_real_optimizer_http_pipeline_persists_fee_adjusted_reviewed_lots_and_reopens(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    database_path = tmp_path / "native-api-integration.sqlite3"
    database_url = f"sqlite:///{database_path}"
    snapshot = _fee_adjusted_snapshot()
    broker = FakeBroker(snapshot)
    app = app_factory(database_url=database_url, broker=broker, seed_demo_data=True)

    with TestClient(app, base_url="http://localhost") as client:
        assert isinstance(app.state.optimizer_supervisor, ProcessSupervisor)
        assert isinstance(app.state.optimizer_validation_executor, BoundedValidationExecutor)
        policy_revision_id = _activate_test_policy(client)

        create_response = client.post(
            "/api/v1/optimizer/runs",
            json={"proposed_trade_date": TRADE_DATE.isoformat()},
        )
        assert create_response.status_code == 201, create_response.text
        initial = create_response.json()
        run_id = initial["run_id"]
        assert initial["status"] == "complete", initial["optimizer_metrics"]

        assert "demo" not in initial
        assert initial["solver_version"] != "DEMO"
        assert initial["proposed_trade_date"] == TRADE_DATE.isoformat()
        assert initial["policy_revision_id"] == policy_revision_id
        assert initial["constraints_satisfied"] is True
        assert initial["orders_count"] == 2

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
            assert policy_provenance["id"] == policy_revision_id
            assert policy_provenance["settings"]["gain_budget_usd"] == "100"
            assert policy_provenance["settings"]["short_term_tax_rate"] == "0.3"
            assert {lot["broker_lot_id"] for lot in provenance["lots"]} == {
                OLD_LOT_ID,
                RECENT_LOT_ID,
            }

        summary_response = client.get(f"/api/v1/optimizer/runs/{run_id}")
        recommendations_response = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations")
        assert summary_response.status_code == 200, summary_response.text
        assert recommendations_response.status_code == 200, recommendations_response.text
        assert summary_response.json()["input_fingerprint"] == initial["input_fingerprint"]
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
        assert not hasattr(broker, "submit_approved_order")

    reopened_app = app_factory(
        database_url=database_url, broker=FakeBroker(snapshot), seed_demo_data=False
    )
    with TestClient(reopened_app, base_url="http://localhost") as reopened_client:
        reopened_summary = reopened_client.get(f"/api/v1/optimizer/runs/{run_id}")
        reopened_recommendations = reopened_client.get(
            f"/api/v1/optimizer/runs/{run_id}/recommendations"
        )
        assert reopened_summary.status_code == 200, reopened_summary.text
        assert reopened_recommendations.status_code == 200, reopened_recommendations.text
        assert reopened_recommendations.json() == confirmed
        assert reopened_summary.json()["policy_revision_id"] == policy_revision_id
        assert reopened_summary.json()["source_generation"] == initial["source_generation"]
        assert reopened_summary.json()["input_fingerprint"] == initial["input_fingerprint"]
        assert reopened_summary.json()["proposed_trade_date"] == TRADE_DATE.isoformat()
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
            assert policy.json()["active"] is None
            failed_run = client.post("/api/v1/optimizer/runs", json={})
            assert failed_run.status_code == 409
            assert failed_run.json()["code"] == "account_not_found"
        with app.state.session_factory() as session:
            assert session.get(Account, 1) is None
            assert session.scalar(select(PolicyRevision.id).limit(1)) is None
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

        summary = client.get(f"/api/v1/optimizer/runs/{run_id}")
        recommendations = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations")
        assert summary.status_code == 200, summary.text
        assert recommendations.status_code == 200, recommendations.text
        assert summary.json()["status"] == "timeout"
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
