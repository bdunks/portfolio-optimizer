from __future__ import annotations

from decimal import Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.domain.decimal_math import exact_sum
from tests.test_foundation import _draft_payload

pytest_plugins = ("test_foundation",)


def test_allocation_editor_draft_round_trip_preserves_configuration_and_roles(
    seeded_client: tuple[FastAPI, TestClient],
) -> None:
    _, client = seeded_client
    policy = client.get("/api/v1/policy").json()
    active = policy["active"]
    assert active is not None
    assert active["status"] == "ACTIVE"
    active_id = active["id"]
    active_cash = next(row for row in active["sleeves"] if row["sleeve_key"] == "cash")
    before_portfolio = client.get("/api/v1/portfolio").json()
    before_transition = before_portfolio["us_transition"]
    before_lots = client.get("/api/v1/lots").json()["items"]
    before_assignments = {
        row["ticker"]: (row["sleeve_key"], row["sub_sleeve_key"]) for row in before_lots
    }
    assert before_assignments["AAPL"] == ("us_equities", "direct_indexing")
    assert before_assignments["VB"] == ("us_equities", "direct_indexing")

    payload = _draft_payload(client)
    payload["sector_bands"] = [
        {"sector_key": "Technology", "target_weight_pct": "30", "band_pct": "5"},
        {"sector_key": "Health Care", "target_weight_pct": "20", "band_pct": "5"},
        {"sector_key": "Other", "target_weight_pct": "50", "band_pct": "10"},
    ]
    sleeves = {row["sleeve_key"]: row for row in payload["sleeves"]}
    legacy_target = "33.3333333333333333333333333333333"
    new_target = "66.6666666666666666666666666666667"
    us = sleeves["us_equities"]
    legacy = sleeves["direct_indexing"]
    new = sleeves["us_etf"]
    us.update(
        {
            "display_name": "US",
            "is_direct_index_container": True,
            "is_direct_index_sleeve": False,
            "is_transition_destination": False,
        }
    )
    legacy.update(
        {
            "display_name": "Legacy",
            "sort_order": 1,
            "target_pct": legacy_target,
            "is_direct_index_container": False,
            "is_direct_index_sleeve": True,
            "is_transition_destination": False,
        }
    )
    new.update(
        {
            "display_name": "New",
            "sort_order": 2,
            "target_pct": new_target,
            "is_direct_index_container": False,
            "is_direct_index_sleeve": False,
            "is_transition_destination": True,
        }
    )
    payload["sleeves"] = list(reversed(payload["sleeves"]))
    assert exact_sum((Decimal(legacy_target), Decimal(new_target))) == Decimal(100)

    candidates = {row["ticker"]: row for row in payload["allowed_securities"]}
    candidates["VTI"].update({"priority": 4, "enabled": True})
    candidates["ITOT"].update({"priority": 8, "enabled": False})
    payload["allowed_securities"].append(
        {
            "ticker": "SCHB",
            "sleeve_key": "international",
            "sub_sleeve_key": None,
            "priority": 6,
            "enabled": False,
        }
    )
    payload["overrides"] = [
        {"ticker": "AAPL", "sleeve_key": "us_equities", "sub_sleeve_key": "direct_indexing"}
    ]

    created = client.post("/api/v1/policy/drafts", json=payload)
    assert created.status_code == 201, created.text
    draft = created.json()
    assert draft["status"] == "DRAFT"
    assert draft["activation_errors"] == []
    assert draft["sector_bands"] == sorted(
        payload["sector_bands"], key=lambda row: row["sector_key"]
    )
    after_draft = client.get("/api/v1/policy").json()
    assert after_draft["active"]["id"] == active_id
    assert after_draft["active"]["status"] == "ACTIVE"
    assert (
        next(row for row in after_draft["active"]["sleeves"] if row["sleeve_key"] == "cash")
        == active_cash
    )
    assert client.get("/api/v1/portfolio").json()["us_transition"] == before_transition

    saved = next(row for row in after_draft["drafts"] if row["id"] == draft["id"])
    saved_sleeves = {row["sleeve_key"]: row for row in saved["sleeves"]}
    role_flags = {
        key: (
            saved_sleeves[key]["is_direct_index_container"],
            saved_sleeves[key]["is_direct_index_sleeve"],
            saved_sleeves[key]["is_transition_destination"],
        )
        for key in ("us_equities", "direct_indexing", "us_etf")
    }
    assert role_flags == {
        "us_equities": (True, False, False),
        "direct_indexing": (False, True, False),
        "us_etf": (False, False, True),
    }
    assert saved_sleeves["direct_indexing"]["target_pct"] == legacy_target
    assert saved_sleeves["us_etf"]["target_pct"] == new_target
    assert saved_sleeves["cash"] == active_cash
    assert [
        row["sleeve_key"] for row in saved["sleeves"] if row["parent_sleeve_key"] == "us_equities"
    ] == [
        "direct_indexing",
        "us_etf",
    ]
    assert {
        (row["sleeve_key"], row["sub_sleeve_key"], row["ticker"]): (
            row["priority"],
            row["enabled"],
        )
        for row in saved["allowed_securities"]
    } == {
        ("us_equities", "us_etf", "VTI"): (4, True),
        ("us_equities", "us_etf", "ITOT"): (8, False),
        ("international", None, "SCHB"): (6, False),
    }
    assert saved["overrides"] == [
        {"ticker": "AAPL", "sleeve_key": "us_equities", "sub_sleeve_key": "direct_indexing"}
    ]

    activated = client.post(f"/api/v1/policy/{draft['id']}/activate")
    assert activated.status_code == 200, activated.text
    assert activated.json()["status"] == "ACTIVE"
    portfolio = client.get("/api/v1/portfolio").json()
    transition = portfolio["us_transition"]
    assert transition["transition_destination_sleeve_key"] == "us_etf"
    assert set(transition["current"]["children"]) == {"direct_indexing", "us_etf"}
    assert portfolio["cash_usd"] == before_portfolio["cash_usd"]
    assert transition["current"] == transition["proposed_basket"]
    assert (
        Decimal(transition["current"]["etf_progress_pct"]),
        Decimal(transition["proposed_basket"]["etf_progress_pct"]),
    ) == (Decimal("0.00"), Decimal("0.00"))
    assert Decimal(transition["target"]["children"]["us_etf"]["within_us_sleeve_pct"]) == Decimal(
        new_target
    )
    after_lots = client.get("/api/v1/lots").json()["items"]
    after_assignments = {
        row["ticker"]: (row["sleeve_key"], row["sub_sleeve_key"]) for row in after_lots
    }
    assert before_assignments == after_assignments


