from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.domain.allocation import (
    AllocationPolicy,
    AllocationSleeve,
    AllowedSecurity,
    SecurityIdentity,
    resolve_holding,
)
from tests.test_support import PolicyPayloadBuilder


def test_policy_save_persists_ordered_sleeve_candidates(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    _, client = seeded_client
    payload = policy_payload_builder(client)
    sleeves = {row["sleeve_key"]: row for row in payload["sleeves"]}
    sleeves["us_equities"]["etfs"] = ["VTI", "ITOT"]
    sleeves["international"]["etfs"] = ["VXUS"]

    saved = client.put("/api/v1/policy", json=payload)
    assert saved.status_code == 200, saved.text
    policy = saved.json()["policy"]
    assert policy["sleeves"] == payload["sleeves"]
    assert "allowed_securities" not in policy
    assert client.get("/api/v1/policy").json()["policy"] == policy

    assert client.get("/api/v1/policy").json()["policy"]["sleeves"][0]["etfs"] == ["VTI", "ITOT"]


def test_candidate_validation_normalizes_duplicates_and_rejects_ambiguous_sleeves(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    _, client = seeded_client
    duplicate = policy_payload_builder(client)
    sleeves = {row["sleeve_key"]: row for row in duplicate["sleeves"]}
    sleeves["international"]["etfs"] = ["vxus", " VXUS "]
    rejected = client.put("/api/v1/policy", json=duplicate)
    assert rejected.status_code == 422
    assert any(
        error["code"] == "duplicate_allowed_security" and error["field"] == "etfs"
        for error in rejected.json()["details"]["errors"]
    )

    ambiguous = policy_payload_builder(client)
    sleeves = {row["sleeve_key"]: row for row in ambiguous["sleeves"]}
    sleeves["us_equities"]["etfs"] = ["DUPL"]
    sleeves["international"]["etfs"] = ["DUPL"]
    rejected = client.put("/api/v1/policy", json=ambiguous)
    assert rejected.status_code == 422
    assert any(
        error["code"] == "ambiguous_allowed_security" and error["field"] == "etfs"
        for error in rejected.json()["details"]["errors"]
    )


def test_unclassified_ticker_never_resolves_as_candidate_or_completion_etf() -> None:
    policy = AllocationPolicy(
        sleeves=(AllocationSleeve(key="us", direct_index_container=True),),
        allowed_securities=(AllowedSecurity(ticker="VB", sleeve_key="us", priority=0),),
    )

    resolution = resolve_holding(
        policy,
        SecurityIdentity(ticker="VB", asset_type="UNCLASSIFIED", is_completion_etf=True),
    )

    assert resolution.assignment is None
    assert resolution.reason == "unclassified_holding"
