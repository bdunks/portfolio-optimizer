from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from app.broker.fake import FakeBroker
from app.db.models import (
    ExposureCacheState,
    ExposureDimensionCoverage,
    PolicyRevision,
    Security,
    SecurityExposure,
)
from app.domain.decimal_math import exact_sum
from app.domain.portfolio_accounting import ConsolidatedLeg, LotAllocation
from app.main import create_app
from app.optimizer.validation import validate_candidate
from app.schemas import BrokerSnapshot, ExposureInput
from app.services.financial_input_loader import load_financial_inputs
from tests.test_foundation import _draft_payload

pytest_plugins = ("test_foundation",)

TRADE_DATE = date(2026, 11, 15)
SOURCE_AS_OF = datetime(2026, 11, 15, 20, 0, tzinfo=UTC)


def _sector_snapshot() -> BrokerSnapshot:
    template = FakeBroker.demo_snapshot()
    aapl_position = next(position for position in template.positions if position.ticker == "AAPL")
    aapl_lot = next(lot for lot in template.lots if lot.ticker == "AAPL")
    aapl_quote = next(quote for quote in template.quotes if quote.ticker == "AAPL")
    vti_quote = next(quote for quote in template.quotes if quote.ticker == "VTI")
    old_purchase = next(
        transaction for transaction in template.transactions if transaction.ticker == "AAPL"
    )

    return template.model_copy(
        update={
            "as_of": SOURCE_AS_OF,
            "coverage": template.coverage.model_copy(
                update={
                    "lookthrough": True,
                    "transaction_history_start_date": date(2025, 9, 1),
                    "transaction_history_end_date": SOURCE_AS_OF.date(),
                }
            ),
            "exposures": [
                ExposureInput(
                    ticker="AAPL",
                    dimension="sector",
                    exposure_key="Technology",
                    weight=Decimal(1),
                    provider="manual_csv",
                    as_of_date=SOURCE_AS_OF.date(),
                ),
                ExposureInput(
                    ticker="VTI",
                    dimension="security",
                    exposure_key="US_MARKET",
                    weight=Decimal(1),
                    provider="manual_csv",
                    as_of_date=SOURCE_AS_OF.date(),
                ),
                ExposureInput(
                    ticker="VTI",
                    dimension="sector",
                    exposure_key="Technology",
                    weight=Decimal("0.50"),
                    provider="manual_csv",
                    as_of_date=SOURCE_AS_OF.date(),
                ),
                ExposureInput(
                    ticker="VTI",
                    dimension="sector",
                    exposure_key="Healthcare",
                    weight=Decimal("0.50"),
                    provider="manual_csv",
                    as_of_date=SOURCE_AS_OF.date(),
                ),
                ExposureInput(
                    ticker="BADETF",
                    dimension="security",
                    exposure_key="ENERGY_INDEX",
                    weight=Decimal(1),
                    provider="manual_csv",
                    as_of_date=SOURCE_AS_OF.date(),
                ),
                ExposureInput(
                    ticker="BADETF",
                    dimension="sector",
                    exposure_key="Energy",
                    weight=Decimal(1),
                    provider="manual_csv",
                    as_of_date=SOURCE_AS_OF.date(),
                ),
            ],
            "cash_usd": Decimal(0),
            "settled_buying_power_usd": Decimal(0),
            "positions": [
                aapl_position.model_copy(
                    update={
                        "shares": Decimal(10),
                        "market_value_usd": Decimal(1000),
                        "as_of": SOURCE_AS_OF,
                    }
                )
            ],
            "lots": [
                aapl_lot.model_copy(
                    update={
                        "broker_lot_id": "AAPL-LOSS-1",
                        "acquired_date": date(2025, 9, 1),
                        "shares": Decimal(10),
                        "available_shares": Decimal(10),
                        "adjusted_unit_basis_usd": Decimal(120),
                        "as_of": SOURCE_AS_OF,
                    }
                )
            ],
            "quotes": [
                aapl_quote.model_copy(
                    update={
                        "bid_usd": Decimal(100),
                        "ask_usd": Decimal(100),
                        "last_usd": Decimal(100),
                        "as_of": SOURCE_AS_OF,
                    }
                ),
                vti_quote.model_copy(
                    update={
                        "bid_usd": Decimal(100),
                        "ask_usd": Decimal(100),
                        "last_usd": Decimal(100),
                        "as_of": SOURCE_AS_OF,
                    }
                ),
                vti_quote.model_copy(
                    update={
                        "ticker": "BADETF",
                        "bid_usd": Decimal(100),
                        "ask_usd": Decimal(100),
                        "last_usd": Decimal(100),
                        "as_of": SOURCE_AS_OF,
                    }
                ),
            ],
            "transactions": [
                old_purchase.model_copy(
                    update={
                        "broker_transaction_key": "SECTOR-AAPL-OLD",
                        "transaction_time": datetime(2025, 9, 1, 15, 0, tzinfo=UTC),
                        "trade_date": date(2025, 9, 1),
                        "shares": Decimal(10),
                        "amount_usd": Decimal(1200),
                        "broker_lot_id": "AAPL-LOSS-1",
                    }
                )
            ],
        }
    )


