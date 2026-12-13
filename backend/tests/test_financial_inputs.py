from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.db.models import Account, SyncState
from app.domain.allocation import (
    AllocationPolicy,
    AllocationSleeve,
    AllowedSecurity,
    SecurityIdentity,
    SleeveAssignment,
    resolve_cash,
    resolve_holding,
)
from app.domain.financial_inputs import financial_inputs_from_provenance
from app.domain.trade_dates import (
    classify_holding_period,
    current_eastern_trade_date,
    resolve_proposed_trade_date,
)
from app.schemas import (
    BrokerSnapshot,
    CoverageInput,
    LotInput,
    LotResponse,
    PositionInput,
    QuoteInput,
    TransactionInput,
)
from app.services.financial_input_loader import load_financial_inputs
from tests.optimizer_test_support import inputs as _optimizer_inputs
from tests.test_support import AppFactory

TEST_TRADE_DATE = date(2026, 11, 5)


def _allocation_policy() -> AllocationPolicy:
    return AllocationPolicy(
        sleeves=(
            AllocationSleeve("us_equities", direct_index_container=True),
            AllocationSleeve("international"),
            AllocationSleeve("cash", cash_sleeve=True),
        ),
        allowed_securities=(AllowedSecurity("ABC", "international", 0),),
    )


def test_allocation_resolver_precedence_defaults_and_invalid_destinations() -> None:
    policy = _allocation_policy()
    assert resolve_holding(policy, SecurityIdentity("ABC", "ETF")).assignment == SleeveAssignment(
        "international"
    )
    assert resolve_holding(
        policy, SecurityIdentity("XYZ", "EQUITY")
    ).assignment == SleeveAssignment("us_equities", "direct_index")
    assert resolve_holding(
        policy, SecurityIdentity("VB", "ETF", True)
    ).assignment == SleeveAssignment("us_equities", "direct_index")
    assert resolve_holding(
        policy, SecurityIdentity("VXF", "ETF", True)
    ).assignment == SleeveAssignment("us_equities", "direct_index")
    assert (
        resolve_holding(policy, SecurityIdentity("OTHER", "ETF")).reason == "no_policy_assignment"
    )
    assert resolve_cash(policy).assignment == SleeveAssignment("cash")

    invalid_destination = AllocationPolicy(
        policy.sleeves,
        (*policy.allowed_securities, AllowedSecurity("BAD", "disabled", 0)),
    )
    assert resolve_holding(invalid_destination, SecurityIdentity("BAD", "ETF")).reason == (
        "assignment_target_missing"
    )
    ambiguous = AllocationPolicy(
        policy.sleeves,
        (
            AllowedSecurity("AMB", "us_equities", 0),
            AllowedSecurity("AMB", "international", 0),
        ),
    )
    assert resolve_holding(ambiguous, SecurityIdentity("AMB", "ETF")).reason == (
        "ambiguous_allowed_security_destination"
    )


def test_default_equities_and_completion_etfs_use_flat_us_buckets() -> None:
    policy = AllocationPolicy(
        sleeves=(AllocationSleeve("us_equities", direct_index_container=True),),
        allowed_securities=(AllowedSecurity("VTI", "us_equities", 0),),
    )
    for security in (
        SecurityIdentity("XYZ", "EQUITY"),
        SecurityIdentity("VB", "ETF", True),
        SecurityIdentity("VXF", "ETF", True),
    ):
        assert resolve_holding(policy, security).assignment == SleeveAssignment(
            "us_equities", "direct_index"
        )
    assert resolve_holding(policy, SecurityIdentity("VTI", "ETF")).assignment == SleeveAssignment(
        "us_equities", "etf"
    )


