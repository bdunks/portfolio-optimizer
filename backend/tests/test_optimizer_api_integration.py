from __future__ import annotations

import csv
import io
import json
import os
import time
from collections.abc import Callable
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.broker.fake import FakeBroker
from app.db.models import (
    Account,
    CurrentPosition,
    OptimizerRun,
    Policy,
    RecommendationGroup,
    RecommendationLeg,
)
from app.dependencies import AppOverrides
from app.domain.decimal_math import fraction_to_decimal
from app.main import create_app
from app.optimizer.core import OptimizerMetadata, OptimizerRequest, OptimizerResult
from app.optimizer.runtime import (
    DEFAULT_TIMEOUT_SECONDS,
    DEFAULT_VALIDATION_RESERVE_SECONDS,
    ProcessSupervisor,
    WorkerCapacityError,
    WorkerResult,
    WorkerTimeoutError,
)
from app.optimizer.validation import CandidateValidation
from tests.optimizer_fixture import (
    OLD_LOT_ID,
    RECENT_LOT_ID,
    SOURCE_AS_OF,
    TRADE_DATE,
    activate_test_policy,
    fee_adjusted_snapshot,
)
from tests.test_support import AppFactory


def hanging_optimizer_worker(request: OptimizerRequest, deadline: float) -> object:
    del request, deadline
    marker = os.environ.get("OPTIMIZER_TEST_HANG_MARKER")
    if marker is not None:
        Path(marker).write_text(str(os.getpid()), encoding="utf-8")
    while True:
        time.sleep(0.01)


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
        return self.outcome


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
        integer_search_complete=not incomplete,
        screened_lot_count=1 if incomplete else 0,
        selected_lot_ids=(),
        candidate_types=(),
        objective_value=None,
        baseline_objective_value=None,
        estimated_tax_benefit_usd=None,
        estimated_trading_cost_usd=None,
        exposure_coverage_complete=None,
        rounding_attempts=0,
        warnings=("tax_region_search_incomplete_deadline_or_solver",) if incomplete else (),
    )
    return OptimizerResult(status, (), metadata)


def _assert_process_reaped(pid: int) -> None:
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def _decimal(value: object) -> Decimal:
    return Decimal(str(value))


