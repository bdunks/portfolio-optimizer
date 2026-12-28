"""Offline order decisions using the normal published plan and a mocked adapter boundary."""

import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import cast
from unittest.mock import Mock, create_autospec
from uuid import uuid4

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.broker.etrade_preview import equity_ticket
from app.broker.etrade_read import EtradeAccountCandidate, EtradeReadAdapter
from app.dependencies import PlacementRelease
from app.domain.trade_dates import current_eastern_trade_date
from app.optimizer.core import OptimizerRequest, OptimizerResult
from app.optimizer.runtime import StageReporter
from app.schemas import (
    BrokerOrder,
    BrokerOrderDetail,
    BrokerOrderLeg,
    BrokerPreviewTerms,
    FundingCheckResponse,
    InspectedLot,
    OrderCheckResponse,
    OrderPreviewResponse,
    OrderReviewResponse,
    PositionCheckResponse,
)
from tests.etrade_read_support import adapter, response
from tests.etrade_snapshot_support import lot
from tests.policy_fixture import activate_test_policy
from tests.published_plan_support import PlanTemplates
from tests.test_optimizer_api_integration import (
    _app,
    _mixed_estimate_app,
    _mixed_partial_stock_basket,
)
from tests.test_support import AppFactory

type Ticket = tuple[TestClient, Mock, str, dict[str, object]]


def _preview_basket(request: OptimizerRequest, report: StageReporter) -> OptimizerResult:
    result = _mixed_partial_stock_basket(request, report)
    sell, buy = result.legs
    allocations = tuple(
        replace(allocation, broker_lot_id=name)
        for allocation, name in zip(sell.selected_lots, ("101", "102"), strict=True)
    )
    return replace(result, legs=(replace(sell, selected_lots=allocations), buy))


@pytest.fixture
def ticket(
    app_factory: AppFactory,
    tmp_path: Path,
    request: pytest.FixtureRequest,
    plan_templates: PlanTemplates,
) -> Iterator[Ticket]:
    day = current_eastern_trade_date()
    scenario = getattr(request, "param", "BUY")
    sell = scenario in {"SELL", "SELL_TODAY", "SELL_GAIN"}
    clock = (
        datetime(day.year, 1, 1, 5, tzinfo=UTC)
        if scenario != "BUY"
        else datetime(day.year, day.month, day.day, 16, tzinfo=UTC)
    )

    def build(folder: Path) -> tuple[FastAPI, TestClient]:
        if scenario == "UNMAPPABLE":
            app, client, _ = _mixed_estimate_app(app_factory, folder)
        elif sell:
            app, client = _app(
                app_factory,
                folder,
                "sell.sqlite3",
                holding="AAPL",
                holding_shares=Decimal(24),
                snapshot_at=clock,
                worker=_preview_basket,
                lots=tuple(
                    lot(
                        lot_id=name,
                        shares=Decimal(12),
                        total_cost=Decimal(cost),
                        acquired_ms=int((clock - timedelta(days=age)).timestamp()) * 1000,
                    )
                    for name, cost, age in (
                        ("101", 1202, 540),
                        ("102", 1202 if scenario == "SELL_GAIN" else 1210, 180),
                    )
                ),
            )
            activate_test_policy(client, candidate_ticker="ITOT", replacement_ticker="VTI")
            policy = client.get("/api/v1/policy").json()["policy"]
            policy["settings"].update(stock_exit="full", ytd_realized_st_usd="-2999.9")
            assert client.put("/api/v1/policy", json=policy).is_success
        else:
            app, client = _app(
                app_factory, folder, "preview.sqlite3", holding="AAA", snapshot_at=clock
            )
            activate_test_policy(client, allocation_targets=("100", "0"))
        return app, client

    path = tmp_path / "preview.sqlite3"
    trade_date = clock.date() if scenario == "SELL" else day
    if scenario == "GAP":
        trade_date = clock.date() + timedelta(days=1)
    run = plan_templates.copy_to(
        path, f"preview-{scenario.lower()}", build, trade_date=trade_date
    ).basket
    app = app_factory(database_url=f"sqlite:///{path}")
    with TestClient(app, base_url="http://localhost") as client:
        leg = run["consolidated_legs"][0]
        url = f"/api/v1/orders/{leg['leg_id']}/preview"
        identity = {"run_id": run["run_id"], "basket_revision": run["basket_revision"]}
        broker = create_autospec(EtradeReadAdapter, instance=True)
        app.state.runtime.broker = broker
        broker.preview_session_id.return_value = "offline-session"
        listing = OrderCheckResponse(observed_at=clock, orders=[], messages=[])
        broker.check_funding.return_value = FundingCheckResponse(
            ticker=leg["ticker"],
            listing=listing,
            investable_cash_usd="1234",
            settled_buying_power_usd="987.654321098765432",
            open_order_cash_usd="0",
            withheld_purchase_power_usd="0",
            withheld_withdrawal_usd="2000",
            unsettled_cash_usd="0",
            cash_call_usd="0",
            balance_as_of=None,
            balance_observed_at=clock,
            quote_observed_at=clock,
            quote_as_of=clock - timedelta(days=1),
            quote_quality="good",
            quote_status="CLOSING",
            last_trade_usd="101.21",
        )
        if sell:
            broker.check_position.return_value = PositionCheckResponse(
                ticker="AAPL",
                position_id="synthetic",
                position_quantity="24",
                position_as_of=clock,
                lots_observed_at=clock,
                open_orders=listing.model_copy(deep=True),
                lots=[
                    InspectedLot(
                        lot_id=name,
                        acquired_date=clock.date() - timedelta(days=age),
                        remaining="12",
                    )
                    for name, age in (("101", 540), ("102", 180))
                ],
            )
        broker.preview_order.return_value = (
            "opaque-preview",
            BrokerPreviewTerms(
                preview_time=None,
                market_session="REGULAR",
                execution_date=None,
                estimated_order_value_usd="987.65",
                estimated_commission_usd=None,
                estimated_fees_usd="0.01",
                estimated_net_usd=None,
                echoed_lots=None,
                messages=["Review this estimate"],
                disclosures=[],
                blockers=["Unverified terms"],
            ),
        )
        yield client, broker, url, identity
    app.state.runtime.engine.dispose()


