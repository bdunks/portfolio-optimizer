from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.broker.fake import FakeBroker
from app.db.migrate import upgrade_database
from app.db.models import (
    Account,
    BrokerTransaction,
    CurrentQuote,
    CurrentTaxLot,
    OptimizerRun,
    PolicyRevision,
    PolicySleeve,
    RecommendationGroup,
    RecommendationLeg,
    RecommendationSelectedLot,
    Security,
    SecurityExposure,
)
from app.db.session import create_database_engine, make_session_factory
from app.domain.allocation import SecurityIdentity, SleeveAssignment, resolve_holding
from app.domain.decimal_math import exact_difference, exact_sum, whole_share_floor
from app.services.financial_input_loader import load_allocation_policy
from tests.test_support import AppFactory, PolicyPayloadBuilder, activate_policy, open_test_app


def test_fresh_upgrade_reupgrade_restart_demo_and_no_order_tables(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    database_url = f"sqlite:///{tmp_path / 'restart.sqlite3'}"
    observed_generation = 0
    for _ in range(2):
        app = app_factory(database_url=database_url, seed_demo_data=True)
        with TestClient(app, base_url="http://localhost") as client:
            assert client.get("/health").json()["schema_ready"] is True
            portfolio = client.get("/api/v1/portfolio").json()
            assert portfolio["status"] == "ready"
            assert portfolio["demo"] is True
            observed_generation = portfolio["sync"]["generation"]
            assert client.get("/api/v1/lots").json()["total"] == 2
            assert client.get("/api/v1/policy").json()["active"]["status"] == "ACTIVE"

            assert (
                client.get("/api/v1/policy").json()["active"]["settings"]["gain_budget_usd"] == "0"
            )
            tables = set(inspect(app.state.engine).get_table_names())
            assert not {"order_record", "order_fill"} & tables
    assert observed_generation == 1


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
            "max_sector_drift_pp": "4.5",
            "objective_band_weight": "1.2500000000000000000000000000001",
            "objective_allocation_weight": "0.50",
            "objective_tax_weight": "0.75",
            "objective_cleanup_weight": "2.0",
        }
    )
    response = client.post("/api/v1/policy/drafts", json=payload)
    assert response.status_code == 201, response.text
    revision = response.json()
    assert revision["settings"]["short_term_tax_rate"] == settings["short_term_tax_rate"]
    assert (
        revision["settings"]["target_retained_net_loss_usd"]
        == settings["target_retained_net_loss_usd"]
    )
    assert revision["settings"]["min_tlh_loss_pct"] == settings["min_tlh_loss_pct"]
    assert revision["settings"]["min_tlh_loss_usd"] == settings["min_tlh_loss_usd"]
    assert revision["settings"]["gain_budget_usd"] == "250.50"
    assert revision["settings"]["max_sector_drift_pp"] == "4.5"
    assert revision["settings"]["max_sell_lots_per_batch"] == 7
    assert revision["settings"]["objective_band_weight"] == settings["objective_band_weight"]
    assert (
        revision["settings"]["objective_allocation_weight"]
        == settings["objective_allocation_weight"]
    )
    assert "sector_bands" not in revision
    with app.state.session_factory() as session:
        persisted = session.get(PolicyRevision, revision["id"])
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
        assert persisted.max_sector_drift_pp == Decimal("4.5")
        assert persisted.max_sell_lots_per_batch == 7
        assert persisted.objective_band_weight == Decimal(settings["objective_band_weight"])
        assert persisted.objective_allocation_weight == Decimal("0.50")

    defaults_payload = policy_payload_builder(client)
    defaults_payload["settings"] = {}
    defaults_response = client.post("/api/v1/policy/drafts", json=defaults_payload)
    assert defaults_response.status_code == 201, defaults_response.text
    defaults = defaults_response.json()["settings"]
    assert defaults["target_retained_net_loss_usd"] == "3000"
    assert defaults["min_tlh_loss_pct"] == "3.0"
    assert defaults["min_tlh_loss_usd"] == "100.00"
    assert defaults["max_sector_drift_pp"] is None
    assert defaults["max_sell_tickers_per_batch"] == 10
    assert defaults["max_sell_lots_per_batch"] == 20
    assert defaults["max_total_orders_per_batch"] == 12
    assert all(
        defaults[name] == "1.0"
        for name in (
            "objective_band_weight",
            "objective_allocation_weight",
            "objective_tax_weight",
            "objective_cleanup_weight",
        )
    )


