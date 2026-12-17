"""Advisory wash-sale history and proposed restrictions."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import (
    Account,
    ActivityEvent,
    BrokerTransaction,
    OptimizerRun,
    Policy,
    RecommendationGroup,
    RecommendationGroupLeg,
    RecommendationLeg,
    RecommendationSelectedLot,
    Security,
    SyncState,
)
from app.services.errors import AppError
from app.services.optimizer_service import current_saved_run_criterion, is_current_saved_run


def wash_sales(session: Session) -> dict[str, object]:
    account = session.get(Account, 1)
    if account is None:
        raise AppError(
            "account_required", "A synced brokerage account is required", status_code=409
        )
    transactions = session.scalars(
        select(BrokerTransaction)
        .where(BrokerTransaction.account_id == account.id)
        .order_by(BrokerTransaction.trade_date.desc(), BrokerTransaction.transaction_time.desc())
    ).all()
    history: list[dict[str, object]] = []
    securities = {row.id: row for row in session.scalars(select(Security)).all()}
    acquisitions: list[dict[str, object]] = []
    for transaction in transactions:
        security = securities.get(transaction.security_id)
        row: dict[str, object] = {
            "broker_transaction_key": transaction.broker_transaction_key,
            "ticker": security.ticker if security else None,
            "transaction_kind": transaction.transaction_kind,
            "trade_date": transaction.trade_date.isoformat(),
            "transaction_time": transaction.transaction_time.isoformat(),
            "shares": str(transaction.shares),
            "source": transaction.source,
            "is_acquisition": transaction.is_acquisition,
        }
        history.append(row)
        if transaction.is_acquisition and transaction.transaction_kind == "BUY":
            acquisitions.append(
                {
                    **row,
                    "lookback_window_end_date": (
                        transaction.trade_date + timedelta(days=30)
                    ).isoformat(),
                }
            )

    proposed: list[dict[str, object]] = []
    state = session.get(SyncState, 1)
    active = session.scalar(select(Policy).where(Policy.id == 1))
    if state is not None and state.complete and active is not None:
        current_run = (
            select(OptimizerRun.id)
            .where(
                OptimizerRun.id == func.json_extract(ActivityEvent.details, "$.run_id"),
                current_saved_run_criterion(),
            )
            .exists()
        )
        run_events = session.scalars(
            select(ActivityEvent)
            .where(ActivityEvent.event_type == "production_optimizer_run", current_run)
            .order_by(ActivityEvent.created_at.desc(), ActivityEvent.id.desc())
        ).all()
        latest_run = None
        for event in run_events:
            candidate = session.get(OptimizerRun, event.details.get("run_id"))
            if (
                candidate is not None
                and is_current_saved_run(candidate)
                and candidate.status == "COMPLETE"
                and candidate.source_generation == state.current_generation
                and candidate.policy_revision_id == active.save_token
            ):
                latest_run = candidate
                break
        if latest_run is not None:
            loss_date = latest_run.proposed_trade_date
            if loss_date is not None:
                metrics = latest_run.metrics if isinstance(latest_run.metrics, dict) else {}
                owner_assessments = metrics.get("sale_wash_assessments")
                selected_losses = session.execute(
                    select(
                        Security.ticker,
                        RecommendationSelectedLot.broker_lot_id,
                        RecommendationSelectedLot.realized_pl_usd,
                    )
                    .select_from(RecommendationGroup)
                    .join(
                        RecommendationGroupLeg,
                        RecommendationGroup.id == RecommendationGroupLeg.group_id,
                    )
                    .join(RecommendationLeg, RecommendationGroupLeg.leg_id == RecommendationLeg.id)
                    .join(
                        RecommendationSelectedLot,
                        RecommendationSelectedLot.leg_id == RecommendationLeg.id,
                    )
                    .join(Security, Security.id == RecommendationLeg.security_id)
                    .where(
                        RecommendationGroup.run_id == latest_run.id,
                        RecommendationGroup.selected.is_(True),
                        RecommendationLeg.side == "SELL",
                        RecommendationSelectedLot.selected.is_(True),
                    )
                ).all()
                selected_loss_tickers: dict[str, str] = {}
                if isinstance(owner_assessments, list):
                    assessments_by_lot: dict[tuple[str, str], dict[str, object]] = {}
                    for assessment in owner_assessments:
                        if not isinstance(assessment, dict):
                            continue
                        ticker = assessment.get("ticker")
                        broker_lot_id = assessment.get("broker_lot_id")
                        if isinstance(ticker, str) and isinstance(broker_lot_id, str):
                            assessments_by_lot[(ticker.upper(), broker_lot_id)] = assessment
                    for ticker, broker_lot_id, _realized_pl in selected_losses:
                        assessment = assessments_by_lot.get((ticker.upper(), broker_lot_id))
                        if assessment is None:
                            continue
                        no_buy_through_value = assessment.get("no_buy_through")
                        next_eligible_value = assessment.get("next_eligible_purchase_date")
                        if not isinstance(no_buy_through_value, str) or not isinstance(
                            next_eligible_value, str
                        ):
                            continue
                        try:
                            no_buy_through = date.fromisoformat(no_buy_through_value)
                            next_eligible = date.fromisoformat(next_eligible_value)
                        except ValueError:
                            continue
                        if no_buy_through != loss_date + timedelta(
                            days=30
                        ) or next_eligible != no_buy_through + timedelta(days=1):
                            continue
                        selected_loss_tickers[ticker] = next_eligible.isoformat()
                proposed = [
                    {
                        "run_id": latest_run.id,
                        "ticker": ticker,
                        "trigger": "proposed_loss_sale",
                        "loss_sale_date": loss_date.isoformat(),
                        "source": "Optimizer recommendation; not an executed trade",
                        "next_eligible_purchase_date": selected_loss_tickers[ticker],
                        "validation": "not_live_validated",
                    }
                    for ticker in sorted(selected_loss_tickers)
                ]
    return {
        "source": account.source,
        "history": history,
        "acquisitions": acquisitions,
        "current_restrictions": [],
        "proposed_restrictions": proposed,
        "warnings": [
            "Transaction history is derived from the last completed account sync",
            "historical realized-loss lot attribution is unavailable, so current restrictions are not inferred",
            "Proposed wash-sale restrictions are advisory and not validated against live execution",
        ],
    }
