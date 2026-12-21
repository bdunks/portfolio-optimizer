from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import override

import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient
from requests.adapters import BaseAdapter
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.broker.etrade_oauth import ACCESS_TOKEN_URL, REQUEST_TOKEN_URL, EtradeOAuthService
from app.db.session import create_database_engine, make_session_factory
from app.domain.trade_dates import current_eastern_trade_date
from app.services.sync import sync_portfolio
from tests.etrade_snapshot_support import (
    adapter,
    http_responses,
    lot,
    position,
    quote,
    quote_response,
    response,
)
from tests.policy_fixture import activate_test_policy
from tests.test_support import create_app as create_test_app


class _BrowserOAuthTransport(BaseAdapter):
    def __init__(self) -> None:
        self._responses = iter(
            (
                (
                    REQUEST_TOKEN_URL,
                    "oauth_token=request-public-token&oauth_token_secret=request-private-secret&oauth_callback_confirmed=true",
                ),
                (
                    ACCESS_TOKEN_URL,
                    "oauth_token=access-public-token&oauth_token_secret=access-private-secret",
                ),
            )
        )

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
        del stream, timeout, verify, cert, proxies
        expected_url, body = next(self._responses, (None, ""))
        if expected_url is None or request.url is None or request.url != expected_url:
            raise AssertionError(f"Unexpected OAuth request: {request.method} {request.url}")
        response = requests.Response()
        response.status_code = 200
        response._content = body.encode()
        response.encoding = "utf-8"
        response.url = request.url
        response.request = request
        return response

    @override
    def close(self) -> None:
        pass


def _required_disposable_database_url() -> str:
    database_url = os.environ.get("PORTFOLIO_DATABASE_URL")
    if not database_url:
        raise RuntimeError("PORTFOLIO_DATABASE_URL is required for the browser test app")
    try:
        url = make_url(database_url)
    except (ArgumentError, TypeError, ValueError) as error:
        raise RuntimeError(
            "Browser tests require a disposable file-backed SQLite database"
        ) from error
    if (
        url.drivername != "sqlite"
        or url.username is not None
        or url.password is not None
        or url.host is not None
        or url.port is not None
        or url.query
        or "#" in database_url
        or not url.database
    ):
        raise RuntimeError("Browser tests require a disposable file-backed SQLite database")
    database_path = Path(url.database)
    if not database_path.is_absolute():
        raise RuntimeError("Browser tests require an absolute SQLite database path")
    database_path = database_path.resolve()
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    if not database_path.is_relative_to(temp_root) or database_path == temp_root:
        raise RuntimeError("Refusing to use a database outside the disposable temp directory")
    return url.set(database=str(database_path)).render_as_string(hide_password=False)


def create_browser_app() -> FastAPI:
    database_url = _required_disposable_database_url()
    oauth = EtradeOAuthService(
        "browser-test-key", "browser-test-secret", transport=_BrowserOAuthTransport()
    )
    app = create_test_app(database_url=database_url, seed_policy=True, etrade_oauth=oauth)
    client = TestClient(app, base_url="http://127.0.0.1")
    activate_test_policy(client)
    return app


def create_transition_browser_app() -> FastAPI:
    database_url = _required_disposable_database_url()
    now = datetime.now(UTC)
    today = current_eastern_trade_date(now)
    timestamp = int(now.timestamp())
    acquired = int((now - timedelta(days=540)).timestamp()) * 1000

    def stock_lot(lot_id: str, quantity: str, basis: str) -> dict[str, object]:
        return lot(
            lot_id=lot_id,
            shares=Decimal(quantity),
            total_cost=Decimal(basis),
            acquired_ms=acquired,
        )

    def stock_quote() -> dict[str, object]:
        return quote("AAPL", timestamp=timestamp, last=Decimal(100))

    def snapshot(*lots: dict[str, object]) -> list[requests.Response]:
        return [
            *http_responses(
                position_rows=(position("AAPL", shares=Decimal(12)),),
                lot_rows=lots,
                balance_source=timestamp * 1000,
                balance_cash_usd=Decimal(0),
                balance_settled_cash_usd=Decimal(0),
            ),
            response(quote_response(stock_quote(), quote("ITOT", timestamp=timestamp))),
        ]

    engine = create_database_engine(database_url)
    # This adapter exhausts its synthetic transport instead of making network requests.
    broker, _, oauth = adapter(
        [
            *snapshot(
                stock_lot("opening-one", "6", "599.50"), stock_lot("opening-two", "6", "599.50")
            ),
            response(quote_response(stock_quote())),
            *snapshot(stock_lot("later-lot", "12", "1199")),
        ],
        session_factory=make_session_factory(engine),
        history_start_date=today - timedelta(days=90),
        history_end_date=today,
        clock=lambda: now,
    )
    app = create_test_app(
        engine=engine,
        broker=broker,
        etrade_oauth=oauth,
        seed_policy=True,
    )
    client = TestClient(app, base_url="http://127.0.0.1")
    portfolio = client.get("/api/v1/portfolio")
    assert portfolio.is_success, portfolio.text
    if portfolio.json()["status"] != "ready":
        activate_test_policy(client, candidate_ticker="ITOT", allocation_targets=("100", "0"))
        policy = client.get("/api/v1/policy").json()["policy"]
        policy["settings"].update(stock_exit="full", gain_budget_usd="1.5")
        saved = client.put("/api/v1/policy", json=policy)
        assert saved.is_success, saved.text
        sync_portfolio(app.state.runtime.session_factory, broker, correlation_id="setup")
    return app
