from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import TypedDict, Unpack, override
from urllib.parse import urlsplit

import pytest
import requests
from requests.adapters import BaseAdapter

from app.broker.etrade_oauth import EtradeOAuthService
from app.broker.etrade_read import EtradeReadAdapter
from app.services.errors import AppError


class FixedClock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class FakePacingClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.advance(seconds)

    def advance(self, seconds: float) -> None:
        self.now += seconds


class StubAdapter(BaseAdapter):
    def __init__(
        self,
        responses: Sequence[requests.Response | Exception],
        *,
        pacing_clock: FakePacingClock | None = None,
        api_request_durations: Sequence[float] = (),
    ) -> None:
        self.responses = list(responses)
        self.calls: list[requests.PreparedRequest] = []
        self.pacing_clock = pacing_clock
        self.api_request_durations = list(api_request_durations)
        self.api_request_starts: list[tuple[str, float]] = []
        self._api_request_index = 0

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
        if request.url is not None and urlsplit(request.url).path.startswith("/v1/accounts/"):
            if self.pacing_clock is not None:
                self.api_request_starts.append((request.url, self.pacing_clock.now))
                if self._api_request_index < len(self.api_request_durations):
                    self.pacing_clock.advance(self.api_request_durations[self._api_request_index])
            self._api_request_index += 1
        if not self.responses:
            raise AssertionError("Unexpected HTTP request; fake transport has no live fallback")
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        if request.url is None:
            raise AssertionError("Fake request was missing its URL")
        result.request = request
        result.url = request.url
        return result

    @override
    def close(self) -> None:
        pass


def _json_text(value: object) -> str:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return (
            "{"
            + ",".join(f"{json.dumps(key)}:{_json_text(item)}" for key, item in value.items())
            + "}"
        )
    if isinstance(value, list):
        return "[" + ",".join(_json_text(item) for item in value) + "]"
    return json.dumps(value, separators=(",", ":"))


def _response(
    payload: object | None = None,
    *,
    status: int = 200,
    content_type: str = "application/json",
    raw_body: str | None = None,
) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = (raw_body if raw_body is not None else _json_text(payload)).encode()
    response.encoding = "utf-8"
    response.headers["Content-Type"] = content_type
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


def _service(
    responses: Sequence[requests.Response | Exception],
    clock: FixedClock,
    *,
    pacing_clock: FakePacingClock | None = None,
    api_request_durations: Sequence[float] = (),
) -> tuple[EtradeOAuthService, StubAdapter]:
    transport = StubAdapter(
        [
            _token_response("request-token-test", "request-secret-test"),
            _token_response("access-token-test", "access-secret-test"),
            *responses,
        ],
        pacing_clock=pacing_clock,
        api_request_durations=api_request_durations,
    )
    oauth = EtradeOAuthService(
        "consumer-key-test",
        "consumer-secret-test",
        transport=transport,
        clock=clock,
    )
    oauth.start()
    oauth.verify("123456")
    return oauth, transport


def _adapter(
    responses: Sequence[requests.Response | Exception],
    *,
    configured: str | None = None,
    clock: FixedClock | None = None,
    pacing_clock: FakePacingClock | None = None,
    api_request_durations: Sequence[float] = (),
) -> tuple[EtradeReadAdapter, EtradeOAuthService, StubAdapter, FixedClock]:
    fixed_clock = clock or FixedClock(datetime(2026, 11, 5, 16, 0, tzinfo=UTC))
    fake_pacing_clock = pacing_clock or FakePacingClock()
    oauth, transport = _service(
        responses,
        fixed_clock,
        pacing_clock=fake_pacing_clock,
        api_request_durations=api_request_durations,
    )
    reader = EtradeReadAdapter(
        oauth,
        environment="sandbox",
        configured_account_id_key=configured,
        clock=fixed_clock,
        monotonic_clock=fake_pacing_clock.monotonic,
        sleep=fake_pacing_clock.sleep,
    )
    return reader, oauth, transport, fixed_clock


def _accounts(*accounts: dict[str, object]) -> dict[str, object]:
    return {"AccountListResponse": {"Accounts": {"Account": list(accounts)}}}


def _account(
    key: str,
    *,
    account_type: str = "INDIVIDUAL",
    institution_type: str | None = "BROKERAGE",
    name: str | None = None,
) -> dict[str, object]:
    return {
        "accountIdKey": key,
        "accountName": name or f"Synthetic {key}",
        "institutionType": institution_type,
        "accountType": account_type,
    }


def _position(
    ticker: str,
    position_id: str,
    shares: Decimal,
    *,
    inline_lots: list[dict[str, object]] | dict[str, object] | None = None,
    asset_type: str = "EQUITY",
    product_id: object | None = None,
) -> dict[str, object]:
    product: dict[str, object] = {
        "securityType": "EQ",
        "cusip": "123456789" if ticker == "AAA" else None,
        "isin": "US1234567890" if ticker == "AAA" else None,
    }
    if asset_type == "ETF":
        product["securitySubType"] = "ETF"
    product["productId"] = (
        product_id if product_id is not None else {"symbol": ticker, "typeCode": "EQUITY"}
    )
    position: dict[str, object] = {
        "symbol": ticker,
        "positionId": position_id,
        "quantity": shares,
        "marketValue": Decimal("100.25"),
        "Product": product,
    }
    if inline_lots is not None:
        position["positionLot"] = inline_lots
    return position


def _lot(
    lot_id: str,
    shares: Decimal,
    *,
    available: Decimal | None = None,
    total_cost: Decimal = Decimal(20),
    acquired_ms: int = 0,
    **extra: object,
) -> dict[str, object]:
    row: dict[str, object] = {
        "positionLotId": lot_id,
        "remainingQty": shares,
        "availableQty": shares if available is None else available,
        "totalCost": total_cost,
        "acquiredDate": acquired_ms,
        **extra,
    }
    return row


def _portfolio(
    positions: list[dict[str, object]] | dict[str, object],
    *,
    account_key: str | None = None,
    **markers: Unpack[_PaginationMarkers],
) -> dict[str, object]:
    wrapper: dict[str, object] = {"Position": positions, **markers}
    if account_key is not None:
        wrapper["accountIdKey"] = account_key
    return {"PortfolioResponse": {"AccountPortfolio": wrapper}}


def _detail(*lots: dict[str, object]) -> dict[str, object]:
    return {"PositionLotsResponse": {"PositionLot": list(lots)}}


class _PaginationMarkers(TypedDict, total=False):
    next: str
    nextPageNo: int
    totalNoOfPages: int
    totalPages: int


def _api_calls(transport: StubAdapter) -> list[requests.PreparedRequest]:
    return transport.calls[2:]


def _header_text(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("ascii")
    if isinstance(value, str):
        return value
    raise AssertionError("Prepared request header was not text or ASCII bytes")


def _raise_code(call: Callable[[], object], code: str) -> AppError:
    with pytest.raises(AppError) as captured:
        call()
    assert captured.value.code == code
    return captured.value


PaginationMarkers = _PaginationMarkers
accounts = _accounts
account = _account
adapter = _adapter
api_calls = _api_calls
detail = _detail
header_text = _header_text
lot = _lot
portfolio = _portfolio
position = _position
raise_code = _raise_code
response = _response
