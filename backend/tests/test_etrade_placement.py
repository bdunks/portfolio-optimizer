"""Offline checks of the unreleased wire boundary. No running broker or API route."""

import json
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from uuid import UUID

import pytest
import requests

from app.broker.debug_reads import Recorder, SessionName
from app.broker.etrade_fields import EtradeAccountCandidate
from app.broker.etrade_order import preview_body
from app.broker.etrade_placement import BoundPost, PendingReceipt, PlacementRejection, place_once
from app.schemas import OrderReviewResponse
from tests.etrade_read_support import adapter, api_calls, response
from tests.test_etrade_preview import ALLOCATION, BUY, CLIENT, SELL

ACCOUNT = EtradeAccountCandidate("bound", "Synthetic", "CASH", "BROKERAGE", None, "110")
PREVIEW_ID = "9007199254740995"


def acknowledgement(review: OrderReviewResponse) -> dict[str, Any]:
    leg: dict[str, Any] = {
        "Product": {"securityType": "EQ", "symbol": "AAA"},
        "orderAction": review.side,
        "quantityType": "QUANTITY",
        "quantity": Decimal("1.001"),
    }
    return {
        "accountId": "110",
        "orderType": "EQ",
        "OrderIds": [{"orderId": 12345}],
        "Order": [
            {
                "allOrNone": False,
                "priceType": "MARKET",
                "marketSession": "REGULAR",
                "orderTerm": "GOOD_FOR_DAY",
                "Instrument": [leg],
                "messages": {
                    "Message": [{"type": "WARNING", "code": 1026, "description": "Created"}]
                },
            }
        ],
    }


@pytest.mark.parametrize(
    ("result", "outcome", "body"),
    [
        (
            response(
                {"PlaceOrderResponse": {"accountId": "110", "OrderIds": [{"orderId": 12345}]}}
            ),
            "HTTP 200",
            '"orderId": 12345',
        ),
        (
            response(
                status=400, content_type="application/xml", raw_body="<Error>Missing shares</Error>"
            ),
            "HTTP 400",
            "<Error>Missing shares</Error>",
        ),
        (requests.Timeout("private-error"), "Timed out", ""),
    ],
)
def test_record_unverified_placement(
    tmp_path: Path, result: requests.Response | Exception, outcome: str, body: str
) -> None:
    reader, _, transport, _ = adapter([result])
    recorder = reader.recorder = Recorder(tmp_path)
    recorder.start(SessionName(name="placement"))
    post = partial(reader.post_placement, reader.preview_session_id(), "bound")
    assert send(post, SELL) is None
    assert len(api_calls(transport)) == 1
    sid = UUID(str(recorder.session_id()))
    recorder.stop(sid)
    [entry] = recorder.reads(sid)
    assert entry["operation"] == "place"
    assert entry["request"].startswith("POST /v1/accounts/[account]/orders/place.json ")
    ticket = json.loads(entry["request"].split(" ", 2)[2], parse_float=Decimal)["PlaceOrderRequest"]
    leg = ticket["Order"][0]["Instrument"][0]
    assert leg["quantity"] == "1.001"
    assert leg["Lots"]["Lot"] == ALLOCATION
    assert entry["outcome"] == outcome
    if body:
        assert body in entry["body"]
    else:
        assert entry["body"] == ""
    assert '"accountId": "110"' not in entry["body"]
    for private in (CLIENT, PREVIEW_ID, "bound", "access-token-test", "private-error"):
        assert private not in str(entry)


def send(
    post: BoundPost, review: OrderReviewResponse = BUY
) -> PendingReceipt | PlacementRejection | None:
    return place_once(
        post,
        account=ACCOUNT,
        account_key="bound",
        review=review,
        client_order_id=CLIENT,
        preview_id=PREVIEW_ID,
    )


@pytest.mark.parametrize(
    ("review", "code", "notice"), [(BUY, 1026, "Created"), (SELL, 1027, "Queued for review")]
)
def test_only_preview_id_is_added_to_the_exact_ticket(
    review: OrderReviewResponse, code: int, notice: str
) -> None:
    data = acknowledgement(review)
    data["Order"][0]["messages"]["Message"][0].update(code=code, description=notice)
    post = Mock(return_value=response({"PlaceOrderResponse": data}))
    receipt = send(post, review)
    assert isinstance(receipt, PendingReceipt)
    assert receipt.broker_order_id == "12345"
    assert receipt.messages == (f"WARNING {code}: {notice}",)
    post.assert_called_once()
    assert post.call_args.args == ("/accounts/bound/orders/place.json",)
    assert post.call_args.kwargs["allow_redirects"] is False
    expected = json.loads(preview_body(review, CLIENT), parse_float=Decimal)["PreviewOrderRequest"]
    expected["PreviewIds"] = [{"previewId": int(PREVIEW_ID)}]
    assert json.loads(post.call_args.kwargs["data"], parse_float=Decimal) == {
        "PlaceOrderRequest": expected
    }


