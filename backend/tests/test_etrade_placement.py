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
from app.broker.etrade_placement import BoundPost, PendingReceipt, place_once
from app.broker.etrade_preview import preview_body
from app.broker.etrade_read import EtradeAccountCandidate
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
    if review.side == "SELL":
        leg["lots"] = {"lot": ALLOCATION}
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
    assert entry["request"].startswith("POST /v1/accounts/[account]/orders/place ")
    ticket = json.loads(entry["request"].split(" ", 2)[2])["PlaceOrderRequest"]
    leg = ticket["Order"][0]["Instrument"][0]
    assert leg["quantity"] == "1.001"
    assert leg["Lots"]["Lot"][0] == {"id": 9007199254740993, "size": "0.001"}
    assert entry["outcome"] == outcome
    if body:
        assert body in entry["body"]
    else:
        assert entry["body"] == ""
    assert '"accountId": "110"' not in entry["body"]
    for private in (CLIENT, PREVIEW_ID, "bound", "access-token-test", "private-error"):
        assert private not in str(entry)


def send(post: BoundPost, review: OrderReviewResponse = BUY) -> PendingReceipt | None:
    return place_once(
        post,
        account=ACCOUNT,
        account_key="bound",
        review=review,
        client_order_id=CLIENT,
        preview_id=PREVIEW_ID,
    )


@pytest.mark.parametrize("review", [BUY, SELL])
def test_only_preview_id_is_added_to_the_exact_ticket(review: OrderReviewResponse) -> None:
    post = Mock(return_value=response({"PlaceOrderResponse": acknowledgement(review)}))
    receipt = send(post, review)
    assert receipt is not None
    assert receipt.broker_order_id == "12345"
    assert receipt.messages == ("WARNING 1026: Created",)
    post.assert_called_once()
    assert post.call_args.args == ("/accounts/bound/orders/place",)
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
        ("leg", {"lots": None}),
        ("leg", {"lots": {"lot": ALLOCATION[:1]}}),
        ("leg", {"Error": {"code": 1028}}),
    ],
)
def test_conflicting_or_missing_evidence_is_not_a_receipt(
    level: str, change: dict[str, object]
) -> None:
    data = acknowledgement(SELL)
    order = data["Order"][0]
    {"receipt": data, "order": order, "leg": order["Instrument"][0]}[level].update(change)
    assert send(Mock(return_value=response({"PlaceOrderResponse": data})), SELL) is None


@pytest.mark.parametrize(
    ("kind", "code"),
    [("WARNING", 7086), ("INFO", 7087), ("INFO", 9019), ("ERROR", 1028), ("WARNING", 99990)],
)
def test_nested_substitution_or_error_cannot_confirm_pending(kind: str, code: int) -> None:
    data = acknowledgement(SELL)
    data["Order"][0]["messages"]["Message"].append(
        {"type": kind, "code": code, "description": "Check"}
    )
    assert send(Mock(return_value=response({"PlaceOrderResponse": data})), SELL) is None