@pytest.mark.parametrize("ticket", ["UNMAPPABLE"], indirect=True)
def test_order_preview_rejects_unmappable_lots_before_reads(ticket: Ticket) -> None:
    client, broker, url, identity = ticket
    assert client.post(url, json=identity).status_code == 409
    broker.check_funding.assert_not_called()
    broker.check_position.assert_not_called()
    broker.preview_order.assert_not_called()


def _release_ticket(ticket: Ticket, outcome: str) -> BrokerPreviewTerms:
    client, broker, url, identity = ticket
    runtime = cast(FastAPI, client.app).state.runtime
    latest = current_eastern_trade_date()
    if outcome == "new_gap":
        # The synthetic sale snapshot covers January 1 only.
        latest = max(latest, latest.replace(month=1, day=2))
    runtime.placement = PlacementRelease(
        str(identity["run_id"]),
        1,
        url.split("/")[-2],
        quote_status="REALTIME",
        quote_not_before=datetime.now(UTC),
        latest_execution=None if outcome == "unknown_window" else latest,
        omitted_charges_usd=None if outcome == "missing_fees" else Decimal("0.01"),
    )
    terms = broker.preview_order.return_value[1]
    terms.blockers.clear()
    terms.preview_time = datetime.now(UTC)
    terms.estimated_order_value_usd = "987"
    terms.estimated_fees_usd = None
    terms.estimated_commission_usd = "0"
    broker.preview_order.return_value = ("123", terms)
    funding = broker.check_funding.return_value
    funding.last_trade_usd = "100.25" if outcome == "new_gap" else "100"
    funding.quote_as_of = datetime.now(UTC)
    funding.quote_status = "CLOSING" if outcome == "stale_quote" else "REALTIME"
    return terms


@pytest.mark.parametrize(
    ("ticket", "outcome"),
    [
        ("BUY", "missing_fees"),
        ("BUY", "stale_quote"),
        ("SELL_TODAY", "unknown_window"),
        ("SELL_TODAY", "late_date"),
        ("BUY", "stop_during_preview"),
    ],
    indirect=["ticket"],
)
def test_preview_withholds_unusable_approval(ticket: Ticket, outcome: str) -> None:
    client, broker, url, identity = ticket
    terms = _release_ticket(ticket, outcome)
    if outcome == "late_date":
        terms.execution_date = current_eastern_trade_date() + timedelta(days=1)
    if outcome == "stop_during_preview":

        def stop(*args: object) -> tuple[str, BrokerPreviewTerms]:
            assert client.post("/api/v1/orders/stop").status_code == 204
            return "123", terms

        broker.preview_order.side_effect = stop
    preview = client.post(url, json=identity).json()
    assert preview["approval_token"] is None
    assert preview["blockers"]


