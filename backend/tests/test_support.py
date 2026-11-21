from __future__ import annotations

import json
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypedDict

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.broker.fake import FakeBroker
from app.broker.protocol import ReadOnlyBroker
from app.db.migrate import upgrade_database
from app.db.models import Account, PolicyRevision
from app.main import create_app as create_production_app
from app.schemas import PolicyDraftInput
from app.services.policy import activate_policy as activate_policy_revision
from app.services.policy import create_policy_draft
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
    application = create_production_app(
        database_url=database_url,
        broker=broker_fixture if seed_demo_data else broker,
        **kwargs,
    )
    if seed_demo_data:
        upgrade_database(application.state.engine)
        sessions: sessionmaker[Session] = application.state.session_factory
        with sessions() as session:
            has_account = session.get(Account, 1) is not None
            has_active_policy = (
                session.scalar(
                    select(PolicyRevision.id).where(PolicyRevision.status == "ACTIVE").limit(1)
                )
                is not None
            )
        if not has_account:
            sync_portfolio(
                sessions,
                broker_fixture,
                correlation_id="test-fixture-sync",
            )
        if not has_active_policy:
            payload = PolicyDraftInput.model_validate(
                json.loads(_FIXTURE_POLICY.read_text(encoding="utf-8"))
            )
            with sessions.begin() as session:
                revision = create_policy_draft(session, payload)
                activated, errors = activate_policy_revision(session, revision.id)
                if errors:
                    raise AssertionError(f"test policy fixture is invalid: {errors}")
                activated.status = "ACTIVE"
    return application


class PolicyDraftPayload(TypedDict, total=False):
    source_revision_id: str
    settings: dict[str, object]
    sleeves: list[dict[str, object]]
    allowed_securities: list[dict[str, object]]
    overrides: list[dict[str, object]]
    reassignments: dict[str, str]


PolicyPayloadBuilder = Callable[[TestClient], PolicyDraftPayload]

AppFactory = Callable[..., FastAPI]


def draft_payload(client: TestClient) -> PolicyDraftPayload:
    active = client.get("/api/v1/policy").json()["active"]
    assert active is not None
    return {
        "source_revision_id": active["id"],
        "settings": active["settings"],
        "sleeves": active["sleeves"],
        "allowed_securities": active["allowed_securities"],
        "overrides": active["overrides"],
        "reassignments": {},
    }


def activate_policy(client: TestClient, payload: PolicyDraftPayload) -> str:
    draft = client.post("/api/v1/policy/drafts", json=payload)
    assert draft.status_code == 201, draft.text
    activated = client.post(f"/api/v1/policy/{draft.json()['id']}/activate")
    assert activated.status_code == 200, activated.text
    return draft.json()["id"]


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
