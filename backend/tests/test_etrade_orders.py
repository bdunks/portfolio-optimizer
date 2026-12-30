import pytest

from tests.etrade_read_support import account, accounts, adapter, api_calls, raise_code, response

ACCOUNTS = accounts({**account("bound"), "accountId": "110"})
LEG = {
    "Product": {"symbol": "AAA", "securityType": "EQ"},
    "orderAction": "SELL",
    "orderedQuantity": 2,
    "filledQuantity": "0.001",
}


def order(number: int, **detail: object) -> dict[str, object]:
    return {
        "orderId": number,
        "orderType": "EQ",
        "details": "https://invalid.example/detail",
        "OrderDetail": [{"status": "OPEN", "Instrument": [LEG], **detail}],
    }


def test_check_orders_pages_only_on_bound_path_and_preserves_evidence() -> None:
    first = order(
        1,
        accountId="110",
        status="CANCELLED",
        messages={"Message": [{"type": "WARNING", "code": 9012, "description": "Review"}]},
    )
    second = order(2, Instrument=[{**LEG, "filledQuantity": 2}, {**LEG, "filledQuantity": None}])
    reader, _, transport, clock = adapter(
        [
            response(ACCOUNTS),
            response(
                {
                    "OrdersResponse": {
                        "Order": [first],
                        "marker": "a+b",
                        "next": "https://invalid.example/page",
                    }
                }
            ),
            response({"OrdersResponse": {"Order": [second]}}),
        ],
        configured="bound",
    )
    result = reader.check_orders()
    assert [t for _, t in transport.api_request_starts] == pytest.approx([0, 0, 0.25])
    assert result.observed_at == clock.now
    assert [row.order_id for row in result.orders] == ["1", "2"]
    detail = result.orders[0].details[0]
    assert detail.status == "CANCELLED"
    assert detail.messages == ["WARNING 9012: Review"]
    assert detail.legs[0].filled == "0.001"
    assert detail.legs[0].progress == "Partially filled"
    legs = result.orders[1].details[0].legs
    assert legs[0].progress.startswith("Conflicting")
    assert legs[1].progress == "Fill unknown"
    assert [call.url for call in api_calls(transport)] == [
        "https://apisb.etrade.com/v1/accounts/list",
        "https://apisb.etrade.com/v1/accounts/bound/orders?count=100",
        "https://apisb.etrade.com/v1/accounts/bound/orders?count=100&marker=a%2Bb",
    ]


def test_order_amounts_preserve_exact_estimates_and_distinguish_zero_from_missing() -> None:
    leg = {**LEG, "estimatedCommission": 0, "estimatedFees": "0.013"}
    rows = [order(1, orderValue="123.4567890123456789", Instrument=[leg]), order(2)]
    reader, *_ = adapter(
        [response(ACCOUNTS), response({"OrdersResponse": {"Order": rows}})], configured="bound"
    )
    reported, missing = (row.details[0] for row in reader.check_orders().orders)
    assert reported.order_value == "123.4567890123456789"
    assert reported.legs[0].estimated_commission == "0"
    assert reported.legs[0].estimated_fees == "0.013"
    assert missing.order_value is None
    assert missing.legs[0].estimated_commission is None
    assert missing.legs[0].estimated_fees is None


@pytest.mark.parametrize(
    ("page", "code"),
    [
        ({"Order": [order(1, accountId="111")]}, "etrade_orders_account"),
        ({"Order": [order(1, orderValue="NaN")]}, "etrade_read_quantity_invalid"),
        ({"Order": [order(1), order(1)]}, "etrade_orders_duplicate"),
        (
            {
                "Order": [
                    order(
                        1,
                        messages={
                            "Message": [
                                {"type": "WARNING", "code": "\u0661", "description": "Review"}
                            ]
                        },
                    )
                ]
            },
            "etrade_orders_message",
        ),
        ({"Order": [order(1, messages={"Message": "bad"})]}, "etrade_read_response_malformed"),
        (
            {"Order": [order(1, Instrument=[{**LEG, "filledQuantity": 3}])]},
            "etrade_orders_quantity",
        ),
        ({"Order": [order(1)], "next": "https://invalid.example"}, "etrade_orders_marker"),
        (
            {"Order": [order(1)], "messages": {"Message": [{"type": "ERROR", "code": 1}]}},
            "etrade_orders_message",
        ),
    ],
)
def test_order_evidence_fails_closed(page: dict[str, object], code: str) -> None:
    reader, *_ = adapter(
        [response(ACCOUNTS), response({"OrdersResponse": page})], configured="bound"
    )
    raise_code(reader.check_orders, code)


