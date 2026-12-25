from pathlib import Path

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.broker.debug_reads import Recorder, debug_router
from tests.etrade_read_support import account, accounts, adapter, response

BASE = "/api/v1/debug"


def client(recorder: Recorder | None) -> TestClient:
    app = FastAPI()
    app.include_router(debug_router(recorder))
    return TestClient(app)


def test_disabled() -> None:
    api = client(None)
    assert api.get(BASE + "/sessions").status_code == 404
    assert api.post(BASE + "/start", json={"name": "test"}).status_code == 404


def test_record_order_attempts_and_review_offline(tmp_path: Path) -> None:
    listing = response(accounts({**account("bound"), "accountId": "110"}))
    reader, *_ = adapter(
        [
            listing,
            listing,
            requests.Timeout("private-error"),
            response(
                raw_body='{"OrdersResponse":{"Order":[]},"Price":42.12345678901234567890,"nested":{"marker":"private-marker","accessToken":"private-value"}}'
            ),
            listing,
        ],
        configured="bound",
    )
    reader.recorder = Recorder(tmp_path)
    api = client(reader.recorder)
    reader.list_accounts()
    api.post(BASE + "/start", json={"name": "../before"}).raise_for_status()
    assert reader.check_orders().orders == []
    sid = api.get(BASE).json()["active"]["id"]
    assert api.get(BASE + "/sessions/" + sid).status_code == 409
    api.post(BASE + "/stop/" + sid).raise_for_status()
    reader.list_accounts()

    offline = client(Recorder(tmp_path))
    assert offline.get(BASE).json()["active"] is None
    assert offline.get(BASE + "/sessions").json()[0]["saved"] == 3
    reads = offline.get(BASE + "/sessions/" + sid).json()
    assert [r["outcome"] for r in reads] == ["HTTP 200", "Timed out", "HTTP 200"]
    assert "private-" not in str(reads)
    assert '"Price": 42.12345678901234567890' in reads[-1]["body"]
    assert '"marker": "[redacted]"' in reads[-1]["body"]
    assert "bound" not in reads[-1]["request"]
    assert [p.name for p in tmp_path.iterdir()] == [sid]
    assert all(not p.stat().st_mode & 0o077 for p in tmp_path.rglob("*"))


def test_storage_failure_preserves_broker_result(tmp_path: Path) -> None:
    reader, *_ = adapter([response(accounts(account("bound")))])
    reader.recorder = Recorder(tmp_path)
    api = client(reader.recorder)
    api.post(BASE + "/start", json={"name": "before"}).raise_for_status()
    sid = api.get(BASE).json()["active"]["id"]
    (tmp_path / sid / "1.json").symlink_to(tmp_path / "outside")
    assert reader.list_accounts()
    assert not (tmp_path / "outside").exists()
    assert api.get(BASE).json()["active"]["incomplete"]


def test_unexpected_transport_error_does_not_block_stop(tmp_path: Path) -> None:
    reader, *_ = adapter([RuntimeError("private-error")])
    reader.recorder = Recorder(tmp_path)
    api = client(reader.recorder)
    api.post(BASE + "/start", json={"name": "before"}).raise_for_status()
    sid = api.get(BASE).json()["active"]["id"]
    with pytest.raises(RuntimeError, match="private-error"):
        reader.list_accounts()
    api.post(BASE + "/stop/" + sid).raise_for_status()
    assert api.get(BASE + "/sessions/" + sid).json()[0]["outcome"] == "Request failed"


def test_retry_stop_and_list_among_stray_folders(tmp_path: Path) -> None:
    api = client(Recorder(tmp_path))
    api.post(BASE + "/start", json={"name": "before"}).raise_for_status()
    sid = api.get(BASE).json()["active"]["id"]
    stop = tmp_path / sid / "stop.json"
    stop.mkdir()
    assert api.post(BASE + "/stop/" + sid).status_code == 503
    stop.rmdir()
    api.post(BASE + "/stop/" + sid).raise_for_status()

    (tmp_path / "unrelated").mkdir()
    (tmp_path / "unrelated" / "start.json").touch()
    (tmp_path / "00000000-0000-0000-0000-000000000000").symlink_to(tmp_path / sid)
    assert [s["id"] for s in api.get(BASE + "/sessions").json()] == [sid]
