from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypedDict, cast

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.broker.protocol import ReadOnlyBroker
from app.db.migrate import upgrade_database
from app.db.models import Policy
from app.dependencies import AppOverrides
from app.main import create_app as create_production_app
from app.schemas import PolicyUpdateInput
from app.services.policy import validate_and_save_policy

_FIXTURE_POLICY = Path(__file__).parent / "fixtures" / "single_account_policy.json"


def create_app(
    database_url: str | None = None,
    broker: ReadOnlyBroker | None = None,
    *,
    seed_policy: bool = False,
    **kwargs: Any,  # noqa: ANN401
) -> FastAPI:
    """Build an app and optionally seed its policy with an offline test fixture."""
    application = create_production_app(
        AppOverrides(database_url=database_url, broker=broker, **kwargs)
    )
    if seed_policy:
        runtime = application.state.runtime
        upgrade_database(runtime.engine)
        payload = PolicyUpdateInput.model_validate(
            json.loads(_FIXTURE_POLICY.read_text(encoding="utf-8"))
        )
        with runtime.session_factory.begin() as session:
            if session.get(Policy, 1) is None:
                validate_and_save_policy(session, payload)
    return application


class PolicyPayload(TypedDict, total=False):
    settings: dict[str, object]
    sleeves: list[dict[str, object]]


PolicyPayloadBuilder = Callable[[TestClient], PolicyPayload]


AppFactory = Callable[..., FastAPI]


def policy_payload(client: TestClient) -> PolicyPayload:
    response = client.get("/api/v1/policy")
    assert response.status_code == 200, response.text
    body = response.json()
    return body["policy"] if body["policy"] is not None else body["defaults"]


def save_policy(client: TestClient, payload: PolicyPayload) -> str:
    response = client.put("/api/v1/policy", json=payload)
    assert response.status_code == 200, response.text
    sessions = cast(FastAPI, client.app).state.runtime.session_factory
    with sessions() as session:
        saved = session.get(Policy, 1)
        assert saved is not None
        return saved.save_token
