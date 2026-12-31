from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.published_plan_support import PlanTemplates
from tests.test_support import AppFactory, PolicyPayloadBuilder, create_app, policy_payload


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(variable, str(tmp_path / variable))
    monkeypatch.delenv("PORTFOLIO_DATABASE_URL", raising=False)
    monkeypatch.delenv("PORTFOLIO_STATE_DIR", raising=False)
    monkeypatch.setattr("app.storage.LOCAL", tmp_path / ".local")


@pytest.fixture
def app_factory() -> AppFactory:
    return create_app


@pytest.fixture(scope="session")
def plan_templates(tmp_path_factory: pytest.TempPathFactory) -> PlanTemplates:
    return PlanTemplates(tmp_path_factory.mktemp)


@pytest.fixture
def app(app_factory: AppFactory, tmp_path: Path) -> FastAPI:
    return app_factory(database_url=f"sqlite:///{tmp_path / 'app.sqlite3'}")


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, base_url="http://localhost") as test_client:
        yield test_client


@pytest.fixture
def seeded_client(app_factory: AppFactory, tmp_path: Path) -> Iterator[tuple[FastAPI, TestClient]]:
    application = app_factory(
        database_url=f"sqlite:///{tmp_path / 'seeded.sqlite3'}",
        seed_policy=True,
    )
    with TestClient(application, base_url="http://localhost") as test_client:
        yield application, test_client


@pytest.fixture
def policy_payload_builder() -> PolicyPayloadBuilder:
    return policy_payload
