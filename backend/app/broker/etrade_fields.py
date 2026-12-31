"""E*TRADE account binding and field readers shared across broker responses."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import NoReturn, cast

from app.schemas import parse_exact_decimal
from app.services.errors import AppError

_ACCOUNT_KEY = re.compile(r"[A-Za-z0-9_-]{1,128}\Z", re.ASCII)


@dataclass(frozen=True, slots=True)
class EtradeAccountCandidate:
    """An account identified from the current read; it is not a durable binding."""

    account_id_key: str
    display_name: str
    account_type: str
    institution_type: str
    tax_treatment: str | None
    account_id: str | None = None

    def broker_fields(self) -> dict[str, str | None]:
        return account_fields(self.account_id_key, self.account_id)

    @property
    def is_brokerage(self) -> bool:
        return self.institution_type.strip().upper() == "BROKERAGE"


def reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON numeric constant: {value}")


def fail(code: str, message: str, status_code: int = 422) -> NoReturn:
    raise AppError(code, message, status_code=status_code)


def as_mapping(value: object, field: str) -> dict[str, object]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        fail("etrade_read_response_malformed", f"E*TRADE {field} is malformed.")
    return cast(dict[str, object], value)


def as_rows(value: object, field: str) -> list[dict[str, object]]:
    if isinstance(value, list):
        rows: list[dict[str, object]] = []
        for item in value:
            if not isinstance(item, dict) or any(not isinstance(key, str) for key in item):
                fail("etrade_read_response_malformed", f"E*TRADE {field} list is malformed.")
            rows.append(cast(dict[str, object], item))
        return rows
    if isinstance(value, dict):
        return [as_mapping(value, field)]
    fail("etrade_read_response_malformed", f"E*TRADE {field} list is missing or malformed.")


def account_fields(key: str, account_id: str | None) -> dict[str, str | None]:
    return {"accountIdKey": key, "accountId": account_id}


def redact_identifiers(value: str, identifiers: Iterable[str | None], replacement: str) -> str:
    for secret in sorted((item for item in identifiers if item), key=len, reverse=True):
        value = value.replace(secret, replacement)
    return value


def check_account(
    row: Mapping[str, object], account: EtradeAccountCandidate, *, orders: bool = False
) -> None:
    for field, expected in account.broker_fields().items():
        # Portfolio identity is bound by the request path; optional echoes may be null.
        if not orders and (row.get(field) is None or expected is None):
            continue
        if field in row and identifier(row[field], field, maximum=128) != expected:
            code = "etrade_orders_account" if orders else "etrade_read_portfolio_account_mismatch"
            fail(code, "E*TRADE returned data for a different account.")


def required_text(row: Mapping[str, object], key: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        fail("etrade_read_field_missing", f"E*TRADE {key} field is missing or invalid.")
    return value.strip()


def optional_text(value: object, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        fail("etrade_read_field_invalid", f"E*TRADE {field} is invalid.")
    return value.strip()


def validate_account_key(value: object) -> str:
    if not isinstance(value, str) or _ACCOUNT_KEY.fullmatch(value) is None:
        fail("etrade_read_account_id_invalid", "E*TRADE returned an invalid account ID.")
    return value


def identifier(value: object, field: str, *, maximum: int) -> str:
    if isinstance(value, bool):
        fail("etrade_read_identifier_invalid", f"E*TRADE {field} is invalid.")
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, Decimal):
        if not value.is_finite() or value != value.to_integral_value():
            fail("etrade_read_identifier_invalid", f"E*TRADE {field} is invalid.")
        text = str(int(value))
    elif isinstance(value, str):
        text = value
    else:
        fail("etrade_read_identifier_invalid", f"E*TRADE {field} is invalid.")
    if not text or len(text) > maximum or not text.strip():
        fail("etrade_read_identifier_invalid", f"E*TRADE {field} is invalid.")
    return text


def decimal_value(value: object, field: str) -> Decimal:
    if isinstance(value, (bool, float)):
        fail("etrade_read_quantity_invalid", f"E*TRADE {field} is invalid.")
    if not isinstance(value, (Decimal, int, str)):
        fail("etrade_read_field_missing", f"E*TRADE {field} is missing or invalid.")
    try:
        return parse_exact_decimal(value)
    except ValueError:
        fail("etrade_read_quantity_invalid", f"E*TRADE {field} is invalid.")
