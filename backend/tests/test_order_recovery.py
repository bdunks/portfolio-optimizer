from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import cast
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import OrderFillObservation, OrderObservation, OrderTicketLot
from app.db.session import create_database_engine, make_session_factory
from app.services.order_intent import record_receipt
from tests.etrade_snapshot_support import (
    ACCOUNT_ID,
    StubTransport,
    account,
    accounts,
    adapter,
    history,
    response,
    transaction,
)
from tests.published_plan_support import TRANSITION, backup_database
from tests.test_order_intent import Ticket
from tests.test_order_intent import ticket as ticket  # noqa: PLC0414 - shared pytest fixture
from tests.test_support import AppFactory

ORDERS = "/api/v1/orders"


@pytest.fixture
def restored(
    ticket: Ticket, app_factory: AppFactory, tmp_path: Path, request: pytest.FixtureRequest
) -> Iterator[tuple[TestClient, StubTransport]]:
    assert ticket.claim(uuid4()).won
    if getattr(request, "param", "receipt") == "receipt":
        with ticket.sessions.begin() as session:
            session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
            record_receipt(session, ticket.account, ticket.client_id, "123", datetime.now(UTC))
    path = tmp_path / "restored.sqlite3"
    backup_database(tmp_path / "intent.sqlite3", path)
    engine = create_database_engine(f"sqlite:///{path}")
    sessions = make_session_factory(engine)
    broker, transport, _ = adapter([], session_factory=sessions, clock=lambda: datetime.now(UTC))
    app = app_factory(engine=engine, broker=broker)
    try:
        with TestClient(app, base_url="http://localhost") as client:
            yield client, transport
    finally:
        engine.dispose()


def _page(
    ticket: Ticket,
    status: str,
    filled: str | None,
    *,
    symbol: str | None = None,
    price: Decimal | None = None,
    **fields: object,
) -> dict[str, object]:
    review = ticket.result.review
    leg = {
        "Product": {"symbol": symbol or review.ticker, "securityType": "EQ"},
        "orderAction": review.side,
        "orderedQuantity": Decimal(review.shares),
        "filledQuantity": Decimal(filled) if filled is not None else None,
        "averageExecutionPrice": price,
    }
    return {
        "orderId": 123,
        "orderType": "EQ",
        "OrderDetail": [{"status": status, "Instrument": [leg], **fields}],
    }


def _check(client: TestClient, transport: StubTransport, *orders: dict[str, object]) -> None:
    transport.responses.extend(
        [response(accounts(account())), response({"OrdersResponse": {"Order": list(orders)}})]
    )
    result = client.post(f"{ORDERS}/check")
    assert result.is_success, result.text


@pytest.mark.parametrize("ticket", ["SELL"], indirect=True)
@pytest.mark.parametrize("restored", ["unknown"], indirect=True)
def test_owner_links_only_the_confirmed_original_receipt(
    restored: tuple[TestClient, StubTransport], ticket: Ticket
) -> None:
    client, transport = restored
    (attempt,) = client.get(f"{ORDERS}/submissions").json()
    placed = int(datetime.now(UTC).timestamp() * 1000)
    payload = {key: attempt[key] for key in ("run_id", "basket_revision", "leg_id", "claimed_at")}
    payload.update(
        broker_order_id="123",
        confirmed_placement=True,
        placed_at=datetime.fromtimestamp(placed / 1000, UTC).isoformat(),
    )
    url = f"{ORDERS}/link-receipt"
    assert client.post(url, json={**payload, "confirmed_placement": False}).status_code == 409
    with patch("app.services.order_recovery.datetime") as clock:
        clock.now.return_value = datetime.now(UTC) + timedelta(minutes=5)
        for instant, symbol, expected in [
            (placed + 1, None, 409),
            (placed, "OTHER", 409),
            (placed, None, 204),
            (placed, None, 409),
        ]:
            order = _page(ticket, "OPEN", "0", placedTime=instant, symbol=symbol)
            transport.responses.extend(
                [response(accounts(account())), response({"OrdersResponse": {"Order": [order]}})]
            )
            assert client.post(url, json=payload).status_code == expected
    (linked,) = client.get(f"{ORDERS}/submissions").json()
    assert linked["broker_order_id"] == "123"
    assert not linked["can_delete_reservation"]
    assert linked["status"] == "Open"
    assert linked["sale_accounting"] == attempt["sale_accounting"]


