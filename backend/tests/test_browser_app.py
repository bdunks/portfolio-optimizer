from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from tests.browser_app import _required_disposable_database_url


def test_browser_database_url_is_normalized_to_checked_temp_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / "browser.sqlite3"
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("PORTFOLIO_DATABASE_URL", f"sqlite:///{database_path}")

    checked_url = _required_disposable_database_url()

    assert make_url(checked_url).database == str(database_path.resolve())


@pytest.mark.parametrize(
    "database_url",
    [
        "sqlite:///tmp/browser.sqlite3",
        "sqlite://localhost/tmp/browser.sqlite3",
        "sqlite:////tmp/browser.sqlite3?mode=ro",
        "sqlite:////tmp/browser.sqlite3#fragment",
        "sqlite:///:memory:",
        "not-a-sqlite-url",
    ],
)
def test_browser_database_url_rejects_non_disposable_sqlite_urls(
    database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("PORTFOLIO_DATABASE_URL", database_url)

    with pytest.raises(RuntimeError):
        _required_disposable_database_url()