def _activate_sector_policy(client: TestClient, *, max_sector_drift_pp: str | None) -> str:
    active = client.get("/api/v1/policy").json()["active"]
    assert active is not None
    settings = dict(active["settings"])
    settings.update(
        {
            "short_term_tax_rate": "0.30",
            "long_term_tax_rate": "0.15",
            "min_tlh_loss_pct": "0",
            "min_tlh_loss_usd": "0",
            "gain_budget_usd": "0",
            "max_sell_tickers_per_batch": 1,
            "max_sell_lots_per_batch": 1,
            "max_total_orders_per_batch": 3,
            "max_batch_turnover_pct": "100",
            "max_sector_drift_pp": max_sector_drift_pp,
            "objective_band_weight": "1",
            "objective_allocation_weight": "1",
            "objective_tax_weight": "1",
            "objective_cleanup_weight": "0",
        }
    )
    draft = client.post(
        "/api/v1/policy/drafts",
        json={
            "source_revision_id": active["id"],
            "settings": settings,
            "sleeves": [
                {
                    "sleeve_key": "equity",
                    "display_name": "US Equities",
                    "sort_order": 0,
                    "parent_sleeve_key": None,
                    "target_pct": "100",
                    "drift_band_pp": "0",
                    "is_direct_index_container": True,
                    "is_direct_index_sleeve": False,
                    "is_transition_destination": False,
                    "is_cash_sleeve": False,
                    "enabled": True,
                },
                {
                    "sleeve_key": "cash",
                    "display_name": "Cash",
                    "sort_order": 1,
                    "parent_sleeve_key": None,
                    "target_pct": "0",
                    "drift_band_pp": "0",
                    "is_direct_index_container": False,
                    "is_direct_index_sleeve": False,
                    "is_transition_destination": False,
                    "is_cash_sleeve": True,
                    "enabled": True,
                },
            ],
            "allowed_securities": [
                {
                    "ticker": "BADETF",
                    "sleeve_key": "equity",
                    "sub_sleeve_key": None,
                    "priority": 1,
                    "enabled": True,
                },
                {
                    "ticker": "VTI",
                    "sleeve_key": "equity",
                    "sub_sleeve_key": None,
                    "priority": 2,
                    "enabled": True,
                },
            ],
            "overrides": [],
            "reassignments": {"direct_indexing": "equity"},
        },
    )
    assert draft.status_code == 201, draft.text
    revision_id = draft.json()["id"]
    activated = client.post(f"/api/v1/policy/{revision_id}/activate")
    assert activated.status_code == 200, activated.text
    return revision_id