def test_trade_date_defaults_timezone_anniversary_and_leap_day() -> None:
    assert resolve_proposed_trade_date(None, now=datetime(2026, 11, 6, 0, 30, tzinfo=UTC)) == date(
        2026, 11, 5
    )
    assert resolve_proposed_trade_date(date(2024, 2, 29)) == date(2024, 2, 29)
    assert current_eastern_trade_date(datetime(2026, 11, 6, 0, 30, tzinfo=UTC)) == date(2026, 11, 5)
    assert current_eastern_trade_date(datetime(2026, 11, 7, 17, tzinfo=UTC)) == date(2026, 11, 7)
    assert classify_holding_period(date(2025, 11, 5), date(2026, 11, 5)) == "ST"
    assert classify_holding_period(date(2025, 11, 5), date(2026, 11, 6)) == "LT"
    assert classify_holding_period(date(2024, 2, 29), date(2025, 2, 28)) == "ST"
    assert classify_holding_period(date(2024, 2, 29), date(2025, 3, 1)) == "LT"
    with pytest.raises(ValueError, match="timezone-aware"):
        current_eastern_trade_date(datetime(2026, 11, 5, 12))


def test_frozen_input_provenance_round_trips_exact_values_and_legacy_basis() -> None:
    inputs = _optimizer_inputs()
    long_cash = Decimal("123456789012345678901234567890.00000000000000000000000000000012300")
    offset_as_of = datetime(
        2026,
        11,
        5,
        15,
        2,
        3,
        456789,
        tzinfo=timezone(timedelta(hours=5, minutes=30)),
    )
    precise_inputs = replace(
        inputs,
        account=replace(inputs.account, cash_usd=long_cash, as_of=offset_as_of),
        proposed_trade_date=TEST_TRADE_DATE,
    )
    provenance = precise_inputs.to_provenance()
    restored = financial_inputs_from_provenance(
        json.loads(json.dumps(provenance)), proposed_trade_date=TEST_TRADE_DATE
    )
    assert restored == precise_inputs
    assert restored.account.cash_usd.as_tuple() == long_cash.as_tuple()
    assert restored.account.as_of.isoformat() == offset_as_of.isoformat()
    assert restored.proposed_trade_date == TEST_TRADE_DATE

    legacy_provenance = cast(dict[str, object], json.loads(json.dumps(provenance)))
    for frozen_lot in cast(list[dict[str, object]], legacy_provenance["lots"]):
        assert frozen_lot.pop("broker_total_cost_usd") is None
    assert financial_inputs_from_provenance(legacy_provenance) == precise_inputs


def test_frozen_input_provenance_rejects_mismatched_or_unknown_documents() -> None:
    provenance = _optimizer_inputs().to_provenance()
    with pytest.raises(ValueError, match="do not match"):
        financial_inputs_from_provenance(provenance, proposed_trade_date=date(2026, 11, 6))

    missing_schema = dict(provenance)
    missing_schema.pop("schema")
    with pytest.raises(ValueError, match="unsupported schema"):
        financial_inputs_from_provenance(missing_schema)
    unsupported_schema = {**provenance, "schema": "unsupported-run-input"}
    with pytest.raises(ValueError, match="unsupported schema"):
        financial_inputs_from_provenance(unsupported_schema)

    unknown_setting = cast(dict[str, object], json.loads(json.dumps(provenance)))
    frozen_policy = cast(dict[str, object], unknown_setting["policy"])
    frozen_settings = cast(dict[str, object], frozen_policy["settings"])
    frozen_settings["unrecognized_optimizer_setting"] = "reject"
    with pytest.raises(ValidationError):
        financial_inputs_from_provenance(unknown_setting)


