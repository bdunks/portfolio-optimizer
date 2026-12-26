"""Offline manual refresh → SQLite → real worker → saved stock-exit review."""

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.optimizer.core import optimize_worker
from app.schemas import BrokerSnapshot, CoverageInput, LotInput, PositionInput, QuoteInput
from app.services.ishares_market_data import DEFAULT_ISHARES_FUNDS, ITOT_URL, IVV_URL
from tests.optimizer_operation_support import confirmed_basket, start_fresh, sync_result
from tests.policy_fixture import activate_test_policy
from tests.test_support import AppFactory
from tests.test_transactions_security import SnapshotBroker

AS_OF = datetime(2026, 11, 5, 20, tzinfo=UTC)


def _holdings(count: int) -> str:
    # Both IVV fixtures total 100,000; use market values, not the published percentages.
    sectors = (
        "Health Care",
        "Energy",
        "Materials",
        "Industrials",
        "Financials",
        "Utilities",
        "Consumer Staples",
        "Consumer Discretionary",
        "Communication Services",
        "Real Estate",
    )
    rows = [
        'Fund Holdings as of,"Nov 4, 2026"',
        "Ticker,Name,Sector,Asset Class,Market Value,Weight (%),Location,Exchange",
    ]
    for i in range(count):
        sector = "Technology" if i < 10 else sectors[i % len(sectors)]
        value = 5000 if i == 0 else 2000 if i < 10 else 500 if i < 100 else 80 if i < 500 else 10
        if count == 20 and i >= 10:
            value = 7700
        # The largest ticker keeps its sector; the next one has conflicting sector labels.
        parts = ((4500, sector), (500, sector)) if i == 0 else ((value, sector),)
        if i == 1:
            parts = ((1000, sector), (1000, "Energy"))
        ticker = "BRK B" if i == 0 else f"EQ{i:04}"
        for market_value, label in parts:
            rows.append(f"{ticker},Stock {i},{label},Equity,{market_value},0.00,United States,NYSE")
    rows.append('"The content contained herein is owned or licensed by BlackRock"')
    return "\n".join(rows)


def _snapshot(*, full_size: bool) -> BrokerSnapshot:
    # $1M of direct stocks, 37% technology, one unmatched name and a separate completion fund.
    positions = []
    lots = []
    quotes = [QuoteInput(ticker="VTI", last_usd=Decimal("287.25"), source="ETRADE", as_of=AS_OF)]
    tech = [100_000] + [30_000] * 9
    rest = [3750] * 90 + [975] * 299 if full_size else [62_900] * 9 + [62_925]
    for i, amount in (*enumerate(tech + rest), (399, 975), (400, 120_000)):
        ticker = "VB" if i == 400 else "OTHER" if i == 399 else "BRK/B" if i == 0 else f"EQ{i:04}"
        price = Decimal((50, 80, 100, 125)[i % 4])
        shares = Decimal(amount) / price
        quotes.append(QuoteInput(ticker=ticker, last_usd=price, source="ETRADE", as_of=AS_OF))
        positions.append(
            PositionInput(
                ticker=ticker,
                asset_type="ETF" if ticker == "VB" else "EQUITY",
                shares=shares,
                market_value_usd=Decimal(amount),
                is_completion_etf=ticker == "VB",
            )
        )
        for j, pct in enumerate((10, 15, 20, 15, 25, 15)):
            quantity = shares * pct / 100
            basis = price * (80 + (i + 7 * j) % 36) / 100
            lots.append(
                LotInput(
                    ticker=ticker,
                    broker_lot_id=f"lot-{i}-{j}",
                    acquired_date=date(2023 + j // 2, 2, 1),
                    shares=quantity,
                    adjusted_unit_basis_usd=basis,
                    broker_total_cost_usd=basis * quantity,
                    source="ETRADE",
                    as_of=AS_OF,
                )
            )
    return BrokerSnapshot(
        account_id_key="synthetic",
        display_name="Synthetic",
        source="ETRADE",
        as_of=AS_OF,
        cash_usd=Decimal(2500),
        settled_buying_power_usd=Decimal(2500),
        coverage=CoverageInput(
            positions=True,
            lots=True,
            transactions=True,
            balances=True,
            quotes=True,
            transaction_history_start_date=date(2026, 1, 1),
            transaction_history_end_date=AS_OF.date(),
        ),
        positions=positions,
        lots=lots,
        quotes=quotes,
        transactions=[],
    )


@pytest.mark.parametrize(
    "full_size",
    [
        pytest.param(False, id="compact"),
        pytest.param(True, marks=pytest.mark.stress, id="full-size"),
    ],
)
def test_ivv_guides_stock_exit_from_the_published_cache(
    app_factory: AppFactory, tmp_path: Path, full_size: bool
) -> None:
    files = {
        ITOT_URL: _holdings(3000 if full_size else 20),
        IVV_URL: _holdings(500 if full_size else 20),
    }

    def serve(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=files.pop(str(request.url)))

    with httpx.Client(transport=httpx.MockTransport(serve)) as transport:
        app = app_factory(
            database_url=f"sqlite:///{tmp_path / 'ivv.sqlite3'}",
            broker=SnapshotBroker(_snapshot(full_size=full_size)),
            exposure_sources=DEFAULT_ISHARES_FUNDS,
            exposure_client=transport,
            exposure_clock=lambda: AS_OF,
            phase_c_worker=optimize_worker,
        )
        with TestClient(app, base_url="http://localhost") as client:
            activate_test_policy(client, allocation_targets=("100", "0"))
            policy = client.get("/api/v1/policy").json()["policy"]
            policy["settings"].update(
                stock_exit="full",
            )
            assert client.put("/api/v1/policy", json=policy).is_success
            sync_result(client)
            refresh = client.post("/api/v1/market-data/exposures/refresh")
            assert refresh.is_success, refresh.text
            assert not files
            response = confirmed_basket(client, start_fresh(client, AS_OF.date()))
            assert response.status_code == 200, response.text
            run = response.json()
            assert run["status"] == "complete", run["warnings"]
            legs = run["consolidated_legs"]
            assert any(leg["side"] == "SELL" for leg in legs), run["warnings"]
            assert all(leg["ticker"] != "VB" for leg in legs)
            assert [leg["ticker"] for leg in legs if leg["side"] == "BUY"] == ["VTI"]
            saved = client.get(f"/api/v1/optimizer/runs/{run['run_id']}/recommendations").json()
            assert saved["frozen_display_context"]["settings"]["benchmark"] == "IVV"
            (group,) = saved["groups"]
            assert "individual stock" in group["rationale"]
            assert "fund losses" not in group["rationale"]
            review = saved["optimizer_metrics"]["allocation_review"]
            assert review["ivv_as_of_date"] == "2026-11-04"
            before = review["no_trade"]
            assert (before["largest_ticker"], Decimal(before["ticker_gap_pp"])) == ("BRK/B", 5)
            assert (before["largest_sector"], Decimal(before["sector_gap_pp"])) == (
                "Technology",
                12,
            )
            assert Decimal(before["unclassified_usd"]) == 30_975
            after = review["proposed"]
            assert (
                Decimal(after["direct_usd"])
                == 1_000_000 - Decimal(after["retired_usd"])
                < 1_000_000
            )
            assert abs(Decimal(after["sector_gap_pp"])) < 12
        app.state.runtime.engine.dispose()
