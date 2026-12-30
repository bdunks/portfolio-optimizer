"""Verify an equity preview and project its estimates and approval blockers."""

import re
from datetime import datetime
from typing import Any

import requests

from app.broker.etrade_order import (
    OrderError,
    OrderIdentity,
    nonnegative_decimal,
    parse_order_response,
    reported_instant,
)
from app.db.models import canonical_decimal
from app.schemas import BrokerPreviewTerms, OrderReviewResponse, parse_exact_decimal
from app.services.errors import AppError


def _estimate(order: dict[str, Any], leg: dict[str, Any], field: str) -> str | None:
    numbers = {
        nonnegative_decimal(row[field]) for row in (order, leg) if row.get(field) is not None
    }
    if len(numbers) > 1:
        raise ValueError
    return canonical_decimal(numbers.pop()) if numbers else None


def _total(value: object, side: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError
    amount = parse_exact_decimal(value)
    if not amount or (amount < 0) != (side == "SELL"):
        raise ValueError
    nonnegative_decimal(amount.copy_abs())
    return canonical_decimal(amount)


def _preview_time(value: object) -> datetime | None:
    if value is None:
        return None
    if (instant := reported_instant(value)) is not None:
        return instant
    if not isinstance(value, str) or "T" not in value:
        raise TypeError
    instant = datetime.fromisoformat(value)
    return instant if instant.tzinfo else None


def verify_preview(
    response: requests.Response,
    review: OrderReviewResponse,
    client_id: str,
    account_key: str,
    account_id: str,
) -> tuple[str, BrokerPreviewTerms]:
    identity = OrderIdentity(
        account_id=account_id, account_key=account_key, client_order_id=client_id
    )
    try:
        result = parse_order_response(response, review, identity, expected="PreviewOrderResponse")
        if isinstance(result, OrderError):
            label = (
                f"E*TRADE preview error {result.code}"
                if result.code is not None
                else "E*TRADE preview error"
            )
            raise AppError(
                "etrade_preview_rejected",
                f"{label}: {result.message}" if result.message else label,
                status_code=502,
                details={"Error": {"code": result.code, "message": result.message}},
            )
        preview, order, leg = result.data, result.order, result.leg
        blockers = result.blockers
        preview_time = _preview_time(preview.get("previewTime"))
        if not result.disclosures:
            blockers.append("Broker disclosures are unconfirmed.")
        value = _total(preview.get("totalOrderValue"), review.side)
        order_value = _estimate(order, leg, "orderValue")
        if order_value is not None:
            if review.side == "SELL":
                order_value = f"-{order_value}"
            if value is not None and value != order_value:
                raise ValueError
            value = order_value
        total = _total(order.get("estimatedTotalAmount"), review.side)
        commission = _estimate(order, leg, "estimatedCommission")
        fees = _estimate(order, leg, "estimatedFees")
        if value in {"0", "-0"}:
            raise ValueError
        return result.response_id, BrokerPreviewTerms(
            preview_time=preview_time,
            market_session="REGULAR",
            execution_date=None,
            estimated_order_value_usd=value,
            estimated_commission_usd=commission,
            estimated_fees_usd=fees,
            estimated_total_usd=total,
            estimated_net_usd=None,
            messages=result.messages,
            disclosures=result.disclosures,
            blockers=blockers,
        )
    except ValueError, TypeError, KeyError, ArithmeticError, RecursionError:
        if response.status_code != 200:
            raise AppError(
                "etrade_preview_http",
                f"E*TRADE preview failed (HTTP {response.status_code}).",
                status_code=502,
            ) from None
        raise AppError(
            "etrade_preview_invalid",
            "E*TRADE returned an error or an unverifiable preview. Check the ticket at E*TRADE.",
            status_code=502,
        ) from None
