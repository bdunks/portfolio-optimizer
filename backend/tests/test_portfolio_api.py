from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import Account, CurrentPosition, Security
from tests.test_support import policy_payload


def _save_sleeves(client: TestClient, *sleeves: tuple[str, str, str, str, list[str]]) -> None:
    payload = policy_payload(client)
    payload["sleeves"] = [
        {
            "sleeve_key": key,
            "display_name": name,
            "sort_order": index,
            "target_pct": target,
            "drift_band_pp": band,
            "is_direct_index_container": key == "us_equities",
            "is_cash_sleeve": key == "cash",
            "etfs": etfs,
        }
        for index, (key, name, target, band, etfs) in enumerate(sleeves)
    ]
    response = client.put("/api/v1/policy", json=payload)
    assert response.status_code == 200, response.text


def _seed_portfolio(
    client: TestClient,
    cash: str,
    *positions: tuple[str, str, str],
    source: str = "FAKE",
) -> None:
    as_of = datetime(2026, 12, 21, 15, tzinfo=UTC)
    with cast(FastAPI, client.app).state.runtime.session_factory.begin() as session:
        account = Account(
            broker_account_id_key="synthetic-account",
            display_name="Synthetic portfolio",
            cash_usd=Decimal(cash),
            settled_buying_power_usd=Decimal(0),
            as_of=as_of,
            source=source,
        )
        session.add(account)
        session.flush()
        for ticker, asset_type, value in positions:
            security = session.scalar(select(Security).where(Security.ticker == ticker))
            if security is None:
                security = Security(
                    ticker=ticker, asset_type=asset_type, is_completion_etf=ticker == "VXF"
                )
                session.add(security)
                session.flush()
            session.add(
                CurrentPosition(
                    account_id=account.id,
                    security_id=security.id,
                    shares=Decimal(1),
                    market_value_usd=Decimal(value),
                    sync_generation=1,
                    as_of=as_of,
                )
            )


def test_current_sleeves_report_target_gaps_and_range_departures(client: TestClient) -> None:
    _save_sleeves(
        client,
        ("us_equities", "US equities", "60", "2", ["ITOT"]),
        ("developed", "Developed markets", "21", "2", ["VEA"]),
        ("emerging", "Emerging markets", "6", "1", ["VWO"]),
        ("municipal", "Municipal bonds", "10", "1", ["VTEB"]),
        ("cash", "Cash", "3", "1", []),
    )
    _seed_portfolio(
        client,
        "37500",
        ("ITOT", "ETF", "516750"),
        ("AAA", "EQUITY", "238500"),
        ("VXF", "ETF", "39750"),
        ("VEA", "ETF", "225000"),
        ("VWO", "ETF", "67500"),
        ("VTEB", "ETF", "125000"),
    )

    response = client.get("/api/v1/portfolio")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["portfolio_total_usd"] == "1250000"
    rows = body["current_sleeves"]
    assert [row["sleeve_key"] for row in rows] == [
        "us_equities",
        "developed",
        "emerging",
        "municipal",
        "cash",
    ]
    assert rows[0] == {
        "sleeve_key": "us_equities",
        "display_name": "US equities",
        "market_value_usd": "795000",
        "weight_pct": "63.6",
        "target_pct": "60",
        "target_gap_pp": "3.6",
        "lower_pct": "58",
        "upper_pct": "62",
        "outside_band_usd": "20000",
    }
    assert [(row["target_gap_pp"], row["outside_band_usd"]) for row in rows[1:]] == [
        ("-3", "-12500"),
        ("-0.6", "0"),
        ("0", "0"),
        ("0", "0"),
    ]
    transition = body["us_transition"]
    assert transition["stock_exit"]["opening_usd"] == "238500"
    assert transition["direct_equity_count"] == 1
    assert transition["current"]["etf_value_usd"] == "516750"
    assert transition["current"]["completion_etf_value_usd"] == "39750"


@pytest.mark.parametrize(
    ("us_value", "cash", "outside"), [("62", "28", "0"), ("62.001", "27.999", "0.001")]
)
def test_current_range_uses_exact_full_portfolio_with_unassigned_holdings(
    client: TestClient, us_value: str, cash: str, outside: str
) -> None:
    _save_sleeves(
        client,
        ("us_equities", "US equities", "60", "2", ["ITOT"]),
        ("cash", "Cash", "30", "2", []),
        ("other", "Other", "10", "10", ["VEA"]),
    )
    _seed_portfolio(client, cash, ("ITOT", "ETF", us_value), ("ZZZ", "UNCLASSIFIED", "10"))

    response = client.get("/api/v1/portfolio")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["unassigned_tickers"] == ["ZZZ"]
    assert Decimal(body["portfolio_total_usd"]) == 100
    assert body["allocation"]["current"]["sleeve_weights_pct"]["us_equities"] == "62.00"
    row = body["current_sleeves"][0]
    assert row["weight_pct"] == us_value
    assert row["outside_band_usd"] == outside
    assert Decimal(body["current_sleeves"][1]["outside_band_usd"]) == -Decimal(outside)
    assert body["us_transition"]["stock_exit"] is None


def test_empty_current_portfolio_has_no_comparable_weight(client: TestClient) -> None:
    _save_sleeves(client, ("us_equities", "US equities", "100", "0", ["ITOT"]))
    _seed_portfolio(client, "0")

    response = client.get("/api/v1/portfolio")
    assert response.status_code == 200, response.text
    [row] = response.json()["current_sleeves"]
    assert row["market_value_usd"] == "0"
    assert row["target_pct"] == "100"
    assert row["weight_pct"] is row["target_gap_pp"] is row["outside_band_usd"] is None


@pytest.mark.parametrize("unpriced", [False, True], ids=["no-saved-policy", "missing-mark"])
def test_current_sleeves_are_unavailable_without_policy_or_marks(
    client: TestClient, unpriced: bool
) -> None:
    if unpriced:
        _save_sleeves(client, ("us_equities", "US equities", "100", "0", ["ITOT"]))
        _seed_portfolio(client, "25", ("AAA", "EQUITY", "100"), source="ETRADE")
    else:
        _seed_portfolio(client, "25", ("AAA", "EQUITY", "100"), ("ITOT", "ETF", "50"))

    response = client.get("/api/v1/portfolio")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["current_sleeves"] is None
    assert body["unpriced_tickers"] == (["AAA"] if unpriced else [])
    if not unpriced:
        assert body["portfolio_total_usd"] == "175"
        assert sorted(body["unassigned_tickers"]) == ["AAA", "ITOT"]
        assert {
            (position["ticker"], position["asset_type"], position["sleeve_key"])
            for position in body["positions"]
        } == {("AAA", "EQUITY", None), ("ITOT", "ETF", None)}