def test_allowed_security_uniqueness_matches_coalesced_sleeve_and_ticker(
    seeded_client: tuple[FastAPI, TestClient],
) -> None:
    _, client = seeded_client
    duplicate_null_empty = _draft_payload(client)
    duplicate_null_empty["allowed_securities"] = [
        {"ticker": "VXUS", "sleeve_key": "international", "sub_sleeve_key": None, "priority": 0},
        {"ticker": "VXUS", "sleeve_key": "international", "sub_sleeve_key": "", "priority": 1},
    ]
    rejected = client.post("/api/v1/policy/drafts", json=duplicate_null_empty)
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "duplicate_allowed_security"

    distinct_sub_sleeves = _draft_payload(client)
    distinct_sub_sleeves["allowed_securities"] = [
        {"ticker": "VTI", "sleeve_key": "us_equities", "sub_sleeve_key": None, "priority": 1},
        {
            "ticker": "VTI",
            "sleeve_key": "us_equities",
            "sub_sleeve_key": "us_etf",
            "priority": 2,
        },
        {"ticker": "VTI", "sleeve_key": "international", "sub_sleeve_key": None, "priority": 3},
    ]
    created = client.post("/api/v1/policy/drafts", json=distinct_sub_sleeves)
    assert created.status_code == 201, created.text
    assert len(created.json()["allowed_securities"]) == 3
