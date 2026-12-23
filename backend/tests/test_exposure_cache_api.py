from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import Security, SecurityExposure
from app.schemas import ExposureCacheTickerResponse
from app.services.exposure_cache import LocalCsvExposureConfig
from app.services.ishares_market_data import ITOT_URL, IVV_URL, IsharesFundConfig
from app.services.market_data import VANGUARD_BASE_URL, VanguardFundConfig
from tests.optimizer_operation_support import sync_result
from tests.test_exposure_cache import FETCHED_AT
from tests.test_support import AppFactory

ROOT = Path(__file__).resolve().parent
VANGUARD_URL = f"{VANGUARD_BASE_URL}/0970/holdings/latest"


def test_exposure_cache_api_persists_reads_and_preserves_success(
    app_factory: AppFactory, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    database_url = f"sqlite:///{tmp_path / 'exposures.sqlite3'}"
    local_path = tmp_path / "schd.csv"
    local_path.write_text(
        "ticker,as_of_date,dimension,exposure_key,weight\n"
        "SCHD,2026-11-17,security,AAA,0.75\n"
        "SCHD,2026-11-17,sector,Industrials,0.75\n",
        encoding="utf-8",
    )
    sources = (
        VanguardFundConfig("VTI", "0970", VANGUARD_URL),
        IsharesFundConfig("ITOT", ITOT_URL),
        LocalCsvExposureConfig("SCHD", local_path),
    )
    vanguard_body = (ROOT / "fixtures/vanguard/vti.json").read_bytes()
    # This representative captured excerpt is served through a fake HTTP client; it is not a full fund universe.
    ishares_body = (ROOT / "fixtures/ishares/itot_excerpt.csv").read_bytes()
    escrow = next(line for line in ishares_body.splitlines() if line.startswith(b'"-","BOWL'))
    warrant = escrow.replace(b'"-","BOWL AMERICA INC ESCROW"', b'"SKYD/WS US","SKYDANCE WARRANTS"')
    ishares_body = ishares_body.replace(escrow, escrow + b"\n" + warrant)
    calls: list[str] = []
    ishares_status = 200

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        responses = {VANGUARD_URL: vanguard_body, ITOT_URL: ishares_body}
        url = str(request.url)
        if url not in responses:
            raise AssertionError(f"Unexpected URL: {url}")
        content = responses[url]
        status = ishares_status if url == ITOT_URL else 200
        return httpx.Response(status, content=content, request=request)

    transport_client = httpx.Client(transport=httpx.MockTransport(handler))
    clock_value = FETCHED_AT
    application = app_factory(
        database_url=database_url,
        exposure_sources=sources,
        exposure_client=transport_client,
        exposure_clock=lambda: clock_value,
    )
    with TestClient(application, base_url="http://localhost:8000") as client:
        assert client.get("/api/v1/market-data/exposures/cache").json() == [
            {
                "ticker": ticker,
                "freshness": "configured_missing",
                "configured_provider": provider,
                "provider": None,
                "as_of_date": None,
                "cached_at": None,
                "last_attempted_at": None,
                "last_attempt_provider": None,
                "last_attempt_status": "never",
                "last_error_code": None,
                "last_error_summary": None,
                "publication_revision": 0,
                "dimensions": [],
                "unmatched_holdings": [],
            }
            for ticker, provider in (
                ("VTI", "vanguard"),
                ("ITOT", "ishares"),
                ("SCHD", "manual_csv"),
            )
        ]
        assert calls == []
        refreshed = client.post("/api/v1/market-data/exposures/refresh")
        assert refreshed.status_code == 200, refreshed.text
        status = [ExposureCacheTickerResponse.model_validate(item) for item in refreshed.json()]
        assert [item.ticker for item in status] == ["VTI", "ITOT", "SCHD"]
        assert status[1].as_of_date == date(2026, 11, 17)
        assert status[1].cached_at == FETCHED_AT
        assert status[1].publication_revision == 1
        assert status[1].dimensions
        assert {row.ticker for row in status[1].unmatched_holdings} == {"-", "SKYD/WS US"}
        assert all(
            isinstance(row.covered_weight, str) for item in status for row in item.dimensions
        )
        assert set(calls) == {VANGUARD_URL, ITOT_URL}
        assert len(calls) == 2

        with application.state.runtime.session_factory() as session:
            itot = session.scalar(select(Security).where(Security.ticker == "ITOT"))
            assert itot is not None
            assert (
                session.scalar(
                    select(SecurityExposure).where(
                        SecurityExposure.security_id == itot.id,
                        SecurityExposure.dimension == "security",
                        SecurityExposure.exposure_key == "AAPL",
                    )
                )
                is not None
            )

        # Cache reads never request any provider; failed staged refresh leaves the successful rows intact.
        ishares_status = 503
        prior_vti_rows = None
        with application.state.runtime.session_factory() as session:
            prior_vti_rows = session.scalar(
                select(SecurityExposure.id).join(Security).where(Security.ticker == "VTI").limit(1)
            )
        local_path.write_text("invalid header\\n", encoding="utf-8")
        failed = client.post("/api/v1/market-data/exposures/refresh")
        assert failed.status_code == 422
        assert failed.json()["code"] == "exposure_refresh_failed"
        assert "HTTP 503" not in failed.text
        assert "configured local exposure CSV header is invalid" not in failed.text
        backend_log = capfd.readouterr().err
        assert (
            "Exposure refresh failed for ITOT (ishares): iShares response HTTP 503" in backend_log
        )
        assert (
            "Exposure refresh failed for SCHD (manual_csv): configured local exposure CSV header is invalid"
            in backend_log
        )
        after_failure = client.get("/api/v1/market-data/exposures/cache")
        assert after_failure.status_code == 200
        assert after_failure.json()[1]["publication_revision"] == 1
        assert after_failure.json()[2]["last_attempt_status"] == "failure"
        with application.state.runtime.session_factory() as session:
            assert (
                session.scalar(
                    select(SecurityExposure.id)
                    .join(Security)
                    .where(Security.ticker == "VTI")
                    .limit(1)
                )
                == prior_vti_rows
            )

    assert not transport_client.is_closed
    restarted = app_factory(
        database_url=database_url,
        exposure_sources=sources,
        exposure_client=transport_client,
        exposure_clock=lambda: FETCHED_AT,
    )
    with TestClient(restarted, base_url="http://localhost:8000") as client:
        cached = client.get("/api/v1/market-data/exposures/cache")
        assert cached.status_code == 200
        assert cached.json()[1]["as_of_date"] == "2026-11-17"
        assert cached.json()[1]["cached_at"] == FETCHED_AT.isoformat().replace("+00:00", "Z")
        assert len(calls) == 4
    application.state.runtime.engine.dispose()
    restarted.state.runtime.engine.dispose()

    assert not transport_client.is_closed
    transport_client.close()


def test_standard_startup_registers_itot_and_ivv_for_manual_refresh_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import main

    monkeypatch.setenv("PORTFOLIO_DATABASE_URL", f"sqlite:///{tmp_path / 'standard.sqlite3'}")
    body = (ROOT / "fixtures/ishares/itot_excerpt.csv").read_bytes()
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, content=body, request=request)

    original_client = httpx.Client

    def fake_client(*, timeout: float, follow_redirects: bool) -> httpx.Client:
        return original_client(
            transport=httpx.MockTransport(handler),
            timeout=timeout,
            follow_redirects=follow_redirects,
        )

    monkeypatch.setattr(main.httpx, "Client", fake_client)
    from tests.test_transactions_security import SnapshotBroker, _snapshot_with_values

    def no_etrade_services(**kwargs: object) -> None:
        return None

    monkeypatch.setattr(main, "build_etrade_services_from_env", no_etrade_services)
    application = main._standard_app(
        exposure_clock=lambda: FETCHED_AT,
    )
    application.state.runtime.broker = SnapshotBroker(_snapshot_with_values("1000", "1000"))
    application.state.runtime.broker_mode = "ETRADE"
    with TestClient(application, base_url="http://localhost:8000") as client:
        assert requests == []  # Startup is not a fetch.
        status = client.get("/api/v1/market-data/exposures/cache")
        assert status.status_code == 200
        assert [row["ticker"] for row in status.json()] == ["ITOT", "IVV"]
        assert requests == []  # GET remains a persisted-cache read.
        portfolio = client.get("/api/v1/portfolio").json()
        assert portfolio["status"] == "not_synced"
        assert requests == []
        synced = sync_result(client)
        assert synced["status"] == "complete"
        assert requests == []  # Broker sync does not fetch look-through data.
        refreshed = client.post("/api/v1/market-data/exposures/refresh")
        assert refreshed.status_code == 200, refreshed.text
        assert refreshed.json()[0]["as_of_date"] == "2026-11-17"
        assert requests == [ITOT_URL, IVV_URL]
    application.state.runtime.engine.dispose()


