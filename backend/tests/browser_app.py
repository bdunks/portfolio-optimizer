from __future__ import annotations

import os
import tempfile
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.broker.fake import FakeBroker
from app.dependencies import AppOverrides
from app.domain import trade_dates
from app.domain.trade_dates import current_eastern_trade_date as _current_eastern_trade_date
from app.main import create_app as create_production_app
from tests.optimizer_fixture import SOURCE_AS_OF, activate_test_policy, fee_adjusted_snapshot
from tests.test_support import create_app as create_test_app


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
    snapshot = fee_adjusted_snapshot()
    bootstrap_app = create_test_app(
        database_url=database_url,
        broker=FakeBroker(snapshot),
        seed_demo_data=True,
    )
    with TestClient(bootstrap_app, base_url="http://127.0.0.1") as client:
        activate_test_policy(client)

    app = create_production_app(
        AppOverrides(database_url=database_url, broker=FakeBroker(snapshot))
    )
    original_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def fixture_lifespan(application: FastAPI) -> AsyncGenerator[None]:
        def fixture_trade_date(now: datetime | None = None) -> date:
            return _current_eastern_trade_date(now if now is not None else SOURCE_AS_OF)

        with patch.object(trade_dates, "current_eastern_trade_date", fixture_trade_date):
            async with original_lifespan(application):
                yield

    app.router.lifespan_context = fixture_lifespan
    return app
