from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import override
from urllib.parse import parse_qs, parse_qsl, quote, unquote, urlencode, urlsplit
from zoneinfo import ZoneInfo

import pytest
import requests
from fastapi.testclient import TestClient
from keyring.backends.chainer import ChainerBackend
from requests.adapters import BaseAdapter, HTTPAdapter

from app.broker.etrade_credentials import system_keyring
from app.broker.etrade_factory import build_etrade_services_from_env
from app.broker.etrade_oauth import EtradeOAuthService
from app.broker.etrade_read import EtradeReadAdapter
from app.dependencies import AppOverrides
from app.main import create_app
from app.services.errors import AppError
from tests.test_support import AppFactory


class FakeKeyring:
    priority = 2

    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], str] = {}
        self.fail_writes = False

    def get_password(self, service: str, username: str) -> str | None:
        return self.entries.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        if self.fail_writes:
            raise RuntimeError("keyring-private-error")
        self.entries[service, username] = password

    def delete_password(self, service: str, username: str) -> None:
        self.entries.pop((service, username), None)


@pytest.fixture(autouse=True)
def fake_keyring(monkeypatch: pytest.MonkeyPatch) -> FakeKeyring:
    class FakeOSKeyring(FakeKeyring):
        __module__ = "keyring.backends.SecretService"
        priority = 1

    backend = FakeOSKeyring()
    monkeypatch.setattr("keyring.get_keyring", ChainerBackend)
    monkeypatch.setattr("keyring.backend.get_all_keyring", lambda: [FakeKeyring(), backend])
    return backend