def _approve(ticket: Ticket, outcome: str) -> dict[str, object]:
    client, broker, url, identity = ticket
    terms = _release_ticket(ticket, outcome)
    preview = client.post(url, json=identity).json()
    assert preview["approval_token"]
    assert terms.preview_time is not None
    assert datetime.fromisoformat(preview["expires_at"]) == terms.preview_time + timedelta(
        seconds=155
    )
    if outcome == "new_gap":
        assert not preview["warnings"]
    account = broker.preview_order.call_args.args[2]
    broker.placement_account.return_value = EtradeAccountCandidate(
        account, "Synthetic", "CASH", "BROKERAGE", None, "110"
    )
    return {
        "approval_token": preview["approval_token"],
        "confirm": True,
        "request_id": str(uuid4()),
    }


@pytest.mark.parametrize(
    ("ticket", "outcome"),
    [
        ("BUY", "stopped"),
        ("BUY", "shortfall"),
        ("BUY", "regressed_quote"),
        ("SELL_TODAY", "gain_overrun"),
        ("SELL_GAIN", "new_gap"),
    ],
    indirect=["ticket"],
)
def test_final_preflight_refuses_changed_evidence(ticket: Ticket, outcome: str) -> None:
    client, broker, url, _ = ticket
    approval = _approve(ticket, outcome)
    submit = url.replace("/preview", "/submit")
    origin = {"Origin": "http://localhost"}
    funding = broker.check_funding.return_value
    if outcome == "stopped":
        assert client.post("/api/v1/orders/stop", headers=origin).status_code == 204
    if outcome == "shortfall":
        funding.settled_buying_power_usd = "987"
    if outcome == "new_gap":
        funding.last_trade_usd = "99"
    if outcome == "gain_overrun":
        funding.last_trade_usd = "1000000"
    if outcome == "regressed_quote":
        funding.quote_as_of -= timedelta(days=1)
    result = client.post(submit, json=approval, headers=origin)
    if outcome == "new_gap":
        assert "wash history" in result.json()["message"]
    assert result.status_code == (503 if outcome == "stopped" else 409)
    assert client.get("/api/v1/orders/submissions").json() == []
    broker.post_placement.assert_not_called()


@pytest.mark.parametrize(
    ("ticket", "outcome"),
    [("BUY", "receipt"), ("BUY", "lost"), ("BUY", "expired_login"), ("SELL_TODAY", "receipt")],
    indirect=["ticket"],
)
def test_individual_approval_and_recovery(ticket: Ticket, outcome: str) -> None:
    client, broker, url, _ = ticket
    reader, _, transport, _ = adapter([])
    broker.preview_session_id.return_value = reader.preview_session_id()
    broker.post_placement.side_effect = reader.post_placement
    approval = _approve(ticket, outcome)
    submit = url.replace("/preview", "/submit")
    origin = {"Origin": "http://localhost"}
    review, client_id, account, _ = broker.preview_order.call_args.args
    order = json.loads(json.dumps(equity_ticket(review, client_id)["Order"]))
    if review.side == "SELL":
        leg = order[0]["Instrument"][0]
        leg["lots"] = {"lot": leg.pop("Lots")["Lot"]}
    transport.responses.append(
        requests.Timeout()
        if outcome == "lost"
        else response(
            {
                "PlaceOrderResponse": {
                    "Order": order,
                    "orderType": "EQ",
                    "accountId": "110",
                    "OrderIds": [{"orderId": 456}],
                }
            }
        )
    )
    if outcome == "lost":
        assert client.post(submit, json=approval).status_code == 403
        assert (
            client.post(submit, json={**approval, "confirm": False}, headers=origin).status_code
            == 409
        )
    result = client.post(submit, json=approval, headers=origin)
    assert result.is_success, result.text
    assert result.json() == {"broker_order_id": None if outcome == "lost" else "456"}
    if outcome == "expired_login":
        broker.preview_session_id.return_value = "replacement"
        assert client.post(submit, json=approval, headers=origin).status_code == 409
    else:
        assert client.post(submit, json=approval, headers=origin).json() == result.json()
    broker.post_placement.assert_called_once()
    request = transport.calls[-1]
    assert request.url
    assert request.url.endswith(f"/accounts/{account}/orders/place")
    assert request.method == "POST"
    assert "Authorization" in request.headers
    assert isinstance(request.body, bytes)
    body = json.loads(request.body)["PlaceOrderRequest"]
    assert body["clientOrderId"] == client_id
    assert body["PreviewIds"] == [{"previewId": 123}]
    assert broker.check_funding.call_count == 2
    (saved,) = client.get("/api/v1/orders/submissions").json()
    assert saved["status"] == (
        "May have been placed. Do not resubmit." if outcome == "lost" else "Submitted · pending"
    )


