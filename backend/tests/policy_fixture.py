from __future__ import annotations

from typing import cast

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db.models import Policy


def activate_test_policy(
    client: TestClient,
    *,
    candidate_ticker: str = "VTI",
    replacement_ticker: str | None = None,
    allocation_weight: str = "0",
    tax_weight: str = "1",
    allocation_targets: tuple[str, str] = ("90", "10"),
) -> str:
    response = client.get("/api/v1/policy")
    assert response.status_code == 200, response.text
    active = response.json()["policy"] or response.json()["defaults"]
    settings = dict(active["settings"])
    settings.update(
        {
            "short_term_tax_rate": "0.30",
            "long_term_tax_rate": "0.15",
            "min_tlh_loss_pct": "0",
            "min_tlh_loss_usd": "0",
            "gain_budget_usd": "100",
            "max_incremental_tax_cost_usd": "100",
            "max_sell_tickers_per_batch": 1,
            "max_sell_lots_per_batch": 2,
            "max_total_orders_per_batch": 2,
            "us_etf_target_pct": "100",
            "objective_band_weight": "0",
            "objective_allocation_weight": allocation_weight,
            "objective_tax_weight": tax_weight,
            "objective_cleanup_weight": "0",
        }
    )
    saved = client.put(
        "/api/v1/policy",
        json={
            "settings": settings,
            "sleeves": [
                {
                    "sleeve_key": "equity",
                    "display_name": "Synthetic equities",
                    "sort_order": 0,
                    "target_pct": allocation_targets[0],
                    "drift_band_pp": "10",
                    "is_direct_index_container": True,
                    "is_cash_sleeve": False,
                    "etfs": [
                        candidate_ticker,
                        *([replacement_ticker] if replacement_ticker else []),
                    ],
                },
                {
                    "sleeve_key": "cash",
                    "display_name": "Synthetic cash",
                    "sort_order": 1,
                    "target_pct": allocation_targets[1],
                    "drift_band_pp": "10",
                    "is_direct_index_container": False,
                    "is_cash_sleeve": True,
                    "etfs": [],
                },
            ],
        },
    )
    assert saved.status_code == 200, saved.text
    with cast(FastAPI, client.app).state.runtime.session_factory() as session:
        policy = session.get(Policy, 1)
        assert policy is not None
        return str(policy.save_token)