def _seed_cached_itot_sectors(app: FastAPI) -> None:
    with app.state.session_factory.begin() as session:
        itot = session.scalar(select(Security).where(Security.ticker == "ITOT"))
        if itot is None:
            itot = Security(ticker="ITOT", asset_type="ETF", is_completion_etf=False, tradable=True)
            session.add(itot)
            session.flush()
        session.add_all(
            [
                SecurityExposure(
                    security_id=itot.id,
                    dimension="sector",
                    exposure_key="Technology",
                    weight=Decimal("0.60"),
                    provider="ishares",
                    as_of_date=TRADE_DATE,
                ),
                SecurityExposure(
                    security_id=itot.id,
                    dimension="sector",
                    exposure_key="Healthcare",
                    weight=Decimal("0.40"),
                    provider="ishares",
                    as_of_date=TRADE_DATE,
                ),
                ExposureCacheState(
                    ticker="ITOT",
                    provider="ishares",
                    as_of_date=TRADE_DATE,
                    cached_at=SOURCE_AS_OF,
                    publication_revision=1,
                    last_attempted_at=SOURCE_AS_OF,
                    last_attempt_provider="ishares",
                    last_attempt_status="success",
                ),
                ExposureDimensionCoverage(
                    ticker="ITOT",
                    dimension="sector",
                    covered_weight=Decimal(1),
                    complete=True,
                    observed_item_count=2,
                    scope_item_count=2,
                    provider_universe_verified=False,
                ),
            ]
        )


def test_policy_sector_band_table_and_dto_field_are_removed(
    seeded_client: tuple[FastAPI, TestClient],
) -> None:
    app, client = seeded_client
    assert not inspect(app.state.engine).has_table("policy_sector_band")
    active = client.get("/api/v1/policy").json()["active"]
    assert active is not None
    assert "sector_bands" not in active
    assert active["settings"]["max_sector_drift_pp"] is None


@pytest.mark.parametrize("valid_pp", [None, "0", "4.25", "100"])
def test_max_sector_drift_pp_valid_values_persist_and_activate(
    seeded_client: tuple[FastAPI, TestClient],
    valid_pp: str | None,
) -> None:
    app, client = seeded_client
    active = client.get("/api/v1/policy").json()["active"]
    assert active is not None
    original_id = active["id"]

    payload = _draft_payload(client)
    payload["settings"]["max_sector_drift_pp"] = valid_pp
    draft = client.post("/api/v1/policy/drafts", json=payload)
    assert draft.status_code == 201, draft.text
    assert draft.json()["activation_errors"] == []
    assert draft.json()["settings"]["max_sector_drift_pp"] == valid_pp

    activated = client.post(f"/api/v1/policy/{draft.json()['id']}/activate")
    assert activated.status_code == 200, activated.text
    assert activated.json()["settings"]["max_sector_drift_pp"] == valid_pp

    with app.state.session_factory() as session:
        prior = session.get(PolicyRevision, original_id)
        current = session.get(PolicyRevision, draft.json()["id"])
        assert prior is not None
        assert current is not None
        assert prior.max_sector_drift_pp is None
        expected = Decimal(valid_pp) if valid_pp is not None else None
        assert current.max_sector_drift_pp == expected


@pytest.mark.parametrize("out_of_range", ["-0.01", "100.01"])
def test_max_sector_drift_pp_out_of_range_blocks_activation(
    seeded_client: tuple[FastAPI, TestClient],
    out_of_range: str,
) -> None:
    _, client = seeded_client
    payload = _draft_payload(client)
    payload["settings"]["max_sector_drift_pp"] = out_of_range
    draft = client.post("/api/v1/policy/drafts", json=payload)
    assert draft.status_code == 201, draft.text
    assert any(
        error["code"] == "invalid_max_sector_drift_pp"
        for error in draft.json()["activation_errors"]
    )
    blocked = client.post(f"/api/v1/policy/{draft.json()['id']}/activate")
    assert blocked.status_code == 422
    assert blocked.json()["code"] == "policy_invalid"


@pytest.mark.parametrize("nonfinite", ["NaN", "Infinity", "-Infinity"])
def test_max_sector_drift_pp_rejects_nonfinite_decimals(
    seeded_client: tuple[FastAPI, TestClient],
    nonfinite: str,
) -> None:
    _, client = seeded_client
    payload = _draft_payload(client)
    payload["settings"]["max_sector_drift_pp"] = nonfinite
    rejected = client.post("/api/v1/policy/drafts", json=payload)
    assert rejected.status_code == 422


