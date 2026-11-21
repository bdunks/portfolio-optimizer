from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import override

import requests
from requests.adapters import BaseAdapter
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.broker.etrade_oauth import EtradeOAuthService
from app.broker.etrade_read import EtradeReadAdapter
from app.db.models import (
    Account,
    Base,
    PolicyAllowedSecurity,
    PolicyRevision,
    PolicySleeve,
    Security,
)
from app.db.session import create_database_engine, make_session_factory
from app.services.broker_snapshot import EtradeReadOnlyBroker

NOW = datetime(2026, 11, 13, 16, 0, tzinfo=UTC)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
ACCOUNT_KEY = "encoded-managed-account"
ACCOUNT_ID = 123456789
HISTORY_START = date(2024, 1, 2)
HISTORY_END = date(2026, 11, 13)
BALANCE_AS_OF_MS = 1_794_470_400_000
_MISSING = object()


class StubTransport(BaseAdapter):
    """Ordered HTTP fixture; exhaustion fails rather than reaching a live endpoint."""

    def __init__(
        self,
        responses: Sequence[requests.Response | Exception],
        *,
        before_send: Callable[[requests.PreparedRequest], None] | None = None,
    ) -> None:
        self.responses = list(responses)
        self.calls: list[requests.PreparedRequest] = []
        self.before_send = before_send

    @override
    def send(
        self,
        request: requests.PreparedRequest,
        stream: bool = False,
        timeout: float | tuple[float, float] | tuple[float, None] | None = None,
        verify: bool | str = True,
        cert: bytes | str | tuple[bytes | str, bytes | str] | None = None,
        proxies: Mapping[str, str] | None = None,
    ) -> requests.Response:
        if self.before_send is not None:
            self.before_send(request)
        self.calls.append(request)
        if not self.responses:
            raise AssertionError("Unexpected HTTP request; fixture has no live fallback")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if request.url is None:
            raise AssertionError("Fake request has no URL")
        response.request = request
        response.url = request.url
        return response

    @override
    def close(self) -> None:
        pass


def _json_text(value: object) -> str:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        fields: list[str] = []
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("Synthetic JSON keys must be strings")
            fields.append(f"{json.dumps(key)}:{_json_text(item)}")
        return "{" + ",".join(fields) + "}"
    if isinstance(value, list):
        return "[" + ",".join(_json_text(item) for item in value) + "]"
    return json.dumps(value, separators=(",", ":"))


def _response(payload: object) -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response._content = _json_text(payload).encode()
    response.encoding = "utf-8"
    response.headers["Content-Type"] = "application/json"
    return response


def _token_response(token: str, secret: str) -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response._content = (
        f"oauth_token={token}&oauth_token_secret={secret}&oauth_callback_confirmed=true".encode()
    )
    response.encoding = "utf-8"
    response.headers["Content-Type"] = "application/x-www-form-urlencoded"
    return response


def _adapter(
    responses: Sequence[requests.Response | Exception],
    *,
    before_send: Callable[[requests.PreparedRequest], None] | None = None,
) -> tuple[EtradeReadAdapter, StubTransport]:
    transport = StubTransport(
        [
            _token_response("request-token-test", "request-secret-test"),
            _token_response("access-token-test", "access-secret-test"),
            *responses,
        ],
        before_send=before_send,
    )
    oauth = EtradeOAuthService(
        "consumer-key-test",
        "consumer-secret-test",
        transport=transport,
        clock=lambda: NOW,
    )
    oauth.start()
    oauth.verify("123456")
    return (
        EtradeReadAdapter(
            oauth,
            environment="sandbox",
            clock=lambda: NOW,
            sleep=lambda _: None,
        ),
        transport,
    )


def _account(key: str = ACCOUNT_KEY, account_id: int = ACCOUNT_ID) -> dict[str, object]:
    return {
        "accountIdKey": key,
        "accountId": account_id,
        "accountName": f"Synthetic {key}",
        "accountType": "BROKERAGE",
        "taxTreatment": "TAXABLE",
    }


def _accounts(*rows: dict[str, object]) -> dict[str, object]:
    return {"AccountListResponse": {"Accounts": {"Account": list(rows)}}}


def _position(
    ticker: str = "AAA",
    *,
    position_id: str = "101",
    shares: Decimal = Decimal(1),
    product_id: object = _MISSING,
) -> dict[str, object]:
    product: dict[str, object] = {"securityType": "EQ", "cusip": "123456789"}
    if product_id is _MISSING:
        product["productId"] = {"symbol": ticker, "typeCode": "EQUITY"}
    else:
        product["productId"] = product_id
    return {
        "symbol": ticker,
        "positionId": position_id,
        "quantity": shares,
        "marketValue": Decimal("100.25"),
        "Product": product,
    }


