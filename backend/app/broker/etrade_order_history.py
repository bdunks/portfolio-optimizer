"""Decode List Orders evidence, including partial executions and individual fills."""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from app.broker.etrade_fields import (
    EtradeAccountCandidate,
    as_mapping,
    as_rows,
    check_account,
    decimal_value,
    fail,
    identifier,
    optional_text,
    redact_identifiers,
    required_text,
)
from app.broker.etrade_order import MESSAGE_TYPES, reported_instant, valid_order_id
from app.db.models import canonical_decimal
from app.schemas import BrokerOrder, BrokerOrderDetail, BrokerOrderLeg


@dataclass(frozen=True)
class OrderPage:
    orders: list[BrokerOrder]
    messages: list[str]
    marker: str | None


def decode_order_page(
    payload: object,
    account: EtradeAccountCandidate,
    *,
    continuation: bool,
    ticker: str | None,
    filtered: bool,
    fills_for: set[str] | None,
) -> OrderPage:
    root = as_mapping(payload, "orders")
    page = as_mapping(root.get("OrdersResponse"), "orders response")
    messages = _order_messages(root, account) + _order_messages(page, account)
    rows = as_rows(page.get("Order"), "orders")
    marker = page.get("marker")
    if len(rows) > 100 or (not rows and (continuation or marker or page.get("next"))):
        fail("etrade_orders_page", "E*TRADE returned an inconsistent order page.")
    orders: list[BrokerOrder] = []
    for row in rows:
        if filtered:
            # Only requested fill fragments count as evidence. Probes can return repeated IDs.
            if (
                fills_for is not None
                and identifier(row.get("orderId"), "order ID", maximum=19) in fills_for
            ):
                orders.append(_decode_order(row, account, per_fill=True))
            else:
                check_account(row, account, orders=True)
                if row.get("OrderDetail") is not None:
                    for detail in as_rows(row["OrderDetail"], "order details"):
                        check_account(detail, account, orders=True)
            continue
        order = _decode_order(row, account)
        if ticker:
            for detail in order.details:
                detail.legs = [
                    leg
                    for leg in detail.legs
                    if leg.symbol.strip().upper() == ticker
                    and leg.security_type.strip().upper() == "EQ"
                ]
            order.details = [
                detail
                for detail in order.details
                if detail.legs
                and detail.status not in {"CANCELLED", "EXECUTED", "EXPIRED", "REJECTED"}
            ]
        orders.append(order)
    if marker is None and not page.get("next"):
        return OrderPage(orders, messages, None)
    if not isinstance(marker, str) or not re.fullmatch(r"[!-~]{1,512}", marker):
        fail("etrade_orders_marker", "E*TRADE order pagination is incomplete.")
    return OrderPage(orders, messages, marker)


def _order_messages(
    row: Mapping[str, object], account: EtradeAccountCandidate, *, per_order: bool = False
) -> list[str]:
    check_account(row, account, orders=True)
    messages: list[str] = []
    allowed = MESSAGE_TYPES | {"ERROR"} if per_order else MESSAGE_TYPES
    for key in ("messages", "Messages", "MessageList"):
        if row.get(key) is None:
            continue
        group = as_mapping(row[key], "order messages")
        if not group or ("Message" in group and group["Message"] is None):
            continue
        for message in as_rows(group.get("Message"), "order messages"):
            kind = required_text(message, "type")
            code = identifier(message.get("code"), "message code", maximum=20)
            if kind not in allowed or not code.isascii() or not code.isdecimal():
                fail("etrade_orders_message", "E*TRADE reported an error or unknown order message.")
            description = required_text(message, "description")
            description = redact_identifiers(
                description, account.broker_fields().values(), "[account]"
            )
            messages.append(f"{kind} {code}: {description}")
    return messages


def order_number(value: object) -> str | None:
    """Keep orderNumber/orderNo text intact for transaction matching, including leading zeros."""
    if (
        isinstance(value, (str, int))
        and re.fullmatch(r"[0-9]{1,19}", str(value))
        and int(value) > 0
    ):
        return str(value)
    return None