def test_max_sector_drift_pp_null_disables_and_non_null_enforces_cached_itot_end_to_end(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "itot-sector-drift.sqlite3"
    app = create_app(
        database_url=f"sqlite:///{database_path}",
        broker=FakeBroker(_sector_snapshot()),
        seed_demo_data=True,
    )
    with TestClient(app, base_url="http://localhost") as client:
        assert not inspect(app.state.engine).has_table("policy_sector_band")

        # Null disables sector drift checks even when ITOT sector exposure is absent.
        _activate_sector_policy(client, max_sector_drift_pp=None)
        disabled_run = client.post(
            "/api/v1/optimizer/runs",
            json={"mode": "real_optimizer", "proposed_trade_date": TRADE_DATE.isoformat()},
        )
        assert disabled_run.status_code == 201, disabled_run.text
        assert disabled_run.json()["status"] == "complete"
        assert disabled_run.json()["orders_count"] >= 2
        assert any(
            leg["side"] == "BUY" and leg["ticker"] == "BADETF"
            for leg in disabled_run.json()["consolidated_legs"]
        )

        # Non-null fails closed when cached ITOT sector exposure is missing.
        _activate_sector_policy(client, max_sector_drift_pp="5")
        missing_itot_run = client.post(
            "/api/v1/optimizer/runs",
            json={"mode": "real_optimizer", "proposed_trade_date": TRADE_DATE.isoformat()},
        )
        assert missing_itot_run.status_code == 201, missing_itot_run.text
        missing_body = missing_itot_run.json()
        assert missing_body["status"] == "infeasible"
        assert missing_body["orders_count"] == 0
        assert "itot_sector_exposure_unavailable" in missing_body["warnings"]

        # Seed cached ITOT sector exposures (60% Technology, 40% Healthcare).
        _seed_cached_itot_sectors(app)

        # Direct validate_candidate rejects BADETF (100% Energy) for worsening sector drift,
        # while accepting VTI (50% Tech / 50% Healthcare) which moves toward ITOT targets.
        with app.state.session_factory() as session:
            from app.db.models import Account, SyncState

            account = session.get(Account, 1)
            sync_state = session.get(SyncState, 1)
            policy = session.scalar(select(PolicyRevision).where(PolicyRevision.status == "ACTIVE"))
            assert account is not None
            assert sync_state is not None
            assert policy is not None
            inputs = load_financial_inputs(session, account, sync_state, policy, TRADE_DATE)
            assert exact_sum(
                row.weight for row in inputs.exposures if row.ticker == "ITOT"
            ) == Decimal(1)

        sell_aapl = ConsolidatedLeg(
            "sell:AAPL",
            "SELL",
            "AAPL",
            Decimal(2),
            Decimal(100),
            (LotAllocation("AAPL-LOSS-1", Decimal(2)),),
            (),
            0,
            ("sale:AAPL",),
        )
        buy_bad = ConsolidatedLeg(
            "buy:BADETF",
            "BUY",
            "BADETF",
            Decimal(2),
            Decimal(100),
            (),
            ("sell:AAPL",),
            1,
            ("sale:AAPL",),
        )
        buy_vti = ConsolidatedLeg(
            "buy:VTI",
            "BUY",
            "VTI",
            Decimal(2),
            Decimal(100),
            (),
            ("sell:AAPL",),
            1,
            ("sale:AAPL",),
        )
        bad_validation = validate_candidate(inputs, (sell_aapl, buy_bad))
        assert not bad_validation.accepted
        assert "sector_drift_worsened:Energy" in bad_validation.reasons

        good_validation = validate_candidate(inputs, (sell_aapl, buy_vti))
        assert good_validation.accepted, good_validation.reasons

        enforced_run = client.post(
            "/api/v1/optimizer/runs",
            json={"mode": "real_optimizer", "proposed_trade_date": TRADE_DATE.isoformat()},
        )
        assert enforced_run.status_code == 201, enforced_run.text
        enforced_body = enforced_run.json()
        assert enforced_body["status"] == "complete", enforced_body["optimizer_metrics"]
        assert enforced_body["constraints_satisfied"] is True
        buys = [leg for leg in enforced_body["consolidated_legs"] if leg["side"] == "BUY"]
        assert [leg["ticker"] for leg in buys] == ["VTI"]