def _portfolio(
    positions: Sequence[dict[str, object]], *, account_key: str = ACCOUNT_KEY
) -> dict[str, object]:
    return {
        "PortfolioResponse": {
            "AccountPortfolio": {"Position": list(positions), "accountIdKey": account_key}
        }
    }


def _lot(
    *,
    lot_id: str = "lot-aaa-1",
    shares: Decimal = Decimal(1),
    available: Decimal = Decimal("0.75"),
    total_cost: Decimal = Decimal("255.87"),
    acquired_ms: int = 1_772_168_400_000,
) -> dict[str, object]:
    return {
        "positionLotId": lot_id,
        "remainingQty": shares,
        "availableQty": available,
        "totalCost": total_cost,
        "acquiredDate": acquired_ms,
    }


def _detail(*lots: dict[str, object]) -> dict[str, object]:
    return {"PositionLotsResponse": {"PositionLot": list(lots)}}


def _transaction(
    *,
    transaction_type: str = "Bought",
    account_id: int = ACCOUNT_ID,
    ticker: str = "AAA",
    trade_date: date = date(2026, 11, 10),
) -> dict[str, object]:
    transaction_time = datetime.combine(trade_date, datetime.min.time(), tzinfo=UTC)
    delta = transaction_time - EPOCH
    timestamp_ms = delta.days * 86_400_000 + delta.seconds * 1_000
    return {
        "transactionId": "transaction-1",
        "accountId": account_id,
        "transactionType": transaction_type,
        "transactionDate": timestamp_ms,
        "amount": Decimal("-10.25"),
        "brokerage": {
            "product": {"symbol": ticker, "securityType": "EQ"},
            "quantity": Decimal(1),
            "settlementCurrency": "USD",
            "paymentCurrency": "USD",
        },
    }


def _history(*rows: dict[str, object]) -> dict[str, object]:
    return {
        "TransactionListResponse": {
            "Transaction": list(rows),
            "transactionCount": len(rows),
            "moreTransactions": False,
        }
    }


def _balance(
    *,
    account_id: int = ACCOUNT_ID,
    as_of: object = BALANCE_AS_OF_MS,
    cash_usd: Decimal = Decimal("1234.567890123456789"),
    settled_cash_usd: Decimal = Decimal("987.654321098765432"),
) -> dict[str, object]:
    return {
        "BalanceResponse": {
            "accountId": account_id,
            "asOfDate": as_of,
            "Computed": {
                "cashBalance": cash_usd,
                "settledCashForInvestment": settled_cash_usd,
                "cashAvailableForInvestment": Decimal("9999.99"),
                "marginBalance": Decimal("8888.88"),
            },
        }
    }


def _epoch_seconds(value: datetime) -> int:
    delta = value - EPOCH
    return delta.days * 86_400 + delta.seconds


def _quote(
    ticker: str,
    *,
    timestamp: int | None = None,
    status: str = "REALTIME",
) -> dict[str, object]:
    quote: dict[str, object] = {
        "Product": {"symbol": ticker},
        "All": {"bid": Decimal("10.01"), "ask": Decimal("10.03"), "lastTrade": Decimal("10.02")},
        "quoteStatus": status,
    }
    if timestamp is not None:
        quote["dateTimeUTC"] = timestamp
    return quote


def _quote_response(*rows: dict[str, object]) -> dict[str, object]:
    return {"QuoteResponse": {"QuoteData": list(rows)}}