def test_negative_and_null_core_objective_parameters_are_rejected(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    _, client = seeded_client
    payload = policy_payload_builder(client)
    payload["settings"]["objective_tax_weight"] = "-0.01"
    response = client.post("/api/v1/policy/drafts", json=payload)
    assert response.status_code == 422

    for weight_name in (
        "objective_band_weight",
        "objective_allocation_weight",
        "objective_tax_weight",
        "objective_cleanup_weight",
    ):
        null_payload = policy_payload_builder(client)
        null_payload["settings"][weight_name] = None
        null_response = client.post("/api/v1/policy/drafts", json=null_payload)
        assert null_response.status_code == 422


def test_policy_tlh_sector_objective_sum_and_ytd_validation(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    app, client = seeded_client
    from app.services.policy import validate_policy_revision

    # Nonzero YTD realized values activate cleanly without legacy YTD provenance fields.
    ytd_payload = policy_payload_builder(client)
    ytd_payload["settings"]["ytd_realized_st_usd"] = "250.00"
    ytd_payload["settings"]["ytd_realized_lt_usd"] = "-100.00"
    ytd_payload["settings"]["min_tlh_loss_pct"] = "0"
    ytd_payload["settings"]["min_tlh_loss_usd"] = "0"
    ytd_payload["settings"]["max_sector_drift_pp"] = "0"
    ytd_payload["settings"]["objective_band_weight"] = "0"
    ytd_payload["settings"]["objective_allocation_weight"] = "0"
    ytd_payload["settings"]["objective_tax_weight"] = "1"
    ytd_payload["settings"]["objective_cleanup_weight"] = "0"
    ytd_draft = client.post("/api/v1/policy/drafts", json=ytd_payload)
    assert ytd_draft.status_code == 201, ytd_draft.text
    assert ytd_draft.json()["activation_errors"] == []
    assert client.post(f"/api/v1/policy/{ytd_draft.json()['id']}/activate").status_code == 200

    for overrides, expected_code in (
        ({"min_tlh_loss_pct": "-0.01"}, "invalid_min_tlh_loss_pct"),
        ({"min_tlh_loss_pct": "100.01"}, "invalid_min_tlh_loss_pct"),
        ({"min_tlh_loss_usd": "-0.01"}, "invalid_min_tlh_loss_usd"),
        ({"max_sector_drift_pp": "-0.01"}, "invalid_max_sector_drift_pp"),
        ({"max_sector_drift_pp": "100.01"}, "invalid_max_sector_drift_pp"),
        (
            {
                "objective_band_weight": "0",
                "objective_allocation_weight": "0",
                "objective_tax_weight": "0",
                "objective_cleanup_weight": "0",
            },
            "invalid_objective_weight_sum",
        ),
    ):
        bad_payload = policy_payload_builder(client)
        bad_payload["settings"].update(overrides)
        bad_draft = client.post("/api/v1/policy/drafts", json=bad_payload)
        assert bad_draft.status_code == 201, bad_draft.text
        assert any(err["code"] == expected_code for err in bad_draft.json()["activation_errors"]), (
            overrides,
            bad_draft.json(),
        )
        blocked = client.post(f"/api/v1/policy/{bad_draft.json()['id']}/activate")
        assert blocked.status_code == 422
        assert blocked.json()["code"] == "policy_invalid"

    with app.state.session_factory() as session:
        revision = session.query(PolicyRevision).filter_by(status="ACTIVE").one()
        session.expunge(revision)
        revision.min_tlh_loss_pct = Decimal("NaN")
        revision.min_tlh_loss_usd = Decimal("Infinity")
        revision.max_sector_drift_pp = Decimal("-Infinity")
        revision.objective_band_weight = Decimal("NaN")
        nan_codes = {err["code"] for err in validate_policy_revision(session, revision)}
        assert {
            "invalid_min_tlh_loss_pct",
            "invalid_min_tlh_loss_usd",
            "invalid_max_sector_drift_pp",
            "invalid_objective_weight",
        } <= nan_codes


def test_exact_top_and_nested_sums_beyond_default_decimal_precision_activate(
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
    by_key["us_etf"]["target_pct"] = "0.0000000000000000000000000000001"
    by_key["direct_indexing"]["target_pct"] = "99.9999999999999999999999999999999"
    created = client.post("/api/v1/policy/drafts", json=payload)
    assert created.status_code == 201, created.text
    assert created.json()["activation_errors"] == []
    activated = client.post(f"/api/v1/policy/{created.json()['id']}/activate")
    assert activated.status_code == 200, activated.text
    assert activated.json()["status"] == "ACTIVE"


def test_invalid_draft_saves_but_cannot_activate(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    _, client = seeded_client
    payload = policy_payload_builder(client)
    cash = next(sleeve for sleeve in payload["sleeves"] if sleeve["sleeve_key"] == "cash")
    cash["target_pct"] = "9"
    saved = client.post("/api/v1/policy/drafts", json=payload)
    assert saved.status_code == 201
    assert any(
        error["code"] == "top_level_target_sum" for error in saved.json()["activation_errors"]
    )
    blocked = client.post(f"/api/v1/policy/{saved.json()['id']}/activate")
    assert blocked.status_code == 422
    assert blocked.json()["code"] == "policy_invalid"
    drafts = client.get("/api/v1/policy").json()["drafts"]
    assert any(revision["id"] == saved.json()["id"] for revision in drafts)


def test_transition_destination_policy_is_explicit_and_unconfigured_progress_is_nullable(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    _, client = seeded_client
    active = client.get("/api/v1/policy").json()["active"]
    assert active is not None
    destination = next(sleeve for sleeve in active["sleeves"] if sleeve["sleeve_key"] == "us_etf")
    assert destination["is_transition_destination"] is True

    payload = policy_payload_builder(client)
    for sleeve in payload["sleeves"]:
        sleeve["is_transition_destination"] = False
    saved = client.post("/api/v1/policy/drafts", json=payload)
    assert saved.status_code == 201, saved.text
    assert all(not sleeve["is_transition_destination"] for sleeve in saved.json()["sleeves"])
    activated = client.post(f"/api/v1/policy/{saved.json()['id']}/activate")
    assert activated.status_code == 200, activated.text

    transition = client.get("/api/v1/portfolio").json()["us_transition"]
    assert transition["transition_destination_sleeve_key"] is None
    assert transition["current"]["etf_progress_pct"] is None
    assert transition["proposed_basket"]["etf_progress_pct"] is None


@pytest.mark.parametrize(
    ("destination_keys", "expected_code"),
    [
        (("us_etf", "international"), "multiple_transition_destinations"),
        (("us_equities",), "transition_destination_outside_direct_index_container"),
        (("direct_indexing",), "transition_destination_overlaps_direct_index_branch"),
        (("international",), "transition_destination_outside_direct_index_container"),
    ],
)
def test_invalid_transition_destination_designations_are_rejected(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
    destination_keys: tuple[str, ...],
    expected_code: str,
) -> None:
    _, client = seeded_client
    payload = policy_payload_builder(client)
    for sleeve in payload["sleeves"]:
        sleeve["is_transition_destination"] = sleeve["sleeve_key"] in destination_keys

    saved = client.post("/api/v1/policy/drafts", json=payload)
    assert saved.status_code == 201, saved.text
    assert any(error["code"] == expected_code for error in saved.json()["activation_errors"])
    activated = client.post(f"/api/v1/policy/{saved.json()['id']}/activate")
    assert activated.status_code == 422
    assert activated.json()["code"] == "policy_invalid"


@pytest.mark.parametrize("remove_sleeve", [False, True])
def test_held_sleeve_disable_or_delete_requires_explicit_reassignment(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
    remove_sleeve: bool,
) -> None:
    _, client = seeded_client
    payload = policy_payload_builder(client)
    sleeves = payload["sleeves"]
    direct = next(sleeve for sleeve in sleeves if sleeve["sleeve_key"] == "direct_indexing")
    if remove_sleeve:
        sleeves.remove(direct)
    else:
        direct["enabled"] = False
    next(sleeve for sleeve in sleeves if sleeve["sleeve_key"] == "us_etf")["target_pct"] = "100"
    missing = client.post("/api/v1/policy/drafts", json=payload)
    assert missing.status_code == 422
    assert missing.json()["code"] == "reassignment_required"

    payload["reassignments"] = {"direct_indexing": "us_etf"}
    saved = client.post("/api/v1/policy/drafts", json=payload)
    assert saved.status_code == 201, saved.text
    moved_tickers = {item["ticker"] for item in saved.json()["overrides"]}
    assert {"AAPL", "VB"} <= moved_tickers


def test_default_direct_index_allowed_etf_and_override_precedence(
    seeded_client: tuple[FastAPI, TestClient],
    policy_payload_builder: PolicyPayloadBuilder,
) -> None:
    app, client = seeded_client
    with app.state.session_factory.begin() as session:
        active = session.query(PolicyRevision).filter_by(status="ACTIVE").one()
        aapl = session.query(Security).filter_by(ticker="AAPL").one()
        allocation = load_allocation_policy(session, active.id)

        def resolved(security: Security) -> SleeveAssignment | None:
            resolution = resolve_holding(
                allocation,
                SecurityIdentity(security.ticker, security.asset_type, security.is_completion_etf),
            )
            return resolution.assignment

        vb = session.query(Security).filter_by(ticker="VB").one()
        vti = session.query(Security).filter_by(ticker="VTI").one()
        vxf = Security(ticker="VXF", asset_type="ETF", is_completion_etf=True)
        session.add(vxf)
        session.flush()
        assert resolved(aapl) == SleeveAssignment("us_equities", "direct_indexing")
        assert resolved(vb) == SleeveAssignment("us_equities", "direct_indexing")
        assert resolved(vxf) == SleeveAssignment("us_equities", "direct_indexing")
        assert resolved(vti) == SleeveAssignment("us_equities", "us_etf")

    payload = policy_payload_builder(client)
    payload["overrides"] = [{"ticker": "VTI", "sleeve_key": "international"}]
    saved = client.post("/api/v1/policy/drafts", json=payload)
    assert saved.status_code == 201, saved.text
    with app.state.session_factory() as session:
        vti = session.query(Security).filter_by(ticker="VTI").one()
        allocation = load_allocation_policy(session, saved.json()["id"])
        resolution = resolve_holding(
            allocation, SecurityIdentity(vti.ticker, vti.asset_type, vti.is_completion_etf)
        )
        assert resolution.assignment == SleeveAssignment("international")


def test_sync_publication_is_atomic_for_failure_incomplete_and_duplicate_payloads(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    broker = FakeBroker()
    publication = {"fail": False}

    def fail_publication() -> None:
        if publication["fail"]:
            raise RuntimeError("injected publish failure")

    app = app_factory(
        database_url=f"sqlite:///{tmp_path / 'atomic.sqlite3'}",
        broker=broker,
        seed_demo_data=True,
        publication_hook=fail_publication,
    )
    with TestClient(app, base_url="http://localhost") as client:
        previous = client.get("/api/v1/portfolio").json()
        changed = broker.fetch_snapshot().model_copy(
            update={"cash_usd": Decimal("321.09"), "settled_buying_power_usd": Decimal("321.09")}
        )
        broker._snapshot = changed
        assert client.post("/api/v1/portfolio/sync").status_code == 200
        current = client.get("/api/v1/portfolio").json()
        assert current["sync"]["generation"] == previous["sync"]["generation"] + 1
        assert current["cash_usd"] == "321.09"
        expected_lots = client.get("/api/v1/lots").json()["items"]

        publication["fail"] = True
        failed = client.post("/api/v1/portfolio/sync")
        assert failed.status_code == 500
        publication["fail"] = False
        after_failure = client.get("/api/v1/portfolio").json()
        assert after_failure["sync"]["generation"] == current["sync"]["generation"]
        assert after_failure["cash_usd"] == current["cash_usd"]
        assert client.get("/api/v1/lots").json()["items"] == expected_lots

        incomplete = changed.model_copy(
            update={"coverage": changed.coverage.model_copy(update={"lots": False})}
        )
        broker._snapshot = incomplete
        assert client.post("/api/v1/portfolio/sync").status_code == 422
        assert (
            client.get("/api/v1/portfolio").json()["sync"]["generation"]
            == current["sync"]["generation"]
        )
        assert client.get("/api/v1/portfolio").json()["cash_usd"] == current["cash_usd"]
        assert client.get("/api/v1/lots").json()["items"] == expected_lots

        duplicate_position = changed.positions[0]
        duplicate = changed.model_copy(
            update={"positions": [*changed.positions, duplicate_position]}
        )
        broker._snapshot = duplicate
        assert client.post("/api/v1/portfolio/sync").status_code == 422
        after_duplicate = client.get("/api/v1/portfolio").json()
        assert after_duplicate["sync"]["generation"] == current["sync"]["generation"]
        assert after_duplicate["cash_usd"] == current["cash_usd"]
        assert client.get("/api/v1/lots").json()["items"] == expected_lots


def test_fractional_quantities_are_lossless_flagged_and_remote_origins_rejected(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    broker = FakeBroker()
    snapshot = broker.fetch_snapshot()
    lots = list(snapshot.lots)
    lots[0] = lots[0].model_copy(
        update={
            "available_shares": Decimal("9.123456789012345678901234567890123456789"),
            "quality_flags": ["fractional legacy lot"],
        }
    )
    broker._snapshot = snapshot.model_copy(update={"lots": lots})
    app = app_factory(database_url=f"sqlite:///{tmp_path / 'fractional.sqlite3'}", broker=broker)
    with TestClient(app, base_url="http://localhost") as client:
        assert client.post("/api/v1/portfolio/sync").status_code == 200
        lot = client.get("/api/v1/lots?ticker=AAPL").json()["items"][0]
        assert lot["available_shares"] == "9.123456789012345678901234567890123456789"
        assert lot["fractional_shares"] == "0.123456789012345678901234567890123456789"
        assert lot["fractional_cleanup_unsupported"] is True
        assert lot["quality_flags"] == ["fractional legacy lot"]
        fetch_count = broker.fetch_count
        rejected = client.post(
            "/api/v1/portfolio/sync", headers={"origin": "https://remote.example"}
        )
        assert rejected.status_code == 403
        assert rejected.json()["code"] == "local_origin_required"
        assert broker.fetch_count == fetch_count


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


def test_replacement_override_controls_buy_assignment_and_effects(
    app_factory: AppFactory, tmp_path: Path, policy_payload_builder: PolicyPayloadBuilder
) -> None:
    cash = Decimal("850.000000000000000000000000001")
    snapshot = FakeBroker.demo_snapshot().model_copy(
        update={"cash_usd": cash, "settled_buying_power_usd": cash}
    )
    with open_test_app(
        app_factory,
        tmp_path,
        "candidate-override.sqlite3",
        broker=FakeBroker(snapshot),
    ) as (_, client):
        payload = policy_payload_builder(client)
        payload["overrides"] = [{"ticker": "VTI", "sleeve_key": "international"}]
        payload["settings"]["max_batch_turnover_pct"] = "100"
        activate_policy(client, payload)

        response = client.post("/api/v1/optimizer/runs", json={})
        assert response.status_code == 201, response.text
        run = response.json()
        recs = client.get(f"/api/v1/optimizer/runs/{run['run_id']}/recommendations").json()
        buy = next(leg for leg in recs["consolidated_legs"] if leg["side"] == "BUY")
        assert buy["ticker"] == "VTI"
        assert buy["shares"] == "2"
        assert buy["details"]["sleeve_key"] == "international"
        assert buy["details"]["sub_sleeve_key"] is None
        assert run["cash_after_usd"] == str(cash)

        effects = recs["groups"][0]["impact"]["portfolio_effects"]["allocation"]
        current = effects["current"]["sleeve_weights_pct"]
        proposed = effects["proposed"]["sleeve_weights_pct"]
        assert proposed["us_equities"] < current["us_equities"]
        assert proposed["international"] > current["international"]


@pytest.mark.parametrize(
    ("turnover_pct", "expected_groups"),
    [
        ("99.9999999999999999999999999998", 0),
        ("100", 1),
    ],
)
def test_turnover_decisions_use_exact_percent_scaling(
    app_factory: AppFactory,
    tmp_path: Path,
    policy_payload_builder: PolicyPayloadBuilder,
    turnover_pct: str,
    expected_groups: int,
) -> None:
    original = FakeBroker.demo_snapshot()
    vb = next(position for position in original.positions if position.ticker == "VB")
    vb_lot = next(lot for lot in original.lots if lot.ticker == "VB")
    snapshot = original.model_copy(
        update={
            "positions": [vb],
            "lots": [vb_lot],
            "cash_usd": Decimal(0),
            "settled_buying_power_usd": Decimal(0),
        }
    )

    with open_test_app(
        app_factory,
        tmp_path,
        f"turnover-{expected_groups}.sqlite3",
        broker=FakeBroker(snapshot),
    ) as (_, client):
        payload = policy_payload_builder(client)
        payload["settings"]["max_batch_turnover_pct"] = turnover_pct
        activate_policy(client, payload)
        run = client.post("/api/v1/optimizer/runs", json={}).json()
        recs = client.get(f"/api/v1/optimizer/runs/{run['run_id']}/recommendations").json()
        assert len(recs["groups"]) == expected_groups


def test_offset_timestamps_survive_sync_restart_and_frozen_run(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    database_url = f"sqlite:///{tmp_path / 'offset.sqlite3'}"
    expected = datetime(2026, 11, 5, 20, tzinfo=UTC)
    supplied = datetime(2026, 11, 5, 15, tzinfo=timezone(timedelta(hours=-5)))
    original = FakeBroker.demo_snapshot()
    snapshot = original.model_copy(
        update={
            "as_of": supplied,
            "lots": [lot.model_copy(update={"as_of": supplied}) for lot in original.lots],
            "quotes": [quote.model_copy(update={"as_of": supplied}) for quote in original.quotes],
            "transactions": [
                txn.model_copy(update={"transaction_time": supplied})
                for txn in original.transactions
            ],
        }
    )
    broker = FakeBroker(snapshot)
    app = app_factory(database_url=database_url, broker=broker, seed_demo_data=True)
    with TestClient(app, base_url="http://localhost") as client:
        created = client.post("/api/v1/optimizer/runs", json={})
        assert created.status_code == 201, created.text
        run_id = created.json()["run_id"]
        detail = client.get(f"/api/v1/optimizer/runs/{run_id}").json()
        assert datetime.fromisoformat(detail["as_of"]) == expected
        with app.state.session_factory() as session:
            assert session.get(Account, 1).as_of == expected
            assert session.query(CurrentTaxLot).first().as_of == expected
            assert session.query(CurrentQuote).first().as_of == expected
            assert session.query(BrokerTransaction).first().transaction_time == expected
            persisted_run = session.get(OptimizerRun, run_id)
            assert persisted_run is not None
            assert persisted_run.as_of == expected
            assert persisted_run.frozen_input_bundle["account"]["as_of"] == expected.isoformat()

    restarted = app_factory(database_url=database_url, broker=broker, seed_demo_data=True)
    with TestClient(restarted, base_url="http://localhost") as client:
        detail = client.get(f"/api/v1/optimizer/runs/{run_id}").json()
        assert datetime.fromisoformat(detail["as_of"]) == expected
        with restarted.state.session_factory() as session:
            persisted_run = session.get(OptimizerRun, run_id)
            assert persisted_run is not None
            assert persisted_run.frozen_input_bundle["account"]["as_of"] == expected.isoformat()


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
        revision = PolicyRevision(
            id="policy", revision_number=1, status="DRAFT", created_at=timestamp
        )
        session.add_all([security, revision])
        session.flush()
        sleeve = PolicySleeve(
            policy_revision_id=revision.id,
            sleeve_key="equities",
            display_name="Equities",
            sort_order=0,
            target_pct=Decimal(100),
            drift_band_pp=Decimal(5),
        )
        session.add(sleeve)
        run = OptimizerRun(
            id="run",
            policy_revision_id=revision.id,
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
