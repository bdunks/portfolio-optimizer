from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import override

import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient
from requests.adapters import BaseAdapter
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.broker.etrade_oauth import ACCESS_TOKEN_URL, REQUEST_TOKEN_URL, EtradeOAuthService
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
    with TestClient(app, base_url="http://127.0.0.1") as client:
        activate_test_policy(client)
    return app