def _http_responses(
    *,
    accounts_by_section: Sequence[Sequence[dict[str, object]]] | None = None,
    position_rows: Sequence[dict[str, object]] | None = None,
    lot_rows: Sequence[dict[str, object]] | None = None,
    transaction_rows: Sequence[dict[str, object]] = (),
    balance_source: object = BALANCE_AS_OF_MS,
    balance_cash_usd: Decimal = Decimal("1234.567890123456789"),
    balance_settled_cash_usd: Decimal = Decimal("987.654321098765432"),
    quote_rows: Sequence[dict[str, object]] = (),
    include_quote_response: bool = True,
    portfolio_account_key: str = ACCOUNT_KEY,
) -> list[requests.Response]:
    account = _account()
    account_sets = accounts_by_section or ((account,), (account,), (account,))
    if len(account_sets) != 3:
        raise ValueError("three account lists are required")
    positions = list(position_rows if position_rows is not None else (_position(),))
    lots = list(lot_rows if lot_rows is not None else (_lot(),))

    def account_id_for(rows: Sequence[dict[str, object]]) -> int:
        for row in rows:
            if row["accountIdKey"] == portfolio_account_key:
                account_id = row.get("accountId")
                if type(account_id) is not int:
                    raise ValueError("synthetic account row needs an integer account ID")
                return account_id
        return ACCOUNT_ID

    balance_account_id = account_id_for(account_sets[2])

    responses = [
        _response(_accounts(*account_sets[0])),
        _response(_portfolio(positions, account_key=portfolio_account_key)),
    ]
    if positions:
        responses.append(_response(_detail(*lots)))
    responses.extend(
        (
            _response(_accounts(*account_sets[1])),
            _response(_history(*transaction_rows)),
            _response(_accounts(*account_sets[2])),
            _response(
                _balance(
                    account_id=balance_account_id,
                    as_of=balance_source,
                    cash_usd=balance_cash_usd,
                    settled_cash_usd=balance_settled_cash_usd,
                )
            ),
        )
    )
    if include_quote_response:
        responses.append(_response(_quote_response(*quote_rows)))
    return responses


def _database(tmp_path: Path) -> tuple[Engine, sessionmaker[Session]]:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'snapshot-composition.sqlite3'}")
    Base.metadata.create_all(engine)
    return engine, make_session_factory(engine)


def _seed_account(factory: sessionmaker[Session], account_key: str = ACCOUNT_KEY) -> None:
    with factory.begin() as session:
        session.add(
            Account(
                id=1,
                broker_account_id_key=account_key,
                display_name="Previously bound account",
                account_type="BROKERAGE",
                tax_treatment="TAXABLE",
                cash_usd=Decimal(1),
                settled_buying_power_usd=Decimal(1),
                source="ETRADE",
                as_of=NOW,
            )
        )


def _seed_policy(
    factory: sessionmaker[Session],
    *,
    status: str,
    revision_id: str,
    candidates: Sequence[tuple[str, bool, str | None]],
) -> None:
    with factory.begin() as session:
        session.add(
            PolicyRevision(
                id=revision_id,
                revision_number=1 if status == "ACTIVE" else 0,
                status=status,
                created_at=NOW,
            )
        )
        session.add(
            PolicySleeve(
                policy_revision_id=revision_id,
                sleeve_key="replacement-sleeve",
                display_name="Replacement sleeve",
                sort_order=0,
                target_pct=Decimal(100),
                drift_band_pp=Decimal(0),
            )
        )
        session.flush()
        session.add(
            PolicySleeve(
                policy_revision_id=revision_id,
                sleeve_key="sub-sleeve",
                parent_sleeve_key="replacement-sleeve",
                display_name="Sub sleeve",
                sort_order=1,
                target_pct=Decimal(100),
                drift_band_pp=Decimal(0),
            )
        )
        session.flush()
        seen_tickers = set(session.scalars(select(Security.ticker)).all())
        for ticker, _, _ in candidates:
            if ticker not in seen_tickers:
                session.add(Security(ticker=ticker, asset_type="ETF"))
                seen_tickers.add(ticker)
        session.flush()
        for ticker, enabled, sub_sleeve_key in candidates:
            session.add(
                PolicyAllowedSecurity(
                    policy_revision_id=revision_id,
                    sleeve_key="replacement-sleeve",
                    sub_sleeve_key=sub_sleeve_key,
                    ticker=ticker,
                    priority=0,
                    enabled=enabled,
                )
            )


def _composer(
    adapter: EtradeReadAdapter,
    factory: sessionmaker[Session],
) -> EtradeReadOnlyBroker:
    return EtradeReadOnlyBroker(
        adapter,
        factory,
        history_start_date=HISTORY_START,
        history_end_date=HISTORY_END,
    )


def _api_urls(transport: StubTransport) -> list[str]:
    return [request.url for request in transport.calls[2:] if request.url is not None]


account = _account
accounts = _accounts
adapter = _adapter
api_urls = _api_urls
balance = _balance
composer = _composer
database = _database
detail = _detail
epoch_seconds = _epoch_seconds
http_responses = _http_responses
history = _history
lot = _lot
portfolio = _portfolio
position = _position
quote = _quote
quote_response = _quote_response
response = _response
seed_account = _seed_account
seed_policy = _seed_policy
transaction = _transaction