def _check_sale(
    client: TestClient, transport: StubTransport, ticket: Ticket, *fragments: dict[str, object]
) -> bool:
    order = _page(
        ticket,
        "EXECUTED",
        "11",
        executedTime=int(datetime.now(UTC).timestamp() * 1000),
        orderValue="9999",
    )
    transport.responses.extend(
        [
            response(accounts(account())),
            response({"OrdersResponse": {"Order": [order]}}),
            response({"OrdersResponse": {"Order": list(fragments)}}),
        ]
    )
    result = client.post(f"{ORDERS}/check")
    assert result.is_success, result.text
    assert "status=INDIVIDUAL_FILLS" in str(transport.calls[-1].url)
    assert not any("transactions" in str(call.url) for call in transport.calls)
    return bool(result.json()["budget_changed"])


@pytest.mark.parametrize("ticket", ["SELL"], indirect=True)
def test_check_status_counts_complete_net_sale_once_and_replaces_corrections(
    restored: tuple[TestClient, StubTransport], ticket: Ticket
) -> None:
    client, transport = restored
    assert client.delete("/api/v1/activity").status_code == 204
    with cast(FastAPI, client.app).state.runtime.session_factory() as session:
        assert {lot.lot_id: lot.shares for lot in session.scalars(select(OrderTicketLot))} == {
            "gain-lt": Decimal(10),
            "loss-st": Decimal(1),
        }
    instant = int(datetime.now(UTC).timestamp() * 1000)
    whole = _page(ticket, "EXECUTED", "10.5", executedTime=instant, orderValue="1055")
    part = _page(ticket, "EXECUTED", "0.5", executedTime=instant, orderValue="50.50")
    assert _check_sale(client, transport, ticket, whole, part)
    assert not _check_sale(client, transport, ticket, part, whole)
    (row,) = client.get(f"{ORDERS}/submissions").json()
    # Average net 100.50; the selected shares cost 3005/3 and 605/6.
    assert row["sale_accounting"] == {
        "accounted_shares": "11",
        "verified_gross_gain_usd": "3.333333333333",
        "verified_net_gain_usd": "3",
        "outstanding_gain_hold_usd": "0",
    }
    budget = client.get(TRANSITION).json()
    assert budget["revision"] == 2
    counted = budget["provisional"]["budget"]["counted"]
    assert counted["gross_gain_usd"] == "10/3"
    # The second January fixture lot can cross its anniversary before execution.
    assert Fraction(counted["realized_st_usd"]) + Fraction(counted["realized_lt_usd"]) == 3
    assert not _check_sale(client, transport, ticket, whole)
    assert client.get(TRANSITION).json() == budget
    # Corrected proceeds of 1500.50 less 1102.50 basis exceed both opening limits.
    corrected = _page(ticket, "EXECUTED", "0.5", executedTime=instant, orderValue="445.50")
    assert _check_sale(client, transport, ticket, whole, corrected)
    (row,) = client.get(f"{ORDERS}/submissions").json()
    assert row["sale_accounting"]["verified_net_gain_usd"] == "398"
    updated = client.get(TRANSITION).json()
    assert updated["revision"] == 3
    provisional = updated["provisional"]
    assert provisional["budget"]["counted"]["gross_gain_usd"] == "398"
    assert provisional["remaining_gain_budget_usd"] == "0"
    assert Fraction(provisional["counted_cumulative_tax_usd"]) == Fraction("119.40")
    assert Fraction(provisional["remaining_cumulative_tax_usd"]) == Fraction("-19.40")
    assert (
        client.get("/api/v1/policy").json()["policy"]["settings"]["ytd_realized_st_usd"]
        == "-2999.9"
    )


