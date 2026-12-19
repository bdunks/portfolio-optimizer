from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.engine import Connection

from app.db.models import Policy, PolicyAllowedSecurity, PolicySleeve, Security


def _saved_policy(client: TestClient) -> dict[str, Any]:
    response = client.get("/api/v1/policy")
    assert response.status_code == 200, response.text
    policy = response.json()["policy"]
    assert policy is not None
    return policy


def test_policy_get_is_read_only_and_returns_unsaved_defaults(
    app: FastAPI, client: TestClient
) -> None:
    first = client.get("/api/v1/policy")
    assert first.status_code == 200
    assert "ETag" not in first.headers
    body = first.json()
    assert body["policy"] is None
    assert body["defaults"]["settings"]["stock_exit"] == "hold"
    assert body["stock_exit_limits"] == {
        "benchmark": "IVV",
        "ticker_warning_pp": "1",
        "sector_warning_pp": "2",
        "extra_retirement_usd": "1000",
    }
    assert body["defaults"]["sleeves"] == []
    assert "allowed_securities" not in body["defaults"]
    with app.state.runtime.session_factory() as session:
        assert session.get(Policy, 1) is None
        assert session.scalar(select(PolicySleeve.id).limit(1)) is None
        assert session.scalar(select(PolicyAllowedSecurity.id).limit(1)) is None
    assert client.get("/api/v1/policy").json() == body


def test_policy_put_round_trips_and_replaces_singleton(
    seeded_client: tuple[FastAPI, TestClient],
) -> None:
    _app, client = seeded_client
    before = _saved_policy(client)
    origin = client.get("/api/v1/policy", headers={"Origin": "http://localhost:9000"})
    assert origin.status_code == 200
    etag = origin.headers["ETag"]
    assert origin.headers["access-control-allow-origin"] == "http://localhost:9000"
    assert "ETag" in origin.headers["access-control-expose-headers"]
    assert origin.headers["ETag"] == etag
    with _app.state.runtime.session_factory() as session:
        initial_token = session.get(Policy, 1).save_token
    response = client.put("/api/v1/policy", json=before)
    assert response.status_code == 200, response.text
    assert response.headers["ETag"] != f'"{initial_token}"'
    assert response.json() == {"policy": before}
    saved_event = client.get("/api/v1/activity?event_type=policy_saved").json()["items"][0]
    assert saved_event["details"] == {}
    second = deepcopy(before)
    second["settings"]["gain_budget_usd"] = "123.45"
    saved = client.put("/api/v1/policy", json=second)
    assert saved.status_code == 200, saved.text
    with _app.state.runtime.session_factory() as session:
        rotated_token = session.get(Policy, 1).save_token
    assert saved.headers["ETag"] == f'"{rotated_token}"'
    assert rotated_token != initial_token
    assert saved.json()["policy"]["settings"]["gain_budget_usd"] == "123.45"
    with _app.state.runtime.session_factory() as session:
        policy = session.get(Policy, 1)
        assert policy is not None
        assert policy.save_token != initial_token
        assert len(session.scalars(select(Policy)).all()) == 1


def test_policy_put_requires_us_etf_target_pct_without_mutation(
    seeded_client: tuple[FastAPI, TestClient],
) -> None:
    app, client = seeded_client
    original = _saved_policy(client)
    nondefault_payload = deepcopy(original)
    nondefault_payload["settings"]["us_etf_target_pct"] = "35"
    saved = client.put("/api/v1/policy", json=nondefault_payload)
    assert saved.status_code == 200, saved.text
    saved_policy = _saved_policy(client)
    saved_etag = client.get("/api/v1/policy").headers["ETag"]
    with app.state.runtime.session_factory() as session:
        saved_token = session.get(Policy, 1).save_token

    incomplete_payload = deepcopy(saved_policy)
    del incomplete_payload["settings"]["us_etf_target_pct"]
    rejected = client.put("/api/v1/policy", json=incomplete_payload)

    assert rejected.status_code == 422
    assert rejected.json()["code"] == "policy_validation_failed"
    assert _saved_policy(client) == saved_policy
    assert client.get("/api/v1/policy").headers["ETag"] == saved_etag
    with app.state.runtime.session_factory() as session:
        policy = session.get(Policy, 1)
        assert policy is not None
        assert policy.us_etf_target_pct == 35
        assert policy.save_token == saved_token


