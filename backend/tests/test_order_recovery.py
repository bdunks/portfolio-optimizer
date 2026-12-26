import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import OrderFillObservation, OrderIntent, OrderObservation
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
    with (
        closing(sqlite3.connect(tmp_path / "intent.sqlite3")) as source,
        closing(sqlite3.connect(path)) as dest,
    ):
        source.backup(dest)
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
    ticket: Ticket, status: str, filled: str | None, *, symbol: str | None = None
) -> dict[str, object]:
    review = ticket.result.review
    leg = {
        "Product": {"symbol": symbol or review.ticker, "securityType": "EQ"},
        "orderAction": review.side,
        "orderedQuantity": Decimal(review.shares),
        "filledQuantity": Decimal(filled) if filled is not None else None,
    }
    return {
        "orderId": 123,
        "orderType": "EQ",
        "OrderDetail": [{"status": status, "Instrument": [leg]}],
    }


def _check(client: TestClient, transport: StubTransport, *orders: dict[str, object]) -> None:
    transport.responses.extend(
        [response(accounts(account())), response({"OrdersResponse": {"Order": list(orders)}})]
    )
    result = client.post(f"{ORDERS}/check")
    assert result.is_success, result.text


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
    assert client.post(f"{ORDERS}/any/submit").status_code == 503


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
    restored: tuple[TestClient, StubTransport], ticket: Ticket, tmp_path: Path
) -> None:
    client, transport = restored
    review = ticket.result.review
    fragment = _page(ticket, "EXECUTED", "0.5")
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
    assert client.delete("/api/v1/activity").status_code == 204
    (submission,) = client.get(f"{ORDERS}/submissions").json()
    assert submission["filled"] == "1"
    assert any("Linked transaction" in notice for notice in submission["notices"])
    engine = create_database_engine(f"sqlite:///{tmp_path / 'restored.sqlite3'}")
    try:
        with make_session_factory(engine)() as session:
            assert len(session.scalars(select(OrderObservation)).all()) == 2
            assert len(session.scalars(select(OrderFillObservation)).all()) == 4
            assert session.get_one(OrderIntent, ticket.client_id).buy_debit_usd is not None
    finally:
        engine.dispose()
