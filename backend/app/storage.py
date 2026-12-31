"""Per-user storage shared by the backend and Alembic."""

import os
from pathlib import Path


def xdg_dir(variable: str, default: str) -> Path:
    base = Path(os.getenv(variable, ""))
    if not base.is_absolute():
        base = Path.home() / default
    return base / "portfolio-optimizer"


def database_url(configured: str | None = None) -> str:
    if override := os.getenv("PORTFOLIO_DATABASE_URL"):
        return override
    if configured:
        return configured
    data = xdg_dir("XDG_DATA_HOME", ".local/share")
    return f"sqlite:///{data / 'portfolio.sqlite3'}"