def test_order_marker_loop() -> None:
    reader, *_ = adapter(
        [
            response(ACCOUNTS),
            *(
                response({"OrdersResponse": {"Order": [order(n)], "marker": "again"}})
                for n in (1, 2)
            ),
        ],
        configured="bound",
    )
    raise_code(reader.check_orders, "etrade_orders_marker")


@pytest.mark.parametrize("status", [204, 200])
def test_empty_orders(status: int) -> None:
    reader, *_ = adapter(
        [response(ACCOUNTS), response({"OrdersResponse": {"Order": []}}, status=status)],
        configured="bound",
    )
    assert reader.check_orders().orders == []


@pytest.mark.parametrize(
    ("status", "code"), [(204, "etrade_read_response_malformed"), (200, "etrade_orders_invalid")]
)
def test_missing_continuation_is_not_a_complete_order_list(status: int, code: str) -> None:
    reader, *_ = adapter(
        [
            response(ACCOUNTS),
            response({"OrdersResponse": {"Order": [order(1)], "marker": "more"}}),
            response(None, status=status),
        ],
        configured="bound",
    )
    raise_code(reader.check_orders, code)


def test_order_rejection_messages_stay_at_their_own_level() -> None:
    rejected = {"type": "ERROR", "code": 1, "description": "Rejected for bound (110)"}
    row = {
        **order(1),
        "messages": {"Message": [rejected]},
        "OrderDetail": [
            {
                "status": "REJECTED",
                "Instrument": [{**LEG, "filledQuantity": 0}],
                "messages": {"Message": [{**rejected, "description": "Unavailable"}]},
            },
            {"status": "OPEN", "Instrument": [LEG], "messages": {"Message": None}},
        ],
    }
    page = {"Order": [row, order(2, messages=None)], "MessageList": None}
    reader, *_ = adapter(
        [response(ACCOUNTS), response({"OrdersResponse": page})], configured="bound"
    )
    first, second = reader.check_orders().orders
    assert first.messages == ["ERROR 1: Rejected for [account] ([account])"]
    assert first.details[0].messages == ["ERROR 1: Unavailable"]
    assert first.details[1].messages == []
    assert second.details[0].messages == []


@pytest.mark.parametrize(
    ("status", "filled", "price", "shown", "progress"),
    [
        ("EXECUTED", "1E+2", "0", "0", "Conflicting evidence"),
        ("OPEN", "1E-7", "0", "0", "Conflicting evidence"),
        ("OPEN", "0", "12", "12", "Conflicting evidence"),
        ("OPEN", "0", "0", None, "No fills reported"),
        ("EXECUTED", "1E+2", "1E-7", "0.0000001", "Filled"),
    ],
)
def test_order_price_and_fill_evidence(
    status: str, filled: str, price: str, shown: str | None, progress: str
) -> None:
    leg = {
        **LEG,
        "orderedQuantity": "1E+2",
        "filledQuantity": filled,
        "averageExecutionPrice": price,
    }
    page = {"Order": [order(1, status=status, Instrument=[leg])]}
    reader, *_ = adapter(
        [response(ACCOUNTS), response({"OrdersResponse": page})], configured="bound"
    )
    result = reader.check_orders().orders[0].details[0].legs[0]
    assert result.progress.startswith(progress)
    assert result.average_price == shown
    assert result.ordered == "100"
    assert result.filled == {"1E+2": "100", "1E-7": "0.0000001", "0": "0"}[filled]