@pytest.mark.parametrize(
    ("section", "index", "field", "value"),
    [
        ("sleeves", 0, "sort_order", 2**63),
        ("sleeves", 0, "sort_order", -(2**63) - 1),
        ("settings", None, "max_sell_tickers_per_batch", 2**63),
        ("settings", None, "max_sell_tickers_per_batch", -(2**63) - 1),
        ("settings", None, "max_sell_lots_per_batch", 2**63),
        ("settings", None, "max_sell_lots_per_batch", -(2**63) - 1),
        ("settings", None, "max_total_orders_per_batch", 2**63),
        ("settings", None, "max_total_orders_per_batch", -(2**63) - 1),
    ],
)
def test_policy_put_rejects_sqlite_integer_overflow_without_mutation(
    seeded_client: tuple[FastAPI, TestClient],
    section: str,
    index: int | None,
    field: str,
    value: int,
) -> None:
    _app, client = seeded_client
    original = _saved_policy(client)
    payload = deepcopy(original)
    (payload[section] if index is None else payload[section][index])[field] = value
    response = client.put("/api/v1/policy", json=payload)
    assert response.status_code == 422
    errors = response.json()["details"]["errors"]
    assert any(error["section"] == section and error["field"] == field for error in errors)
    assert _saved_policy(client) == original


def test_invalid_put_has_field_errors_and_preserves_saved_policy_rows(
    seeded_client: tuple[FastAPI, TestClient],
) -> None:
    _app, client = seeded_client
    original = _saved_policy(client)
    prior_get = client.get("/api/v1/policy")
    prior_etag = prior_get.headers["ETag"]
    with _app.state.runtime.session_factory() as session:
        original_token = session.get(Policy, 1).save_token
    with _app.state.runtime.session_factory() as session:
        prior_sleeves = len(session.scalars(select(PolicySleeve.id)).all())
        prior_allowed = len(session.scalars(select(PolicyAllowedSecurity.id)).all())
        prior_securities = len(session.scalars(select(Security.id)).all())
    invalid = deepcopy(original)
    invalid["sleeves"][0]["target_pct"] = "not-a-decimal"
    response = client.put("/api/v1/policy", json=invalid)
    assert response.status_code == 422
    envelope = response.json()
    assert envelope["code"] == "policy_validation_failed"
    assert envelope["message"] == "Policy validation failed"
    assert envelope["details"]["errors"]
    first_error = envelope["details"]["errors"][0]
    assert {"code", "message", "section", "field"} <= set(first_error)
    assert first_error["section"] in {"settings", "sleeves", "allowed_securities"}
    assert _saved_policy(client) == original
    assert client.get("/api/v1/policy").headers["ETag"] == prior_etag
    with _app.state.runtime.session_factory() as session:
        assert session.get(Policy, 1).save_token == original_token
        assert len(session.scalars(select(PolicySleeve.id)).all()) == prior_sleeves
        assert len(session.scalars(select(PolicyAllowedSecurity.id)).all()) == prior_allowed
        assert len(session.scalars(select(Security.id)).all()) == prior_securities