def test_mixed_remote_sources_without_injected_client_do_not_create_transport(
    app_factory: AppFactory, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app import main

    sources = (
        IsharesFundConfig("ITOT", ITOT_URL),
        VanguardFundConfig("VTI", "0970", VANGUARD_URL),
    )

    def fail_fast_client(*, timeout: float, follow_redirects: bool) -> httpx.Client:
        pytest.fail("mixed remote sources must not construct an HTTP client")

    monkeypatch.setattr(main.httpx, "Client", fail_fast_client)
    application = app_factory(
        database_url=f"sqlite:///{tmp_path / 'mixed-sources.sqlite3'}",
        exposure_sources=sources,
        exposure_clock=lambda: FETCHED_AT,
    )
    with TestClient(application, base_url="http://localhost:8000") as client:
        response = client.post("/api/v1/market-data/exposures/refresh")
        assert response.status_code == 422, response.text
        cache_rows = client.get("/api/v1/market-data/exposures/cache").json()
        assert [row["ticker"] for row in cache_rows] == ["ITOT", "VTI"]
        assert [row["publication_revision"] for row in cache_rows] == [0, 0]
        assert all(row["freshness"] == "configured_missing" for row in cache_rows)
    application.state.runtime.engine.dispose()


def test_exposure_cache_api_is_unavailable_without_sources(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    application = app_factory(database_url=f"sqlite:///{tmp_path / 'empty.sqlite3'}")
    specification = application.openapi()
    refresh_operation = specification["paths"]["/api/v1/market-data/exposures/refresh"]["post"]
    cache_operation = specification["paths"]["/api/v1/market-data/exposures/cache"]["get"]
    assert "requestBody" not in refresh_operation
    assert refresh_operation["responses"]["503"]["content"]["application/json"]["schema"][
        "$ref"
    ].endswith("/ErrorEnvelope")
    assert cache_operation["responses"]["200"]["content"]["application/json"]["schema"]["items"][
        "$ref"
    ].endswith("/ExposureCacheTickerResponse")
    assert (
        specification["components"]["schemas"]["ExposureDimensionCoverageResponse"]["properties"][
            "covered_weight"
        ]["type"]
        == "string"
    )
    with TestClient(application, base_url="http://localhost:8000") as client:
        assert client.get("/api/v1/market-data/exposures/cache").json() == []
        response = client.post("/api/v1/market-data/exposures/refresh")
        assert response.status_code == 503
        assert response.json()["code"] == "exposure_sources_unconfigured"
        assert set(response.json()) == {"code", "message", "details", "correlation_id"}
    application.state.runtime.engine.dispose()
