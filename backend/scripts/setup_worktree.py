"""Provision a private snapshot from XDG storage without loading broker credentials."""

import json
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from uuid import UUID

from app.storage import LOCAL, shared_storage, storage


def snapshot_database(source: Path, target: Path) -> None:
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as live,
        closing(sqlite3.connect(target)) as copy,
    ):
        live.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RuntimeError("Snapshot integrity check failed")
        if copy.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Snapshot foreign key check failed")
        if not copy.execute("SELECT version_num FROM alembic_version").fetchone():
            raise RuntimeError("Missing migration revision in snapshot")


def copy_recordings(source: Path, target: Path) -> None:
    target.mkdir()
    if not source.exists():
        return
    if source.is_symlink():
        raise ValueError("Refusing linked recording root")
    for session in source.iterdir():
        if session.is_symlink() or not session.is_dir():
            continue
        stop = session / "stop.json"
        if stop.is_symlink() or not stop.is_file():
            continue
        try:
            if str(UUID(session.name)) != session.name:
                continue
            metadata = json.loads(stop.read_bytes())
        except ValueError:
            # A recording can still be writing its stop marker.
            continue
        if not isinstance(metadata, dict) or metadata.get("id") != session.name:
            continue
        dest = target / session.name
        dest.mkdir()
        for entry in session.glob("*.json"):
            if not entry.is_symlink() and entry.is_file():
                shutil.copyfile(entry, dest / entry.name)


def setup(stage: Path) -> None:
    if LOCAL.is_symlink() or LOCAL.stat().st_mode & 0o077:
        raise RuntimeError("Expected a private .local directory (0700)")
    if (LOCAL / "storage.toml").exists():
        storage()
        print("Worktree already provisioned; existing snapshot preserved.")
        return
    if any(entry != stage for entry in LOCAL.iterdir()):
        raise RuntimeError("Unfinished .local storage; inspect before retrying")
    source = shared_storage()
    (stage / "data").mkdir()
    (stage / "state").mkdir()
    (stage / "state/logs").mkdir()
    snapshot_database(source.database, stage / "data/portfolio.sqlite3")
    copy_recordings(source.state / "recordings", stage / "state/recordings")
    (stage / "storage.toml").write_text(
        '[storage]\ndata = "data"\nstate = "state"\n', encoding="utf-8"
    )


if __name__ == "__main__":
    setup(Path(sys.argv[1]).resolve())