@pytest.mark.parametrize("ticket", ["SELL"], indirect=True)
def test_incomplete_or_conflicting_sell_evidence_keeps_the_gain_hold(
    restored: tuple[TestClient, StubTransport], ticket: Ticket
) -> None:
    client, transport = restored
    _check(client, transport, _page(ticket, "OPEN", "1"))
    (partial,) = client.get(f"{ORDERS}/submissions").json()
    assert partial["filled"] == "1"
    assert partial["sale_accounting"]["outstanding_gain_hold_usd"] == "0.833333333333"
    assert partial["sale_accounting"]["accounted_shares"] == "0"
    instant = int(datetime.now(UTC).timestamp() * 1000)
    wrong = _page(ticket, "EXECUTED", "11", symbol="OTHER", executedTime=instant, orderValue="100")
    missing = _page(ticket, "EXECUTED", "11", executedTime=instant)
    valid = _page(ticket, "EXECUTED", "11", executedTime=instant, orderValue="100")
    for rows in [(wrong,), (missing,), (valid, valid)]:
        assert not _check_sale(client, transport, ticket, *rows)

    (row,) = client.get(f"{ORDERS}/submissions").json()
    assert row["sale_accounting"] == partial["sale_accounting"]
    assert client.get(TRANSITION).json()["revision"] == 1


@pytest.mark.parametrize("ticket", ["SELL"], indirect=True)
def test_later_execution_cannot_override_a_conflicting_terminal_status(
    restored: tuple[TestClient, StubTransport], ticket: Ticket
) -> None:
    client, transport = restored
    _check(client, transport, _page(ticket, "CANCELLED", "0"))
    instant = int(datetime.now(UTC).timestamp() * 1000)
    fill = _page(ticket, "EXECUTED", "11", executedTime=instant, orderValue="100")
    assert not _check_sale(client, transport, ticket, fill)
    (row,) = client.get(f"{ORDERS}/submissions").json()
    assert row["status"] == "Cancelled"
    assert row["sale_accounting"]["accounted_shares"] == "0"


@pytest.mark.parametrize("ticket", ["SELL"], indirect=True)
def test_owner_deletes_only_the_confirmed_unplaced_attempt(ticket: Ticket) -> None:
    assert ticket.claim(uuid4()).won
    client = ticket.client
    url = f"{ORDERS}/delete-reservation"
    (attempt,) = client.get(f"{ORDERS}/submissions").json()
    assert not attempt["can_delete_reservation"]
    request = {key: attempt[key] for key in ("run_id", "basket_revision", "leg_id", "claimed_at")}
    request["confirmed_not_placed"] = True
    assert client.post(url, json=request).status_code == 409

    with patch("app.services.order_recovery.datetime") as clock:
        clock.now.return_value = datetime.now(UTC) + timedelta(minutes=5)
        (expired,) = client.get(f"{ORDERS}/submissions").json()
        assert expired["can_delete_reservation"]
        assert client.post(url, json={**request, "confirmed_not_placed": False}).status_code == 409
        assert client.post(url, json=request).status_code == 204
        assert client.get(f"{ORDERS}/submissions").json() == []
        # A stale tab must not remove a later attempt for the same plan, leg and lots.
        assert ticket.preview().claim(uuid4()).won
        assert client.post(url, json=request).status_code == 409


def test_receipted_reservation_cannot_be_deleted(
    restored: tuple[TestClient, StubTransport],
) -> None:
    client, transport = restored
    before = len(transport.calls)
    with patch("app.services.order_recovery.datetime") as clock:
        clock.now.return_value = datetime.now(UTC) + timedelta(minutes=5)
        (row,) = client.get(f"{ORDERS}/submissions").json()
        assert not row["can_delete_reservation"]
        request = {key: row[key] for key in ("run_id", "basket_revision", "leg_id", "claimed_at")}
        request["confirmed_not_placed"] = True
        assert client.post(f"{ORDERS}/delete-reservation", json=request).status_code == 409
        assert client.get(f"{ORDERS}/submissions").json() == [row]
    assert len(transport.calls) == before


