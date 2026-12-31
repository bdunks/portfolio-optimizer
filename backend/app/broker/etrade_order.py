"""Shared E*TRADE equity tickets, response validation and identity redaction."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

import requests

from app.broker.etrade_fields import account_fields, redact_identifiers, reject_json_constant
from app.db.models import canonical_decimal
from app.domain.decimal_math import exact_sum
from app.schemas import OrderReviewResponse, parse_exact_decimal
from app.services.errors import AppError

MESSAGE_TYPES = frozenset({"WARNING", "INFO", "INFO_HOLD"})
_TERMS = {"priceType": "MARKET", "marketSession": "REGULAR", "orderTerm": "GOOD_FOR_DAY"}


@dataclass(frozen=True, kw_only=True, repr=False)
class OrderIdentity:
    account_id: str
    account_key: str
    client_order_id: str
    preview_id: str | None = None
    order_id: str | None = None

    def broker_fields(self) -> dict[str, str | None]:
        fields = account_fields(self.account_key, self.account_id)
        fields["clientOrderId"] = self.client_order_id
        if self.preview_id is not None:
            fields["previewId"] = self.preview_id
        if self.order_id is not None:
            fields["orderId"] = self.order_id
        return fields

    def redact(self, value: str) -> str:
        value.encode("utf-8")  # Reject unpaired surrogates before persistence.
        return redact_identifiers(value, self.broker_fields().values(), "[redacted]")


def valid_order_id(value: str) -> bool:
    return bool(re.fullmatch(r"[1-9][0-9]{0,18}", value)) and int(value) < 2**63


def reported_instant(value: object) -> datetime | None:
    # Do not guess units or turn a zero placeholder into a date.
    if isinstance(value, (str, int)) and re.fullmatch(r"[1-9][0-9]{12}", str(value)):
        return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(value))
    return None


def nonnegative_decimal(value: object) -> Decimal:
    if isinstance(value, str) and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError
    number = parse_exact_decimal(value)
    if number < 0 or abs(number.adjusted()) > 100 or len(number.as_tuple().digits) > 100:
        raise ValueError
    return number


def _shares(value: object) -> Decimal:
    shares = nonnegative_decimal(value)
    if not shares or len(canonical_decimal(shares).partition(".")[2]) > 3:
        raise ValueError
    return shares


def _id(value: object) -> str:
    if not isinstance(value, (int, str)) or not valid_order_id(str(value)):
        raise ValueError
    return str(value)


def _wire(value: object) -> str:
    # Emit validated lot sizes directly, without rounding through a binary float.
    if isinstance(value, Decimal):
        return canonical_decimal(value)
    if isinstance(value, dict):
        return (
            "{" + ",".join(f"{json.dumps(key)}:{_wire(item)}" for key, item in value.items()) + "}"
        )
    if isinstance(value, list):
        return "[" + ",".join(_wire(item) for item in value) + "]"
    return json.dumps(value, allow_nan=False)


def validate_equity_order(review: OrderReviewResponse) -> dict[str, object]:
    try:
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,31}", review.ticker):
            raise ValueError
        quantity = _shares(review.shares)
        instrument: dict[str, object] = {
            "Product": {"securityType": "EQ", "symbol": review.ticker},
            "orderAction": review.side,
            "quantityType": "QUANTITY",
            "quantity": canonical_decimal(quantity),
        }
        if review.side == "SELL":
            lots = {int(_id(lot.lot_id)): _shares(lot.shares) for lot in review.lots}
            if len(lots) != len(review.lots) or exact_sum(lots.values()) != quantity:
                raise ValueError
            if not review.full_position_exit:
                instrument["Lots"] = {
                    "Lot": [{"id": key, "size": size} for key, size in lots.items()]
                }
        elif review.lots:
            raise ValueError
    except ValueError, ArithmeticError:
        raise AppError(
            "etrade_preview_ticket",
            "Cannot represent this exact equity ticket at E*TRADE.",
            status_code=409,
        ) from None
    return instrument


def _equity_ticket(review: OrderReviewResponse, client_order_id: str) -> dict[str, object]:
    if not re.fullmatch(r"[A-Za-z0-9]{1,20}", client_order_id):
        raise AppError("etrade_preview_ticket", "Invalid client order ID.", status_code=409)
    instrument = validate_equity_order(review)
    return {
        "orderType": "EQ",
        "clientOrderId": client_order_id,
        "Order": [{**_TERMS, "allOrNone": "false", "Instrument": [instrument]}],
    }


def preview_body(review: OrderReviewResponse, client_order_id: str) -> bytes:
    return _wire({"PreviewOrderRequest": _equity_ticket(review, client_order_id)}).encode()


def placement_body(review: OrderReviewResponse, client_order_id: str, preview_id: str) -> bytes:
    ticket = _equity_ticket(review, client_order_id)
    ticket["PreviewIds"] = [{"previewId": int(_id(preview_id))}]
    return _wire({"PlaceOrderRequest": ticket}).encode()


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _one(rows: object) -> dict[str, Any]:
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError
    return rows[0]


def _single_order_id(rows: object, field: str) -> str:
    return _id(_one(rows)[field])


def _check_reported_lots(
    leg: dict[str, Any], review: OrderReviewResponse, blockers: list[str]
) -> None:
    if leg.get("lots") is None:
        return
    if review.side == "BUY":
        raise ValueError
    rows = leg["lots"]["lot"]
    if not isinstance(rows, list):
        raise TypeError
    actual = {_id(row["id"]): _shares(row["size"]) for row in rows}
    if len(actual) != len(rows) or actual != {
        lot.lot_id: Decimal(lot.shares) for lot in review.lots
    }:
        blockers.append("Broker lot IDs or quantities differ from the requested allocation.")


def _fields(node: object) -> Iterator[tuple[str, Any]]:
    """MessageList can be empty while a nested order reports an error."""
    if isinstance(node, list):
        for item in node:
            yield from _fields(item)
    elif isinstance(node, dict):
        for key, value in node.items():
            yield key, value
            yield from _fields(value)


def _order_notices(
    payload: object, identity: OrderIdentity, blockers: list[str]
) -> tuple[list[str], list[str]]:
    identities = identity.broker_fields()
    receipt = identity.order_id is not None
    messages: list[str] = []
    disclosures: list[str] = []
    for key, value in _fields(payload):
        if key in identities and (
            not isinstance(value, (int, str))
            or isinstance(value, bool)
            or str(value) != identities[key]
        ):
            raise ValueError
        name = key.lower()
        if receipt and name in {"status", "orderstatus"} and value != "OPEN":
            # A conflicting or unrecognized status needs independent resolution.
            raise ValueError
        if name in {"error", "errors", "errorcode", "errormessage"}:
            raise ValueError
        if name in {"messages", "messagelist"} and (
            not isinstance(value, dict) or set(value) - {"Message"}
        ):
            raise ValueError
        if name == "message":
            if not isinstance(value, list):
                raise TypeError
            for message in value:
                kind = message["type"]
                code = _id(message["code"])
                description = message["description"]
                if (
                    kind not in MESSAGE_TYPES
                    or not isinstance(description, str)
                    or not description.strip()
                ):
                    raise ValueError
                messages.append(f"{kind} {code}: {identity.redact(description)}")
                # The default-lot reminder describes what happens without instructions.
                if not receipt and kind == "WARNING" and code == "1078":
                    continue
                if code in {"7086", "7087", "9019"} or re.search(
                    r"fifo|preference|substitut|best efforts"
                    if receipt
                    else r"\b(?:fifo|first in,? first out) (?:will be|was|is) (?:applied|used)\b"
                    r"|\blots? (?:will be|were|was) (?:substituted|assigned by preference)\b",
                    description,
                    re.IGNORECASE,
                ):
                    blockers.append(f"Broker message {code}: shares or lot selection are at risk.")
                elif receipt:
                    # Creation and next-session review both acknowledge submission, not a fill.
                    if code not in {"1026", "1027"} or kind == "INFO_HOLD":
                        raise ValueError
                elif kind != "INFO":
                    blockers.append(f"Broker message {code} requires review.")
        if name == "disclosure":
            if not isinstance(value, dict):
                raise TypeError
            for label, detail in value.items():
                if not isinstance(detail, (bool, str)) or not str(detail).strip():
                    raise ValueError
                disclosures.append(identity.redact(f"{label}: {detail}"))
    return messages, disclosures


def _order_envelope(response: requests.Response) -> tuple[str, dict[str, Any]]:
    if (
        response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
        != "application/json"
    ):
        raise ValueError
    payload = json.loads(
        response.content,
        parse_float=Decimal,
        object_pairs_hook=_unique,
        parse_constant=reject_json_constant,
    )
    if not isinstance(payload, dict) or len(payload) != 1:
        raise ValueError
    envelope = next(iter(payload))
    if not isinstance(payload[envelope], dict):
        raise TypeError
    return envelope, payload[envelope]


def _matching_order(
    data: dict[str, Any], review: OrderReviewResponse, identity: OrderIdentity
) -> tuple[dict[str, Any], dict[str, Any]]:
    order = _one(data["Order"])
    leg = _one(order["Instrument"])
    product = leg["Product"]
    if (
        str(data["accountId"]) != identity.account_id
        or data["orderType"] != "EQ"
        or any(order[key] != value for key, value in _TERMS.items())
        or (order["allOrNone"] is not False and order["allOrNone"] != "false")
        or (order.get("reserveOrder", False) is not False and order["reserveOrder"] != "false")
        or any(
            nonnegative_decimal(order[key])
            for key in ("limitPrice", "stopPrice", "reserveQuantity")
            if order.get(key) is not None
        )
        or product["securityType"] != "EQ"
        or product["symbol"] != review.ticker
        or leg["orderAction"] != review.side
        or leg["quantityType"] != "QUANTITY"
        or _shares(leg["quantity"]) != Decimal(review.shares)
        or (
            leg.get("orderedQuantity") is not None
            and _shares(leg["orderedQuantity"]) != Decimal(review.shares)
        )
    ):
        raise ValueError
    return order, leg


@dataclass(frozen=True)
class OrderError:
    code: int | str | None
    message: str | None

    @classmethod
    def parse(cls, data: dict[str, Any], identity: OrderIdentity) -> OrderError:
        code = data.get("code")
        message = data.get("message")
        if isinstance(code, str) and code.strip():
            code = identity.redact(code)
        elif type(code) is not int:
            code = None
        message = identity.redact(message) if isinstance(message, str) and message.strip() else None
        if code is None and message is None:
            raise ValueError
        return cls(code, message)


@dataclass(frozen=True, repr=False)
class MatchedOrder:
    response_id: str
    data: dict[str, Any]
    order: dict[str, Any]
    leg: dict[str, Any]
    messages: list[str]
    disclosures: list[str]
    blockers: list[str]


def parse_order_response(
    response: requests.Response,
    review: OrderReviewResponse,
    identity: OrderIdentity,
    *,
    expected: Literal["PreviewOrderResponse", "PlaceOrderResponse"],
) -> MatchedOrder | OrderError:
    """Match a single response to the request. Each operation decides how to handle blockers."""
    envelope, data = _order_envelope(response)
    if envelope == "Error":
        return OrderError.parse(data, identity)
    if response.status_code != 200 or envelope != expected:
        raise ValueError
    if expected == "PreviewOrderResponse":
        response_id = _single_order_id(data["PreviewIds"], "previewId")
        identity = replace(identity, preview_id=response_id)
    else:
        response_id = _single_order_id(data["OrderIds"], "orderId")
        if (
            "PreviewIds" in data
            and _single_order_id(data["PreviewIds"], "previewId") != identity.preview_id
        ):
            raise ValueError
        identity = replace(identity, order_id=response_id)

    order, leg = _matching_order(data, review, identity)
    blockers: list[str] = []
    messages, disclosures = _order_notices(data, identity, blockers)
    _check_reported_lots(leg, review, blockers)
    return MatchedOrder(response_id, data, order, leg, messages, disclosures, blockers)