def test_lot_paging_keeps_exact_ties_and_loader_includes_transactions(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    as_of = datetime(2026, 11, 4, 20, tzinfo=UTC)
    snapshot = BrokerSnapshot(
        account_id_key="synthetic-account",
        display_name="Synthetic account",
        source="ETRADE",
        as_of=as_of,
        cash_usd=Decimal(0),
        settled_buying_power_usd=Decimal(0),
        coverage=CoverageInput(
            positions=True,
            lots=True,
            transactions=True,
            balances=True,
            quotes=True,
            transaction_history_start_date=date(2026, 10, 1),
            transaction_history_end_date=TEST_TRADE_DATE,
        ),
        positions=[
            PositionInput(
                ticker="AAA", asset_type="EQUITY", shares=Decimal("2.5"), market_value_usd=200
            )
        ],
        lots=[
            LotInput(
                ticker="AAA",
                broker_lot_id=lot_id,
                acquired_date=date(2025, 1, 1),
                shares=Decimal("0.5") if lot_id == "LOT-B" else Decimal(1),
                adjusted_unit_basis_usd=50,
                broker_total_cost_usd=50,
                source="ETRADE",
                as_of=as_of,
            )
            for lot_id in ("LOT-B", "LOT-A", "LOT-C")
        ],
        quotes=[QuoteInput(ticker="AAA", last_usd=100, source="ETRADE", as_of=as_of)],
        transactions=[
            TransactionInput(
                broker_transaction_key="sale-1",
                ticker="AAA",
                transaction_kind="SELL",
                transaction_time=as_of,
                trade_date=date(2026, 11, 4),
                shares=1,
                amount_usd=100,
                realized_pl_usd=50,
                is_acquisition=False,
                source="ETRADE",
            )
        ],
    )

    class SnapshotBroker:
        def fetch_snapshot(self) -> BrokerSnapshot:
            return snapshot

    app = app_factory(
        database_url=f"sqlite:///{tmp_path / 'financial-inputs.sqlite3'}",
        broker=SnapshotBroker(),
    )
    with TestClient(app, base_url="http://localhost") as client:
        assert client.post("/api/v1/portfolio/sync").status_code == 200
        first = client.get(
            "/api/v1/lots?sort_by=remaining_shares&sort_direction=desc&limit=1"
        ).json()
        second = client.get(
            "/api/v1/lots?sort_by=remaining_shares&sort_direction=desc&offset=1&limit=1"
        ).json()
        assert [first["items"][0]["broker_lot_id"], second["items"][0]["broker_lot_id"]] == [
            "LOT-A",
            "LOT-C",
        ]
        fractional = client.get("/api/v1/lots?fractional=true").json()
        assert [
            (lot["broker_lot_id"], lot["has_fractional_shares"]) for lot in fractional["items"]
        ] == [("LOT-B", True)]
        integral = client.get("/api/v1/lots?fractional=false").json()
        assert [lot["broker_lot_id"] for lot in integral["items"]] == ["LOT-A", "LOT-C"]
        exact_id = " LOT-B "
        lot = LotResponse.model_validate({**fractional["items"][0], "broker_lot_id": exact_id})
        assert lot.broker_lot_id == exact_id
        with app.state.runtime.session_factory() as session:
            account = session.get(Account, 1)
            sync_state = session.get(SyncState, 1)
            assert account is not None
            assert sync_state is not None
            inputs = load_financial_inputs(
                session,
                account,
                sync_state,
                None,
                TEST_TRADE_DATE,
                require_resolved_assignments=False,
            )
            without_transactions = load_financial_inputs(
                session,
                account,
                sync_state,
                None,
                TEST_TRADE_DATE,
                include_transactions=False,
                require_resolved_assignments=False,
            )
        assert [transaction.broker_transaction_key for transaction in inputs.transactions] == [
            "sale-1"
        ]
        assert inputs.transactions[0].realized_pl_usd == Decimal(50)
        assert without_transactions.transactions == ()
        assert inputs.source_metadata.transaction_history_complete is True
        assert inputs.source_metadata.transaction_history_start_date == date(2026, 10, 1)
        assert inputs.source_metadata.transaction_history_end_date == TEST_TRADE_DATE
        assert without_transactions.source_metadata.transaction_history_complete is False


@pytest.mark.parametrize("total", ["-1", "NaN", "Infinity"])
def test_frozen_inputs_reject_invalid_authoritative_lot_totals(total: str) -> None:
    bundle = _optimizer_inputs().to_provenance()
    lots = cast(list[dict[str, object]], bundle["lots"])
    lots[0]["broker_total_cost_usd"] = total

    with pytest.raises(ValidationError):
        financial_inputs_from_provenance(bundle)


def test_frozen_inputs_accept_zero_authoritative_lot_total() -> None:
    bundle = _optimizer_inputs().to_provenance()
    lots = cast(list[dict[str, object]], bundle["lots"])
    lots[0]["broker_total_cost_usd"] = "0"

    assert financial_inputs_from_provenance(bundle).lots[0].broker_total_cost_usd == Decimal(0)