@pytest.mark.parametrize("restored", ["unknown"], indirect=True)
def test_order_recovery_after_lost_receipt_never_matches_by_terms(
    restored: tuple[TestClient, StubTransport], ticket: Ticket
) -> None:
    client, transport = restored
    assert client.delete("/api/v1/activity").status_code == 204
    before = len(transport.calls)
    (unknown,) = client.get(f"{ORDERS}/submissions").json()
    assert len(transport.calls) == before
    assert unknown["status"] == "May have been placed. Do not resubmit."
    assert unknown["broker_order_id"] is None
    assert not {"account_key", "session_id", "client_order_id", "request_id"} & unknown.keys()
    _check(client, transport, _page(ticket, "OPEN", "0"))
    assert client.get(f"{ORDERS}/submissions").json() == [unknown]


def test_order_status_keeps_partial_through_gaps_cancel_and_conflicting_evidence(
    restored: tuple[TestClient, StubTransport], ticket: Ticket
) -> None:
    client, transport = restored
    url = f"{ORDERS}/submissions"
    _check(client, transport, _page(ticket, "OPEN", "0", symbol="OTHER"))
    (pending,) = client.get(url).json()
    assert pending["status"] == "Submitted · pending"
    assert pending["filled"] is None
    assert any("differ from the submitted ticket" in note for note in pending["notices"])
    _check(client, transport, _page(ticket, "OPEN", "0.001"))
    (partial,) = client.get(url).json()
    assert partial["status"] == "Partially filled"
    assert partial["filled"] == "0.001"
    _check(client, transport)
    assert client.get(url).json() == [partial]
    _check(client, transport, _page(ticket, "CANCEL_REQUESTED", None))
    (cancelling,) = client.get(url).json()
    assert cancelling["status"] == "Cancellation requested"
    assert cancelling["filled"] == partial["filled"]
    _check(client, transport, _page(ticket, "CANCELLED", None))
    (cancelled,) = client.get(url).json()
    assert cancelled["status"] == "Cancelled"
    assert cancelled["filled"] == partial["filled"]
    _check(client, transport, _page(ticket, "CANCELLED", None))
    (repeated,) = client.get(url).json()
    assert repeated["notices"] == cancelled["notices"]
    _check(client, transport, _page(ticket, "OPEN", "0"))
    (retained,) = client.get(url).json()
    assert retained["observed_at"] == repeated["observed_at"]
    assert retained["status"] == "Cancelled"
    assert retained["filled"] == partial["filled"]
    assert retained["notices"] != cancelled["notices"]


def test_order_activity_records_repeated_fragments_without_credit(
    restored: tuple[TestClient, StubTransport], ticket: Ticket
) -> None:
    client, transport = restored
    review = ticket.result.review
    price = Decimal("10.123456789012345678901")
    fragment = _page(ticket, "EXECUTED", "0.5", price=price)
    trade = transaction(ticker=review.ticker, trade_date=review.proposed_trade_date)
    trade.update(
        transactionId="101",
        storeId=2,
        detailsURI=f"https://apisb.etrade.com/v1/accounts/{ticket.account}/transactions/101?storeId=2",
    )
    detail = {
        "transactionId": 101,
        "accountId": str(ACCOUNT_ID),
        "Brokerage": {"orderNo": "123", "quantity": 1},
    }
    for _ in range(2):
        transport.responses.extend(
            [
                response(accounts(account())),
                response({"OrdersResponse": {"Order": [_page(ticket, "OPEN", "1")]}}),
                response(history(trade)),
                response({"TransactionDetailsResponse": detail}),
                response({"OrdersResponse": {"Order": [fragment, fragment]}}),
            ]
        )
        result = client.post(f"{ORDERS}/check-activity", params={"order_id": "123"})
        assert result.is_success, result.text
    (submission,) = client.get(f"{ORDERS}/submissions").json()
    assert submission["filled"] == "1"
    assert any("Linked transaction" in notice for notice in submission["notices"])
    with cast(FastAPI, client.app).state.runtime.session_factory() as session:
        assert len(session.scalars(select(OrderObservation)).all()) == 2
        assert session.scalars(select(OrderFillObservation.price)).all() == [price] * 4