@pytest.mark.parametrize("shortfall", ["fees", "total"])
def test_order_preview_closing_quote_and_funding_shortfall(ticket: Ticket, shortfall: str) -> None:
    client, broker, url, identity = ticket
    if shortfall == "total":
        terms = broker.preview_order.return_value[1]
        terms.estimated_order_value_usd = "980"
        terms.estimated_total_usd = "987.654321098765433"
    run_url = f"/api/v1/optimizer/runs/{identity['run_id']}"
    params = {"basket_revision": str(identity["basket_revision"])}
    reopened = client.get(f"{run_url}/recommendations", params=params)
    assert reopened.is_success, reopened.text
    assert client.post(url.replace("/preview", "/review"), json=identity).is_success
    assert broker.mock_calls == []
    response = client.post(url, json=identity)
    assert response.is_success, response.text
    result = OrderPreviewResponse.model_validate(response.json())
    broker.check_position.assert_not_called()
    broker.preview_order.assert_called_once()
    review, client_id, account, login = broker.preview_order.call_args.args
    assert login == "offline-session"
    assert review == result.review
    assert review.side == "BUY"
    assert all(
        secret not in response.text
        for secret in (account, client_id, "opaque-preview", "offline-session")
    )
    assert result.quote_status == "CLOSING"
    assert result.quote_as_of == broker.check_funding.return_value.quote_as_of
    assert result.balance_as_of is None
    assert result.balance_observed_at == broker.check_funding.return_value.balance_observed_at
    assert result.open_order_cash_usd == "0"
    assert result.expires_at is not None
    assert result.expires_at < result.observed_at + timedelta(minutes=3)
    assert result.broker.blockers == ["Unverified terms"]
    assert any("exceeds" in reason for reason in result.blockers)


@pytest.mark.parametrize("ticket", ["GAP"], indirect=True)
def test_order_preview_shows_uncovered_wash_dates_for_review(ticket: Ticket) -> None:
    client, broker, url, identity = ticket
    terms = broker.preview_order.return_value[1]
    terms.estimated_order_value_usd = "100"
    terms.blockers.clear()
    response = client.post(url, json=identity)
    assert response.is_success, response.text
    result = OrderPreviewResponse.model_validate(response.json())
    day = result.review.proposed_trade_date
    assert result.warnings == [f"Check missing wash history from {day} through {day}."]
    assert not result.blockers


@pytest.mark.parametrize("ticket", ["SELL"], indirect=True)
def test_order_preview_partial_lots_and_broker_time_cap(ticket: Ticket) -> None:
    client, broker, url, identity = ticket
    reviewed = client.post(url.replace("/preview", "/review"), json=identity)
    assert reviewed.is_success, reviewed.text
    instant = datetime.now(UTC) - timedelta(seconds=45)
    terms = broker.preview_order.return_value[1]
    terms.preview_time = instant
    terms.execution_date = current_eastern_trade_date().replace(
        year=current_eastern_trade_date().year + 1, month=1, day=1
    )
    response = client.post(url, json=identity)
    assert response.is_success, response.text
    result = OrderPreviewResponse.model_validate(response.json())
    assert result.review.estimated_gain_usd is not None
    assert Decimal(reviewed.json()["estimated_gain_usd"]) == Decimal(
        result.review.estimated_gain_usd
    )
    assert result.expires_at is not None
    assert result.expires_at < instant + timedelta(minutes=3)
    assert any("tax year" in item for item in result.blockers)
    assert broker.preview_order.call_args.args[0].lots == result.review.lots
    assert {lot.lot_id: lot.shares for lot in result.review.lots} == {
        "101": "10",
        "102": "1",
    }


@pytest.mark.parametrize("ticket", ["SELL"], indirect=True)
def test_order_preview_rejects_lot_change_despite_same_position_total(ticket: Ticket) -> None:
    client, broker, url, identity = ticket
    lots = broker.check_position.return_value.lots
    lots[0].remaining, lots[1].remaining = "11", "13"
    response = client.post(url, json=identity)
    assert response.json()["code"] == "order_lots_changed"
    broker.preview_order.assert_not_called()