def _order_amount(row: Mapping[str, object], field: str) -> str | None:
    value = row.get(field)
    return canonical_decimal(decimal_value(value, field)) if value is not None else None


def _decode_order(
    row: Mapping[str, object], account: EtradeAccountCandidate, *, per_fill: bool = False
) -> BrokerOrder:
    order_id = identifier(row.get("orderId"), "order ID", maximum=19)
    if not valid_order_id(order_id):
        fail("etrade_orders_id", "E*TRADE returned an invalid order ID.")
    messages = _order_messages(row, account, per_order=True)
    details: list[BrokerOrderDetail] = []
    for detail in as_rows(row.get("OrderDetail"), "order details"):
        status = optional_text(detail.get("status"), "order status") or "UNKNOWN"
        instruments = as_rows(detail.get("Instrument"), "instruments")
        legs = [_order_leg(item, status, per_fill=per_fill) for item in instruments]
        if any(item.get("lots") or item.get("Lots") for item in instruments):
            # Never silently override explicit lot information with our modeled allocation.
            messages.append("Broker reported lot information. Verify allocation at E*TRADE.")
        if not legs:
            fail("etrade_orders_incomplete", "E*TRADE returned no order instruments.")
        details.append(
            BrokerOrderDetail(
                order_number=order_number(detail.get("orderNumber")),
                order_value=_order_amount(detail, "orderValue"),
                placed_at=reported_instant(detail.get("placedTime")),
                executed_at=reported_instant(detail.get("executedTime")),
                status=status,
                messages=_order_messages(detail, account, per_order=True),
                legs=legs,
            )
        )
    if not details:
        fail("etrade_orders_incomplete", "E*TRADE returned no order details.")
    return BrokerOrder(
        order_id=order_id,
        order_type=required_text(row, "orderType"),
        details=details,
        messages=messages,
    )


def _order_leg(item: Mapping[str, object], status: str, *, per_fill: bool) -> BrokerOrderLeg:
    product = as_mapping(item.get("Product"), "order product")
    ordered, filled, price = (
        decimal_value(item[key], key) if item.get(key) is not None else None
        for key in ("orderedQuantity", "filledQuantity", "averageExecutionPrice")
    )
    # A fill fragment is not an order; orderedQuantity may describe the whole ticket.
    if per_fill and ordered is not None and ordered >= 0:
        ordered = None
    if (
        (ordered is not None and ordered <= 0)
        or (filled is not None and filled < 0)
        or (price is not None and price < 0)
        or (ordered is not None and filled is not None and filled > ordered)
    ):
        fail("etrade_orders_quantity", "E*TRADE returned invalid order quantities or price.")
    executed = status == "EXECUTED"
    # A zero price is a placeholder only when there is no execution evidence.
    if price == 0 and not executed and (filled is None or filled == 0):
        price = None
    if (
        price == 0
        or (filled == 0 and (price is not None or executed))
        or (ordered is not None and filled is not None and (filled == ordered) != executed)
    ):
        progress = "Conflicting evidence — verify at E*TRADE"
    elif ordered is None or filled is None:
        progress = "Fill unknown"
    elif executed:
        progress = "Filled"
    elif filled > 0:
        progress = "Partially filled"
    else:
        progress = "No fills reported"
    return BrokerOrderLeg(
        symbol=required_text(product, "symbol"),
        security_type=required_text(product, "securityType"),
        action=required_text(item, "orderAction"),
        ordered=canonical_decimal(ordered) if ordered is not None else None,
        filled=canonical_decimal(filled) if filled is not None else None,
        average_price=canonical_decimal(price) if price is not None else None,
        estimated_commission=_order_amount(item, "estimatedCommission"),
        estimated_fees=_order_amount(item, "estimatedFees"),
        progress=progress,
    )
