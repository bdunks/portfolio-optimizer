import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.storage import shared_storage
from tests.test_support import AppFactory


def test_worktree_setup_copies_committed_data_and_completed_recordings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_factory: AppFactory
) -> None:
    root = Path(__file__).resolve().parents[2]
    for name in (
        "scripts/setup-worktree.sh",
        "backend/app/storage.py",
        "backend/scripts/setup_worktree.py",
    ):
        (tmp_path / name).parent.mkdir(parents=True)
        shutil.copy(root / name, tmp_path / name)
    (tmp_path / "frontend").mkdir()
    # Exercise the hook without fetching packages or requiring Node in backend tests.
    npm = tmp_path / "npm"
    npm.write_text(
        '#!/bin/sh\nset -e\ntest "$1" = ci\ntest "${PWD##*/}" = frontend\nexit "${NPM_EXIT:-0}"\n'
    )
    npm.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")

    with TestClient(app_factory(), base_url="http://localhost") as client:
        client.post("/api/v1/debug/start", json={"name": "complete"}).raise_for_status()
        session_id = client.get("/api/v1/debug").json()["active"]["id"]
        client.post(f"/api/v1/debug/stop/{session_id}").raise_for_status()
        client.post("/api/v1/debug/start", json={"name": "pending"}).raise_for_status()
        source = shared_storage()
        script = tmp_path / "scripts/setup-worktree.sh"
        with monkeypatch.context() as failed:
            failed.setenv("NPM_EXIT", "7")
            assert subprocess.run([script], check=False).returncode == 7
        assert not (tmp_path / ".local/storage.toml").exists()
        subprocess.run([script], check=True)
    local = tmp_path / ".local"
    recordings = local / "state/recordings"
    assert list(recordings.iterdir()) == [recordings / session_id]
    assert not (recordings / session_id / "stop.json").samefile(
        source.recordings / session_id / "stop.json"
    )
    database = local / "data/portfolio.sqlite3"
    assert not database.samefile(source.database)
    with closing(sqlite3.connect(database)) as db:
        db.execute("CREATE TABLE local_only (id INTEGER)")
    subprocess.run([script], check=True)
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT * FROM local_only").fetchall() == []


def test_worktree_blocks_live_submission(tmp_path: Path, app_factory: AppFactory) -> None:
    local = tmp_path / ".local"
    (local / "db").mkdir(parents=True)
    (local / "private").mkdir()
    (local / "storage.toml").write_text('[storage]\ndata="db"\nstate="private"\n')
    with pytest.raises(RuntimeError, match="worktree database"):
        app_factory()
    database = local / "db/portfolio.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        db.execute("CREATE TABLE sample (id INTEGER)")
    with TestClient(app_factory(), base_url="http://localhost") as client:
        assert client.get("/health").json()["worktree_snapshot"]
        response = client.post(
            "/api/v1/orders/leg/submit",
            json={"approval_token": "0" * 64, "request_id": str(uuid4()), "confirm": True},
        )
        assert response.status_code == 403
        client.post("/api/v1/debug/start", json={"name": "isolated"}).raise_for_status()
        assert (local / "private/recordings").is_dir()
        assert not shared_storage().database.exists()
