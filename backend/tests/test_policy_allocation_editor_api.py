from __future__ import annotations

from decimal import Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.test_support import PolicyPayloadBuilder


def test_policy_save_round_trip_preserves_configuration_and_roles(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    _, client = seeded_client
    payload = policy_payload_builder(client)
    payload["settings"]["max_sector_drift_pp"] = "5"
    payload["settings"]["us_etf_target_pct"] = "12.34567890123456789"
    sleeves = {row["sleeve_key"]: row for row in payload["sleeves"]}
    assert sleeves["us_equities"]["is_direct_index_container"] is True
    assert Decimal(payload["settings"]["us_etf_target_pct"]) == Decimal("12.34567890123456789")
    payload["allowed_securities"] = [
        {
            "ticker": "VTI",
            "sleeve_key": "us_equities",
            "sub_sleeve_key": None,
            "priority": 4,
            "enabled": True,
        },
        {
            "ticker": "ITOT",
            "sleeve_key": "us_equities",
            "sub_sleeve_key": None,
            "priority": 8,
            "enabled": False,
        },
    ]

    saved = client.put("/api/v1/policy", json=payload)
    assert saved.status_code == 200, saved.text
    policy = saved.json()["policy"]
    assert policy["settings"]["max_sector_drift_pp"] == "5"
    assert policy["sleeves"] == payload["sleeves"]
    assert policy["allowed_securities"] == payload["allowed_securities"]
    assert client.get("/api/v1/policy").json()["policy"] == policy

    replacement = dict(payload)
    replacement["settings"] = dict(payload["settings"])
    replacement["settings"]["gain_budget_usd"] = "123.45"
    replaced = client.put("/api/v1/policy", json=replacement)
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["policy"]["settings"]["gain_budget_usd"] == "123.45"
    assert Decimal(replaced.json()["policy"]["settings"]["max_sector_drift_pp"]) == Decimal(5)
    zero_target = dict(payload)
    zero_target["settings"] = dict(payload["settings"])
    zero_target["settings"]["us_etf_target_pct"] = "0"
    zero_saved = client.put("/api/v1/policy", json=zero_target)
    assert zero_saved.status_code == 200, zero_saved.text
    assert zero_saved.json()["policy"]["settings"]["us_etf_target_pct"] == "0"


def test_allowed_security_uniqueness_rejects_null_empty_and_repeated_ticker_assignments(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    _, client = seeded_client
    duplicate_null_empty = policy_payload_builder(client)
    duplicate_null_empty["allowed_securities"] = [
        {
            "ticker": "VXUS",
            "sleeve_key": "international",
            "sub_sleeve_key": None,
            "priority": 0,
            "enabled": True,
        },
        {
            "ticker": "VXUS",
            "sleeve_key": "international",
            "sub_sleeve_key": "",
            "priority": 1,
            "enabled": True,
        },
    ]
    rejected = client.put("/api/v1/policy", json=duplicate_null_empty)
    assert rejected.status_code == 422
    assert any(
        error["code"] == "duplicate_allowed_security"
        for error in rejected.json()["details"]["errors"]
    )

    repeated_ticker = policy_payload_builder(client)
    repeated_ticker["allowed_securities"] = [
        {
            "ticker": "VTI",
            "sleeve_key": "us_equities",
            "sub_sleeve_key": None,
            "priority": 1,
            "enabled": True,
        },
        {
            "ticker": "VTI",
            "sleeve_key": "us_equities",
            "sub_sleeve_key": "us_etf",
            "priority": 2,
            "enabled": True,
        },
        {
            "ticker": "VTI",
            "sleeve_key": "international",
            "sub_sleeve_key": None,
            "priority": 3,
            "enabled": True,
        },
    ]
    repeated_rejected = client.put("/api/v1/policy", json=repeated_ticker)
    assert repeated_rejected.status_code == 422
    assert any(
        error["code"] == "ambiguous_allowed_security"
        for error in repeated_rejected.json()["details"]["errors"]
    )