def test_duplicate_sleeve_sort_order_is_rejected_atomically(
    seeded_client: tuple[FastAPI, TestClient],
) -> None:
    app, client = seeded_client
    original = _saved_policy(client)
    original_etag = client.get("/api/v1/policy").headers["ETag"]
    with app.state.runtime.session_factory() as session:
        original_token = session.get(Policy, 1).save_token

    invalid = deepcopy(original)
    invalid["sleeves"][1]["sort_order"] = invalid["sleeves"][0]["sort_order"]
    response = client.put("/api/v1/policy", json=invalid)

    assert response.status_code == 422
    errors = response.json()["details"]["errors"]
    assert any(
        error["section"] == "sleeves"
        and error["field"] == "sort_order"
        and error["code"] == "duplicate_sleeve_sort_order"
        for error in errors
    )
    assert _saved_policy(client) == original
    assert client.get("/api/v1/policy").headers["ETag"] == original_etag
    with app.state.runtime.session_factory() as session:
        assert session.get(Policy, 1).save_token == original_token


@pytest.mark.parametrize(
    "ticker",
    ["", "   ", "ABC,DEF", "ABC\x01DEF", "A" * 33, "ß" * 17],
)
def test_invalid_ticker_put_preserves_saved_policy_rows(
    seeded_client: tuple[FastAPI, TestClient], ticker: str
) -> None:
    app, client = seeded_client
    original = _saved_policy(client)
    with app.state.runtime.session_factory() as session:
        prior_sleeves = len(session.scalars(select(PolicySleeve.id)).all())
        prior_allowed = len(session.scalars(select(PolicyAllowedSecurity.id)).all())
        prior_securities = len(session.scalars(select(Security.id)).all())

    invalid = deepcopy(original)
    invalid["sleeves"][0]["etfs"][0] = ticker
    response = client.put("/api/v1/policy", json=invalid)
    assert response.status_code == 422
    errors = response.json()["details"]["errors"]
    assert any(
        error["section"] == "allowed_securities" and error["field"] == "etfs" for error in errors
    )
    assert _saved_policy(client) == original
    with app.state.runtime.session_factory() as session:
        assert len(session.scalars(select(PolicySleeve.id)).all()) == prior_sleeves
        assert len(session.scalars(select(PolicyAllowedSecurity.id)).all()) == prior_allowed
        assert len(session.scalars(select(Security.id)).all()) == prior_securities


def test_parse_errors_use_policy_error_contract(seeded_client: tuple[FastAPI, TestClient]) -> None:
    _app, client = seeded_client
    response = client.put("/api/v1/policy", json={"settings": {}})
    assert response.status_code == 422
    error = response.json()
    assert error["code"] == "policy_validation_failed"
    assert error["message"] == "Policy validation failed"
    assert all(
        {"code", "message", "section", "field"} <= set(item) for item in error["details"]["errors"]
    )


@pytest.mark.parametrize(
    ("section", "row_index", "field"),
    [
        ("settings", None, "gain_budget_usd"),
        ("sleeves", 0, "etfs"),
    ],
)
def test_policy_put_rejects_omitted_required_fields_without_mutation(
    seeded_client: tuple[FastAPI, TestClient],
    section: str | None,
    row_index: int | None,
    field: str,
) -> None:
    _app, client = seeded_client
    original = _saved_policy(client)
    payload = deepcopy(original)
    if section is None:
        del payload[field]
    elif row_index is None:
        del payload[section][field]
    else:
        del payload[section][row_index][field]

    response = client.put("/api/v1/policy", json=payload)
    assert response.status_code == 422
    assert response.json()["code"] == "policy_validation_failed"
    assert _saved_policy(client) == original


