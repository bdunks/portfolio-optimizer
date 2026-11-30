from __future__ import annotations

import json
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypedDict, cast

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.broker.fake import FakeBroker
from app.broker.protocol import ReadOnlyBroker
from app.db.migrate import upgrade_database
from app.db.models import Account, Policy
from app.dependencies import AppOverrides
from app.main import create_app as create_production_app
from app.schemas import PolicyUpdateInput
from app.services.policy import validate_and_save_policy
from app.services.sync import sync_portfolio

_FIXTURE_POLICY = Path(__file__).parent / "fixtures" / "single_account_policy.json"


def create_app(
    database_url: str | None = None,
    broker: ReadOnlyBroker | None = None,
    *,
    seed_demo_data: bool = False,
    **kwargs: Any,  # noqa: ANN401
) -> FastAPI:
    """Build an app and optionally seed its database with offline test fixtures."""
    broker_fixture = broker or FakeBroker()
    overrides = AppOverrides(
        database_url=database_url,
        broker=broker_fixture if seed_demo_data else broker,
        **kwargs,
    )
    application = create_production_app(overrides)
    if seed_demo_data:
        runtime = application.state.runtime
        upgrade_database(runtime.engine)
        sessions: sessionmaker[Session] = runtime.session_factory
        with sessions() as session:
            has_account = session.get(Account, 1) is not None
            has_policy = session.get(Policy, 1) is not None
        if not has_account:
            sync_portfolio(
                sessions,
                broker_fixture,
                correlation_id="test-fixture-sync",
            )
        if not has_policy:
            payload = PolicyUpdateInput.model_validate(
                json.loads(_FIXTURE_POLICY.read_text(encoding="utf-8"))
            )
            with sessions.begin() as session:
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


@contextmanager
def open_test_app(
    app_factory: AppFactory,
    tmp_path: Path,
    name: str,
    *,
    broker: ReadOnlyBroker | None = None,
    engine: Engine | None = None,
    seed_demo_data: bool = True,
) -> Generator[tuple[FastAPI, TestClient]]:
    app = app_factory(
        database_url=f"sqlite:///{tmp_path / name}" if engine is None else None,
        engine=engine,
        broker=broker,
        seed_demo_data=seed_demo_data,
    )
    with TestClient(app, base_url="http://localhost") as client:
        yield app, client