def _to_eight_places(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.00000001"))


def test_real_optimizer_run_persists_fee_adjusted_lots_and_frozen_inputs(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    database_url = f"sqlite:///{tmp_path / 'optimizer-run.sqlite3'}"
    snapshot = fee_adjusted_snapshot()
    app = app_factory(database_url=database_url, broker=FakeBroker(snapshot), seed_demo_data=True)
    with TestClient(app, base_url="http://localhost") as client:
        policy_revision_id = activate_test_policy(client)
        created = client.post(
            "/api/v1/optimizer/runs",
            json={"proposed_trade_date": TRADE_DATE.isoformat()},
        )
        assert created.status_code == 201, created.text
        initial = created.json()
        run_id = initial["run_id"]
        assert initial["status"] == "complete"
        assert initial["policy_revision_id"] == policy_revision_id
        assert initial["proposed_trade_date"] == TRADE_DATE.isoformat()
        assert initial["constraints_satisfied"] is True
        assert initial["orders_count"] == 2
        assert initial["frozen_display_context"]["available"] is True
        assert initial["frozen_display_context"]["source"] == "frozen_input_bundle"
        assert "demo" not in initial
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

        legs = initial["consolidated_legs"]
        sells = [leg for leg in legs if leg["side"] == "SELL"]
        buys = [leg for leg in legs if leg["side"] == "BUY"]
        assert len(sells) == len(buys) == 1
        sell, buy = sells[0], buys[0]
        assert sell["ticker"] == "AAPL"
        assert buy["ticker"] == "VTI"
        assert buy["dependencies"] == [sell["leg_id"]]
        assert sell["estimated_unit_price_usd"] == "100"
        assert buy["estimated_unit_price_usd"] == "200"
        assert _decimal(initial["optimizer_metrics"]["estimated_trading_cost_usd"]) == Decimal(0)

        selected_lots = {lot["broker_lot_id"]: lot for lot in sell["selected_lots"]}
        assert set(selected_lots) == {OLD_LOT_ID, RECENT_LOT_ID}
        old_shares = _decimal(selected_lots[OLD_LOT_ID]["shares"])
        recent_shares = _decimal(selected_lots[RECENT_LOT_ID]["shares"])
        assert Decimal(0) < old_shares <= Decimal(10)
        assert old_shares.to_integral_value() == old_shares
        assert recent_shares == Decimal(1)
        assert selected_lots[OLD_LOT_ID]["st_lt"] == "LT"
        assert selected_lots[RECENT_LOT_ID]["st_lt"] == "ST"
        assert _decimal(selected_lots[OLD_LOT_ID]["adjusted_basis_usd"]) == Decimal(110)
        assert _decimal(selected_lots[RECENT_LOT_ID]["adjusted_basis_usd"]) == Decimal(95)
        with localcontext() as context:
            context.prec = 100
            expected_old_realized = (Decimal(100) - Decimal(110)) * old_shares
            expected_recent_realized = (Decimal(100) - Decimal(95)) * recent_shares
            expected_net_realized = expected_old_realized + expected_recent_realized
        assert _to_eight_places(_decimal(selected_lots[OLD_LOT_ID]["realized_pl_usd"])) == (
            _to_eight_places(expected_old_realized)
        )
        assert _to_eight_places(_decimal(selected_lots[RECENT_LOT_ID]["realized_pl_usd"])) == (
            _to_eight_places(expected_recent_realized)
        )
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
        assert _to_eight_places(
            _decimal(sell["net_lt_realized_usd"]) + _decimal(sell["net_st_realized_usd"])
        ) == _to_eight_places(expected_net_realized)
        sell_notional = _decimal(sell["shares"]) * _decimal(sell["estimated_unit_price_usd"])
        buy_notional = _decimal(buy["shares"]) * _decimal(buy["estimated_unit_price_usd"])
        assert _decimal(initial["cash_after_usd"]) == (
            _decimal(initial["cash_before_usd"]) + sell_notional - buy_notional
        )

        wash = client.get("/api/v1/wash-sales").json()
        assert wash["proposed_restrictions"] == [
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
        assert wash["proposed_restrictions"][0]["run_id"] == run_id

        with app.state.runtime.session_factory() as session:
            saved_run = session.get(OptimizerRun, run_id)
            assert saved_run is not None
            assert saved_run.policy_revision_id == policy_revision_id
            assert saved_run.source_generation == initial["source_generation"]
            assert saved_run.input_fingerprint == initial["input_fingerprint"]
            assert saved_run.as_of == SOURCE_AS_OF
            assert saved_run.proposed_trade_date == TRADE_DATE
            provenance = saved_run.frozen_input_bundle
            assert provenance["proposed_trade_date"] == TRADE_DATE.isoformat()
            assert provenance["input_fingerprint"] == saved_run.input_fingerprint
            assert provenance["source_checksum"] == initial["source_checksum"]
            assert provenance["source_metadata"]["transaction_history_complete"] is True
            assert provenance["source_metadata"]["transaction_history_start_date"] == "2025-09-01"
            assert (
                provenance["source_metadata"]["transaction_history_end_date"]
                == TRADE_DATE.isoformat()
            )
            assert provenance["source_metadata"]["lookthrough_complete"] is True
            assert provenance["policy"]["revision_id"] == policy_revision_id
            assert provenance["policy"]["settings"]["gain_budget_usd"] == "100"
            assert provenance["policy"]["settings"]["short_term_tax_rate"] == "0.3"
            assert provenance["policy"]["allocation"]["us_etf_target_pct"] == "100"
            assert {lot["broker_lot_id"] for lot in provenance["lots"]} == {
                OLD_LOT_ID,
                RECENT_LOT_ID,
            }

        readback = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations")
        assert readback.status_code == 200, readback.text
        assert readback.json()["input_fingerprint"] == initial["input_fingerprint"]
        assert readback.json()["consolidated_legs"] == legs


def test_etrade_run_reports_exact_position_mark_notional(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    database_url = f"sqlite:///{tmp_path / 'etrade-notional.sqlite3'}"
    snapshot = fee_adjusted_snapshot()
    aapl_position = snapshot.positions[0]
    vti_position = aapl_position.model_copy(
        update={
            "ticker": "VTI",
            "asset_type": "ETF",
            "shares": Decimal(3),
            "market_value_usd": Decimal(2),
        }
    )
    vti_lot = snapshot.lots[0].model_copy(
        update={
            "ticker": "VTI",
            "broker_lot_id": "VTI-EXACT-MARK",
            "shares": Decimal(3),
            "available_shares": Decimal(3),
            "adjusted_unit_basis_usd": Decimal("0.1"),
            "broker_total_cost_usd": Decimal("0.3"),
        }
    )
    snapshot = snapshot.model_copy(
        update={
            "source": "ETRADE",
            "positions": [*snapshot.positions, vti_position],
            "lots": [*snapshot.lots, vti_lot],
            "quotes": [],
            "coverage": snapshot.coverage.model_copy(update={"quotes": False}),
        }
    )
    app = app_factory(
        database_url=database_url,
        broker=FakeBroker(snapshot),
        seed_demo_data=True,
    )

    with TestClient(app, base_url="http://localhost") as client:
        activate_test_policy(client)
        synced = client.post("/api/v1/portfolio/sync")
        assert synced.status_code == 200, synced.text
        created = client.post(
            "/api/v1/optimizer/runs",
            json={"proposed_trade_date": TRADE_DATE.isoformat()},
        )
        assert created.status_code == 201, created.text
        run_id = created.json()["run_id"]
        recommendations = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations")
        assert recommendations.status_code == 200, recommendations.text
        legs = recommendations.json()["consolidated_legs"]
        sells = [leg for leg in legs if leg["side"] == "SELL"]
        buys = [leg for leg in legs if leg["side"] == "BUY"]

        assert len(sells) == len(buys) == 1
        assert buys[0]["ticker"] == "VTI"
        assert buys[0]["estimated_unit_price_usd"] == "0.666666666667"
        exact_notional = fraction_to_decimal(Fraction(2, 3) * Fraction(Decimal(buys[0]["shares"])))
        assert buys[0]["estimated_notional_usd"] == str(exact_notional)
        assert Decimal(buys[0]["estimated_notional_usd"]) != (
            Decimal(buys[0]["estimated_unit_price_usd"]) * Decimal(buys[0]["shares"])
        )

        assert str(exact_notional) in {
            group["impact"]["replacement_buy_cost_usd"]
            for group in recommendations.json()["groups"]
        }
        assert sells[0]["estimated_notional_usd"] in {
            group["impact"]["sell_proceeds_usd"] for group in recommendations.json()["groups"]
        }


def test_lot_review_export_policy_revision_and_restart_are_persisted(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    database_url = f"sqlite:///{tmp_path / 'optimizer-review.sqlite3'}"
    snapshot = fee_adjusted_snapshot()
    broker = FakeBroker(snapshot)
    app = app_factory(database_url=database_url, broker=broker, seed_demo_data=True)
    with TestClient(app, base_url="http://localhost") as client:
        policy_revision_id = activate_test_policy(client)
        created = client.post(
            "/api/v1/optimizer/runs",
            json={"proposed_trade_date": TRADE_DATE.isoformat()},
        )
        assert created.status_code == 201, created.text
        initial = created.json()
        run_id = initial["run_id"]

        empty = client.post(
            f"/api/v1/optimizer/runs/{run_id}/selection",
            json={"selected_group_ids": [], "selected_sell_lots": {}},
        )
        assert empty.status_code == 200, empty.text
        assert not any(group["selected"] for group in empty.json()["groups"])
        assert all(leg["shares"] == "0" for leg in empty.json()["consolidated_legs"])
        assert client.get("/api/v1/wash-sales").json()["proposed_restrictions"] == []

        intent = client.post(
            f"/api/v1/optimizer/runs/{run_id}/lot-review-intent",
            json={
                "source_generation": initial["source_generation"],
                "broker_lot_ids": [OLD_LOT_ID, RECENT_LOT_ID],
            },
        )
        assert intent.status_code == 200, intent.text
        confirmed = intent.json()
        confirmed_legs = cast(list[dict[str, object]], confirmed["consolidated_legs"])
        confirmed_sell = next(leg for leg in confirmed_legs if leg["side"] == "SELL")
        confirmed_sell_lots = cast(list[dict[str, object]], confirmed_sell["selected_lots"])
        assert confirmed["constraints_satisfied"] is True
        assert confirmed["orders_count"] == 2
        assert {str(lot["broker_lot_id"]) for lot in confirmed_sell_lots} == {
            OLD_LOT_ID,
            RECENT_LOT_ID,
        }
        assert all(lot["selected"] is True for lot in confirmed_sell_lots)
        confirmed_buy = next(leg for leg in confirmed_legs if leg["side"] == "BUY")
        assert confirmed["status"] == "complete"
        assert all(
            _decimal(leg["shares"]).to_integral_value() == _decimal(leg["shares"])
            for leg in confirmed_legs
        )
        assert confirmed_buy["dependencies"] == [confirmed_sell["leg_id"]]
        assert _decimal(confirmed["optimizer_metrics"]["estimated_trading_cost_usd"]) == Decimal(0)
        confirmed_cash = (
            _decimal(confirmed["cash_before_usd"])
            + _decimal(confirmed_sell["shares"])
            * _decimal(confirmed_sell["estimated_unit_price_usd"])
            - _decimal(confirmed_buy["shares"])
            * _decimal(confirmed_buy["estimated_unit_price_usd"])
        )
        assert _decimal(confirmed["cash_after_usd"]) == confirmed_cash
        assert client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations").json() == confirmed
        restrictions = client.get("/api/v1/wash-sales").json()["proposed_restrictions"]
        assert [row["ticker"] for row in restrictions] == ["AAPL"]
        assert restrictions[0]["run_id"] == run_id

        json_export = client.get(f"/api/v1/optimizer/runs/{run_id}/export?format=json")
        assert json_export.status_code == 200, json_export.text
        exported = json_export.json()
        assert exported["metadata"]["run_id"] == run_id
        assert "mode" not in exported["metadata"]
        assert "demo" not in exported["metadata"]
        assert exported["run"]["groups"] == confirmed["groups"]
        assert exported["run"]["consolidated_legs"] == confirmed["consolidated_legs"]
        assert set(exported["metadata"]) == {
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
        rows = list(csv.DictReader(io.StringIO(csv_export.text)))
        assert rows[0]["record_type"] == "metadata"
        assert rows[0]["proposed_trade_date"] == TRADE_DATE.isoformat()
        metadata_row = rows[0]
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
        for field in ("portfolio_effects", "frozen_display_context"):
            assert json.loads(metadata_row[f"{field}_json"]) == confirmed[field]

        csv_legs = {row["leg_id"] for row in rows[1:] if row["leg_id"]}
        assert csv_legs == {leg["leg_id"] for leg in confirmed_legs}
        for leg in confirmed_legs:
            for row in rows[1:]:
                if row["leg_id"] != leg["leg_id"]:
                    continue
                assert row["shares"] == str(leg["shares"])
                assert row["estimated_notional_usd"] == str(leg["estimated_notional_usd"])
                assert json.loads(row["dependencies"]) == leg["dependencies"]
                assert json.loads(row["group_ids"]) == leg["group_ids"]

        sell_rows = [row for row in rows[1:] if row["broker_lot_id"]]
        csv_lots = {row["broker_lot_id"]: row for row in sell_rows}
        expected_lots = {str(lot["broker_lot_id"]): lot for lot in confirmed_sell_lots}
        assert len(sell_rows) == len(expected_lots)
        assert set(csv_lots) == set(expected_lots)
        approximate_lots = confirmed["optimizer_metrics"]["approximate_unit_basis_lot_ids"]
        for lot_id, lot in expected_lots.items():
            row = csv_lots[lot_id]
            assert row["leg_id"] == confirmed_sell["leg_id"]
            assert row["lot_shares"] == str(lot["shares"])
            assert row["acquired_date"] == str(lot["acquired_date"])
            assert row["adjusted_basis_usd"] == str(lot["adjusted_basis_usd"])
            assert row["unit_basis_approximate"] == str(lot_id in approximate_lots)
            assert row["st_lt"] == str(lot["st_lt"])
            assert row["realized_pl_usd"] == str(lot["realized_pl_usd"])
            assert row["lot_selected"] == str(lot["selected"])
        assert "mode" not in metadata_row
        assert "demo" not in metadata_row

        policy_payload = client.get("/api/v1/policy").json()
        policy = cast(dict[str, object] | None, policy_payload["policy"])
        assert policy is not None
        settings = cast(dict[str, object], policy["settings"])
        sleeves = cast(list[dict[str, object]], policy["sleeves"])
        changed_policy = {**policy, "settings": {**settings, "gain_budget_usd": "777"}}
        us_sleeve = next(
            sleeve for sleeve in sleeves if sleeve["is_direct_index_container"] is True
        )
        previous_candidates = cast(list[str], us_sleeve["etfs"])
        assert "ZZZZ" not in previous_candidates
        us_sleeve["etfs"] = [*previous_candidates, "ZZZZ"]
        saved_policy = client.put("/api/v1/policy", json=changed_policy)
        assert saved_policy.status_code == 200, saved_policy.text
        after_policy_change = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations").json()
        assert after_policy_change == confirmed
        assert after_policy_change["policy_revision_id"] == policy_revision_id
        assert client.get("/api/v1/wash-sales").json()["proposed_restrictions"] == []
        assert broker.fetch_count == 1

    restarted = app_factory(
        database_url=database_url,
        broker=FakeBroker(snapshot),
        seed_demo_data=False,
    )
    with TestClient(restarted, base_url="http://localhost") as client:
        readback = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations")
        assert readback.status_code == 200, readback.text
        assert readback.json() == confirmed
        assert readback.json()["policy_revision_id"] == policy_revision_id
        assert restarted.state.runtime.broker.fetch_count == 0


def test_optimizer_api_capacity_and_owner_validation_timeout_are_truthful(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app = app_factory(
        database_url=f"sqlite:///{tmp_path / 'optimizer-worker-outcomes.sqlite3'}",
        broker=FakeBroker(FakeBroker.demo_snapshot()),
        seed_demo_data=True,
    )
    with TestClient(app, base_url="http://localhost") as client:
        activate_test_policy(client)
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
                exposure_coverage=None,
                objective_value=None,
                estimated_tax_benefit_usd=None,
                estimated_trading_cost_usd=None,
            )
        )
        rejected = client.post("/api/v1/optimizer/runs", json={})
        assert rejected.status_code == 422, rejected.text
        assert rejected.json()["code"] == "optimizer_candidate_rejected"
        assert "source_sync_incomplete_or_unknown" in rejected.json()["details"]["reasons"]
        with app.state.runtime.session_factory() as session:
            assert session.scalar(select(func.count()).select_from(OptimizerRun)) == 0

        app.state.runtime.optimizer_validation_executor = _InjectedValidationExecutor(
            WorkerTimeoutError("owner validation deadline")
        )
        timeout = client.post("/api/v1/optimizer/runs", json={})
        assert timeout.status_code == 504, timeout.text
        assert timeout.json()["code"] == "optimizer_timeout"
        run_id = timeout.json()["details"]["run_id"]
        recommendations = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations").json()
        assert recommendations["status"] == "timeout"
        assert recommendations["groups"] == []
        assert recommendations["consolidated_legs"] == []
        assert recommendations["optimizer_metrics"]["orders_count"] == 0
        with app.state.runtime.session_factory() as session:
            saved_run = session.get(OptimizerRun, run_id)
            assert saved_run is not None
            assert saved_run.status == "TIMEOUT"
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(RecommendationGroup)
                    .where(RecommendationGroup.run_id == run_id)
                )
                == 0
            )


def test_optimizer_api_incomplete_result_and_stale_initial_run_do_not_publish(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app = app_factory(
        database_url=f"sqlite:///{tmp_path / 'optimizer-incomplete-outcome.sqlite3'}",
        broker=FakeBroker(FakeBroker.demo_snapshot()),
        seed_demo_data=True,
    )
    with TestClient(app, base_url="http://localhost") as client:
        activate_test_policy(client)
        app.state.runtime.optimizer_supervisor = _InjectedOptimizerSupervisor(
            lambda request: _candidate_result(request, "search_incomplete")
        )
        incomplete = client.post("/api/v1/optimizer/runs", json={})
        assert incomplete.status_code == 201, incomplete.text
        incomplete_run_id = incomplete.json()["run_id"]
        incomplete_readback = client.get(
            f"/api/v1/optimizer/runs/{incomplete_run_id}/recommendations"
        ).json()
        assert incomplete_readback["status"] == "failed"
        metrics = incomplete_readback["optimizer_metrics"]
        assert metrics["optimizer_status"] == "search_incomplete"
        assert metrics["search_evidence"]["search_state"] == "incomplete"
        assert metrics["search_evidence"]["feasibility_proven"] is False
        assert "search_incomplete_no_feasibility_claim" in incomplete_readback["warnings"]
        assert incomplete_readback["groups"] == []
        assert incomplete_readback["consolidated_legs"] == []

        def change_saved_policy_revision(_request: OptimizerRequest) -> None:
            with app.state.runtime.session_factory.begin() as session:
                policy = session.get(Policy, 1)
                assert policy is not None
                policy.save_token = str(uuid4())

        app.state.runtime.optimizer_supervisor = _InjectedOptimizerSupervisor(
            lambda request: _candidate_result(request, "search_incomplete"),
            before_return=change_saved_policy_revision,
        )
        stale = client.post("/api/v1/optimizer/runs", json={})
        assert stale.status_code == 409, stale.text
        assert stale.json()["code"] == "stale_optimizer_input"
        with app.state.runtime.session_factory() as session:
            assert session.scalar(select(func.count()).select_from(OptimizerRun)) == 1
        assert (
            client.get(f"/api/v1/optimizer/runs/{incomplete_run_id}/recommendations").json()
            == incomplete_readback
        )


def test_optimizer_api_subset_incomplete_and_timeout_preserve_saved_readback(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app = app_factory(
        database_url=f"sqlite:///{tmp_path / 'optimizer-subset-outcomes.sqlite3'}",
        broker=FakeBroker(fee_adjusted_snapshot()),
        seed_demo_data=True,
    )
    with TestClient(app, base_url="http://localhost") as client:
        activate_test_policy(client)
        created = client.post(
            "/api/v1/optimizer/runs", json={"proposed_trade_date": TRADE_DATE.isoformat()}
        )
        assert created.status_code == 201, created.text
        run_id = created.json()["run_id"]
        before = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations").json()
        assert before["status"] == "complete"
        assert before["groups"]
        assert before["consolidated_legs"]
        group_id = before["groups"][0]["group_id"]
        selection_url = f"/api/v1/optimizer/runs/{run_id}/selection"
        selection_request: dict[str, object] = {
            "selected_group_ids": [group_id],
            "selected_sell_lots": {},
        }

        app.state.runtime.optimizer_supervisor = _InjectedOptimizerSupervisor(
            lambda request: _candidate_result(request, "search_incomplete")
        )
        incomplete = client.post(selection_url, json=selection_request)
        assert incomplete.status_code == 422, incomplete.text
        assert incomplete.json()["code"] == "optimizer_subset_rejected"
        assert incomplete.json()["details"]["basket_unchanged"] is True
        assert client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations").json() == before

        app.state.runtime.optimizer_supervisor = _InjectedOptimizerSupervisor(
            WorkerTimeoutError("subset worker deadline")
        )
        timeout = client.post(selection_url, json=selection_request)
        assert timeout.status_code == 504, timeout.text
        assert timeout.json()["code"] == "optimizer_timeout"
        assert timeout.json()["details"]["basket_unchanged"] is True
        assert client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations").json() == before


def test_empty_production_database_does_not_seed_fake_portfolio_or_policy(tmp_path: Path) -> None:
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
            assert "demo" not in portfolio.json()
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


def test_real_optimizer_http_hang_persists_timeout_and_reaps_spawned_worker(
    app_factory: AppFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "forced-hang.sqlite3"
    marker_path = tmp_path / "worker-child.pid"
    monkeypatch.setenv("OPTIMIZER_TEST_HANG_MARKER", str(marker_path))
    broker = FakeBroker(FakeBroker.demo_snapshot())
    app = app_factory(database_url=f"sqlite:///{database_path}", broker=broker, seed_demo_data=True)
    supervisor = app.state.runtime.optimizer_supervisor
    assert isinstance(supervisor, ProcessSupervisor)

    class HangingWorkerAdapter:
        def __init__(self, process_supervisor: ProcessSupervisor) -> None:
            self.process_supervisor = process_supervisor

        async def run(
            self,
            worker_input: OptimizerRequest,
            worker: Callable[[OptimizerRequest, float], object],
            *,
            timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
            validation_reserve_seconds: float = DEFAULT_VALIDATION_RESERVE_SECONDS,
        ) -> WorkerResult[object]:
            del worker, timeout_seconds, validation_reserve_seconds
            return await self.process_supervisor.run(
                worker_input,
                hanging_optimizer_worker,
                timeout_seconds=3.0,
                validation_reserve_seconds=0.2,
            )

    app.state.runtime.optimizer_supervisor = HangingWorkerAdapter(supervisor)

    with TestClient(app, base_url="http://localhost") as client:
        response = client.post("/api/v1/optimizer/runs", json={})
        assert response.status_code == 504, response.text
        body = response.json()
        assert body["code"] == "optimizer_timeout"
        run_id = body["details"]["run_id"]
        assert run_id

        child_pid = int(marker_path.read_text(encoding="utf-8"))
        _assert_process_reaped(child_pid)
        assert supervisor.active_workers == 0

        recommendations = client.get(f"/api/v1/optimizer/runs/{run_id}/recommendations")
        assert recommendations.status_code == 200, recommendations.text
        assert recommendations.json()["status"] == "timeout"
        assert recommendations.json()["groups"] == []
        assert recommendations.json()["consolidated_legs"] == []
        with app.state.runtime.session_factory() as session:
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
    try:
        # Sync rejects this state; stale persisted read models must still fail closed.
        with app.state.runtime.session_factory.begin() as session:
            position = session.scalar(select(CurrentPosition))
            assert position is not None
            position.shares += Decimal("0.25")
        with TestClient(app, base_url="http://localhost") as client:
            activate_test_policy(client)
            status = client.get("/api/v1/lots").json()["cache"]
            assert status["freshness"] == "stale"
            assert status["quantity_coverage_complete"] is False
            rejected = client.post("/api/v1/optimizer/runs", json={})
            assert rejected.status_code == 422, rejected.text
            assert rejected.json()["code"] == "incomplete_lots"
    finally:
        app.state.runtime.engine.dispose()


@pytest.mark.parametrize(
    (
        "lot_shares",
        "position_value",
        "authoritative_total",
        "unit_basis",
        "total_basis",
        "unrealized_pl",
        "approximate",
    ),
    [
        (Decimal(10), Decimal(1100), Decimal(500), "50", "500", "500", False),
        (Decimal(3), Decimal(400), Decimal(1), "0.333333333333", "1", "299", True),
    ],
)
def test_lot_api_uses_authoritative_total_and_flags_approximation(
    app_factory: AppFactory,
    tmp_path: Path,
    lot_shares: Decimal,
    position_value: Decimal,
    authoritative_total: Decimal,
    unit_basis: str,
    total_basis: str,
    unrealized_pl: str,
    approximate: bool,
) -> None:
    snapshot = fee_adjusted_snapshot()
    old_lot = next(lot for lot in snapshot.lots if lot.broker_lot_id == OLD_LOT_ID)
    updated_lot = old_lot.model_copy(
        update={
            "shares": lot_shares,
            "available_shares": lot_shares,
            "adjusted_unit_basis_usd": Decimal(120),
            "broker_total_cost_usd": authoritative_total,
            "broker_total_cost_source_usd": authoritative_total,
        }
    )
    position = snapshot.positions[0].model_copy(
        update={"shares": lot_shares + Decimal(1), "market_value_usd": position_value}
    )
    snapshot = snapshot.model_copy(
        update={
            "positions": [position],
            "lots": [
                updated_lot if lot.broker_lot_id == OLD_LOT_ID else lot for lot in snapshot.lots
            ],
        }
    )
    app = app_factory(
        database_url=f"sqlite:///{tmp_path / 'lot-basis-report.sqlite3'}",
        broker=FakeBroker(snapshot),
        seed_demo_data=True,
    )
    try:
        with TestClient(app, base_url="http://localhost") as client:
            activate_test_policy(client)
            row = next(
                item
                for item in client.get("/api/v1/lots?ticker=AAPL").json()["items"]
                if item["broker_lot_id"] == OLD_LOT_ID
            )
            assert row["adjusted_unit_basis_usd"] == unit_basis
            assert row["adjusted_total_basis_usd"] == total_basis
            assert row["unrealized_pl_usd"] == unrealized_pl
            assert ("lot_unit_basis_approximate" in row["quality_flags"]) is approximate
    finally:
        app.state.runtime.engine.dispose()
