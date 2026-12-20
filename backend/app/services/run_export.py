"""CSV and JSON exports for persisted optimizer runs."""

from __future__ import annotations

import csv
import io
import json
from typing import cast

from sqlalchemy.orm import Session

from app.db.models import OptimizerRun
from app.schemas import OptimizerRecommendationsResponse
from app.services.errors import AppError
from app.services.optimizer_service import real_run_recommendations


def export_run(session: Session, run: OptimizerRun, file_format: str) -> tuple[str, str]:
    response = OptimizerRecommendationsResponse.model_validate(
        real_run_recommendations(session, run)
    ).model_dump(mode="json")
    metadata = {
        key: response[key]
        for key in (
            "run_id",
            "basket_revision",
            "mode",
            "policy_revision_id",
            "source_generation",
            "as_of",
            "proposed_trade_date",
            "solver_version",
            "actionable",
            "input_fingerprint",
            "source_checksum",
            "warnings",
            "frozen_display_context",
            "optimizer_metrics",
        )
    }
    if file_format == "json":
        return "application/json", json.dumps(
            {"metadata": metadata, "run": response}, default=str, sort_keys=True
        )
    if file_format != "csv":
        raise AppError(
            "invalid_export_format", "Export format must be json or csv", status_code=422
        )
    output = io.StringIO(newline="")
    fields = [
        "run_id",
        "basket_revision",
        "mode",
        "record_type",
        "status",
        "prices_updated_at",
        "batch_settings_json",
        "constraints_satisfied",
        "no_trade_reason_json",
        "policy_revision_id",
        "source_generation",
        "as_of",
        "proposed_trade_date",
        "solver_version",
        "input_fingerprint",
        "source_checksum",
        "orders_count",
        "lots_sold_count",
        "positions_exited_count",
        "estimated_realized_st_usd",
        "estimated_realized_lt_usd",
        "cash_before_usd",
        "cash_after_usd",
        "portfolio_effects_json",
        "frozen_display_context_json",
        "actionable",
        "group_id",
        "group_ids",
        "rank",
        "selected",
        "leg_id",
        "side",
        "ticker",
        "shares",
        "estimated_notional_usd",
        "dependencies",
        "estimated_unit_price_usd",
        "broker_lot_id",
        "lot_shares",
        "lot_selected",
        "acquired_date",
        "adjusted_basis_usd",
        "unit_basis_approximate",
        "st_lt",
        "realized_pl_usd",
        "net_st_realized_usd",
        "net_lt_realized_usd",
        "estimated_tax_benefit_usd",
        "estimated_tax_benefit_status",
        "warnings",
        "optimizer_metrics_json",
        "wash_history_reviews_json",
    ]
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    writer.writerow(
        {
            **{key: metadata.get(key) for key in fields if key in metadata},
            "record_type": "metadata",
            "status": response["status"],
            "prices_updated_at": response["prices_updated_at"],
            "batch_settings_json": json.dumps(response["batch_settings"], sort_keys=True),
            "constraints_satisfied": response["constraints_satisfied"],
            "no_trade_reason_json": json.dumps(response["no_trade_reason"], sort_keys=True),
            "warnings": ";".join(cast(list[str], metadata["warnings"])),
            "estimated_tax_benefit_status": response["estimated_tax_benefit_status"],
            "optimizer_metrics_json": json.dumps(
                response["optimizer_metrics"], sort_keys=True, separators=(",", ":"), default=str
            ),
            "orders_count": response["orders_count"],
            "lots_sold_count": response["lots_sold_count"],
            "positions_exited_count": response["positions_exited_count"],
            "estimated_realized_st_usd": response["estimated_realized_st_usd"],
            "estimated_realized_lt_usd": response["estimated_realized_lt_usd"],
            "estimated_tax_benefit_usd": response["estimated_tax_benefit_usd"],
            "cash_before_usd": response["cash_before_usd"],
            "cash_after_usd": response["cash_after_usd"],
            "frozen_display_context_json": json.dumps(
                response["frozen_display_context"],
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            ),
            "portfolio_effects_json": json.dumps(
                response["portfolio_effects"], sort_keys=True, separators=(",", ":"), default=str
            ),
        }
    )
    export_groups = cast(list[dict[str, object]], response["groups"])
    export_legs = cast(list[dict[str, object]], response["consolidated_legs"])
    optimizer_metrics = cast(dict[str, object], response["optimizer_metrics"])
    raw_approximate_basis_ids = optimizer_metrics.get("approximate_unit_basis_lot_ids")
    approximate_basis_ids = (
        set(cast(list[str], raw_approximate_basis_ids))
        if isinstance(raw_approximate_basis_ids, list)
        else set()
    )
    groups_by_id = {group["group_id"]: group for group in export_groups}
    reviews_by_leg: dict[object, list[dict[str, object]]] = {}
    for group in export_groups:
        for review in cast(list[dict[str, object]], group["wash_history_reviews"]):
            reviews_by_leg.setdefault(review["leg_id"], []).append(
                {**review, "group_id": group["group_id"]}
            )
    for leg in export_legs:
        group_ids = cast(list[str], leg["group_ids"])
        linked_groups = [groups_by_id[group_id] for group_id in group_ids]
        lot_rows = (
            cast(list[dict[str, object]], leg["selected_lots"]) if leg["side"] == "SELL" else [None]
        )
        for lot in lot_rows:
            reviews = [
                review
                for review in reviews_by_leg.get(leg["leg_id"], [])
                if lot is None or lot["broker_lot_id"] in cast(list[str], review["broker_lot_ids"])
            ]

            writer.writerow(
                {
                    **{key: metadata.get(key) for key in fields if key in metadata},
                    "estimated_tax_benefit_usd": "",
                    "estimated_tax_benefit_status": response["estimated_tax_benefit_status"],
                    "group_id": ";".join(group_ids),
                    "group_ids": json.dumps(leg["group_ids"], separators=(",", ":")),
                    "rank": ";".join(str(group["rank"]) for group in linked_groups),
                    "selected": leg["selected"],
                    "leg_id": leg["leg_id"],
                    "side": leg["side"],
                    "wash_history_reviews_json": json.dumps(reviews, separators=(",", ":"))
                    if reviews
                    else "",
                    "ticker": leg["ticker"],
                    "shares": leg["shares"],
                    "estimated_notional_usd": leg["estimated_notional_usd"],
                    "dependencies": json.dumps(leg["dependencies"], separators=(",", ":")),
                    "estimated_unit_price_usd": leg["estimated_unit_price_usd"],
                    "broker_lot_id": lot["broker_lot_id"] if lot else "",
                    "lot_shares": lot["shares"] if lot else "",
                    "lot_selected": lot["selected"] if lot else "",
                    "acquired_date": lot["acquired_date"] if lot else "",
                    "adjusted_basis_usd": lot["adjusted_basis_usd"] if lot else "",
                    "unit_basis_approximate": (
                        lot["broker_lot_id"] in approximate_basis_ids if lot else ""
                    ),
                    "st_lt": lot["st_lt"] if lot else "",
                    "realized_pl_usd": lot["realized_pl_usd"] if lot else "",
                    "net_st_realized_usd": leg["net_st_realized_usd"],
                    "net_lt_realized_usd": leg["net_lt_realized_usd"],
                    "warnings": ";".join(
                        dict.fromkeys(
                            warning
                            for group in linked_groups
                            for warning in cast(list[str], group["warnings"])
                        )
                    ),
                }
            )
    return "text/csv; charset=utf-8", output.getvalue()
