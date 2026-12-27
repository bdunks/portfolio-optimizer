"""Unwired Place Order contract. No broker host, transport implementation or release switch."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import requests

from app.broker.etrade_preview import (
    _allocation,
    _id,
    _notices,
    _one,
    _wire,
    equity_ticket,
    matching_order,
)
from app.broker.etrade_read import EtradeAccountCandidate, _validate_account_key
from app.schemas import OrderReviewResponse
from app.services.errors import AppError


class BoundPost(Protocol):
    """One attempt on the prevalidated login. No renewals, retries or redirects."""

    def __call__(
        self,
        path: str,
        *,
        data: bytes,
        headers: dict[str, str],
        timeout: int,
        allow_redirects: bool,
    ) -> requests.Response: ...


@dataclass(frozen=True)
class PendingReceipt:
    broker_order_id: str
    received_at: datetime
    messages: tuple[str, ...]
    disclosures: tuple[str, ...]


def place_once(
    post: BoundPost,
    *,
    account: EtradeAccountCandidate,
    account_key: str,
    review: OrderReviewResponse,
    client_order_id: str,
    preview_id: str,
) -> PendingReceipt | None:
    """Only for the committed claim winner, using its original approved inputs.

    None or any failure after claim means possibly placed. Keep all reservations;
    never retry. A verified acknowledgement is pending, not execution evidence.
    """
    try:
        if (
            not account.is_brokerage
            or not account.account_id
            or account.account_id_key != account_key
        ):
            return None
        path = f"/accounts/{_validate_account_key(account_key)}/orders/place"
        ticket = equity_ticket(review, client_order_id)
        ticket["PreviewIds"] = [{"previewId": int(_id(preview_id))}]
        response = post(
            path,
            data=_wire({"PlaceOrderRequest": ticket}).encode(),
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            timeout=10,
            allow_redirects=False,
        )
        received_at = datetime.now(UTC)
        if response.status_code != 200:
            return None
        result, _, leg = matching_order(response, "PlaceOrderResponse", review, account.account_id)
        order_id = _id(_one(result["OrderIds"])["orderId"])
        if "PreviewIds" in result and _id(_one(result["PreviewIds"])["previewId"]) != preview_id:
            return None
        blockers: list[str] = []
        messages, disclosures = _notices(
            result,
            {
                "accountId": account.account_id,
                "accountIdKey": account_key,
                "clientOrderId": client_order_id,
                "previewId": preview_id,
                "orderId": order_id,
            },
            blockers,
            receipt=True,
        )
        lots = _allocation(leg, review, blockers)
        if blockers or (review.side == "SELL" and lots is None):
            return None
        return PendingReceipt(order_id, received_at, tuple(messages), tuple(disclosures))
    except (
        requests.RequestException,
        AppError,
        ValueError,
        TypeError,
        KeyError,
        ArithmeticError,
        RecursionError,
    ):
        return None
