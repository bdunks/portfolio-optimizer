"""Offline order decisions using the normal published plan and a mocked adapter boundary."""

import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, create_autospec, patch
from uuid import uuid4

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.broker.etrade_fields import EtradeAccountCandidate
from app.broker.etrade_order import preview_body
from app.broker.etrade_read import EtradeReadAdapter
from app.domain.portfolio_accounting import LotAllocation
from app.domain.trade_dates import current_eastern_trade_date
from app.optimizer.core import OptimizerRequest, OptimizerResult
from app.optimizer.runtime import StageReporter
from app.schemas import (
    BrokerPreviewTerms,
    OrderReviewResponse,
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
    allocations = (LotAllocation("101", Decimal("10.75")), LotAllocation("102", Decimal("0.25")))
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
    sell = scenario in {"SELL", "FULL", "PART", "POSITION_ONLY"}
    clock = (
        datetime(day.year, 1, 1, 5, tzinfo=UTC)
        if scenario != "BUY"
        else datetime(day.year, day.month, day.day, 16, tzinfo=UTC)
    )

    def build(folder: Path) -> tuple[FastAPI, TestClient]:
        if scenario == "UNMAPPABLE":
            app, client, _ = _mixed_estimate_app(app_factory, folder)
        elif sell:
            holdings = [("101", "10.75", 1078, 540), ("102", "0.25", 26, 180)]
            if scenario == "SELL":
                holdings = [("101", "12", 1202, 540), ("102", "12", 1210, 180)]
            elif scenario == "PART":
                holdings.append(("103", "1", 100, 450))
            position_size = sum((Decimal(size) for _, size, _, _ in holdings), Decimal(0))
            if scenario == "POSITION_ONLY":
                # The position endpoint can report less precision than remaining lot balances.
                holdings[1] = ("102", "0.251", 26, 180)
            app, client = _app(
                app_factory,
                folder,
                "sell.sqlite3",
                holding="AAPL",
                holding_shares=position_size,
                snapshot_at=clock,
                worker=_preview_basket,
                lots=tuple(
                    lot(
                        lot_id=name,
                        shares=Decimal(size),
                        total_cost=Decimal(cost),
                        acquired_ms=int((clock - timedelta(days=age)).timestamp()) * 1000,
                    )
                    for name, size, cost, age in holdings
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
    trade_date = clock.date() if sell else day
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


def _set_approvable_preview(ticket: Ticket) -> BrokerPreviewTerms:
    _, broker, _, _ = ticket
    terms = broker.preview_order.return_value[1]
    terms.blockers.clear()
    terms.preview_time = datetime.now(UTC)
    terms.estimated_fees_usd = None
    broker.preview_order.return_value = ("123", terms)
    return terms


def test_preview_rejects_changed_login(ticket: Ticket) -> None:
    client, broker, url, identity = ticket
    terms = _set_approvable_preview(ticket)

    def reconnect(*args: object) -> tuple[str, BrokerPreviewTerms]:
        broker.preview_session_id.return_value = "new-session"
        return "123", terms

    broker.preview_order.side_effect = reconnect
    assert client.post(url, json=identity).status_code == 409


def _approve(ticket: Ticket) -> dict[str, object]:
    client, broker, url, identity = ticket
    terms = _set_approvable_preview(ticket)
    preview = client.post(url, json=identity).json()
    assert preview["approval_token"]
    assert terms.preview_time is not None
    assert datetime.fromisoformat(preview["expires_at"]) == terms.preview_time + timedelta(
        minutes=3
    )
    account = broker.preview_order.call_args.args[2]
    broker.placement_account.return_value = EtradeAccountCandidate(
        account, "Synthetic", "CASH", "BROKERAGE", None, "110"
    )
    return {
        "approval_token": preview["approval_token"],
        "confirm": True,
        "request_id": str(uuid4()),
    }


def test_cannot_delete_reservation_during_placement(ticket: Ticket) -> None:
    client, broker, url, _ = ticket
    approval = _approve(ticket)

    def delayed_post(*args: object, **kwargs: object) -> None:
        with patch("app.services.order_recovery.datetime") as clock:
            clock.now.return_value = datetime.now(UTC) + timedelta(minutes=5)
            (row,) = client.get("/api/v1/orders/submissions").json()
            assert not row["can_delete_reservation"]
            request = {
                key: row[key] for key in ("run_id", "basket_revision", "leg_id", "claimed_at")
            }
            request["confirmed_not_placed"] = True
            assert client.post("/api/v1/orders/delete-reservation", json=request).status_code == 409
        raise requests.Timeout

    broker.post_placement.side_effect = delayed_post
    assert client.post(url.replace("/preview", "/submit"), json=approval).is_success
    broker.post_placement.assert_called_once()


def test_request_id_cannot_be_reused_for_another_preview(ticket: Ticket) -> None:
    client, broker, url, identity = ticket
    approval = _approve(ticket)
    broker.preview_order.return_value = ("124", broker.preview_order.return_value[1])
    other = client.post(url, json=identity).json()["approval_token"]
    assert other
    assert other != approval["approval_token"]
    broker.post_placement.side_effect = requests.Timeout()
    submit = url.replace("/preview", "/submit")
    origin = {"Origin": "http://localhost"}
    wrong_order = f"/api/v1/orders/{uuid4()}/submit"
    assert client.post(wrong_order, json=approval, headers=origin).status_code == 409
    broker.post_placement.assert_not_called()
    assert client.post(submit, json=approval, headers=origin).is_success
    reused = client.post(submit, json={**approval, "approval_token": other}, headers=origin)
    assert reused.status_code == 409
    assert reused.json()["code"] == "order_recheck_failed"
    broker.post_placement.assert_called_once()


@pytest.mark.parametrize(
    ("ticket", "outcome"),
    [("BUY", "receipt"), ("BUY", "lost"), ("SELL", "receipt")],
    indirect=["ticket"],
)
def test_individual_approval_and_recovery(ticket: Ticket, outcome: str) -> None:
    client, broker, url, _ = ticket
    reader, _, transport, _ = adapter([])
    broker.preview_session_id.return_value = reader.preview_session_id()
    broker.post_placement.side_effect = reader.post_placement
    approval = _approve(ticket)
    submit = url.replace("/preview", "/submit")
    origin = {"Origin": "http://localhost"}
    review, client_id, account, _ = broker.preview_order.call_args.args
    order = json.loads(preview_body(review, client_id), parse_float=Decimal)["PreviewOrderRequest"][
        "Order"
    ]
    if review.side == "SELL":
        del order[0]["Instrument"][0]["Lots"]
        order[0]["messages"] = {
            "Message": [{"type": "WARNING", "code": 1027, "description": "Queued for review"}]
        }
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
        assert (
            client.post(submit, json={**approval, "confirm": False}, headers=origin).status_code
            == 409
        )
    result = client.post(submit, json=approval)
    assert result.is_success, result.text
    assert result.json() == {"broker_order_id": None if outcome == "lost" else "456"}
    assert client.post(submit, json=approval, headers=origin).json() == result.json()
    duplicate = client.post(submit, json={**approval, "request_id": str(uuid4())}, headers=origin)
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "order_already_submitted"
    broker.post_placement.assert_called_once()
    request = transport.calls[-1]
    assert request.url
    assert request.url.endswith(f"/accounts/{account}/orders/place.json")
    assert request.method == "POST"
    assert "Authorization" in request.headers
    assert isinstance(request.body, bytes)
    body = json.loads(request.body)["PlaceOrderRequest"]
    assert body["clientOrderId"] == client_id
    assert body["PreviewIds"] == [{"previewId": 123}]
    broker.preview_order.assert_called_once()
    broker.check_funding.assert_not_called()
    broker.check_position.assert_not_called()
    broker.check_orders.assert_not_called()
    (saved,) = client.get("/api/v1/orders/submissions").json()
    assert saved["status"] == (
        "May have been placed. Do not resubmit." if outcome == "lost" else "Submitted · pending"
    )


@pytest.mark.parametrize(
    ("ticket", "full_exit"),
    [("FULL", True), ("PART", False), ("SELL", False), ("POSITION_ONLY", False)],
    indirect=["ticket"],
)
def test_only_full_exit_omits_lots_on_preview_and_placement(
    ticket: Ticket, full_exit: bool
) -> None:
    client, broker, url, _ = ticket
    approval = _approve(ticket)
    review, client_id, _, _ = broker.preview_order.call_args.args
    assert review.full_position_exit is full_exit
    assert {lot.lot_id: Decimal(lot.shares) for lot in review.lots} == {
        "101": Decimal("10.75"),
        "102": Decimal("0.25"),
    }
    preview = json.loads(preview_body(review, client_id), parse_float=Decimal)[
        "PreviewOrderRequest"
    ]
    instrument = preview["Order"][0]["Instrument"][0]
    assert instrument["quantityType"] == "QUANTITY"
    assert instrument["quantity"] == "11"
    if full_exit:
        assert "Lots" not in instrument
    else:
        assert instrument["Lots"]["Lot"] == [
            {"id": 101, "size": Decimal("10.75")},
            {"id": 102, "size": Decimal("0.25")},
        ]
    broker.post_placement.return_value = response(
        {
            "PlaceOrderResponse": {
                "Order": preview["Order"],
                "orderType": "EQ",
                "accountId": "110",
                "OrderIds": [{"orderId": 456}],
            }
        }
    )
    result = client.post(url.replace("/preview", "/submit"), json=approval)
    assert result.json() == {"broker_order_id": "456"}
    placement = json.loads(broker.post_placement.call_args.kwargs["data"], parse_float=Decimal)
    assert placement["PlaceOrderRequest"]["Order"] == preview["Order"]


@pytest.mark.parametrize("missing", [True, False])
def test_unconfirmed_time_has_no_deadline_or_approval(ticket: Ticket, missing: bool) -> None:
    client, _, url, identity = ticket
    terms = _set_approvable_preview(ticket)
    terms.preview_time = None if missing else datetime.now(UTC) + timedelta(minutes=1)
    result = client.post(url, json=identity).json()
    assert any("unconfirmed" in reason for reason in result["blockers"])
    assert result["expires_at"] is None
    assert result["approval_token"] is None


def test_order_preview_expired_at_receipt_never_retries(ticket: Ticket) -> None:
    client, broker, url, identity = ticket
    broker.preview_order.return_value[1].preview_time = datetime.now(UTC) - timedelta(minutes=3)
    assert client.post(url, json=identity).json()["code"] == "order_preview_expired"
    broker.preview_order.assert_called_once()


def test_order_preview_uses_frozen_instructions_despite_policy_change(ticket: Ticket) -> None:
    client, broker, url, identity = ticket

    def change_policy(
        review: OrderReviewResponse, client_id: str, account_key: str, login: str
    ) -> tuple[str, BrokerPreviewTerms]:
        policy = client.get("/api/v1/policy").json()["policy"]
        policy["settings"].update(gain_budget_usd="0")
        assert client.put("/api/v1/policy", json=policy).is_success
        return broker.preview_order.return_value

    broker.preview_order.side_effect = change_policy
    assert client.post(url, json=identity).is_success
    broker.preview_order.assert_called_once()


@pytest.mark.parametrize("ticket", ["SELL"], indirect=True)
def test_broker_rejection_releases_lots_but_consumes_approval(ticket: Ticket) -> None:
    client, broker, url, identity = ticket
    approval = _approve(ticket)
    submit = url.replace("/preview", "/submit")
    error = {"code": 8345, "message": "This order cannot be accepted."}
    broker.post_placement.return_value = response({"Error": error}, status=422)
    for request in (approval, {**approval, "request_id": str(uuid4())}):
        result = client.post(submit, json=request)
        assert result.status_code == 409
        assert result.json()["code"] == "order_placement_rejected"
        assert result.json()["details"] == {"Error": error}
        assert error["message"] in result.json()["message"]
    broker.post_placement.assert_called_once()
    (failed,) = client.get("/api/v1/orders/submissions").json()
    assert failed["rejection_code"] == error["code"]
    assert failed["rejection_message"] == error["message"]
    assert error["message"] in failed["notices"]
    assert failed["status"].startswith("Failed")
    assert not failed["can_delete_reservation"]
    assert failed["sale_accounting"] is None
    broker.preview_order.return_value = ("124", broker.preview_order.return_value[1])
    fresh = client.post(url, json=identity).json()
    assert fresh["approval_token"]
    assert fresh["approval_token"] != approval["approval_token"]
