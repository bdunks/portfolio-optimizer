from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError

from app.main import app as default_app
from app.schemas import (
    ActivityPageResponse,
    EtradeAuthStatusResponse,
    HealthResponse,
    LotPageResponse,
    OptimizerRunInput,
    PolicyResponse,
    PolicySettingsInput,
    PortfolioResponse,
)
from app.services.policy import canonical_policy_defaults
from tests.test_support import AppFactory


def test_openapi_http_preserves_exact_sqlite_integer_bounds() -> None:
    response = TestClient(default_app).get("/openapi.json")
    assert response.status_code == 200
    schemas = response.json()["components"]["schemas"]
    property_schema = schemas["SleeveInput"]["properties"]["sort_order"]
    assert type(property_schema["minimum"]) is int
    assert property_schema["minimum"] == -(2**63)
    assert type(property_schema["maximum"]) is int
    assert property_schema["maximum"] == 2**63 - 1


def _response_schema(response: dict[str, object]) -> dict[str, object]:
    content = response.get("content")
    assert isinstance(content, dict)
    assert "application/json" in content
    json_content = content["application/json"]
    assert isinstance(json_content, dict)
    schema = json_content.get("schema")
    assert isinstance(schema, dict)
    return schema


def _schema_ref(schema: dict[str, object]) -> str:
    reference = schema.get("$ref")
    assert isinstance(reference, str)
    return reference


def test_openapi_has_named_phase_one_success_and_error_models() -> None:
    specification = default_app.openapi()
    schemas = specification["components"]["schemas"]
    for path, path_item in specification["paths"].items():
        if path != "/health" and not path.startswith("/api/v1/"):
            continue
        for method, operation in path_item.items():
            if method not in {"get", "post", "patch", "delete"}:
                continue
            for status_code, response in operation["responses"].items():
                if int(status_code) < 400:
                    continue
                schema = _response_schema(response)
                assert _schema_ref(schema).endswith("/ErrorEnvelope"), (
                    path,
                    status_code,
                    schema,
                )
            if path == "/api/v1/optimizer/runs/{run_id}/export":
                export_response = operation["responses"]["200"]
                assert set(export_response["content"]) == {"application/json", "text/csv"}
                assert _schema_ref(_response_schema(export_response)).endswith(
                    "/OptimizerExportJSONResponse"
                )
                assert export_response["content"]["text/csv"]["schema"]["type"] == "string"
                continue
            success_status = next(
                (status for status in operation["responses"] if 200 <= int(status) < 300), None
            )
            if success_status is None:
                continue
            if success_status == "204":
                assert "content" not in operation["responses"][success_status]
                continue
            success_schema = _response_schema(operation["responses"][success_status])
            if success_schema.get("type") == "array":
                items = success_schema.get("items")
                assert isinstance(items, dict)
                branches = [items]
            else:
                branches = success_schema.get(
                    "anyOf", success_schema.get("oneOf", [success_schema])
                )
            assert isinstance(branches, list)
            references = [
                _schema_ref(branch).rsplit("/", 1)[-1]
                for branch in branches
                if isinstance(branch, dict)
            ]
            assert references, (path, success_schema)
            assert all(name in schemas for name in references), (path, success_schema)
            if success_schema.get("type") == "object":
                assert success_schema.get("properties")

    lots_operation = specification["paths"]["/api/v1/lots"]["get"]
    lot_parameters = {parameter["name"]: parameter for parameter in lots_operation["parameters"]}
    assert "fractional" in lot_parameters
    lot_properties = schemas["LotResponse"]["properties"]
    assert "has_fractional_shares" in lot_properties
    assert any(
        branch.get("type") == "string" and branch.get("maxLength") == 128
        for branch in lot_parameters["search"]["schema"]["anyOf"]
    )
    assert lot_parameters["sort_by"]["schema"]["enum"] == [
        "ticker",
        "broker_lot_id",
        "acquired_date",
        "remaining_shares",
        "adjusted_unit_basis_usd",
        "adjusted_total_basis_usd",
        "current_price_usd",
        "unrealized_pl_usd",
        "unrealized_pl_pct",
        "term",
        "sleeve_key",
        "sub_sleeve_key",
    ]
    assert lot_parameters["sort_direction"]["schema"]["enum"] == ["asc", "desc"]

    preview = specification["paths"]["/api/v1/orders/{leg_id}/preview"]["post"]["responses"]
    assert _schema_ref(_response_schema(preview["200"])).endswith("/OrderPreviewResponse")
    disabled = specification["paths"]["/api/v1/orders/{leg_id}/submit"]["post"]["responses"]
    assert "503" in disabled
    assert _schema_ref(_response_schema(disabled["200"])).endswith("/OrderReceipt")
    disabled_schema = _response_schema(disabled["503"])
    assert _schema_ref(disabled_schema).endswith("/ErrorEnvelope")
    exact_decimal = schemas["PolicySettingsInput"]["properties"]["target_retained_net_loss_usd"]
    assert exact_decimal["type"] == "string"


