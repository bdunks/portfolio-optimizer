"""Per-user defaults and checkout-local storage shared by the backend and Alembic."""

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

LOCAL = Path(__file__).resolve().parents[2] / ".local"


def xdg_dir(variable: str, default: str) -> Path:
    base = Path(os.getenv(variable, ""))
    if not base.is_absolute():
        base = Path.home() / default
    return base / "portfolio-optimizer"


@dataclass(frozen=True)
class Storage:
    database: Path
    state: Path
    snapshot: bool

    def database_url(self, configured: str | None = None) -> str:
        return os.getenv("PORTFOLIO_DATABASE_URL") or configured or f"sqlite:///{self.database}"

    @property
    def recordings(self) -> Path:
        return Path(os.getenv("PORTFOLIO_STATE_DIR") or self.state) / "recordings"


def shared_storage() -> Storage:
    return Storage(
        xdg_dir("XDG_DATA_HOME", ".local/share") / "portfolio.sqlite3",
        xdg_dir("XDG_STATE_HOME", ".local/state"),
        False,
    )


def storage() -> Storage:
    # The directory reserves this checkout before setup publishes storage.toml.
    try:
        LOCAL.lstat()
    except FileNotFoundError:
        return shared_storage()

    config = LOCAL / "storage.toml"
    if LOCAL.is_symlink() or config.is_symlink() or not config.is_file():
        raise RuntimeError("Incomplete worktree storage. Finish scripts/setup-worktree.sh first.")
    settings = tomllib.loads(config.read_text(encoding="utf-8")).get("storage")
    if not isinstance(settings, dict) or settings.keys() != {"data", "state"}:
        raise ValueError("Expected [storage] data and state in .local/storage.toml")

    def directory(key: str) -> Path:
        value = settings[key]
        if not isinstance(value, str) or not value or Path(value).is_absolute():
            raise ValueError(f"Expected a relative {key} directory in .local/storage.toml")
        path = LOCAL / value
        if path.resolve() != path or not path.is_dir() or path == LOCAL:
            raise ValueError(f"Invalid worktree {key} directory")
        return path

    database = directory("data") / "portfolio.sqlite3"
    if database.is_symlink() or not database.is_file() or database.stat().st_nlink != 1:
        raise RuntimeError("Missing or linked worktree database; refusing to start")
    return Storage(database, directory("state"), True)
