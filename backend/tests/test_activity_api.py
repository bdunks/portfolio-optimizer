from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db.models import (
    Account,
    ActivityEvent,
    BrokerTransaction,
    CurrentPosition,
    CurrentQuote,
    OptimizerRun,
    Policy,
    RecommendationGroup,
    RecommendationLeg,
    Security,
    SyncState,
)
from app.optimizer.core import OPTIMIZER_IMPLEMENTATION_VERSION
from tests.optimizer_test_support import frozen_run_payload
from tests.optimizer_test_support import inputs as _optimizer_inputs


def test_delete_activity_removes_history_and_saved_runs_only(
    seeded_client: tuple[FastAPI, TestClient],
) -> None:
    app, client = seeded_client
    session_factory = app.state.runtime.session_factory
    now = datetime.now(UTC)

    run_inputs = _optimizer_inputs()
    batch: dict[str, int | str | None] = {"mode": "orders_20", "order_limit": 20}
    with session_factory.begin() as session:
        policy = session.get(Policy, 1)
        assert policy is not None
        run_inputs = replace(
            run_inputs, policy=replace(run_inputs.policy, revision_id=policy.save_token)
        )
        frozen_input_bundle, input_fingerprint = frozen_run_payload(run_inputs, batch)
        security = Security(ticker="ACTIVITYTEST", asset_type="EQUITY")
        session.add_all(
            [
                Account(
                    id=1,
                    broker_account_id_key="account-key",
                    display_name="Offline test account",
                    account_type="BROKERAGE",
                    cash_usd=Decimal(25),
                    settled_buying_power_usd=Decimal(25),
                    source="FAKE",
                    as_of=now,
                ),
                SyncState(
                    id=1,
                    current_generation=1,
                    started_at=now - timedelta(minutes=1),
                    completed_at=now,
                    complete=True,
                ),
                security,
                ActivityEvent(
                    id="current-run-event",
                    created_at=now,
                    event_type="production_optimizer_run",
                    status="complete",
                    correlation_id="current-run-correlation",
                    details={"run_id": "current-run"},
                ),
                ActivityEvent(
                    id="current-selection-event",
                    created_at=now - timedelta(seconds=1),
                    event_type="production_recommendation_selection",
                    status="complete",
                    correlation_id="current-selection-correlation",
                    details={"run_id": "current-run", "selected_group_ids": ["current-group"]},
                ),
                ActivityEvent(
                    id="sync-event",
                    created_at=now - timedelta(minutes=1),
                    event_type="sync",
                    status="complete",
                    correlation_id="sync-correlation",
                    details={"generation": 1},
                ),
            ]
        )
        session.flush()
        session.add_all(
            [
                CurrentPosition(
                    account_id=1,
                    security_id=security.id,
                    shares=Decimal(2),
                    market_value_usd=Decimal(20),
                    sync_generation=1,
                    as_of=now,
                ),
                CurrentQuote(
                    security_id=security.id,
                    bid_usd=Decimal(9),
                    ask_usd=Decimal(11),
                    last_usd=Decimal(10),
                    source="FAKE",
                    as_of=now,
                    quality="good",
                    sync_generation=1,
                ),
                BrokerTransaction(
                    id=1,
                    broker_transaction_key="broker-transaction-key",
                    account_id=1,
                    security_id=security.id,
                    transaction_kind="BUY",
                    transaction_time=now,
                    trade_date=now.date(),
                    shares=Decimal(2),
                    amount_usd=Decimal(20),
                    realized_pl_usd=None,
                    is_acquisition=True,
                    broker_lot_id="broker-lot-id",
                    source="FAKE",
                ),
                OptimizerRun(
                    id="current-run",
                    policy_revision_id=policy.save_token,
                    source_generation=run_inputs.source_generation,
                    as_of=run_inputs.account.as_of,
                    proposed_trade_date=run_inputs.proposed_trade_date,
                    solver_version=OPTIMIZER_IMPLEMENTATION_VERSION,
                    status="COMPLETE",
                    batch_settings=batch,
                    metrics={"basket_revision": 0},
                    warnings=[],
                    input_fingerprint=input_fingerprint,
                    frozen_input_bundle=frozen_input_bundle,
                ),
            ]
        )
        session.flush()
        session.add_all(
            [
                RecommendationGroup(
                    id="current-group",
                    run_id="current-run",
                    rank=1,
                    group_type="optimizer_trade",
                    rationale="Current saved basket",
                    impact={
                        "wash_status": "clear",
                        "selected_sell_lots_count": 0,
                        "sell_proceeds_usd": "0",
                        "realized_st_usd": "0",
                        "realized_lt_usd": "0",
                        "replacement_buy_shares": None,
                        "replacement_buy_cost_usd": None,
                        "cash_after_usd": None,
                        "portfolio_effects": None,
                    },
                ),
                RecommendationLeg(
                    id="current-leg",
                    group_id="current-group",
                    account_id=1,
                    security_id=security.id,
                    side="BUY",
                    shares=Decimal(1),
                    estimated_unit_price_usd=Decimal(10),
                    net_st_realized_usd=Decimal(0),
                    net_lt_realized_usd=Decimal(0),
                    sequence=1,
                    details={},
                ),
            ]
        )

    opened = client.get("/api/v1/optimizer/runs/current-run/recommendations")
    assert opened.status_code == 200

    before = client.get("/api/v1/activity")
    assert before.status_code == 200
    assert {event["id"] for event in before.json()["items"]} == {
        "current-run-event",
        "current-selection-event",
        "sync-event",
    }

    deleted = client.delete("/api/v1/activity")
    assert deleted.status_code == 204
    assert deleted.content == b""
    assert client.get("/api/v1/activity").json()["total"] == 0

    wash_review = client.get("/api/v1/wash-sales")
    assert wash_review.status_code == 200
    wash_data = wash_review.json()
    assert wash_data["history"][0]["broker_transaction_key"] == "broker-transaction-key"
    assert wash_data["acquisitions"][0]["ticker"] == "ACTIVITYTEST"
    assert wash_data["proposed_restrictions"] == []

    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(ActivityEvent)) == 0
        assert session.scalar(select(func.count()).select_from(OptimizerRun)) == 0
        assert session.scalar(select(func.count()).select_from(RecommendationGroup)) == 0
        assert session.scalar(select(func.count()).select_from(RecommendationLeg)) == 0
        assert session.get(Account, 1) is not None
        assert session.get(SyncState, 1) is not None
        assert session.scalar(select(func.count()).select_from(CurrentPosition)) == 1
        assert session.scalar(select(func.count()).select_from(CurrentQuote)) == 1
        assert session.scalar(select(func.count()).select_from(BrokerTransaction)) == 1
        assert session.get(Policy, 1) is not None