@pytest.mark.parametrize(
    ("key", "preview_id"), [("wrong", PREVIEW_ID), ("bound", "0001"), ("bound", "")]
)
def test_invalid_binding_or_preview_id_cannot_send(key: str, preview_id: str) -> None:
    post = Mock()
    assert (
        place_once(
            post,
            account=ACCOUNT,
            account_key=key,
            review=BUY,
            client_order_id=CLIENT,
            preview_id=preview_id,
        )
        is None
    )
    post.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [
        requests.Timeout(),
        requests.ConnectionError(),
        response(status=307),
        response(status=503),
        response({"Error": {}}, status=400),
        response(
            {"Error": {"code": 101, "message": "Missing"}, "PlaceOrderResponse": {}}, status=400
        ),
        response(raw_body="{"),
    ],
)
def test_lost_acknowledgement_stays_uncertain_without_retry(
    failure: requests.Response | Exception,
) -> None:
    post = Mock(side_effect=[failure])
    assert send(post) is None
    post.assert_called_once()


@pytest.mark.parametrize(
    ("level", "change"),
    [
        ("receipt", {"accountId": "other"}),
        ("receipt", {"OrderIds": []}),
        ("receipt", {"OrderIds": [{"orderId": 12345}, {"orderId": 12346}]}),
        ("receipt", {"OrderIds": [{"orderId": True}]}),
        ("receipt", {"clientOrderId": "different"}),
        ("receipt", {"PreviewIds": [{"previewId": 1}]}),
        ("order", {"orderId": 12346}),
        ("order", {"marketSession": "EXTENDED"}),
        ("order", {"status": "REJECTED"}),
        ("leg", {"quantity": 1}),
        ("leg", {"lots": {"lot": ALLOCATION[:1]}}),
        ("leg", {"Error": {"code": 1028}}),
        *[
            ("message", {"type": kind, "code": code, "description": "Check"})
            for kind, code in [
                ("WARNING", 7086),
                ("INFO", 7087),
                ("INFO", 9019),
                ("ERROR", 1028),
                ("WARNING", 99990),
            ]
        ],
    ],
)
def test_conflicting_or_missing_evidence_is_not_a_receipt(
    level: str, change: dict[str, object]
) -> None:
    data = acknowledgement(SELL)
    order = data["Order"][0]
    if level == "message":
        order["messages"]["Message"].append(change)
    else:
        {"receipt": data, "order": order, "leg": order["Instrument"][0]}[level].update(change)
    assert send(Mock(return_value=response({"PlaceOrderResponse": data})), SELL) is None


@pytest.mark.parametrize(
    ("status", "code", "message"),
    [
        (400, 101, "Broker wording changed."),
        (503, "TEMP", "Unavailable"),
        (200, None, "Order declined."),
        (403, 900, None),
    ],
)
def test_broker_error_is_a_rejection(
    status: int, code: int | str | None, message: str | None
) -> None:
    error = {
        key: value
        for key, value in {"code": code, "message": message, "extra": True}.items()
        if value is not None
    }
    post = Mock(return_value=response({"Error": error}, status=status))
    assert send(post) == PlacementRejection(code, message)


def test_rejection_redacts_bound_identifiers() -> None:
    error = {"code": 88, "message": f"Invalid account bound for {CLIENT}"}
    assert send(Mock(return_value=response({"Error": error}, status=400))) == PlacementRejection(
        88, "Invalid account [redacted] for [redacted]"
    )


def test_receipt_redacts_order_id_in_broker_notices() -> None:
    data = acknowledgement(BUY)
    data["Order"][0]["messages"]["Message"][0]["description"] = "Created order 12345"
    receipt = send(Mock(return_value=response({"PlaceOrderResponse": data})))
    assert isinstance(receipt, PendingReceipt)
    assert receipt.broker_order_id == "12345"
    assert receipt.messages == ("WARNING 1026: Created order [redacted]",)
