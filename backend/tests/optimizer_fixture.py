from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi.testclient import TestClient

from app.broker.fake import FakeBroker
from app.schemas import BrokerSnapshot, ExposureInput

TRADE_DATE = date(2026, 11, 15)
SOURCE_AS_OF = datetime(2026, 11, 15, 20, 0, tzinfo=UTC)
OLD_LOT_ID = "AAPL-OLD-001"
RECENT_LOT_ID = "AAPL-RECENT-001"


def fee_adjusted_snapshot() -> BrokerSnapshot:
    template = FakeBroker.demo_snapshot()
    aapl_position = next(position for position in template.positions if position.ticker == "AAPL")
    aapl_lot = next(lot for lot in template.lots if lot.ticker == "AAPL")
    aapl_quote = next(quote for quote in template.quotes if quote.ticker == "AAPL")
    vti_quote = next(quote for quote in template.quotes if quote.ticker == "VTI")
    old_purchase = next(
        transaction for transaction in template.transactions if transaction.ticker == "AAPL"
    )

    old_lot = aapl_lot.model_copy(
        update={
            "broker_lot_id": OLD_LOT_ID,
            "acquired_date": date(2025, 9, 1),
            "shares": Decimal(10),
            "available_shares": Decimal(10),
            "adjusted_unit_basis_usd": Decimal(110),
            "as_of": SOURCE_AS_OF,
        }
    )
    recent_lot = aapl_lot.model_copy(
        update={
            "broker_lot_id": RECENT_LOT_ID,
            "acquired_date": date(2026, 11, 5),
            "shares": Decimal(1),
            "available_shares": Decimal(1),
            "adjusted_unit_basis_usd": Decimal(95),
            "as_of": SOURCE_AS_OF,
        }
    )
    old_transaction = old_purchase.model_copy(
        update={
            "broker_transaction_key": "INTEGRATION-AAPL-OLD",
            "transaction_time": datetime(2025, 9, 1, 15, 0, tzinfo=UTC),
            "trade_date": date(2025, 9, 1),
            "shares": Decimal(10),
            "amount_usd": Decimal(1100),
            "broker_lot_id": OLD_LOT_ID,
        }
    )
    recent_transaction = old_purchase.model_copy(
        update={
            "broker_transaction_key": "INTEGRATION-AAPL-RECENT",
            "transaction_time": datetime(2026, 11, 5, 15, 0, tzinfo=UTC),
            "trade_date": date(2026, 11, 5),
            "shares": Decimal(1),
            "amount_usd": Decimal(95),
            "broker_lot_id": RECENT_LOT_ID,
        }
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
                    exposure_key="TEST",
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
                    exposure_key="TEST",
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
                        "shares": Decimal(11),
                        "market_value_usd": Decimal(1100),
                        "as_of": SOURCE_AS_OF,
                    }
                )
            ],
            "lots": [old_lot, recent_lot],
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
                        "bid_usd": Decimal(200),
                        "ask_usd": Decimal(200),
                        "last_usd": Decimal(200),
                        "as_of": SOURCE_AS_OF,
                    }
                ),
            ],
            "transactions": [old_transaction, recent_transaction],
        }
    )


def activate_test_policy(client: TestClient) -> str:
    policy_response = client.get("/api/v1/policy")
    assert policy_response.status_code == 200, policy_response.text
    active = policy_response.json()["active"]
    settings = dict(active["settings"])
    settings.update(
        {
            "short_term_tax_rate": "0.30",
            "long_term_tax_rate": "0.15",
            "min_tlh_loss_pct": "0",
            "min_tlh_loss_usd": "0",
            "gain_budget_usd": "100",
            "max_incremental_tax_cost_usd": "100",
            "st_gain_limit_usd": "100",
            "lt_gain_limit_usd": "100",
            "max_sell_tickers_per_batch": 1,
            "max_sell_lots_per_batch": 2,
            "max_total_orders_per_batch": 2,
            "max_batch_turnover_pct": "100",
            "max_sector_drift_pp": None,
            "objective_band_weight": "0",
            "objective_allocation_weight": "0",
            "objective_tax_weight": "1",
            "objective_cleanup_weight": "0",
        }
    )
    draft_response = client.post(
        "/api/v1/policy/drafts",
        json={
            "source_revision_id": active["id"],
            "settings": settings,
            "sleeves": [
                {
                    "sleeve_key": "equity",
                    "display_name": "Synthetic equities",
                    "sort_order": 0,
                    "parent_sleeve_key": None,
                    "target_pct": "90",
                    "drift_band_pp": "10",
                    "is_direct_index_container": True,
                    "is_direct_index_sleeve": False,
                    "is_transition_destination": False,
                    "is_cash_sleeve": False,
                    "enabled": True,
                },
                {
                    "sleeve_key": "cash",
                    "display_name": "Synthetic cash",
                    "sort_order": 1,
                    "parent_sleeve_key": None,
                    "target_pct": "10",
                    "drift_band_pp": "10",
                    "is_direct_index_container": False,
                    "is_direct_index_sleeve": False,
                    "is_transition_destination": False,
                    "is_cash_sleeve": True,
                    "enabled": True,
                },
            ],
            "allowed_securities": [
                {
                    "ticker": "VTI",
                    "sleeve_key": "equity",
                    "sub_sleeve_key": None,
                    "priority": 1,
                    "enabled": True,
                }
            ],
            "overrides": [],
            "reassignments": {"direct_indexing": "equity"},
        },
    )
    assert draft_response.status_code == 201, draft_response.text
    revision_id = draft_response.json()["id"]
    activation_response = client.post(f"/api/v1/policy/{revision_id}/activate")
    assert activation_response.status_code == 200, activation_response.text
    return revision_id