def test_policy_put_escaped_lone_surrogate_missing_etfs_returns_utf8_safe_error_without_mutation(
    seeded_client: tuple[FastAPI, TestClient],
) -> None:
    _app, client = seeded_client
    original = _saved_policy(client)
    payload = deepcopy(original)
    payload["sleeves"][0]["sleeve_key"] = "bad-\ud800-key"
    del payload["sleeves"][0]["etfs"]

    response = client.put(
        "/api/v1/policy",
        content=json.dumps(payload),
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422
    envelope = response.json()
    assert envelope["code"] == "policy_validation_failed"
    assert any(
        error["section"] == "allowed_securities" and error["field"] == "etfs"
        for error in envelope["details"]["errors"]
    )
    assert _saved_policy(client) == original


def test_policy_put_accepts_explicit_null_and_empty_security_list(
    seeded_client: tuple[FastAPI, TestClient],
) -> None:
    _app, client = seeded_client
    payload = deepcopy(_saved_policy(client))
    payload["settings"]["short_term_tax_rate"] = None
    for sleeve in payload["sleeves"]:
        sleeve["etfs"] = []

    response = client.put("/api/v1/policy", json=payload)
    assert response.status_code == 200, response.text
    saved = response.json()["policy"]
    assert saved["settings"]["short_term_tax_rate"] is None
    assert all(sleeve["etfs"] == [] for sleeve in saved["sleeves"])
    assert "allowed_securities" not in saved


@pytest.mark.parametrize(
    ("kind", "field", "value", "error_code"),
    [
        ("setting", "min_tlh_loss_pct", "-0.01", "invalid_min_tlh_loss_pct"),
        ("setting", "min_tlh_loss_pct", "100.01", "invalid_min_tlh_loss_pct"),
        ("setting", "us_etf_target_pct", "-0.01", "invalid_us_etf_target_pct"),
        ("setting", "us_etf_target_pct", "100.01", "invalid_us_etf_target_pct"),
        ("setting", "min_tlh_loss_usd", "-0.01", "invalid_min_tlh_loss_usd"),
        ("weight_sum", "objective_weights", "0", "invalid_objective_weight_sum"),
        ("top_sum", "target_pct", "99", "top_level_target_sum"),
    ],
)
def test_policy_put_rejects_invalid_rules_without_mutation(
    seeded_client: tuple[FastAPI, TestClient],
    kind: str,
    field: str,
    value: str,
    error_code: str,
) -> None:
    _app, client = seeded_client
    original = _saved_policy(client)
    payload = deepcopy(original)
    if kind == "setting":
        payload["settings"][field] = value
    elif kind == "weight_sum":
        for name in (
            "objective_band_weight",
            "objective_allocation_weight",
            "objective_tax_weight",
            "objective_cleanup_weight",
        ):
            payload["settings"][name] = value
    elif kind == "top_sum":
        payload["sleeves"][0][field] = value

    response = client.put("/api/v1/policy", json=payload)
    assert response.status_code == 422
    errors = response.json()["details"]["errors"]
    assert any(error["code"] == error_code for error in errors)
    assert _saved_policy(client) == original


def test_policy_put_begins_immediate_transaction_before_validation(
    seeded_client: tuple[FastAPI, TestClient],
) -> None:
    app, client = seeded_client
    payload = _saved_policy(client)
    begun_modes: list[str] = []

    def track_begin(connection: Connection) -> None:
        execution_options = connection.get_execution_options()
        begun_modes.append(str(execution_options.get("sqlite_begin_mode", "DEFERRED")))

    event.listen(app.state.runtime.engine, "begin", track_begin)
    try:
        response = client.put("/api/v1/policy", json=payload)
    finally:
        event.remove(app.state.runtime.engine, "begin", track_begin)
    assert response.status_code == 200, response.text
    assert begun_modes[0] == "IMMEDIATE"


def test_reserved_replacement_etf_is_rejected(seeded_client: tuple[FastAPI, TestClient]) -> None:
    _app, client = seeded_client
    payload = deepcopy(_saved_policy(client))
    payload["sleeves"][0]["etfs"].append("VB")
    response = client.put("/api/v1/policy", json=payload)
    assert response.status_code == 422
    errors = response.json()["details"]["errors"]
    assert any(
        error["code"] == "reserved_direct_index_security" and error["field"] == "etfs"
        for error in errors
    )
    assert "VB" not in _saved_policy(client)["sleeves"][0]["etfs"]