@pytest.mark.parametrize("field", ["investable_cash_usd", "settled_buying_power_usd"])
def test_order_preview_checks_each_balance(ticket: Ticket, field: str) -> None:
    client, broker, url, identity = ticket
    setattr(broker.check_funding.return_value, field, "0")
    assert client.post(url, json=identity).json()["code"] == "insufficient_order_funding"
    broker.preview_order.assert_not_called()


@pytest.mark.parametrize("ticket", ["SELL"], indirect=True)
def test_order_preview_blocks_competing_pending_sale(ticket: Ticket) -> None:
    client, broker, url, identity = ticket
    broker.check_position.return_value.open_orders.orders.append(
        BrokerOrder(
            order_id="synthetic",
            order_type="EQ",
            messages=[],
            details=[
                BrokerOrderDetail(
                    status="CANCEL_REQUESTED",
                    messages=[],
                    legs=[
                        BrokerOrderLeg(
                            symbol="AAPL",
                            security_type="EQ",
                            action="SELL",
                            ordered="1",
                            filled="0",
                            average_price=None,
                            progress="No fills reported",
                        )
                    ],
                )
            ],
        )
    )
    assert client.post(url, json=identity).json()["code"] == "order_conflict"
    broker.preview_order.assert_not_called()


@pytest.mark.parametrize("source", ["order", "detail", "historical"])
def test_order_preview_flags_messages_and_unreconciled_terminal_fills(
    ticket: Ticket, source: str
) -> None:
    client, broker, url, identity = ticket
    funding = broker.check_funding.return_value
    unknown = source == "order"
    detail = BrokerOrderDetail(
        status="CANCELLED",
        messages=[] if unknown else ["Review the remaining shares"],
        executed_at=funding.balance_observed_at
        + timedelta(seconds=-1 if source == "historical" else 1),
        legs=[
            BrokerOrderLeg(
                symbol=funding.ticker,
                security_type="EQ",
                action="SELL",
                ordered="2",
                filled=None if unknown else "1",
                average_price=None,
                progress="Fill unknown" if unknown else "Partially filled",
            )
        ],
    )
    funding.listing.orders.append(
        BrokerOrder(
            order_id="synthetic",
            order_type="EQ",
            details=[detail],
            messages=["Review partial fills"] if unknown else [],
        )
    )
    response = client.post(url, json=identity)
    assert response.is_success, response.text
    blockers = response.json()["blockers"]
    assert any("order-list messages" in reason for reason in blockers)
    if unknown:
        assert any("wash" in reason and "fill" in reason for reason in blockers)
    else:
        assert any("fill" in reason for reason in response.json()["warnings"]) == (
            source == "detail"
        )


def test_order_preview_flags_future_broker_time(ticket: Ticket) -> None:
    client, broker, url, identity = ticket
    broker.preview_order.return_value[1].preview_time = datetime.now(UTC) + timedelta(minutes=1)
    result = client.post(url, json=identity).json()
    assert any("local clock" in reason for reason in result["blockers"])


def test_order_preview_expired_at_receipt_never_retries(ticket: Ticket) -> None:
    client, broker, url, identity = ticket
    broker.preview_order.return_value[1].preview_time = datetime.now(UTC) - timedelta(minutes=3)
    assert client.post(url, json=identity).json()["code"] == "order_preview_expired"
    broker.preview_order.assert_called_once()


def test_order_preview_rejects_session_change_during_reads(ticket: Ticket) -> None:
    client, broker, url, identity = ticket

    def reconnect(ticker: str) -> FundingCheckResponse:
        broker.preview_session_id.return_value = "new-session"
        return broker.check_funding.return_value

    broker.check_funding.side_effect = reconnect
    assert client.post(url, json=identity).json()["code"] == "order_session_changed"
    broker.preview_order.assert_not_called()


def test_order_preview_rechecks_authority_after_broker_io(ticket: Ticket) -> None:
    client, broker, url, identity = ticket

    def change_policy(
        review: OrderReviewResponse, client_id: str, account_key: str, login: str
    ) -> tuple[str, BrokerPreviewTerms]:
        policy = client.get("/api/v1/policy").json()["policy"]
        policy["settings"].update(gain_budget_usd="0")
        assert client.put("/api/v1/policy", json=policy).is_success
        return broker.preview_order.return_value

    broker.preview_order.side_effect = change_policy
    assert client.post(url, json=identity).json()["code"] == "stale_optimizer_input"
    broker.preview_order.assert_called_once()
