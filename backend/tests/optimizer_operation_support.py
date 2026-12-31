"""Test clients for the isolated Phase C optimizer composition."""

from __future__ import annotations

from datetime import date
from time import sleep
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient
from httpx2 import Response

RUNS = "/api/v1/optimizer/runs"
OPERATIONS = "/api/v1/optimizer/operations"


def terminal_operation(client: TestClient, start: Response) -> dict[str, Any]:
    assert start.status_code == 202, start.text
    status_url = start.json()["status_url"]
    while True:
        response = client.get(status_url)
        assert response.status_code == 200, response.text
        operation: dict[str, Any] = response.json()
        if operation["status"] not in {"active", "stopping"}:
            return operation
        sleep(0.025)


def sync_result(client: TestClient, *, failed: bool = False, scope: str = "all") -> dict[str, Any]:
    start = client.post("/api/v1/portfolio/sync", json={"request_id": str(uuid4()), "scope": scope})
    operation = terminal_operation(client, start)
    assert operation["status"] == ("failed" if failed else "completed"), operation
    result: dict[str, Any] = operation["error" if failed else "result"]
    return result


def confirmed_basket(client: TestClient, accepted: Response) -> Response:
    operation = terminal_operation(client, accepted)
    assert operation["status"] == "completed", operation
    assert operation["result_run_id"], operation
    return client.get(
        f"{RUNS}/{operation['result_run_id']}/recommendations",
        params={"basket_revision": operation["basket_revision"]},
    )


def start_fresh(client: TestClient, trade_date: date) -> Response:
    return client.post(
        RUNS, json={"request_id": str(uuid4()), "proposed_trade_date": str(trade_date)}
    )


def start_selection(client: TestClient, basket: dict[str, Any], groups: list[str]) -> Response:
    return client.post(
        f"{RUNS}/{basket['run_id']}/selection",
        json={
            "request_id": str(uuid4()),
            "selected_group_ids": groups,
            "basket_revision": basket["basket_revision"],
        },
    )
