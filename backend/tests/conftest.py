from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.broker.fake import FakeBroker
from app.main import create_app
from tests.test_support import AppFactory, PolicyPayloadBuilder, draft_payload


@pytest.fixture
def app_factory() -> AppFactory:
    return create_app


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
        broker=FakeBroker(),
        seed_demo_data=True,
    )
    with TestClient(application, base_url="http://localhost") as test_client:
        yield application, test_client


@pytest.fixture
def policy_payload_builder() -> PolicyPayloadBuilder:
    return draft_payload

