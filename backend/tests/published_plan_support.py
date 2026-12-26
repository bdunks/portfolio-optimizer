"""Reuse real publications as read-only templates, never a shared test database."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response

from app.domain.trade_dates import current_eastern_trade_date
from tests.optimizer_operation_support import RUNS, confirmed_basket

TRANSITION = "/api/v1/transition"


def open_transition(client: TestClient, revision: int = 0) -> Response:
    policy = client.get("/api/v1/policy")
    return client.post(
        f"{TRANSITION}/start",
        json={
            "expected_revision": revision,
            "reviewed_policy_save_token": policy.headers["ETag"].strip('"'),
            "reviewed_tax_year": current_eastern_trade_date().year,
        },
    )


def backup_database(source: Path, destination: Path) -> None:
    with (
        closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as original,
        closing(sqlite3.connect(destination)) as copy,
    ):
        original.backup(copy)


@dataclass(frozen=True)
class PublishedPlan:
    transition: dict[str, Any]
    basket: dict[str, Any]
    operation_id: str


class PlanTemplates:
    def __init__(self, make_directory: Callable[[str], Path]) -> None:
        self._make_directory = make_directory
        self._plans: dict[tuple[str, date | None], tuple[Path, PublishedPlan]] = {}

    def copy_to(
        self,
        destination: Path,
        scenario: str,
        build: Callable[[Path], tuple[FastAPI, TestClient]],
        *,
        trade_date: date | None = None,
    ) -> PublishedPlan:
        key = (scenario, trade_date)
        if key not in self._plans:
            app, client = build(self._make_directory(scenario))
            engine = app.state.runtime.engine
            try:
                with client:
                    opened = open_transition(client)
                    assert opened.is_success, opened.text
                    operation_id = str(uuid4())
                    payload = {"request_id": operation_id}
                    if trade_date is not None:
                        payload["proposed_trade_date"] = trade_date.isoformat()
                    response = confirmed_basket(client, client.post(RUNS, json=payload))
                    assert response.is_success, response.text
                self._plans[key] = (
                    Path(engine.url.database),
                    PublishedPlan(opened.json(), response.json(), operation_id),
                )
            finally:
                engine.dispose()
        path, plan = self._plans[key]
        backup_database(path, destination)
        return deepcopy(plan)
