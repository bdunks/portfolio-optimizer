"""One equity Preview Order ticket. No placement or inferred execution evidence."""

import json
import re
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from typing import Any

import requests

from app.db.models import canonical_decimal
from app.domain.decimal_math import exact_sum
from app.schemas import BrokerPreviewTerms, OrderLot, OrderReviewResponse, parse_exact_decimal
from app.services.errors import AppError

_TERMS = {"priceType": "MARKET", "marketSession": "REGULAR", "orderTerm": "GOOD_FOR_DAY"}


def _number(value: object) -> Decimal:
    if isinstance(value, str) and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError
    number = parse_exact_decimal(value)
    if number < 0 or abs(number.adjusted()) > 100 or len(number.as_tuple().digits) > 100:
        raise ValueError
    return number


def _shares(value: object) -> Decimal:
    shares = _number(value)
    if not shares or len(canonical_decimal(shares).partition(".")[2]) > 3:
        raise ValueError
    return shares


def _id(value: object) -> str:
    if (
        not isinstance(value, (int, str))
        or not re.fullmatch(r"[1-9][0-9]{0,18}", str(value))
        or int(value) >= 2**63
    ):
        raise ValueError
    return str(value)


def _wire(value: object) -> str:
    # JSON's default encoder cannot emit exact decimal number literals for lot sizes.
    if isinstance(value, Decimal):
        return canonical_decimal(value)
    if isinstance(value, dict):
        return "{" + ",".join(json.dumps(k) + ":" + _wire(v) for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(_wire, value)) + "]"
    return json.dumps(value)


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
            instrument["lots"] = {"lot": [{"id": key, "size": size} for key, size in lots.items()]}
        elif review.lots:
            raise ValueError
    except ValueError, ArithmeticError:
        raise AppError(
            "etrade_preview_ticket",
            "Cannot represent this exact equity ticket at E*TRADE.",
            status_code=409,
        ) from None
    return instrument


def equity_ticket(review: OrderReviewResponse, client_order_id: str) -> dict[str, object]:
    if not re.fullmatch(r"[A-Za-z0-9]{1,20}", client_order_id):
        raise AppError("etrade_preview_ticket", "Invalid client order ID.", status_code=409)
    instrument = validate_equity_order(review)
    return {
        "orderType": "EQ",
        "clientOrderId": client_order_id,
        "Order": [{**_TERMS, "allOrNone": "false", "Instrument": [instrument]}],
    }


def preview_body(review: OrderReviewResponse, client_order_id: str) -> bytes:
    return _wire({"PreviewOrderRequest": equity_ticket(review, client_order_id)}).encode()


def _reject_constant(_: str) -> None:
    raise ValueError


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _one(rows: object) -> dict[str, Any]:
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError
    return rows[0]


def _estimate(order: dict[str, Any], leg: dict[str, Any], field: str) -> str | None:
    numbers = {_number(row[field]) for row in (order, leg) if row.get(field) is not None}
    if len(numbers) > 1:
        raise ValueError
    return canonical_decimal(numbers.pop()) if numbers else None


def _allocation(
    leg: dict[str, Any], review: OrderReviewResponse, blockers: list[str]
) -> list[OrderLot] | None:
    if review.side == "BUY":
        if leg.get("lots") is not None:
            raise ValueError
        return None
    if leg.get("lots") is None:
        blockers.append("E*TRADE did not confirm the requested lots.")
        return None
    rows = leg["lots"]["lot"]
    if not isinstance(rows, list):
        raise TypeError
    echoed = [
        OrderLot(lot_id=_id(row["id"]), shares=canonical_decimal(_shares(row["size"])))
        for row in rows
    ]
    actual = {lot.lot_id: Decimal(lot.shares) for lot in echoed}
    if len(actual) != len(rows) or actual != {
        lot.lot_id: Decimal(lot.shares) for lot in review.lots
    }:
        blockers.append("Broker lot IDs or quantities differ from the requested allocation.")
    return echoed


def _preview_time(value: object) -> datetime | None:
    # No verified epoch units. Only a self-describing instant could supply a time.
    if value is None or (isinstance(value, (int, str)) and re.fullmatch(r"[0-9]+", str(value))):
        return None
    if not isinstance(value, str) or "T" not in value:
        raise TypeError
    instant = datetime.fromisoformat(value)
    return instant if instant.tzinfo else None


def _fields(node: object) -> Iterator[tuple[str, Any]]:
    """MessageList can be empty while a nested order reports an error."""
    if isinstance(node, list):
        for item in node:
            yield from _fields(item)
    elif isinstance(node, dict):
        for key, value in node.items():
            yield key, value
            yield from _fields(value)


