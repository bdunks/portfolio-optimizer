"""Single-attempt Place Order contract for a committed dispatch."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import requests

from app.broker.etrade_fields import EtradeAccountCandidate, validate_account_key
from app.broker.etrade_order import OrderError, OrderIdentity, parse_order_response, placement_body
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


@dataclass(frozen=True)
class PlacementRejection(OrderError):
    """A standalone broker error that releases this dispatch reservation."""


def place_once(
    post: BoundPost,
    *,
    account: EtradeAccountCandidate,
    account_key: str,
    review: OrderReviewResponse,
    client_order_id: str,
    preview_id: str,
) -> PendingReceipt | PlacementRejection | None:
    """Only for the committed claim winner, using its original approved inputs.

    None means possibly placed. Keep all reservations;
    never retry. A verified acknowledgement is pending, not execution evidence.
    """
    response: requests.Response | None = None
    reason = "ticket or transport"
    try:
        if (
            not account.is_brokerage
            or not account.account_id
            or account.account_id_key != account_key
        ):
            return None
        path = f"/accounts/{validate_account_key(account_key)}/orders/place.json"
        identity = OrderIdentity(
            account_id=account.account_id,
            account_key=account_key,
            client_order_id=client_order_id,
            preview_id=preview_id,
        )
        response = post(
            path,
            data=placement_body(review, client_order_id, preview_id),
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            timeout=10,
            allow_redirects=False,
        )
        received_at = datetime.now(UTC)
        reason = "placement response"
        result = parse_order_response(response, review, identity, expected="PlaceOrderResponse")
        if isinstance(result, OrderError):
            return PlacementRejection(result.code, result.message)
        if result.blockers:
            reason = "broker notices or lot allocation"
            raise ValueError
        return PendingReceipt(
            result.response_id, received_at, tuple(result.messages), tuple(result.disclosures)
        )
    except (
        requests.RequestException,
        AppError,
        ValueError,
        TypeError,
        KeyError,
        ArithmeticError,
        RecursionError,
    ) as exc:
        # Local evidence only. Never log request headers or promote unverified IDs to receipts.
        logging.getLogger(__name__).error(
            "Possibly placed: client %s, %s (%s), HTTP %s, unverified response %r. Do not resubmit.",
            client_order_id,
            reason,
            type(exc).__name__,
            response.status_code if response is not None else None,
            response.content if response is not None else None,
        )
        return None