@pytest.fixture
def configured_etrade(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ETRADE_CONSUMER_KEY", "consumer-key-test")
    monkeypatch.setenv("ETRADE_CONSUMER_SECRET", "consumer-secret-test")
    monkeypatch.setenv("ETRADE_ACCOUNT_ID_KEY", "synthetic-test-account")


def test_keyring_uses_only_os_storage_from_chain(
    fake_keyring: FakeKeyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert system_keyring() is fake_keyring
    monkeypatch.setattr("keyring.get_keyring", FakeKeyring)
    assert system_keyring() is None


def test_default_transport_sends_an_oauth_signed_request_through_http_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = StubAdapter([_token_response("request-token", "request-secret")])
    monkeypatch.setattr(HTTPAdapter, "send", transport.send)
    service = EtradeOAuthService("consumer-key", "consumer-secret")
    try:
        authorization = service.start()
        assert parse_qs(urlsplit(authorization["authorize_url"]).query) == {
            "key": ["consumer-key"],
            "token": ["request-token"],
        }
        request = transport.calls[0]
        assert request.url == "https://api.etrade.com/oauth/request_token"
        assert request.method == "GET"
        parameters = _oauth_parameters(request)
        assert parameters["oauth_callback"] == "oob"
        assert parameters["oauth_signature_method"] == "HMAC-SHA1"
        assert unquote(parameters["oauth_signature"]) == _expected_signature(
            request, consumer_secret="consumer-secret"
        )
    finally:
        service.close()


@pytest.mark.parametrize(
    ("key", "secret"),
    [(None, "secret"), ("key", None), ("   ", "secret"), ("key", "  ")],
)
def test_etrade_factory_requires_nonblank_credentials(
    monkeypatch: pytest.MonkeyPatch, key: str | None, secret: str | None
) -> None:
    if key is None:
        monkeypatch.delenv("ETRADE_CONSUMER_KEY", raising=False)
    else:
        monkeypatch.setenv("ETRADE_CONSUMER_KEY", key)
    if secret is None:
        monkeypatch.delenv("ETRADE_CONSUMER_SECRET", raising=False)
    else:
        monkeypatch.setenv("ETRADE_CONSUMER_SECRET", secret)
    assert build_etrade_services_from_env() is None


@pytest.mark.parametrize("account_key", ["1234567890", " \t ", None])
def test_etrade_factory_composes_read_services_with_observable_account_binding(
    monkeypatch: pytest.MonkeyPatch,
    account_key: str | None,
) -> None:
    if account_key is None:
        monkeypatch.delenv("ETRADE_ACCOUNT_ID_KEY", raising=False)
    else:
        monkeypatch.setenv("ETRADE_ACCOUNT_ID_KEY", account_key)
    monkeypatch.setenv("ETRADE_CONSUMER_KEY", "factory-test-key")
    monkeypatch.setenv("ETRADE_CONSUMER_SECRET", "factory-test-secret")

    def json_response(payload: object) -> requests.Response:
        response = _response(text=json.dumps(payload))
        response.headers["Content-Type"] = "application/json"
        return response

    accounts = {
        "AccountListResponse": {
            "Accounts": {
                "Account": [
                    {
                        "accountIdKey": "1234567890",
                        "accountType": "INDIVIDUAL",
                        "institutionType": "BROKERAGE",
                    },
                    {
                        "accountIdKey": "0987654321",
                        "accountType": "INDIVIDUAL",
                        "institutionType": "BROKERAGE",
                    },
                ]
            }
        }
    }
    responses = [
        _token_response("request-public-token", "request-private-secret"),
        _token_response("access-public-token", "access-private-secret"),
        json_response(accounts),
    ]
    if account_key == "1234567890":
        responses.append(
            json_response(
                {
                    "PortfolioResponse": {
                        "AccountPortfolio": {
                            "accountIdKey": "1234567890",
                            "Position": [],
                        }
                    }
                }
            )
        )
    transport = StubAdapter(responses)
    oauth, reader = build_etrade_services_from_env(transport=transport) or pytest.fail(
        "Expected configured services"
    )
    try:
        assert oauth.available is True
        assert isinstance(reader, EtradeReadAdapter)
        assert transport.calls == []

        oauth.start()
        oauth.verify("123456")
        if account_key == "1234567890":
            result = reader.fetch_portfolio_with_lots()
            assert result.account.account_id_key == "1234567890"
            assert result.positions == ()
            assert [
                (parts.hostname, parts.path)
                for request in transport.calls[2:]
                if request.url is not None
                for parts in [urlsplit(request.url)]
            ] == [
                ("api.etrade.com", "/v1/accounts/list"),
                ("api.etrade.com", "/v1/accounts/1234567890/portfolio"),
            ]
        else:
            with pytest.raises(AppError) as error:
                reader.fetch_portfolio_with_lots()
            assert error.value.code == "etrade_read_account_ambiguous"
            assert [
                (parts.hostname, parts.path)
                for request in transport.calls[2:]
                if request.url is not None
                for parts in [urlsplit(request.url)]
            ] == [("api.etrade.com", "/v1/accounts/list")]
        assert all(
            _oauth_parameters(request)["oauth_signature_method"] == "HMAC-SHA1"
            for request in transport.calls[2:]
        )
        assert transport.remaining == []
    finally:
        oauth.close()


def test_factory_closes_oauth_when_invalid_account_key_rejects_reader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ETRADE_CONSUMER_KEY", "key")
    monkeypatch.setenv("ETRADE_CONSUMER_SECRET", "secret")
    monkeypatch.setenv("ETRADE_ACCOUNT_ID_KEY", "invalid-account-key!")
    tripwire = StubAdapter([])
    monkeypatch.setattr(HTTPAdapter, "send", tripwire.send)
    original_close = HTTPAdapter.close
    close_calls = 0

    def close_spy(adapter: HTTPAdapter) -> None:
        nonlocal close_calls
        close_calls += 1
        original_close(adapter)

    monkeypatch.setattr(HTTPAdapter, "close", close_spy)
    with pytest.raises(AppError) as error:
        build_etrade_services_from_env()

    assert error.value.code == "etrade_read_account_id_invalid"
    assert close_calls == 1
    assert tripwire.calls == []


class FixedClock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _response(status_code: int = 200, text: str = "") -> requests.Response:
    response = requests.Response()
    response.status_code = status_code
    response._content = text.encode()
    response.encoding = "utf-8"
    return response


def _token_response(token: str, secret: str) -> requests.Response:
    body = urlencode(
        {
            "oauth_token": token,
            "oauth_token_secret": secret,
            "oauth_callback_confirmed": "true",
        }
    )
    return _response(text=body)


class StubAdapter(BaseAdapter):
    def __init__(self, responses: Sequence[requests.Response | Exception]) -> None:
        self.remaining = list(responses)
        self.calls: list[requests.PreparedRequest] = []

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
        self.calls.append(request)
        if not self.remaining:
            raise AssertionError(f"Unexpected fake HTTP request: {request.method} {request.url}")
        result = self.remaining.pop(0)
        if isinstance(result, Exception):
            raise result
        assert request.url is not None
        result.request = request
        result.url = request.url
        return result

    @override
    def close(self) -> None:
        pass


def _queued_transport(
    responses: Sequence[requests.Response | Exception],
) -> tuple[StubAdapter, list[requests.PreparedRequest]]:
    adapter = StubAdapter(responses)
    return adapter, adapter.calls


def _oauth_parameters(request: requests.PreparedRequest) -> dict[str, str]:
    header = request.headers["authorization"]
    if isinstance(header, bytes):
        header = header.decode()
    assert header.startswith("OAuth ")
    parameters: dict[str, str] = {}
    for item in header.removeprefix("OAuth ").split(","):
        key, value = item.strip().split("=", 1)
        parameters[unquote(key)] = unquote(value.strip('"'))
    return parameters


def _expected_signature(
    request: requests.PreparedRequest,
    *,
    consumer_secret: str,
    token_secret: str = "",
    include_query: bool = True,
) -> str:
    parts = urlsplit(str(request.url))
    parameters = [
        (key, value)
        for key, value in _oauth_parameters(request).items()
        if key not in {"oauth_signature", "realm"}
    ]
    if include_query:
        parameters.extend(parse_qsl(parts.query, keep_blank_values=True))
    normalized_parameters = sorted(
        (quote(key, safe="~"), quote(value, safe="~")) for key, value in parameters
    )
    normalized = "&".join(f"{key}={value}" for key, value in normalized_parameters)
    base_url = parts._replace(query="", fragment="").geturl()
    assert request.method is not None
    base_string = "&".join(
        (request.method.upper(), quote(base_url, safe="~"), quote(normalized, safe="~"))
    )
    signing_key = f"{quote(consumer_secret, safe='~')}&{quote(token_secret, safe='~')}"
    digest = hmac.new(signing_key.encode(), base_string.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def _service(
    clock: FixedClock,
    responses: Sequence[requests.Response | Exception],
) -> tuple[EtradeOAuthService, StubAdapter, list[requests.PreparedRequest]]:
    transport, calls = _queued_transport(responses)
    service = EtradeOAuthService(
        "consumer-key-test",
        "consumer-secret-test",
        transport=transport,
        clock=clock,
    )
    return service, transport, calls


def _active_service(
    clock: FixedClock,
    responses: Sequence[requests.Response | Exception],
) -> tuple[EtradeOAuthService, StubAdapter, list[requests.PreparedRequest]]:
    service, transport, calls = _service(clock, responses)
    service.start()
    service.verify("123456")
    return service, transport, calls


def test_oauth_api_flow_signs_requests_and_keeps_sync_manual(
    app_factory: AppFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="app.broker.etrade_oauth")
    clock = FixedClock(datetime(2026, 11, 5, 16, 0, tzinfo=UTC))
    transport, calls = _queued_transport(
        [
            _token_response("request-public-token", "request-private-secret"),
            _token_response("access-private-token", "access-private-secret"),
            _response(200, text="{}"),
        ]
    )
    service = EtradeOAuthService(
        "consumer-public-key",
        "consumer-private-secret",
        transport=transport,
        clock=clock,
    )

    application = app_factory(
        database_url=f"sqlite:///{tmp_path / 'oauth-flow.sqlite3'}",
        etrade_oauth=service,
    )

    origin = "https://optimizer.example"
    with TestClient(application, base_url=origin, headers={"Origin": origin}) as client:
        initial = client.get("/api/v1/auth/etrade/status").json()
        assert initial["status"] == "unauthenticated"
        assert initial["available"] is True

        started = client.post("/api/v1/auth/etrade/start")
        assert started.status_code == 200, started.text
        authorization_url = urlsplit(started.json()["authorize_url"])
        assert authorization_url.scheme == "https"
        assert authorization_url.netloc == "us.etrade.com"
        assert authorization_url.path == "/e/t/etws/authorize"
        assert parse_qs(authorization_url.query) == {
            "key": ["consumer-public-key"],
            "token": ["request-public-token"],
        }
        assert "request-private-secret" not in started.text
        assert "consumer-private-secret" not in started.text

        pending = client.get("/api/v1/auth/etrade/status").json()
        assert pending["status"] == "pending"
        assert pending["authenticated"] is False
        assert pending["pending_expires_at"] == "2026-11-05T16:05:00Z"

        verified = client.post("/api/v1/auth/etrade/verify", json={"verifier": "246810"})
        assert verified.status_code == 200, verified.text
        assert verified.json()["status"] == "authenticated"
        assert verified.json()["account_id_key"] is None
        assert verified.json()["expires_at"] == "2026-11-06T00:00:00-05:00"
        assert "access-private-token" not in verified.text
        assert "access-private-secret" not in verified.text
        assert "246810" not in verified.text
        assert (
            client.post("/api/v1/auth/etrade/verify", json={"verifier": "246810"}).status_code
            == 409
        )
        assert len(calls) == 2
        polled = client.get("/api/v1/auth/etrade/status").json()
        assert polled["last_activity_at"] == verified.json()["last_activity_at"]
        assert polled["renewal_due"] is False

        read_session = service.auth_for_read()
        try:
            read = read_session.get(
                "https://api.etrade.com/v1/future-read?tag=one&tag=two&count=200",
                timeout=10,
                allow_redirects=False,
            )
        finally:
            read_session.close()
        assert read.status_code == 200
        read_request = calls[-1]
        assert _oauth_parameters(read_request)["oauth_token"] == "access-private-token"
        signature = _oauth_parameters(read_request)["oauth_signature"]
        assert signature == _expected_signature(
            read_request,
            consumer_secret="consumer-private-secret",
            token_secret="access-private-secret",
        )
        assert signature != _expected_signature(
            read_request,
            consumer_secret="consumer-private-secret",
            token_secret="access-private-secret",
            include_query=False,
        )
        request_auth = _oauth_parameters(calls[0])
        assert calls[0].url == "https://api.etrade.com/oauth/request_token"
        assert request_auth["oauth_signature_method"] == "HMAC-SHA1"
        assert calls[1].url == "https://api.etrade.com/oauth/access_token"
        access_auth = _oauth_parameters(calls[1])
        assert access_auth["oauth_token"] == "request-public-token"
        assert access_auth["oauth_verifier"] == "246810"
        assert access_auth["oauth_signature_method"] == "HMAC-SHA1"
        assert access_auth["oauth_signature"] == _expected_signature(
            calls[1],
            consumer_secret="consumer-private-secret",
            token_secret="request-private-secret",
        )

    forbidden = (
        "consumer-private-secret",
        "request-private-secret",
        "access-private-token",
        "access-private-secret",
        "246810",
    )
    assert all(value not in caplog.text for value in forbidden)


def _configured_services(
    clock: FixedClock, transport: StubAdapter
) -> tuple[EtradeOAuthService, EtradeReadAdapter]:
    return build_etrade_services_from_env(transport=transport, oauth_clock=clock) or pytest.fail(
        "Expected configured services"
    )


@pytest.fixture
def saved_grant(configured_etrade: None) -> FixedClock:
    clock = FixedClock(datetime(2026, 11, 5, 16, 0, tzinfo=UTC))
    service, _ = _configured_services(
        clock,
        StubAdapter([_token_response("request", "secret"), _token_response("original", "secret")]),
    )
    service.start()
    service.verify("123456")
    service.close()
    return clock


@pytest.mark.parametrize("setting", ["ETRADE_CONSUMER_KEY", "ETRADE_ACCOUNT_ID_KEY"])
def test_restored_grant_is_scoped_to_consumer_and_account(
    saved_grant: FixedClock, setting: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(setting, "different")
    service, _ = _configured_services(saved_grant, StubAdapter([]))
    assert not service.status()["authenticated"]
    service.close()


@pytest.mark.parametrize("case", ["expired", "future", "malformed"])
def test_invalid_saved_grant_is_discarded_without_publishing_its_timestamps(
    saved_grant: FixedClock, fake_keyring: FakeKeyring, case: str
) -> None:
    if case == "expired":
        saved_grant.now = datetime(2026, 11, 6, 5, 0, tzinfo=UTC)
    elif case == "future":
        saved_grant.now -= timedelta(minutes=1)
    else:
        fake_keyring.entries[next(iter(fake_keyring.entries))] = "malformed"
    service, _ = _configured_services(saved_grant, StubAdapter([]))
    assert service.status()["status"] == "unauthenticated"
    assert service.status()["expires_at"] is None
    assert not fake_keyring.entries
    service.close()


def test_late_401_cannot_erase_a_renewed_grant_across_reloads(saved_grant: FixedClock) -> None:
    transport = StubAdapter([_token_response("rotated", "new-secret"), _response(401)])
    service, _ = _configured_services(saved_grant, transport)
    with service.auth_for_read() as stale:
        saved_grant.now += timedelta(hours=3)
        service.auth_for_read().close()
        assert stale.get("https://api.etrade.com/v1/accounts/list").status_code == 401
    assert _oauth_parameters(transport.calls[0])["oauth_token"] == "original"
    service.close()

    after = StubAdapter([_response(204)])
    restored, reader = _configured_services(saved_grant, after)
    assert reader.list_accounts() == ()
    assert _oauth_parameters(after.calls[0])["oauth_token"] == "rotated"
    assert restored.status()["expires_at"] == datetime(2026, 11, 6, 5, 0, tzinfo=UTC)
    restored.close()


def test_restart_restores_only_completed_keyring_access(
    app_factory: AppFactory,
    tmp_path: Path,
    configured_etrade: None,
    fake_keyring: FakeKeyring,
) -> None:
    database_path = tmp_path / "oauth-keyring.sqlite3"
    clock = FixedClock(datetime(2026, 11, 5, 16, 0, tzinfo=UTC))
    service, reader = _configured_services(
        clock,
        StubAdapter(
            [
                _token_response("request-public-token", "request-private-secret"),
                _token_response("access-private-token", "access-private-secret"),
                _response(204),
                _token_response("pending-token", "pending-secret"),
            ]
        ),
    )
    app = app_factory(database_url=f"sqlite:///{database_path}", etrade_oauth=service)
    with TestClient(app, base_url="http://localhost") as client:
        assert client.post("/api/v1/auth/etrade/start").status_code == 200
        verified = client.post("/api/v1/auth/etrade/verify", json={"verifier": "246810"})
        assert verified.status_code == 200
        expires_at = verified.json()["expires_at"]
        login = reader.preview_session_id()
        clock.now += timedelta(hours=1)
        assert reader.list_accounts() == ()
        assert client.post("/api/v1/auth/etrade/start").status_code == 200

    forbidden = (
        "consumer-secret-test",
        "request-public-token",
        "request-private-secret",
        "pending-token",
        "pending-secret",
        "246810",
        login,
    )
    assert all(value not in entry for value in forbidden for entry in fake_keyring.entries.values())
    database_bytes = database_path.read_bytes()
    assert all(
        value.encode() not in database_bytes
        for value in (*forbidden, "access-private-token", "access-private-secret")
    )

    clock.now += timedelta(hours=2)
    tripwire = StubAdapter([])
    fresh_service, _ = _configured_services(clock, tripwire)
    restarted = app_factory(database_url=f"sqlite:///{database_path}", etrade_oauth=fresh_service)
    with TestClient(restarted, base_url="http://localhost") as client:
        status = client.get("/api/v1/auth/etrade/status").json()
        assert status["status"] == "authenticated"
        assert status["last_activity_at"] == "2026-11-05T17:00:00Z"
        assert status["expires_at"] == expires_at
        assert status["renewal_due"] is True
        assert status["pending_expires_at"] is None
        assert (
            client.post("/api/v1/auth/etrade/verify", json={"verifier": "123456"}).status_code
            == 409
        )
        with pytest.raises(AppError) as stale:
            fresh_service.auth_for_read(expected_session_id=login)
        assert stale.value.code == "etrade_preview_session"
        assert tripwire.calls == []


@pytest.mark.parametrize("idle", [timedelta(), timedelta(hours=2)])
def test_broker_authentication_rejection_invalidates_stored_access(
    configured_etrade: None, idle: timedelta
) -> None:
    clock = FixedClock(datetime(2026, 11, 5, 16, 0, tzinfo=UTC))
    transport = StubAdapter(
        [
            _token_response("request-token", "request-secret"),
            _token_response("access-token", "access-secret"),
            _response(401),
        ]
    )
    service, reader = _configured_services(clock, transport)
    try:
        service.start()
        service.verify("123456")
        clock.now += idle
        with pytest.raises(AppError) as error:
            reader.list_accounts()
        assert error.value.status_code == 502
        endpoint = "/oauth/renew_access_token" if idle else "/v1/accounts/list"
        assert urlsplit(str(transport.calls[-1].url)).path == endpoint
        assert service.status()["status"] == "expired"
    finally:
        service.close()

    fresh_service, _ = _configured_services(clock, StubAdapter([]))
    try:
        with pytest.raises(AppError) as required:
            fresh_service.auth_for_read()
        assert required.value.code == "etrade_auth_required"
    finally:
        fresh_service.close()


def test_keyring_save_failure_keeps_access_only_in_memory(
    configured_etrade: None, fake_keyring: FakeKeyring, caplog: pytest.LogCaptureFixture
) -> None:
    clock = FixedClock(datetime(2026, 11, 5, 16, 0, tzinfo=UTC))
    service, reader = _configured_services(
        clock,
        StubAdapter(
            [
                _token_response("request-token", "request-secret"),
                _token_response("access-token", "access-secret"),
                _response(204),
            ]
        ),
    )
    fake_keyring.fail_writes = True
    try:
        service.start()
        assert service.verify("123456")["authenticated"] is True
        assert reader.list_accounts() == ()
        assert "continuing in memory" in caplog.text
        assert "keyring-private-error" not in caplog.text
    finally:
        service.close()

    fresh_service, _ = _configured_services(clock, StubAdapter([]))
    try:
        assert fresh_service.status()["status"] == "unauthenticated"
    finally:
        fresh_service.close()


def test_default_and_unconfigured_auth_never_fall_back_to_network(
    app_factory: AppFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ETRADE_CONSUMER_KEY", "environment-key")
    monkeypatch.setenv("ETRADE_CONSUMER_SECRET", "environment-secret")
    default_app = app_factory(
        database_url=f"sqlite:///{tmp_path / 'default.sqlite3'}",
    )
    with TestClient(default_app, base_url="http://localhost") as client:
        assert client.get("/api/v1/auth/etrade/status").json()["status"] == "disabled"
        assert client.post("/api/v1/auth/etrade/start").status_code == 503
        assert (
            client.post(
                "/api/v1/auth/etrade/verify",
                json={"verifier": "12345"},
            ).status_code
            == 503
        )

    transport, calls = _queued_transport([])
    unconfigured = EtradeOAuthService(
        None,
        "",
        transport=transport,
        clock=FixedClock(datetime(2026, 11, 5, 16, 0, tzinfo=UTC)),
    )
    application = app_factory(
        database_url=f"sqlite:///{tmp_path / 'unconfigured.sqlite3'}",
        etrade_oauth=unconfigured,
    )
    with TestClient(application, base_url="http://localhost") as client:
        status = client.get("/api/v1/auth/etrade/status").json()
        assert status["status"] == "unavailable"
        assert status["available"] is False
        assert client.post("/api/v1/auth/etrade/start").status_code == 503
        assert calls == []


def test_invalid_verifier_shapes_do_not_consume_pending_state(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    for verifier_body in (None, {"verifier": "1234"}, {"verifier": "1234567"}):
        transport, calls = _queued_transport([_token_response("request-token", "request-secret")])
        service = EtradeOAuthService(
            "consumer-key",
            "consumer-secret",
            transport=transport,
            clock=lambda: datetime(2026, 11, 5, 16, 0, tzinfo=UTC),
        )
        application = app_factory(
            database_url=f"sqlite:///{tmp_path / f'invalid-{verifier_body}.sqlite3'}",
            etrade_oauth=service,
        )
        with TestClient(application, base_url="http://localhost") as client:
            assert client.post("/api/v1/auth/etrade/start").status_code == 200
            if verifier_body is None:
                response = client.post("/api/v1/auth/etrade/verify")
            else:
                response = client.post("/api/v1/auth/etrade/verify", json=verifier_body)
            assert response.status_code == 422
            assert client.get("/api/v1/auth/etrade/status").json()["status"] == "pending"
            assert len(calls) == 1


@pytest.mark.parametrize(
    ("body", "status_code"),
    [
        ("oauth_token_secret=request-secret-marker", 200),
        (
            "oauth_token=first&oauth_token=second&oauth_token_secret=request-secret-marker",
            200,
        ),
        ("malformed=response=request-secret-marker", 200),
        ("oauth_token_secret=request-secret-marker", 503),
    ],
)
def test_start_rejects_invalid_or_failed_broker_responses_without_leaking(
    app_factory: AppFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    body: str,
    status_code: int,
) -> None:
    caplog.set_level(logging.INFO, logger="app.broker.etrade_oauth")
    transport, _ = _queued_transport([_response(status_code, text=body)])
    service = EtradeOAuthService(
        "consumer-key",
        "consumer-secret-marker",
        transport=transport,
        clock=lambda: datetime(2026, 11, 5, 16, 0, tzinfo=UTC),
    )
    application = app_factory(
        database_url=f"sqlite:///{tmp_path / 'bad-start.sqlite3'}",
        etrade_oauth=service,
    )
    with TestClient(application, base_url="http://localhost") as client:
        response = client.post("/api/v1/auth/etrade/start")
        assert response.status_code == 502
        assert client.get("/api/v1/auth/etrade/status").json()["status"] == "unauthenticated"
    assert "request-secret-marker" not in response.text
    assert "consumer-secret-marker" not in response.text
    assert "request-secret-marker" not in caplog.text
    assert "consumer-secret-marker" not in caplog.text


@pytest.mark.parametrize(
    ("access_body", "access_status"),
    [
        ("oauth_token_secret=access-secret-marker", 200),
        (
            "oauth_token=first&oauth_token=second&oauth_token_secret=access-secret-marker",
            200,
        ),
        ("oauth_token=bad&oauth_token_secret=access-secret-marker", 401),
    ],
)
def test_access_exchange_errors_are_sanitized_and_pending_is_one_use(
    app_factory: AppFactory,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    access_body: str,
    access_status: int,
) -> None:
    caplog.set_level(logging.INFO, logger="app.broker.etrade_oauth")
    transport, calls = _queued_transport(
        [
            _token_response("request-token", "request-secret-marker"),
            _response(access_status, text=access_body),
        ]
    )
    service = EtradeOAuthService(
        "consumer-key",
        "consumer-secret-marker",
        transport=transport,
        clock=lambda: datetime(2026, 11, 5, 16, 0, tzinfo=UTC),
    )
    application = app_factory(
        database_url=f"sqlite:///{tmp_path / 'bad-access.sqlite3'}",
        etrade_oauth=service,
    )
    with TestClient(application, base_url="http://localhost") as client:
        assert client.post("/api/v1/auth/etrade/start").status_code == 200
        response = client.post("/api/v1/auth/etrade/verify", json={"verifier": "123456"})
        assert response.status_code == 502
        assert client.get("/api/v1/auth/etrade/status").json()["status"] == "unauthenticated"
        repeated = client.post("/api/v1/auth/etrade/verify", json={"verifier": "123456"})
        assert repeated.status_code == 409
        assert len(calls) == 2
    assert "access-secret-marker" not in response.text
    assert "request-secret-marker" not in response.text
    assert "consumer-secret-marker" not in response.text
    assert "access-secret-marker" not in caplog.text
    assert "request-secret-marker" not in caplog.text
    assert "consumer-secret-marker" not in caplog.text


def test_replaced_and_expired_pending_states_cannot_be_reused(
    app_factory: AppFactory,
    tmp_path: Path,
) -> None:
    clock = FixedClock(datetime(2026, 11, 5, 16, 0, tzinfo=UTC))
    responses = [
        _token_response("request-one", "secret-one"),
        _token_response("request-two", "secret-two"),
        _response(401, text="old verifier rejected"),
        _token_response("request-three", "secret-three"),
    ]
    service, _, calls = _service(clock, responses)
    application = app_factory(
        database_url=f"sqlite:///{tmp_path / 'pending.sqlite3'}",
        etrade_oauth=service,
    )
    with TestClient(application, base_url="http://localhost") as client:
        first = client.post("/api/v1/auth/etrade/start").json()
        second = client.post("/api/v1/auth/etrade/start").json()
        assert parse_qs(urlsplit(first["authorize_url"]).query)["token"] == ["request-one"]
        assert parse_qs(urlsplit(second["authorize_url"]).query)["token"] == ["request-two"]

        stale = client.post("/api/v1/auth/etrade/verify", json={"verifier": "123456"})
        assert stale.status_code == 502
        assert _oauth_parameters(calls[2])["oauth_token"] == "request-two"
        assert (
            client.post(
                "/api/v1/auth/etrade/verify",
                json={"verifier": "123456"},
            ).status_code
            == 409
        )
        assert len(calls) == 3

        assert client.post("/api/v1/auth/etrade/start").status_code == 200
        clock.now += timedelta(minutes=5)
        expired = client.post("/api/v1/auth/etrade/verify", json={"verifier": "123456"})
        assert expired.status_code == 409
        assert client.get("/api/v1/auth/etrade/status").json()["status"] == "unauthenticated"
        assert len(calls) == 4


def test_reauthorization_status_keeps_active_session_and_reports_pending_expiry() -> None:
    clock = FixedClock(datetime(2026, 11, 5, 16, 0, tzinfo=UTC))
    service, _, calls = _service(
        clock,
        [
            _token_response("request-one", "request-secret-one"),
            _token_response("access-token", "access-secret"),
            _token_response("request-two", "request-secret-two"),
        ],
    )
    try:
        service.start()
        service.verify("123456")
        service.start()
        status = service.status()
        assert status["status"] == "authenticated"
        assert status["authenticated"] is True
        assert status["pending_expires_at"] == datetime(2026, 11, 5, 16, 5, tzinfo=UTC)
        assert len(calls) == 3
    finally:
        service.close()


@pytest.mark.parametrize("renewal_body", ["", "Access Token has been renewed\n"])
def test_idle_access_renews_on_read_but_never_after_original_midnight(renewal_body: str) -> None:
    initial = datetime(2026, 11, 5, 16, 0, tzinfo=UTC)
    clock = FixedClock(initial)
    service, _, calls = _active_service(
        clock,
        [
            _token_response("request-token", "request-secret"),
            _token_response("access-token", "access-secret"),
            _response(200, text=renewal_body),
            _response(204),
        ],
    )
    deadline = datetime(2026, 11, 6, 5, 0, tzinfo=UTC)
    try:
        clock.now = initial + timedelta(hours=2, seconds=-1)
        assert service.status()["renewal_due"] is False
        service.auth_for_read().close()
        assert len(calls) == 2

        clock.now += timedelta(seconds=1)
        idle = service.status()
        assert idle["authenticated"] is True
        assert idle["renewal_due"] is True
        assert idle["last_activity_at"] == initial
        assert len(calls) == 2

        with service.auth_for_read() as session:
            assert session.get("https://api.etrade.com/v1/accounts/list").status_code == 204
        assert calls[2].url == "https://api.etrade.com/oauth/renew_access_token"
        assert _oauth_parameters(calls[2])["oauth_token"] == "access-token"
        assert _oauth_parameters(calls[3])["oauth_token"] == "access-token"
        renewed = service.status()
        assert renewed["last_activity_at"] == clock.now
        assert renewed["expires_at"] == deadline
        assert renewed["renewal_due"] is False

        clock.now = deadline - timedelta(seconds=1)
        assert service.status()["authenticated"] is True
        clock.now = deadline
        with pytest.raises(AppError) as expired:
            service.auth_for_read()
        assert expired.value.code == "etrade_auth_expired"
        assert service.status()["status"] == "expired"
        assert len(calls) == 4
    finally:
        service.close()


def test_malformed_renewal_response_expires_tokens_without_extending_activity(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    initial = datetime(2026, 11, 5, 16, 0, tzinfo=UTC)
    clock = FixedClock(initial)
    service, _, calls = _active_service(
        clock,
        [
            _token_response("request-token", "request-secret-marker"),
            _token_response("access-token-marker", "access-secret-marker"),
            _response(200, text="oauth_token"),
        ],
    )
    clock.now += timedelta(hours=2)

    with pytest.raises(AppError) as error:
        service.auth_for_read()

    assert error.value.status_code == 502
    assert error.value.code == "etrade_oauth_invalid_response"
    assert error.value.details == {"operation": "renew-access-token"}
    status = service.status()
    assert status["status"] == "expired"
    assert status["authenticated"] is False
    assert status["last_activity_at"] == initial
    assert len(calls) == 3
    with pytest.raises(AppError) as unusable:
        service.auth_for_read()
    assert unusable.value.status_code == 401
    assert all(
        value not in caplog.text
        for value in (
            "consumer-secret-test",
            "request-secret-marker",
            "access-token-marker",
            "access-secret-marker",
            "partial-token-marker",
        )
    )
    service.close()


def test_oauth_dependency_debug_logging_does_not_expose_credentials(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    clock = FixedClock(datetime(2026, 11, 5, 16, 0, tzinfo=UTC))
    service, _, calls = _service(
        clock,
        [
            _token_response("request-public-token", "request-private-secret"),
            _token_response("access-private-token", "access-private-secret"),
            _token_response("rotated-access-token", "rotated-access-secret"),
            _response(200, text="{}"),
        ],
    )
    started = service.start()
    assert parse_qs(urlsplit(started["authorize_url"]).query)["token"] == ["request-public-token"]
    service.verify("246810")
    clock.now += timedelta(hours=2)

    session = service.auth_for_read()
    try:
        response = session.get(
            "https://api.etrade.com/v1/future-read?count=200",
            timeout=10,
            allow_redirects=False,
        )
    finally:
        session.close()
    assert response.status_code == 200
    assert [call.url for call in calls] == [
        "https://api.etrade.com/oauth/request_token",
        "https://api.etrade.com/oauth/access_token",
        "https://api.etrade.com/oauth/renew_access_token",
        "https://api.etrade.com/v1/future-read?count=200",
    ]
    rotated = _oauth_parameters(calls[-1])
    assert rotated["oauth_token"] == "rotated-access-token"
    assert rotated["oauth_signature"] == _expected_signature(
        calls[-1], consumer_secret="consumer-secret-test", token_secret="rotated-access-secret"
    )
    assert "OAuth request-token request completed (HTTP 200)" in caplog.text
    assert "OAuth access-token request completed (HTTP 200)" in caplog.text
    assert "OAuth renew-access-token request completed (HTTP 200)" in caplog.text
    assert all(
        value not in caplog.text
        for value in (
            "consumer-private-secret",
            "request-private-secret",
            "access-private-token",
            "access-private-secret",
            "rotated-access-token",
            "rotated-access-secret",
            "246810",
        )
    )
    service.close()


def test_renewal_failure_expires_tokens_and_hides_broker_body(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="app.broker.etrade_oauth")
    clock = FixedClock(datetime(2026, 11, 5, 16, 0, tzinfo=UTC))
    service, _, calls = _active_service(
        clock,
        [
            _token_response("request-token", "request-secret"),
            _token_response("access-token", "access-secret"),
            _response(500, text="oauth_token_secret=upstream-secret-marker"),
        ],
    )
    clock.now += timedelta(hours=2)
    with pytest.raises(AppError) as error:
        service.auth_for_read()
    assert error.value.status_code == 502
    assert "upstream-secret-marker" not in str(error.value)
    status = service.status()
    assert status["status"] == "expired"
    assert status["authenticated"] is False
    assert len(calls) == 3
    assert "upstream-secret-marker" not in caplog.text
    service.close()


@pytest.mark.parametrize(
    ("issued_at", "expected_expiry"),
    [
        (
            datetime(2026, 11, 1, 5, 30, tzinfo=UTC),
            datetime(2026, 11, 2, 0, 0, tzinfo=ZoneInfo("America/New_York")),
        ),
        (
            datetime(2026, 3, 8, 6, 30, tzinfo=UTC),
            datetime(2026, 3, 9, 0, 0, tzinfo=ZoneInfo("America/New_York")),
        ),
    ],
)
def test_expiry_uses_next_eastern_midnight_across_dst(
    issued_at: datetime,
    expected_expiry: datetime,
) -> None:
    clock = FixedClock(issued_at)
    service, _, calls = _active_service(
        clock,
        [
            _token_response("request-token", "request-secret"),
            _token_response("access-token", "access-secret"),
        ],
    )
    assert service.status()["expires_at"] == expected_expiry
    deadline = expected_expiry.astimezone(UTC)
    while clock.now + timedelta(hours=1) < deadline:
        clock.now += timedelta(hours=1)
        service.record_activity()
    clock.now = deadline - timedelta(seconds=1)
    assert service.status()["authenticated"] is True
    clock.now = deadline
    assert service.status()["status"] == "expired"
    with pytest.raises(AppError) as error:
        service.auth_for_read()
    assert error.value.status_code == 401
    assert len(calls) == 2
    service.close()


def test_default_launch_uses_private_user_storage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setenv("XDG_DATA_HOME", "relative")
    for key in ("ETRADE_CONSUMER_KEY", "ETRADE_CONSUMER_SECRET", "ETRADE_ACCOUNT_ID_KEY"):
        monkeypatch.delenv(key, raising=False)
    config = tmp_path / ".config/portfolio-optimizer"
    config.mkdir(parents=True)
    (config / ".env").write_text(
        "ETRADE_CONSUMER_KEY=synthetic\nETRADE_CONSUMER_SECRET=synthetic\n"
    )

    with TestClient(create_app(), base_url="http://localhost:8000") as client:
        assert client.get("/api/v1/auth/etrade/status").json()["available"] is True
        assert (tmp_path / ".local/share/portfolio-optimizer/portfolio.sqlite3").is_file()
        client.post("/api/v1/debug/start", json={"name": "storage"}).raise_for_status()
        assert (tmp_path / "XDG_STATE_HOME/portfolio-optimizer/recordings").is_dir()


def test_create_app_composes_etrade_from_env_without_network_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    consumer_key = "synthetic-default-key"
    consumer_secret = "synthetic-default-secret"
    monkeypatch.setenv("ETRADE_CONSUMER_KEY", consumer_key)
    monkeypatch.setenv("ETRADE_CONSUMER_SECRET", consumer_secret)
    monkeypatch.setenv("ETRADE_ACCOUNT_ID_KEY", " \t ")
    monkeypatch.setenv("PORTFOLIO_DATABASE_URL", f"sqlite:///{tmp_path / 'default-app.sqlite3'}")
    tripwire = StubAdapter([])
    monkeypatch.setattr(HTTPAdapter, "send", tripwire.send)

    with TestClient(create_app(), base_url="http://localhost:8000") as client:
        status = client.get("/api/v1/auth/etrade/status")
        assert status.status_code == 200
        assert status.json()["available"] is True
        assert status.json()["account_id_key"] is None
        assert consumer_key not in status.text
        assert consumer_secret not in status.text
        assert tripwire.calls == []

    with TestClient(create_app(AppOverrides()), base_url="http://localhost:8000") as client:
        assert client.get("/api/v1/auth/etrade/status").json()["status"] == "disabled"
        assert client.post("/api/v1/auth/etrade/start").status_code == 503
    assert tripwire.calls == []
