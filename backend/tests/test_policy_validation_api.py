from __future__ import annotations

import copy
import time
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session

from app.db.models import (
    ActivityEvent,
    CurrentPosition,
    PolicyAllowedSecurity,
    PolicyRevision,
    PolicySecurityOverride,
    PolicySleeve,
    Security,
)
from app.schemas import (
    PolicyDefaultsResponse,
    PolicyResponse,
    PolicySettingsResponse,
    PolicyValidateResponse,
    PolicyValidationErrorResponse,
)
from app.services.policy import validate_policy_revision
from tests.test_support import PolicyPayloadBuilder

EXPECTED_ERROR_KEYS = {"code", "message", "section", "field", "sleeve_key", "ticker"}




def _validate(client: TestClient, payload: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/api/v1/policy/validate", json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    PolicyValidateResponse.model_validate(body)
    for err in body["errors"]:
        assert set(err) == EXPECTED_ERROR_KEYS
        PolicyValidationErrorResponse.model_validate(err)
    return body


def _find_error(
    errors: Sequence[Mapping[str, Any]], code: str, *, field: str | None = None
) -> Mapping[str, Any]:
    matches = [
        err for err in errors if err["code"] == code and (field is None or err["field"] == field)
    ]
    assert matches, f"Expected code={code!r}, field={field!r} in {errors!r}"
    return matches[0]


def test_policy_defaults_endpoint_and_policy_response_defaults(
    client: TestClient,
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    _, seeded_http = seeded_client

    defaults_resp = seeded_http.get("/api/v1/policy/defaults")
    assert defaults_resp.status_code == 200, defaults_resp.text
    defaults_body = defaults_resp.json()
    PolicyDefaultsResponse.model_validate(defaults_body)
    assert set(defaults_body["settings"]) == set(PolicySettingsResponse.model_fields)

    policy_resp = seeded_http.get("/api/v1/policy")
    assert policy_resp.status_code == 200, policy_resp.text
    policy_body = policy_resp.json()
    PolicyResponse.model_validate(policy_body)
    assert policy_body["defaults"] == defaults_body

    # Validate, persist, and read back the canonical settings through the public contract.
    payload = policy_payload_builder(seeded_http)
    payload["settings"] = defaults_body["settings"]
    validated = seeded_http.post("/api/v1/policy/validate", json=payload)
    assert validated.status_code == 200, validated.text
    assert validated.json() == {"valid": True, "errors": []}
    saved = seeded_http.post("/api/v1/policy/drafts", json=payload)
    assert saved.status_code == 201, saved.text
    assert saved.json()["activation_errors"] == []
    assert PolicySettingsResponse.model_validate(
        saved.json()["settings"]
    ) == PolicySettingsResponse.model_validate(defaults_body["settings"])
    readback = seeded_http.get("/api/v1/policy").json()
    persisted = next(row for row in readback["drafts"] if row["id"] == saved.json()["id"])
    saved_settings = saved.json()["settings"]

    def normalize(value: object) -> object:
        return Decimal(value) if isinstance(value, str) else value

    assert {key: normalize(value) for key, value in persisted["settings"].items()} == {
        key: normalize(value) for key, value in saved_settings.items()
    }

    invalid = copy.deepcopy(payload)
    invalid["settings"]["short_term_tax_rate"] = "1.01"
    invalid_validation = seeded_http.post("/api/v1/policy/validate", json=invalid)
    assert invalid_validation.status_code == 200, invalid_validation.text
    error = _find_error(invalid_validation.json()["errors"], "invalid_tax_rate")
    assert error["section"] == "settings"
    assert error["field"] == "short_term_tax_rate"
    saved_invalid = seeded_http.post("/api/v1/policy/drafts", json=invalid)
    assert saved_invalid.status_code == 201, saved_invalid.text
    assert saved_invalid.json()["settings"]["short_term_tax_rate"] == "1.01"

    # Unseeded database still exposes canonical defaults cleanly.
    unseeded_defaults = client.get("/api/v1/policy/defaults")
    assert unseeded_defaults.status_code == 200
    assert unseeded_defaults.json() == defaults_body
    unseeded_policy = client.get("/api/v1/policy")
    assert unseeded_policy.status_code == 200
    assert unseeded_policy.json()["active"] is None
    assert unseeded_policy.json()["defaults"] == defaults_body


def test_validate_policy_draft_valid_and_missing_source_revision(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    _, client = seeded_client
    payload = dict(policy_payload_builder(client))
    valid_body = _validate(client, payload)
    assert valid_body == {"valid": True, "errors": []}

    missing_source = copy.deepcopy(payload)
    missing_source["source_revision_id"] = "nonexistent-revision-id"
    missing_body = _validate(client, missing_source)
    assert missing_body["valid"] is False
    err = _find_error(missing_body["errors"], "policy_revision_not_found")
    assert err["section"] == "sleeves"
    assert err["field"] == "source_revision_id"
    assert err["sleeve_key"] is None
    assert err["ticker"] is None

    # POST /drafts preserves 404 when source_revision_id does not exist.
    draft_resp = client.post("/api/v1/policy/drafts", json=missing_source)
    assert draft_resp.status_code == 404
    assert draft_resp.json()["code"] == "policy_revision_not_found"


def test_validate_policy_draft_sleeve_structural_and_activation_errors(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    _, client = seeded_client
    base: dict[str, Any] = dict(policy_payload_builder(client))

    # 1. duplicate_sleeve
    dup = copy.deepcopy(base)
    dup["sleeves"].append(copy.deepcopy(dup["sleeves"][0]))
    err = _find_error(_validate(client, dup)["errors"], "duplicate_sleeve")
    assert err["section"] == "sleeves"
    assert err["field"] == "sleeve_key"
    assert err["sleeve_key"] == dup["sleeves"][0]["sleeve_key"]
    assert err["ticker"] is None

    # 2. invalid_sleeve_tree: self-parent
    self_parent = copy.deepcopy(base)
    self_parent["sleeves"].append(
        {
            "sleeve_key": "self_node",
            "display_name": "Self",
            "sort_order": 9,
            "parent_sleeve_key": "self_node",
            "target_pct": "0",
            "drift_band_pp": "1",
            "enabled": False,
        }
    )
    err = _find_error(_validate(client, self_parent)["errors"], "invalid_sleeve_tree")
    assert err["section"] == "sleeves"
    assert err["field"] == "parent_sleeve_key"
    assert err["sleeve_key"] == "self_node"

    # 3. invalid_sleeve_tree: missing parent
    missing_parent = copy.deepcopy(base)
    missing_parent["sleeves"].append(
        {
            "sleeve_key": "orphan",
            "display_name": "Orphan",
            "sort_order": 9,
            "parent_sleeve_key": "ghost_parent",
            "target_pct": "0",
            "drift_band_pp": "1",
            "enabled": False,
        }
    )
    err = _find_error(_validate(client, missing_parent)["errors"], "invalid_sleeve_tree")
    assert err["section"] == "sleeves"
    assert err["field"] == "parent_sleeve_key"
    assert err["sleeve_key"] == "orphan"

    # 4. invalid_sleeve_tree: cycle (plus non-cycle descendant not falsely blamed)
    cycle = copy.deepcopy(base)
    cycle["sleeves"].extend(
        [
            {
                "sleeve_key": "cycle_a",
                "display_name": "Cycle A",
                "sort_order": 10,
                "parent_sleeve_key": "cycle_b",
                "target_pct": "0",
                "drift_band_pp": "1",
                "enabled": False,
            },
            {
                "sleeve_key": "cycle_b",
                "display_name": "Cycle B",
                "sort_order": 11,
                "parent_sleeve_key": "cycle_a",
                "target_pct": "0",
                "drift_band_pp": "1",
                "enabled": False,
            },
            {
                "sleeve_key": "cycle_child",
                "display_name": "Cycle Child",
                "sort_order": 12,
                "parent_sleeve_key": "cycle_a",
                "target_pct": "0",
                "drift_band_pp": "1",
                "enabled": False,
            },
        ]
    )
    cycle_errors = [
        e for e in _validate(client, cycle)["errors"] if e["code"] == "invalid_sleeve_tree"
    ]
    assert {e["sleeve_key"] for e in cycle_errors} == {"cycle_a", "cycle_b"}
    assert all(
        e["section"] == "sleeves" and e["field"] == "parent_sleeve_key" for e in cycle_errors
    )

    # 5. missing_top_level_sleeves
    no_top = copy.deepcopy(base)
    for sleeve in no_top["sleeves"]:
        sleeve["enabled"] = False
    no_top["allowed_securities"] = list[dict[str, Any]]()
    no_top["reassignments"] = dict[str, str]()
    err = _find_error(_validate(client, no_top)["errors"], "missing_top_level_sleeves")
    assert err["section"] == "sleeves"
    assert err["field"] == "sleeves"
    assert err["sleeve_key"] is None

    # 6. top_level_target_sum
    bad_top_sum = copy.deepcopy(base)
    next(s for s in bad_top_sum["sleeves"] if s["sleeve_key"] == "cash")["target_pct"] = "9"
    err = _find_error(_validate(client, bad_top_sum)["errors"], "top_level_target_sum")
    assert err["section"] == "sleeves"
    assert err["field"] == "target_pct"
    assert err["sleeve_key"] is None

    # 7. nested_target_sum
    bad_nested = copy.deepcopy(base)
    next(s for s in bad_nested["sleeves"] if s["sleeve_key"] == "us_etf")["target_pct"] = "10"
    err = _find_error(_validate(client, bad_nested)["errors"], "nested_target_sum")
    assert err["section"] == "sleeves"
    assert err["field"] == "target_pct"
    assert err["sleeve_key"] == "us_equities"

    # 8. negative_sleeve_value (both target_pct and drift_band_pp individually)
    neg_sleeve = copy.deepcopy(base)
    intl = next(s for s in neg_sleeve["sleeves"] if s["sleeve_key"] == "international")
    intl["target_pct"] = "-1"
    intl["drift_band_pp"] = "-0.5"
    neg_errors = _validate(client, neg_sleeve)["errors"]
    err_target = _find_error(neg_errors, "negative_sleeve_value", field="target_pct")
    assert err_target["section"] == "sleeves"
    assert err_target["sleeve_key"] == "international"
    err_band = _find_error(neg_errors, "negative_sleeve_value", field="drift_band_pp")
    assert err_band["section"] == "sleeves"
    assert err_band["sleeve_key"] == "international"

    # 9. disabled_parent
    dis_parent = copy.deepcopy(base)
    next(s for s in dis_parent["sleeves"] if s["sleeve_key"] == "international")["target_pct"] = (
        "90"
    )
    next(s for s in dis_parent["sleeves"] if s["sleeve_key"] == "us_equities")["enabled"] = False
    dis_parent["allowed_securities"] = list[dict[str, Any]]()
    err = _find_error(_validate(client, dis_parent)["errors"], "disabled_parent")
    assert err["section"] == "sleeves"
    assert err["field"] == "parent_sleeve_key"
    assert err["sleeve_key"] in {"direct_indexing", "us_etf"}

    # 10. multiple_direct_index_containers & multiple_cash_sleeves
    multi_roles = copy.deepcopy(base)
    intl = next(s for s in multi_roles["sleeves"] if s["sleeve_key"] == "international")
    intl["is_direct_index_container"] = True
    intl["is_cash_sleeve"] = True
    role_errors = _validate(client, multi_roles)["errors"]
    err_di = _find_error(role_errors, "multiple_direct_index_containers")
    assert err_di["section"] == "sleeves"
    assert err_di["field"] == "role"
    assert err_di["sleeve_key"] is None
    err_cash = _find_error(role_errors, "multiple_cash_sleeves")
    assert err_cash["section"] == "sleeves"
    assert err_cash["field"] == "role"
    assert err_cash["sleeve_key"] is None

    # 11. transition_destination_* variants
    multi_dest = copy.deepcopy(base)
    next(s for s in multi_dest["sleeves"] if s["sleeve_key"] == "international")[
        "is_transition_destination"
    ] = True
    err = _find_error(_validate(client, multi_dest)["errors"], "multiple_transition_destinations")
    assert err["section"] == "sleeves"
    assert err["field"] == "role"
    assert err["sleeve_key"] is None

    no_container = copy.deepcopy(base)
    next(s for s in no_container["sleeves"] if s["sleeve_key"] == "us_equities")[
        "is_direct_index_container"
    ] = False
    err = _find_error(
        _validate(client, no_container)["errors"],
        "transition_destination_requires_unique_direct_index_container",
    )
    assert err["section"] == "sleeves"
    assert err["field"] == "role"
    assert err["sleeve_key"] == "us_etf"

    outside = copy.deepcopy(base)
    next(s for s in outside["sleeves"] if s["sleeve_key"] == "us_etf")[
        "is_transition_destination"
    ] = False
    next(s for s in outside["sleeves"] if s["sleeve_key"] == "international")[
        "is_transition_destination"
    ] = True
    err = _find_error(
        _validate(client, outside)["errors"],
        "transition_destination_outside_direct_index_container",
    )
    assert err["section"] == "sleeves"
    assert err["field"] == "role"
    assert err["sleeve_key"] == "international"

    overlap = copy.deepcopy(base)
    next(s for s in overlap["sleeves"] if s["sleeve_key"] == "us_etf")[
        "is_transition_destination"
    ] = False
    next(s for s in overlap["sleeves"] if s["sleeve_key"] == "direct_indexing")[
        "is_transition_destination"
    ] = True
    err = _find_error(
        _validate(client, overlap)["errors"],
        "transition_destination_overlaps_direct_index_branch",
    )
    assert err["section"] == "sleeves"
    assert err["field"] == "role"
    assert err["sleeve_key"] == "direct_indexing"

    invalid_ancestry = copy.deepcopy(base)
    invalid_ancestry["sleeves"].append(
        {
            "sleeve_key": "disabled_root",
            "display_name": "Disabled Root",
            "sort_order": 99,
            "parent_sleeve_key": None,
            "target_pct": "0",
            "drift_band_pp": "0",
            "enabled": False,
        }
    )
    next(s for s in invalid_ancestry["sleeves"] if s["sleeve_key"] == "us_equities")[
        "parent_sleeve_key"
    ] = "disabled_root"
    err = _find_error(
        _validate(client, invalid_ancestry)["errors"],
        "transition_destination_has_invalid_container_ancestry",
    )
    assert err["section"] == "sleeves"
    assert err["field"] == "role"
    assert err["sleeve_key"] == "us_etf"


def test_validate_policy_draft_allowed_securities_overrides_and_reassignments(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    _, client = seeded_client
    base: dict[str, Any] = dict(policy_payload_builder(client))

    # duplicate_allowed_security (None vs "")
    dup_allowed = copy.deepcopy(base)
    dup_allowed["allowed_securities"] = [
        {"ticker": "VXUS", "sleeve_key": "international", "sub_sleeve_key": None, "priority": 0},
        {"ticker": "VXUS", "sleeve_key": "international", "sub_sleeve_key": "", "priority": 1},
    ]
    err = _find_error(_validate(client, dup_allowed)["errors"], "duplicate_allowed_security")
    assert err["section"] == "allowed_securities"
    assert err["field"] == "ticker"
    assert err["sleeve_key"] == "international"
    assert err["ticker"] == "VXUS"

    # invalid_allowed_security: bad sleeve_key, bad sub_sleeve_key, bad parent, non-ETF
    bad_sleeve_etf = copy.deepcopy(base)
    bad_sleeve_etf["allowed_securities"].append(
        {"ticker": "SCHD", "sleeve_key": "missing_sleeve", "sub_sleeve_key": None, "priority": 3}
    )
    err = _find_error(_validate(client, bad_sleeve_etf)["errors"], "invalid_allowed_security")
    assert err["section"] == "allowed_securities"
    assert err["field"] == "sleeve_key"
    assert err["sleeve_key"] == "missing_sleeve"
    assert err["ticker"] == "SCHD"

    bad_sub_etf = copy.deepcopy(base)
    bad_sub_etf["allowed_securities"].append(
        {"ticker": "SCHD", "sleeve_key": "international", "sub_sleeve_key": "us_etf", "priority": 3}
    )
    err = _find_error(_validate(client, bad_sub_etf)["errors"], "invalid_allowed_security")
    assert err["section"] == "allowed_securities"
    assert err["field"] == "sub_sleeve_key"
    assert err["sleeve_key"] == "international"
    assert err["ticker"] == "SCHD"

    non_etf = copy.deepcopy(base)
    non_etf["allowed_securities"].append(
        {"ticker": "AAPL", "sleeve_key": "international", "sub_sleeve_key": None, "priority": 3}
    )
    err = _find_error(_validate(client, non_etf)["errors"], "invalid_allowed_security")
    assert err["section"] == "allowed_securities"
    assert err["field"] == "ticker"
    assert err["sleeve_key"] == "international"
    assert err["ticker"] == "AAPL"

    # duplicate_override, invalid_override, unknown_override_security
    dup_override = copy.deepcopy(base)
    dup_override["overrides"] = [
        {"ticker": "AAPL", "sleeve_key": "international", "sub_sleeve_key": None},
        {"ticker": "AAPL", "sleeve_key": "cash", "sub_sleeve_key": None},
    ]
    err = _find_error(_validate(client, dup_override)["errors"], "duplicate_override")
    assert err["section"] == "overrides"
    assert err["field"] == "ticker"
    assert err["sleeve_key"] == "cash"
    assert err["ticker"] == "AAPL"

    bad_ovr_sleeve = copy.deepcopy(base)
    bad_ovr_sleeve["overrides"] = [
        {"ticker": "AAPL", "sleeve_key": "missing", "sub_sleeve_key": None}
    ]
    err = _find_error(_validate(client, bad_ovr_sleeve)["errors"], "invalid_override")
    assert err["section"] == "overrides"
    assert err["field"] == "sleeve_key"
    assert err["sleeve_key"] == "missing"
    assert err["ticker"] == "AAPL"

    bad_ovr_sub = copy.deepcopy(base)
    bad_ovr_sub["overrides"] = [
        {"ticker": "AAPL", "sleeve_key": "international", "sub_sleeve_key": "us_etf"}
    ]
    err = _find_error(_validate(client, bad_ovr_sub)["errors"], "invalid_override")
    assert err["section"] == "overrides"
    assert err["field"] == "sub_sleeve_key"
    assert err["sleeve_key"] == "international"
    assert err["ticker"] == "AAPL"

    unknown_ovr = copy.deepcopy(base)
    unknown_ovr["overrides"] = [
        {"ticker": "NOPE", "sleeve_key": "international", "sub_sleeve_key": None}
    ]
    err = _find_error(_validate(client, unknown_ovr)["errors"], "unknown_override_security")
    assert err["section"] == "overrides"
    assert err["field"] == "ticker"
    assert err["sleeve_key"] == "international"
    assert err["ticker"] == "NOPE"

    # unassigned_holding (turn off DI container so AAPL and VB have no default assignment)
    unassigned = copy.deepcopy(base)
    next(s for s in unassigned["sleeves"] if s["sleeve_key"] == "us_equities")[
        "is_direct_index_container"
    ] = False
    unassigned_errors = _validate(client, unassigned)["errors"]
    err_unassigned = _find_error(unassigned_errors, "unassigned_holding")
    assert err_unassigned["section"] == "overrides"
    assert err_unassigned["field"] == "overrides"
    assert err_unassigned["sleeve_key"] is None
    assert err_unassigned["ticker"] in {"AAPL", "VB"}

    # reassignment_required & invalid_reassignment & valid reassignment resolution
    missing_reassignment = copy.deepcopy(base)
    missing_reassignment["sleeves"] = [
        s for s in missing_reassignment["sleeves"] if s["sleeve_key"] != "direct_indexing"
    ]
    next(s for s in missing_reassignment["sleeves"] if s["sleeve_key"] == "us_etf")[
        "target_pct"
    ] = "100"
    # Also introduce a settings error to verify all issues surface together.
    missing_reassignment["settings"]["min_tlh_loss_pct"] = "-1"
    combined_errors = _validate(client, missing_reassignment)["errors"]
    err_req = _find_error(combined_errors, "reassignment_required")
    assert err_req["section"] == "reassignments"
    assert err_req["field"] == "reassignments"
    assert err_req["sleeve_key"] == "direct_indexing"
    assert err_req["ticker"] in {"AAPL", "VB"}
    _find_error(combined_errors, "invalid_min_tlh_loss_pct")

    invalid_reassignment = copy.deepcopy(missing_reassignment)
    invalid_reassignment["settings"]["min_tlh_loss_pct"] = "3.0"
    invalid_reassignment["reassignments"] = {
        "direct_indexing": "missing_target",
        "unused_sleeve": "missing_target_2",
    }
    inv_errors = _validate(client, invalid_reassignment)["errors"]
    reassignment_errs = [e for e in inv_errors if e["code"] == "invalid_reassignment"]
    assert len(reassignment_errs) == 2
    by_sleeve = {e["sleeve_key"]: e for e in reassignment_errs}
    assert by_sleeve["direct_indexing"]["section"] == "reassignments"
    assert by_sleeve["direct_indexing"]["field"] == "reassignments"
    assert by_sleeve["direct_indexing"]["ticker"] in {"AAPL", "VB"}
    assert by_sleeve["unused_sleeve"]["ticker"] is None

    valid_reassignment = copy.deepcopy(missing_reassignment)
    valid_reassignment["settings"]["min_tlh_loss_pct"] = "3.0"
    valid_reassignment["reassignments"] = {"direct_indexing": "us_etf"}
    assert _validate(client, valid_reassignment) == {"valid": True, "errors": []}


def test_validate_policy_draft_settings_and_sector_drift_field_mapping(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    app, client = seeded_client
    base: dict[str, Any] = dict(policy_payload_builder(client))

    # Tax rate bounds and ordering
    st_bad = copy.deepcopy(base)
    st_bad["settings"]["short_term_tax_rate"] = "1.01"
    err = _find_error(_validate(client, st_bad)["errors"], "invalid_tax_rate")
    assert err["section"] == "settings"
    assert err["field"] == "short_term_tax_rate"

    lt_bad = copy.deepcopy(base)
    lt_bad["settings"]["long_term_tax_rate"] = "-0.01"
    err = _find_error(_validate(client, lt_bad)["errors"], "invalid_tax_rate")
    assert err["section"] == "settings"
    assert err["field"] == "long_term_tax_rate"

    order_bad = copy.deepcopy(base)
    order_bad["settings"]["short_term_tax_rate"] = "0.15"
    order_bad["settings"]["long_term_tax_rate"] = "0.20"
    err = _find_error(_validate(client, order_bad)["errors"], "invalid_tax_rate_order")
    assert err["section"] == "settings"
    assert err["field"] == "short_term_tax_rate"

    # Individual nonnegative setting field attribution
    nonnegative_fields = (
        "st_loss_carryforward_usd",
        "lt_loss_carryforward_usd",
        "target_retained_net_loss_usd",
        "ordinary_income_deduction_limit_usd",
        "gain_budget_usd",
        "max_incremental_tax_cost_usd",
        "st_gain_limit_usd",
        "lt_gain_limit_usd",
    )
    for field_name in nonnegative_fields:
        bad = copy.deepcopy(base)
        bad["settings"][field_name] = "-1"
        err = _find_error(
            _validate(client, bad)["errors"], "invalid_nonnegative_setting", field=field_name
        )
        assert err["section"] == "settings"
        assert err["sleeve_key"] is None
        assert err["ticker"] is None

    # Discount factor, TLH thresholds, turnover, sector drift
    for setting_overrides, expected_code, expected_section, expected_field in (
        (
            {"carryforward_loss_discount_factor": "1.01"},
            "invalid_discount_factor",
            "settings",
            "carryforward_loss_discount_factor",
        ),
        (
            {"min_tlh_loss_pct": "100.01"},
            "invalid_min_tlh_loss_pct",
            "settings",
            "min_tlh_loss_pct",
        ),
        (
            {"min_tlh_loss_usd": "-0.01"},
            "invalid_min_tlh_loss_usd",
            "settings",
            "min_tlh_loss_usd",
        ),
        (
            {"max_batch_turnover_pct": "-0.01"},
            "invalid_turnover",
            "settings",
            "max_batch_turnover_pct",
        ),
        (
            {"max_sector_drift_pp": "100.01"},
            "invalid_max_sector_drift_pp",
            "sector_drift",
            "max_sector_drift_pp",
        ),
    ):
        bad = copy.deepcopy(base)
        bad["settings"].update(setting_overrides)
        err = _find_error(_validate(client, bad)["errors"], expected_code)
        assert err["section"] == expected_section
        assert err["field"] == expected_field
        assert err["sleeve_key"] is None
        assert err["ticker"] is None

    # Individual batch limits
    for limit_field in (
        "max_sell_tickers_per_batch",
        "max_sell_lots_per_batch",
        "max_total_orders_per_batch",
    ):
        bad = copy.deepcopy(base)
        bad["settings"][limit_field] = 0
        err = _find_error(
            _validate(client, bad)["errors"], "invalid_batch_limit", field=limit_field
        )
        assert err["section"] == "settings"

    # Zero sum of objective weights
    zero_weights = copy.deepcopy(base)
    zero_weights["settings"].update(
        {
            "objective_band_weight": "0",
            "objective_allocation_weight": "0",
            "objective_tax_weight": "0",
            "objective_cleanup_weight": "0",
        }
    )
    err = _find_error(_validate(client, zero_weights)["errors"], "invalid_objective_weight_sum")
    assert err["section"] == "settings"
    assert err["field"] == "objective_weights"

    # Individual negative objective weights via real HTTP /validate and 422 parity with /drafts
    weight_fields = (
        "objective_band_weight",
        "objective_allocation_weight",
        "objective_tax_weight",
        "objective_cleanup_weight",
    )
    for weight_field in weight_fields:
        neg_weight = copy.deepcopy(base)
        neg_weight["settings"][weight_field] = "-0.01"
        validate_body = _validate(client, neg_weight)
        assert validate_body["valid"] is False
        err = _find_error(validate_body["errors"], "invalid_objective_weight", field=weight_field)
        assert err["section"] == "settings"
        assert err["sleeve_key"] is None
        assert err["ticker"] is None

        draft_rejected = client.post("/api/v1/policy/drafts", json=neg_weight)
        assert draft_rejected.status_code == 422
        rejected_body = draft_rejected.json()
        assert rejected_body["code"] == "invalid_objective_weight"
        assert rejected_body["details"]["errors"] == validate_body["errors"]
        assert rejected_body["details"]["field"] == weight_field

    with app.state.session_factory() as session:
        revision = session.scalar(select(PolicyRevision).where(PolicyRevision.status == "ACTIVE"))
        assert revision is not None
        session.expunge(revision)
        revision.objective_cleanup_weight = Decimal("NaN")
        rev_errs = validate_policy_revision(session, revision)
        err = _find_error(
            rev_errs,
            "invalid_objective_weight",
            field="objective_cleanup_weight",
        )
        assert err["section"] == "settings"


def test_validate_policy_draft_has_zero_db_side_effects_and_fast_latency(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    app, client = seeded_client

    def _db_snapshot() -> tuple[dict[str, int], int, dict[str, Any]]:
        with app.state.session_factory() as session:
            counts = {
                "policy_revision": int(
                    session.scalar(select(func.count()).select_from(PolicyRevision)) or 0
                ),
                "policy_sleeve": int(
                    session.scalar(select(func.count()).select_from(PolicySleeve)) or 0
                ),
                "policy_allowed_security": int(
                    session.scalar(select(func.count()).select_from(PolicyAllowedSecurity)) or 0
                ),
                "policy_security_override": int(
                    session.scalar(select(func.count()).select_from(PolicySecurityOverride)) or 0
                ),
                "security": int(session.scalar(select(func.count()).select_from(Security)) or 0),
                "activity_event": int(
                    session.scalar(select(func.count()).select_from(ActivityEvent)) or 0
                ),
                "current_position": int(
                    session.scalar(select(func.count()).select_from(CurrentPosition)) or 0
                ),
            }
            data_version = int(session.execute(text("PRAGMA data_version")).scalar_one())
        policy_body = client.get("/api/v1/policy").json()
        return counts, data_version, policy_body

    flush_commits = {"count": 0}

    @event.listens_for(Session, "before_flush")
    def _record_flush(session: Session, flush_context: object, instances: object) -> None:
        del session, flush_context, instances
        flush_commits["count"] += 1

    @event.listens_for(Session, "before_commit")
    def _record_commit(session: Session) -> None:
        del session
        flush_commits["count"] += 1

    try:
        before_counts, before_version, before_policy = _db_snapshot()

        base: dict[str, Any] = dict(policy_payload_builder(client))
        # Valid draft introducing brand-new ETF tickers never seen in Security table.
        new_etfs = copy.deepcopy(base)
        new_etfs["allowed_securities"].extend(
            [
                {
                    "ticker": "NEWETF1",
                    "sleeve_key": "international",
                    "sub_sleeve_key": None,
                    "priority": 1,
                    "enabled": True,
                },
                {
                    "ticker": "NEWETF2",
                    "sleeve_key": "us_equities",
                    "sub_sleeve_key": "us_etf",
                    "priority": 3,
                    "enabled": True,
                },
            ]
        )
        assert _validate(client, new_etfs) == {"valid": True, "errors": []}

        # Reassignment draft deleting direct_indexing (no overrides persisted).
        reassigned = copy.deepcopy(base)
        reassigned["sleeves"] = [
            s for s in reassigned["sleeves"] if s["sleeve_key"] != "direct_indexing"
        ]
        next(s for s in reassigned["sleeves"] if s["sleeve_key"] == "us_etf")["target_pct"] = "100"
        reassigned["reassignments"] = {"direct_indexing": "us_etf"}
        assert _validate(client, reassigned) == {"valid": True, "errors": []}

        # Invalid draft with multiple errors.
        invalid = copy.deepcopy(base)
        invalid["settings"]["gain_budget_usd"] = "-10"
        invalid["settings"]["max_sector_drift_pp"] = "120"
        invalid["overrides"] = [
            {"ticker": "UNKNOWN1", "sleeve_key": "international", "sub_sleeve_key": None}
        ]
        assert _validate(client, invalid)["valid"] is False

        assert flush_commits["count"] == 0
        after_counts, after_version, after_policy = _db_snapshot()
        assert after_counts == before_counts
        assert after_version == before_version
        assert after_policy == before_policy

        # Warm latency check (< 50ms median across 5 calls).
        timings_ms: list[float] = []
        for _ in range(5):
            started = time.perf_counter()
            resp = client.post("/api/v1/policy/validate", json=new_etfs)
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            assert resp.status_code == 200
            timings_ms.append(elapsed_ms)
        median_ms = sorted(timings_ms)[len(timings_ms) // 2]
        assert median_ms < 50.0, f"Warm /validate latency too high: {timings_ms}"
    finally:
        event.remove(Session, "before_flush", _record_flush)
        event.remove(Session, "before_commit", _record_commit)


def test_validate_draft_save_and_activate_error_parity(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    _, client = seeded_client
    base: dict[str, Any] = dict(policy_payload_builder(client))

    failing_draft = copy.deepcopy(base)
    failing_draft["sleeves"] = list(reversed(failing_draft["sleeves"]))
    next(s for s in failing_draft["sleeves"] if s["sleeve_key"] == "us_equities")[
        "is_direct_index_container"
    ] = False
    next(s for s in failing_draft["sleeves"] if s["sleeve_key"] == "cash")["target_pct"] = "9"
    next(s for s in failing_draft["sleeves"] if s["sleeve_key"] == "us_etf")["target_pct"] = "10"
    next(s for s in failing_draft["sleeves"] if s["sleeve_key"] == "international")[
        "is_transition_destination"
    ] = True
    failing_draft["settings"].update(
        {
            "short_term_tax_rate": "0.15",
            "long_term_tax_rate": "0.25",
            "gain_budget_usd": "-5",
            "max_sector_drift_pp": "101",
            "max_sell_lots_per_batch": 0,
        }
    )

    validate_resp = _validate(client, failing_draft)
    assert validate_resp["valid"] is False
    validate_errors = validate_resp["errors"]

    draft_resp = client.post("/api/v1/policy/drafts", json=failing_draft)
    assert draft_resp.status_code == 201, draft_resp.text
    draft_body = draft_resp.json()
    assert draft_body["activation_errors"] == validate_errors

    activate_resp = client.post(f"/api/v1/policy/{draft_body['id']}/activate")
    assert activate_resp.status_code == 422
    activate_body = activate_resp.json()
    assert activate_body["code"] == "policy_invalid"
    assert activate_body["details"] == validate_errors

    # Also verify structural 422 rejection details match /validate structured error objects.
    structural_bad = copy.deepcopy(base)
    structural_bad["allowed_securities"].append(
        {"ticker": "AAPL", "sleeve_key": "international", "sub_sleeve_key": None, "priority": 9}
    )
    validate_structural = _validate(client, structural_bad)
    assert validate_structural["valid"] is False
    draft_rejected = client.post("/api/v1/policy/drafts", json=structural_bad)
    assert draft_rejected.status_code == 422
    rejected_body = draft_rejected.json()
    assert rejected_body["code"] == "invalid_allowed_security"
    assert rejected_body["details"]["errors"] == validate_structural["errors"]
    assert rejected_body["details"]["ticker"] == "AAPL"


def test_reassignment_to_child_with_disabled_parent_is_rejected_without_orphan_override(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    app, client = seeded_client
    base: dict[str, Any] = dict(policy_payload_builder(client))

    with app.state.session_factory() as session:
        before_revisions = int(
            session.scalar(select(func.count()).select_from(PolicyRevision)) or 0
        )
        before_overrides = int(
            session.scalar(select(func.count()).select_from(PolicySecurityOverride)) or 0
        )

    bad_reassignment = copy.deepcopy(base)
    bad_reassignment["sleeves"] = [
        s for s in bad_reassignment["sleeves"] if s["sleeve_key"] != "direct_indexing"
    ]
    next(s for s in bad_reassignment["sleeves"] if s["sleeve_key"] == "us_etf")["target_pct"] = (
        "100"
    )
    bad_reassignment["sleeves"].extend(
        [
            {
                "sleeve_key": "disabled_parent",
                "display_name": "Disabled Parent",
                "sort_order": 98,
                "parent_sleeve_key": None,
                "target_pct": "0",
                "drift_band_pp": "0",
                "enabled": False,
            },
            {
                "sleeve_key": "orphan_child",
                "display_name": "Orphan Child",
                "sort_order": 99,
                "parent_sleeve_key": "disabled_parent",
                "target_pct": "100",
                "drift_band_pp": "0",
                "enabled": True,
            },
        ]
    )
    bad_reassignment["reassignments"] = {"direct_indexing": "orphan_child"}

    validate_body = _validate(client, bad_reassignment)
    assert validate_body["valid"] is False
    err_reassign = _find_error(validate_body["errors"], "invalid_reassignment")
    assert err_reassign["section"] == "reassignments"
    assert err_reassign["field"] == "reassignments"
    assert err_reassign["sleeve_key"] == "direct_indexing"
    assert err_reassign["ticker"] in {"AAPL", "VB"}
    err_disabled_parent = _find_error(validate_body["errors"], "disabled_parent")
    assert err_disabled_parent["sleeve_key"] == "orphan_child"

    draft_rejected = client.post("/api/v1/policy/drafts", json=bad_reassignment)
    assert draft_rejected.status_code == 422
    rejected_body = draft_rejected.json()
    assert rejected_body["code"] == "invalid_reassignment"
    assert rejected_body["details"]["source_sleeve_key"] == "direct_indexing"
    assert rejected_body["details"]["target_sleeve_key"] == "orphan_child"
    assert _find_error(rejected_body["details"]["errors"], "invalid_reassignment") == err_reassign

    with app.state.session_factory() as session:
        after_revisions = int(session.scalar(select(func.count()).select_from(PolicyRevision)) or 0)
        after_overrides = int(
            session.scalar(select(func.count()).select_from(PolicySecurityOverride)) or 0
        )
    assert after_revisions == before_revisions
    assert after_overrides == before_overrides
