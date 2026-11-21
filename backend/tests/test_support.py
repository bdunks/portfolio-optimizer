from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TypedDict

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.broker.protocol import ReadOnlyBroker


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
