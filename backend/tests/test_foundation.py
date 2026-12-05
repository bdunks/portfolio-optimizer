from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal, localcontext
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.db.migrate import upgrade_database
from app.db.models import (
    Account,
    CurrentQuote,
    CurrentTaxLot,
    OptimizerRun,
    Policy,
    PolicySleeve,
    RecommendationGroup,
    RecommendationLeg,
    RecommendationSelectedLot,
    Security,
    SecurityExposure,
)
from app.db.session import create_database_engine, make_session_factory
from app.domain.decimal_math import exact_difference, exact_sum, whole_share_floor
from tests.test_support import AppFactory, PolicyPayloadBuilder


def test_fresh_upgrade_restart_and_no_order_tables(app_factory: AppFactory, tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'restart.sqlite3'}"
    for _ in range(2):
        app = app_factory(database_url=database_url, seed_policy=True)
        with TestClient(app, base_url="http://localhost") as client:
            assert client.get("/health").json()["schema_ready"] is True
            assert client.get("/api/v1/policy").json()["policy"] is not None
            tables = set(inspect(app.state.runtime.engine).get_table_names())
            assert not {"order_record", "order_fill"} & tables
        app.state.runtime.engine.dispose()


def test_policy_settings_are_typed_lossless_and_nested_api_shape_persists(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    app, client = seeded_client
    payload = policy_payload_builder(client)
    settings = payload["settings"]
    assert isinstance(settings, dict)
    settings.update(
        {
            "short_term_tax_rate": "0.35500000000000000000000000000001",
            "long_term_tax_rate": "0.15500000000000000000000000000001",
            "st_loss_carryforward_usd": "123.123456789012345678901234567890123",
            "ytd_realized_st_usd": "42.5",
            "target_retained_net_loss_usd": "1234567890123456789012345678.123456789",
            "min_tlh_loss_pct": "2.2500000000000000000000000001",
            "min_tlh_loss_usd": "125.50",
            "gain_budget_usd": "250.50",
            "max_sell_tickers_per_batch": 3,
            "max_sell_lots_per_batch": 7,
            "max_total_orders_per_batch": 5,
            "objective_band_weight": "1.2500000000000000000000000000001",
            "objective_allocation_weight": "0.50",
            "objective_tax_weight": "0.75",
            "objective_cleanup_weight": "2.0",
        }
    )
    response = client.put("/api/v1/policy", json=payload)
    assert response.status_code == 200, response.text
    revision = response.json()["policy"]
    assert revision["settings"]["short_term_tax_rate"] == settings["short_term_tax_rate"]
    assert (
        revision["settings"]["target_retained_net_loss_usd"]
        == settings["target_retained_net_loss_usd"]
    )
    assert revision["settings"]["min_tlh_loss_pct"] == settings["min_tlh_loss_pct"]
    assert revision["settings"]["min_tlh_loss_usd"] == settings["min_tlh_loss_usd"]
    assert revision["settings"]["gain_budget_usd"] == "250.50"
    assert revision["settings"]["max_sell_lots_per_batch"] == 7
    assert revision["settings"]["objective_band_weight"] == settings["objective_band_weight"]
    assert (
        revision["settings"]["objective_allocation_weight"]
        == settings["objective_allocation_weight"]
    )
    assert "sector_bands" not in revision
    with app.state.runtime.session_factory() as session:
        persisted = session.get(Policy, 1)
        assert persisted is not None
        assert isinstance(settings["target_retained_net_loss_usd"], str)
        assert isinstance(settings["st_loss_carryforward_usd"], str)
        assert isinstance(settings["min_tlh_loss_pct"], str)
        assert isinstance(settings["objective_band_weight"], str)
        assert persisted.target_retained_net_loss_usd == Decimal(
            settings["target_retained_net_loss_usd"]
        )
        assert persisted.st_loss_carryforward_usd == Decimal(settings["st_loss_carryforward_usd"])
        assert persisted.min_tlh_loss_pct == Decimal(settings["min_tlh_loss_pct"])
        assert persisted.min_tlh_loss_usd == Decimal("125.50")
        assert persisted.gain_budget_usd == Decimal("250.50")
        assert persisted.max_sell_lots_per_batch == 7
        assert persisted.objective_band_weight == Decimal(settings["objective_band_weight"])
        assert persisted.objective_allocation_weight == Decimal("0.50")


def test_negative_and_null_core_objective_parameters_are_rejected(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    _, client = seeded_client
    payload = policy_payload_builder(client)
    payload["settings"]["objective_tax_weight"] = "-0.01"
    response = client.put("/api/v1/policy", json=payload)
    assert response.status_code == 422

    for weight_name in (
        "objective_band_weight",
        "objective_allocation_weight",
        "objective_tax_weight",
        "objective_cleanup_weight",
    ):
        null_payload = policy_payload_builder(client)
        null_payload["settings"][weight_name] = None
        null_response = client.put("/api/v1/policy", json=null_payload)
        assert null_response.status_code == 422


def test_flat_top_level_targets_and_us_etf_target_are_exact_decimal(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    _, client = seeded_client
    payload = policy_payload_builder(client)
    sleeves = payload["sleeves"]
    assert isinstance(sleeves, list)
    by_key = {sleeve["sleeve_key"]: sleeve for sleeve in sleeves}
    by_key["us_equities"]["target_pct"] = "60.0000000000000000000000000000001"
    by_key["international"]["target_pct"] = "29.9999999999999999999999999999999"
    by_key["cash"]["target_pct"] = "10"
    payload["settings"]["us_etf_target_pct"] = "12.3456789012345678901234567890123"

    saved = client.put("/api/v1/policy", json=payload)
    assert saved.status_code == 200, saved.text
    revision = saved.json()["policy"]
    assert revision["settings"]["us_etf_target_pct"] == payload["settings"]["us_etf_target_pct"]
    assert Decimal(revision["settings"]["us_etf_target_pct"]) == Decimal(
        "12.3456789012345678901234567890123"
    )
    assert sum((Decimal(row["target_pct"]) for row in revision["sleeves"]), Decimal(0)) == Decimal(
        100
    )


def test_exact_difference_does_not_round_unary_negation() -> None:
    left = Decimal(1)
    right = Decimal("0.123456789012345678901234567890123456789")
    assert exact_difference(left, right) == Decimal("0.876543210987654321098765432109876543211")


def test_whole_share_floor_respects_exact_integer_boundary() -> None:
    with localcontext() as context:
        context.prec = 3
        assert whole_share_floor(
            Decimal("400.0000000000000000000000000001"),
            Decimal("200.0000000000000000000000000001"),
        ) == Decimal(1)
        assert whole_share_floor(
            Decimal("400.0000000000000000000000000002"),
            Decimal("200.0000000000000000000000000001"),
        ) == Decimal(2)


@pytest.mark.parametrize("special_value", ["NaN", "sNaN", "Infinity", "-Infinity"])
def test_exact_sum_rejects_nonfinite_decimal_values(special_value: str) -> None:
    with pytest.raises(TypeError, match="Decimal exponent must be an integer"):
        exact_sum([Decimal(special_value)])


def test_exact_sum_preserves_empty_and_finite_sum_behavior() -> None:
    assert exact_sum(list[Decimal]()) == Decimal(0)
    assert exact_sum([Decimal("1.25"), Decimal("2.75")]) == Decimal(4)


def test_orm_persistence_rejects_invalid_decimal_and_enum_values(tmp_path: Path) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'checks.sqlite3'}")
    upgrade_database(engine)
    factory: sessionmaker[Session] = make_session_factory(engine)
    timestamp = datetime(2026, 11, 5, 20, tzinfo=UTC)
    with factory.begin() as session:
        session.add(
            Account(
                id=1,
                broker_account_id_key="acct",
                display_name="Test",
                account_type="BROKERAGE",
                cash_usd=Decimal(0),
                settled_buying_power_usd=Decimal(0),
                source="TEST",
                as_of=timestamp,
            )
        )
        security = Security(ticker="ABC", asset_type="EQUITY")
        revision = Policy(id=1, saved_at=timestamp)
        session.add_all([security, revision])
        session.flush()
        sleeve = PolicySleeve(
            policy_id=revision.id,
            sleeve_key="equities",
            display_name="Equities",
            sort_order=0,
            target_pct=Decimal(100),
            drift_band_pp=Decimal(5),
        )
        session.add(sleeve)
        run = OptimizerRun(
            id="run",
            policy_revision_id=revision.save_token,
            source_generation=1,
            as_of=timestamp,
            status="COMPLETE",
        )
        session.add(run)
        group = RecommendationGroup(
            id="group",
            run_id=run.id,
            rank=1,
            group_type="SELL",
            rationale="test",
        )
        session.add(group)
        leg = RecommendationLeg(
            id="leg",
            group_id=group.id,
            account_id=1,
            security_id=security.id,
            side="SELL",
            shares=Decimal(1),
            estimated_unit_price_usd=Decimal(10),
            net_st_realized_usd=Decimal(0),
            net_lt_realized_usd=Decimal(0),
            sequence=1,
        )
        session.add(leg)

    def assert_rejected(record: object) -> None:
        with pytest.raises(IntegrityError), factory.begin() as session:
            session.add(record)

    lot_values = {
        "account_id": 1,
        "broker_lot_id": "lot",
        "security_id": 1,
        "acquired_date": date(2025, 1, 1),
        "shares": Decimal(1),
        "available_shares": Decimal(-1),
        "adjusted_unit_basis_usd": Decimal(1),
        "source": "TEST",
        "as_of": timestamp,
        "sync_generation": 1,
    }
    assert_rejected(CurrentTaxLot(**lot_values))
    assert_rejected(
        CurrentTaxLot(
            **{
                **lot_values,
                "broker_lot_id": "zero-lot",
                "shares": Decimal(0),
                "available_shares": Decimal(0),
            }
        )
    )

    for field in ("bid_usd", "ask_usd", "last_usd"):
        assert_rejected(
            CurrentQuote(
                security_id=1,
                source="TEST",
                as_of=timestamp,
                **{field: Decimal(0)},
            )
        )
    assert_rejected(
        SecurityExposure(
            security_id=1,
            dimension="sector",
            exposure_key="technology",
            weight=Decimal(1),
            provider="unknown",
            as_of_date=date(2026, 11, 5),
        )
    )
    selected_lot = {
        "leg_id": "leg",
        "broker_lot_id": "selected-lot",
        "shares": Decimal(1),
        "acquired_date": date(2025, 1, 1),
        "adjusted_basis_usd": Decimal(1),
        "st_lt_term": "XX",
        "realized_pl_usd": Decimal(0),
    }
    assert_rejected(RecommendationSelectedLot(**selected_lot))
    assert_rejected(
        RecommendationSelectedLot(
            **{
                **selected_lot,
                "broker_lot_id": "zero-selected-lot",
                "shares": Decimal(0),
                "st_lt_term": "ST",
            }
        )
    )
    engine.dispose()
