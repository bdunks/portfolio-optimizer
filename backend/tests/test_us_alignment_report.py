from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from scripts.report_us_alignment import alignment_report, read_report
from tests.us_exposure_cases import alignment_inputs


def test_calibration_report_uses_only_direct_stocks_and_omits_ticker_names() -> None:
    inputs = alignment_inputs((("A", 60), ("B", 20), ("VB", 20)))
    assert alignment_report(inputs)["alignment"] == {
        "max_absolute_ticker_gap_pp": "25",
        "max_absolute_sector_gap_pp": "25",
        "unknown_sector_pct": "0",
    }


def test_read_only_report_on_new_database(
    seeded_client: tuple[FastAPI, TestClient], tmp_path: Path
) -> None:
    assert read_report(tmp_path / "seeded.sqlite3") == {
        "alignment": None,
        "blocker": "need_synced_portfolio_and_saved_policy",
    }