def test_unseeded_response_dtos_validate(app_factory: AppFactory, tmp_path: Path) -> None:
    app = app_factory(database_url=f"sqlite:///{tmp_path / 'unseeded.sqlite3'}")
    try:
        with TestClient(app, base_url="http://localhost") as client:
            assert (
                TypeAdapter(PortfolioResponse)
                .validate_python(client.get("/api/v1/portfolio").json())
                .status
                == "not_synced"
            )
            assert PolicyResponse.model_validate(client.get("/api/v1/policy").json()).policy is None
            LotPageResponse.model_validate(client.get("/api/v1/lots").json())
            ActivityPageResponse.model_validate(client.get("/api/v1/activity").json())
            HealthResponse.model_validate(client.get("/health").json())
            EtradeAuthStatusResponse.model_validate(client.get("/api/v1/auth/etrade/status").json())
    finally:
        app.state.runtime.engine.dispose()


def test_exact_decimal_openapi_input_and_runtime_float_rejection() -> None:
    assert (
        PolicySettingsInput.model_json_schema(mode="validation")["properties"][
            "target_retained_net_loss_usd"
        ]["type"]
        == "string"
    )
    settings = canonical_policy_defaults()["settings"]
    assert isinstance(settings, dict)
    settings["target_retained_net_loss_usd"] = 12.5
    with pytest.raises(ValidationError, match="exact strings or integers"):
        PolicySettingsInput.model_validate(settings)
    assert (
        OptimizerRunInput.model_validate(
            {"request_id": "9137cae9-f3d1-42bb-8f54-b2ce0d8e3562"}
        ).proposed_trade_date
        is None
    )


def test_order_probes_are_unavailable_without_debug_recording(
    seeded_client: tuple[FastAPI, TestClient],
) -> None:
    _, client = seeded_client
    for probe in ("individual-fills", "transaction-details"):
        assert (
            client.post(f"/api/v1/debug/{probe}/00000000-0000-0000-0000-000000000000").status_code
            == 404
        )


@pytest.mark.parametrize(
    "path",
    ["check", "check-activity?order_id=1", "check-position?ticker=AAA", "check-funding?ticker=AAA"],
)
def test_order_check_requires_etrade(seeded_client: tuple[FastAPI, TestClient], path: str) -> None:
    _, client = seeded_client
    result = client.post(f"/api/v1/orders/{path}")
    assert result.status_code == 503
    assert result.json()["code"] == "broker_unavailable"


def test_errors_are_consistently_serialized_and_future_routes_fail_closed(
    seeded_client: tuple[FastAPI, TestClient],
) -> None:
    _, client = seeded_client
    invalid = client.post("/api/v1/optimizer/runs", json={"mode": "not-a-mode"})
    assert invalid.status_code == 422
    assert set(invalid.json()) == {"code", "message", "details", "correlation_id"}
    for route, payload in (
        ("/api/v1/auth/etrade/start", None),
        ("/api/v1/auth/etrade/verify", {"verifier": "12345"}),
        (
            "/api/v1/orders/demo-leg/preview",
            {"run_id": "9137cae9-f3d1-42bb-8f54-b2ce0d8e3562", "basket_revision": 1},
        ),
        ("/api/v1/orders/demo-leg/submit", None),
    ):
        response = client.post(route, json=payload) if payload is not None else client.post(route)
        assert response.status_code == 503
        assert set(response.json()) == {"code", "message", "details", "correlation_id"}


def test_checked_in_contract_artifacts_are_current() -> None:
    backend = Path(__file__).resolve().parents[1]
    checked = subprocess.run(
        [sys.executable, "scripts/generate_api_contract.py", "--check"],
        cwd=backend,
        check=False,
        capture_output=True,
        text=True,
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr
