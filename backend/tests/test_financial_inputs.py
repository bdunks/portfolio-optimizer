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

from app.broker.fake import FakeBroker
from app.db.models import (
    Account,
    Policy,
    SyncState,
)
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
from app.schemas import BrokerSnapshot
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


def _large_snapshot() -> BrokerSnapshot:
    template = FakeBroker.demo_snapshot()
    account_as_of = template.as_of
    positions: list[dict[str, object]] = []
    lots: list[dict[str, object]] = []
    quotes: list[dict[str, object]] = []
    for index in range(460):
        ticker = f"STK{index:03d}"
        positions.append(
            {
                "ticker": ticker,
                "asset_type": "EQUITY",
                "shares": "10",
                "market_value_usd": "1000",
            }
        )
        quantities = [Decimal(1)] * 5 + [Decimal(5)] if index < 200 else [Decimal(2)] * 5
        for lot_index, shares in enumerate(quantities):
            available = (
                Decimal("0.9999999999999999999999999999")
                if index == 0 and lot_index == 0
                else Decimal(1)
                if index == 0 and lot_index == 1
                else Decimal(0)
                if index == 0 and lot_index >= 2
                else shares
            )
            lots.append(
                {
                    "ticker": ticker,
                    "broker_lot_id": f"{ticker}-LOT-{lot_index:02d}",
                    "acquired_date": date(2020, 1, 1),
                    "shares": str(shares),
                    "available_shares": str(available),
                    "adjusted_unit_basis_usd": "50",
                    "broker_total_cost_usd": str(shares * Decimal(50)),
                    "source": "ETRADE",
                    "as_of": account_as_of,
                    "quality_flags": [],
                }
            )
        quotes.append(
            {
                "ticker": ticker,
                "bid_usd": "99.99",
                "ask_usd": "100.01",
                "last_usd": "100",
                "source": "ETRADE",
                "as_of": account_as_of,
                "quality": "good",
            }
        )

    snapshot_data = template.model_dump()
    coverage = dict(snapshot_data["coverage"])
    coverage.update(
        {
            "transaction_history_start_date": date(2026, 10, 1),
            "transaction_history_end_date": TEST_TRADE_DATE,
            "lookthrough": True,
        }
    )
    snapshot_data.update(
        {
            "positions": positions,
            "lots": lots,
            "quotes": [
                *quotes,
                next(row.model_dump() for row in template.quotes if row.ticker == "VTI"),
            ],
            "transactions": [
                {
                    "broker_transaction_key": "TEST-EXECUTED-LOSS",
                    "ticker": "STK000",
                    "transaction_kind": "SELL",
                    "transaction_time": datetime(2026, 11, 4, 20, tzinfo=UTC),
                    "trade_date": date(2026, 11, 4),
                    "shares": "1",
                    "amount_usd": "0",
                    "realized_pl_usd": "-5",
                    "is_acquisition": False,
                    "source": "ETRADE",
                }
            ],
            "exposures": [
                {
                    "ticker": "VTI",
                    "dimension": "security",
                    "exposure_key": "AAPL",
                    "weight": "0.25",
                    "provider": "vanguard",
                    "as_of_date": date(2026, 11, 4),
                }
            ],
            "coverage": coverage,
        }
    )
    return BrokerSnapshot.model_validate(snapshot_data)


def test_large_portfolio_lot_api_pages_and_sorts_exact_available_shares(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app = app_factory(
        database_url=f"sqlite:///{tmp_path / 'bulk-lots.sqlite3'}",
        broker=FakeBroker(_large_snapshot()),
        seed_demo_data=True,
    )
    try:
        with TestClient(app, base_url="http://localhost") as client:
            portfolio = client.get("/api/v1/portfolio")
            assert portfolio.status_code == 200, portfolio.text
            assert portfolio.json()["position_count"] == 460

            lot_page = client.get("/api/v1/lots?limit=500")
            assert lot_page.status_code == 200, lot_page.text
            assert lot_page.json()["total"] == 2500
            assert len(lot_page.json()["items"]) == 500
            assert lot_page.json()["source_generation"] == 1

            outside_page = client.get("/api/v1/lots?search=stk459-lot-04&limit=1")
            assert outside_page.status_code == 200, outside_page.text
            assert outside_page.json()["items"][0]["broker_lot_id"] == "STK459-LOT-04"
            assert outside_page.json()["source_generation"] == 1

            tied_first = client.get(
                "/api/v1/lots?search=LOT-05&sort_by=remaining_shares&sort_direction=desc&limit=2"
            ).json()
            tied_second = client.get(
                "/api/v1/lots?search=LOT-05&sort_by=remaining_shares&sort_direction=desc&offset=2&limit=2"
            ).json()
            assert tied_first["total"] == tied_second["total"] == 200
            assert [row["broker_lot_id"] for row in tied_first["items"]] == [
                "STK000-LOT-05",
                "STK001-LOT-05",
            ]
            assert [row["broker_lot_id"] for row in tied_second["items"]] == [
                "STK002-LOT-05",
                "STK003-LOT-05",
            ]

            exact_numeric_page = client.get(
                "/api/v1/lots?search=STK000-LOT-0&sort_by=available_shares&sort_direction=desc&limit=2"
            ).json()
            assert [row["broker_lot_id"] for row in exact_numeric_page["items"]] == [
                "STK000-LOT-01",
                "STK000-LOT-00",
            ]
            assert exact_numeric_page["items"][0]["available_shares"] == "1"
            assert exact_numeric_page["items"][1]["available_shares"] == (
                "0.9999999999999999999999999999"
            )

            empty_page = client.get("/api/v1/lots?search=no-such-lot&offset=4&limit=2").json()
            assert empty_page["items"] == []
            assert empty_page["total"] == 0
            assert empty_page["offset"] == 4
            assert empty_page["limit"] == 2
    finally:
        app.state.runtime.engine.dispose()


def test_financial_input_loader_preserves_snapshot_coverage_exposures_and_transactions(
    app_factory: AppFactory, tmp_path: Path
) -> None:
    app = app_factory(
        database_url=f"sqlite:///{tmp_path / 'financial-inputs.sqlite3'}",
        broker=FakeBroker(_large_snapshot()),
        seed_demo_data=True,
    )
    try:
        with (
            TestClient(app, base_url="http://localhost"),
            app.state.runtime.session_factory() as session,
        ):
            account = session.get(Account, 1)
            state = session.get(SyncState, 1)
            policy = session.get(Policy, 1)
            assert account is not None
            assert state is not None
            assert policy is not None
            inputs = load_financial_inputs(session, account, state, policy, TEST_TRADE_DATE)
            without_transactions = load_financial_inputs(
                session,
                account,
                state,
                policy,
                TEST_TRADE_DATE,
                include_transactions=False,
            )
        assert inputs.account.as_of == account.as_of
        assert len(inputs.positions) == 460
        assert len(inputs.lots) == 2500
        lot = next(lot for lot in inputs.lots if lot.broker_lot_id == "STK000-LOT-00")
        assert lot.broker_total_cost_usd == Decimal(50)
        quote = inputs.quote_for("STK000")
        assert quote is not None
        assert quote.bid_usd == Decimal("99.99")
        assert inputs.exposures[0].ticker == "VTI"
        assert inputs.exposures[0].weight == Decimal("0.25")
        (transaction,) = inputs.transactions
        assert transaction.broker_transaction_key == "TEST-EXECUTED-LOSS"
        assert transaction.realized_pl_usd == Decimal(-5)
        assert inputs.source_metadata.transaction_history_complete is True
        assert inputs.source_metadata.transaction_history_start_date == date(2026, 10, 1)
        assert inputs.source_metadata.transaction_history_end_date == TEST_TRADE_DATE
        assert inputs.source_metadata.lookthrough_complete is True
        assert without_transactions.transactions == ()
        assert without_transactions.source_metadata.transaction_history_complete is False
        assert without_transactions.source_metadata.transaction_history_start_date == date(
            2026, 10, 1
        )
    finally:
        app.state.runtime.engine.dispose()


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
