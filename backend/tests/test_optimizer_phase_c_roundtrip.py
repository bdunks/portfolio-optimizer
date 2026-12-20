"""Phase C revisions and exports against a small, isolated current-state book."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Account, CurrentPosition, CurrentQuote, CurrentTaxLot, Security, SyncState
from app.optimizer.core import optimize_worker
from app.schemas import OptimizerMode
from app.services.exposure_cache import LocalCsvExposureConfig, refresh_exposure_cache
from tests.optimizer_operation_support import RUNS, confirmed_basket
from tests.policy_fixture import activate_test_policy
from tests.test_support import AppFactory, policy_payload, save_policy

AS_OF = datetime(2026, 11, 5, 20, tzinfo=UTC)


def _seed_book(sessions: sessionmaker[Session]) -> None:
    # Twenty sale tickers are the smallest book that can exceed twenty orders with one BUY.
    with sessions.begin() as session:
        session.add(
            Account(
                id=1,
                broker_account_id_key="phase-c-synthetic",
                display_name="Phase C synthetic",
                source="FAKE",
                cash_usd=Decimal(0),
                settled_buying_power_usd=Decimal(0),
                as_of=AS_OF,
            )
        )
        state = session.get(SyncState, 1) or SyncState(id=1)
        state.current_generation = 1
        state.complete = True
        state.completed_at = state.prices_updated_at = AS_OF
        state.coverage = {
            "positions": True,
            "lots": True,
            "balances": True,
            "transactions": True,
            "quotes": True,
            "transaction_history_start_date": str(AS_OF.date() - timedelta(days=90)),
            "transaction_history_end_date": str(AS_OF.date()),
        }
        session.add(state)
        session.flush()
        for ticker in ("ITOT", "VB", *(f"S{i:02d}" for i in range(20))):
            fund = ticker in {"ITOT", "VB"}
            security = session.scalar(select(Security).where(Security.ticker == ticker))
            if security is None:
                security = Security(ticker=ticker, asset_type="ETF" if fund else "EQUITY")
                session.add(security)
            if ticker == "VB":
                security.is_completion_etf = True
            session.flush()
            session.add(
                CurrentQuote(
                    security_id=security.id,
                    last_usd=Decimal(1),
                    source="FAKE",
                    as_of=AS_OF,
                    sync_generation=1,
                )
            )
            if ticker == "ITOT":
                continue
            lots = (Decimal("14.25"), Decimal("15.75")) if ticker == "S00" else (Decimal(10),)
            shares = sum(lots, Decimal(0))
            session.add(
                CurrentPosition(
                    account_id=1,
                    security_id=security.id,
                    shares=shares,
                    market_value_usd=shares,
                    sync_generation=1,
                    as_of=AS_OF,
                )
            )
            basis = Decimal(2 if ticker == "VB" else 1)
            session.add_all(
                CurrentTaxLot(
                    account_id=1,
                    security_id=security.id,
                    broker_lot_id=f"{ticker}-{index}",
                    acquired_date=AS_OF.date() - timedelta(days=400),
                    shares=quantity,
                    adjusted_unit_basis_usd=basis,
                    broker_total_cost_usd=basis * quantity,
                    source="FAKE",
                    as_of=AS_OF,
                    sync_generation=1,
                )
                for index, quantity in enumerate(lots)
            )


def _publish_ivv(sessions: sessionmaker[Session], path: Path, as_of: datetime, ticker: str) -> None:
    path.write_text(
        f"ticker,as_of_date,dimension,exposure_key,weight\nIVV,{as_of.date()},security,{ticker},1\n",
        encoding="utf-8",
    )
    refresh_exposure_cache(sessions, [LocalCsvExposureConfig("IVV", path)], clock=lambda: as_of)


@pytest.mark.parametrize(
    ("mode", "cap", "orders"), [("orders_20", 20, 20), ("full_portfolio", None, 21)]
)
def test_real_mode_round_trips_frozen_review_and_exports(
    app_factory: AppFactory,
    tmp_path: Path,
    mode: OptimizerMode,
    cap: int | None,
    orders: int,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'roundtrip.sqlite3'}"
    app = app_factory(
        database_url=database_url,
        seed_policy=True,
        phase_c_worker=optimize_worker,
    )
    runtime = app.state.runtime
    sessions: sessionmaker[Session] = runtime.session_factory
    weights = tmp_path / "weights.csv"
    try:
        _seed_book(sessions)
        _publish_ivv(sessions, weights, AS_OF, "S00")
        with TestClient(app, base_url="http://localhost") as client:
            activate_test_policy(client, candidate_ticker="ITOT", allocation_targets=("100", "0"))
            policy = policy_payload(client)
            policy["settings"].update(
                stock_exit="full", gain_budget_usd="0", max_incremental_tax_cost_usd="0"
            )
            for sleeve in policy["sleeves"]:
                sleeve["drift_band_pp"] = "0"
            revision = save_policy(client, policy)
            accepted = client.post(
                RUNS,
                json={
                    "request_id": str(uuid4()),
                    "mode": mode,
                    "proposed_trade_date": str(AS_OF.date()),
                },
            )
            basket = confirmed_basket(client, accepted).json()
            run_path = f"{RUNS}/{basket['run_id']}"
            guard = {"basket_revision": basket["basket_revision"]}
            assert basket["batch_settings"] == {"mode": mode, "order_limit": cap}
            assert basket["mode"] == mode
            assert basket["policy_revision_id"] == revision
            assert basket["source_generation"] == 1
            assert basket["source_checksum"]
            assert basket["input_fingerprint"]
            assert basket["proposed_trade_date"] == str(AS_OF.date())
            assert basket["constraints_satisfied"] is True
            assert basket["actionable"] is False
            sells = [leg for leg in basket["consolidated_legs"] if leg["side"] == "SELL"]
            (buy,) = [leg for leg in basket["consolidated_legs"] if leg["side"] == "BUY"]
            assert basket["orders_count"] == len(sells) + 1 == orders
            assert (
                basket["lots_sold_count"]
                == sum(len(leg["selected_lots"]) for leg in sells)
                == orders
            )
            large_sell = next(leg for leg in sells if leg["ticker"] == "S00")
            assert [Decimal(lot["shares"]) for lot in large_sell["selected_lots"]] == [
                Decimal("14.25"),
                Decimal("15.75"),
            ]
            assert not any(leg["ticker"] == "VB" for leg in sells)
            assert buy["ticker"] == "ITOT"
            assert set(buy["dependencies"]) == {leg["leg_id"] for leg in sells}
            assert Decimal(buy["shares"]) % Decimal("0.01") == 0
            metrics = basket["optimizer_metrics"]
            assert metrics["comparisons"]["funded_no_gain"] == "validated"
            assert metrics["allocation_review"]["funded_no_gain"]["orders"] == orders
            assert metrics["exposure_publications"] == [
                {
                    "ticker": "IVV",
                    "provider": "manual_csv",
                    "as_of_date": str(AS_OF.date()),
                    "publication_revision": 1,
                }
            ]

            newer = AS_OF + timedelta(days=1)
            with sessions.begin() as session:
                # Publish different synthetic marks and their timestamp in the same transaction.
                session.execute(update(CurrentQuote).values(last_usd=Decimal(2), as_of=newer))
                session.execute(update(SyncState).values(prices_updated_at=newer))
            _publish_ivv(sessions, weights, newer, "S19")
            policy["sleeves"][0]["display_name"] = "New equity label"
            assert save_policy(client, policy) != revision

        reader = app_factory(database_url=database_url)
        with TestClient(reader, base_url="http://localhost") as client:
            assert (
                client.get("/api/v1/optimizer/operations/active").json()["starts_available"]
                is False
            )
            assert client.get(f"{run_path}/recommendations", params=guard).json() == basket
            exported = client.get(f"{run_path}/export", params=guard).json()
            assert exported["run"] == basket
            csv_response = client.get(f"{run_path}/export", params={**guard, "format": "csv"})
            assert csv_response.is_success
            header, *rows = list(csv.DictReader(io.StringIO(csv_response.text)))
            assert header["prices_updated_at"] == basket["prices_updated_at"]
            assert json.loads(header["batch_settings_json"]) == basket["batch_settings"]
            assert json.loads(header["optimizer_metrics_json"]) == metrics
            assert (
                json.loads(header["frozen_display_context_json"])
                == basket["frozen_display_context"]
            )
            assert int(header["orders_count"]) == orders
            (csv_buy,) = [row for row in rows if row["side"] == "BUY"]
            assert json.loads(csv_buy["dependencies"]) == buy["dependencies"]
            assert csv_buy["estimated_notional_usd"] == buy["estimated_notional_usd"]
    finally:
        runtime.engine.dispose()