def _notices(
    payload: object, identities: dict[str, str], blockers: list[str], *, receipt: bool = False
) -> tuple[list[str], list[str]]:
    def safe(value: str) -> str:
        value.encode("utf-8")  # Reject unpaired surrogates before persistence.
        for secret in sorted(identities.values(), key=len, reverse=True):
            value = value.replace(secret, "[redacted]")
        return value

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
                    kind not in {"WARNING", "INFO", "INFO_HOLD"}
                    or not isinstance(description, str)
                    or not description.strip()
                ):
                    raise ValueError
                messages.append(f"{kind} {code}: {safe(description)}")
                if code in {"7086", "7087", "9019"} or re.search(
                    r"fifo|preference|substitut|best efforts", description, re.IGNORECASE
                ):
                    blockers.append(f"Broker message {code}: shares or lot selection are at risk.")
                elif receipt:
                    # Only the documented creation notice is understood at placement.
                    if code != "1026" or kind == "INFO_HOLD":
                        raise ValueError
                elif kind != "INFO":
                    blockers.append(f"Broker message {code} requires review.")
        if name == "disclosure":
            if not isinstance(value, dict):
                raise TypeError
            for label, detail in value.items():
                if not isinstance(detail, (bool, str)) or not str(detail).strip():
                    raise ValueError
                disclosures.append(safe(f"{label}: {detail}"))
    return messages, disclosures


def matching_order(
    response: requests.Response, envelope: str, review: OrderReviewResponse, account_id: str
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    if (
        response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
        != "application/json"
    ):
        raise ValueError
    payload = json.loads(
        response.content,
        parse_float=Decimal,
        object_pairs_hook=_unique,
        parse_constant=_reject_constant,
    )
    if not isinstance(payload, dict) or set(payload) != {envelope}:
        raise ValueError
    data = payload[envelope]
    order = _one(data["Order"])
    leg = _one(order["Instrument"])
    product = leg["Product"]
    if (
        str(data["accountId"]) != account_id
        or data["orderType"] != "EQ"
        or any(order[key] != value for key, value in _TERMS.items())
        or (order["allOrNone"] is not False and order["allOrNone"] != "false")
        or (order.get("reserveOrder", False) is not False and order["reserveOrder"] != "false")
        or any(
            _number(order[key])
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
    return data, order, leg


def verify_preview(
    response: requests.Response,
    review: OrderReviewResponse,
    client_id: str,
    account_key: str,
    account_id: str,
) -> tuple[str, BrokerPreviewTerms]:
    try:
        preview, order, leg = matching_order(response, "PreviewOrderResponse", review, account_id)
        preview_id = _id(_one(preview["PreviewIds"])["previewId"])
        blockers: list[str] = []
        messages, disclosures = _notices(
            preview,
            {
                "accountId": account_id,
                "accountIdKey": account_key,
                "clientOrderId": client_id,
                "previewId": preview_id,
            },
            blockers,
        )
        preview_time = _preview_time(preview.get("previewTime"))
        if preview_time is None:
            blockers.append("Broker preview time and submission deadline are unconfirmed.")
        if not disclosures:
            blockers.append("Broker disclosures are unconfirmed.")
        value = _estimate(order, leg, "orderValue")
        commission = _estimate(order, leg, "estimatedCommission")
        fees = _estimate(order, leg, "estimatedFees")
        if value == "0":
            raise ValueError
        if None in (value, commission, fees):
            blockers.append("Broker value, commission or fee estimates are incomplete.")
        # No verified net-amount or execution-date field. Never infer either.
        blockers.append("All-in debit or net proceeds and execution date are unconfirmed.")
        if review.side == "SELL":
            blockers.append(
                "A preview cannot establish executable shares or guarantee final lot selection."
            )
        lots = _allocation(leg, review, blockers)
        return preview_id, BrokerPreviewTerms(
            preview_time=preview_time,
            market_session="REGULAR",
            execution_date=None,
            estimated_order_value_usd=value,
            estimated_commission_usd=commission,
            estimated_fees_usd=fees,
            estimated_net_usd=None,
            echoed_lots=lots,
            messages=messages,
            disclosures=disclosures,
            blockers=blockers,
        )
    except ValueError, TypeError, KeyError, ArithmeticError, RecursionError:
        raise AppError(
            "etrade_preview_invalid",
            "E*TRADE returned an error or an unverifiable preview. Check the ticket at E*TRADE.",
            status_code=502,
        ) from None
