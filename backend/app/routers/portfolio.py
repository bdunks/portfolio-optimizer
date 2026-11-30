from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Account, Policy, SyncState
from app.dependencies import AppRuntime, get_runtime, get_session
from app.domain.decimal_math import exact_difference
from app.domain.portfolio_accounting import evaluate_portfolio
from app.domain.trade_dates import resolve_proposed_trade_date
from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import PortfolioResponse, SyncResponseDTO
from app.services.errors import AppError
from app.services.financial_input_loader import load_financial_inputs
from app.services.portfolio_presentation import present_portfolio_evaluation
from app.services.sync import sync_portfolio

router = APIRouter()
session_dependency = Depends(get_session)
runtime_dependency = Depends(get_runtime)


@router.post(
    "/api/v1/portfolio/sync", response_model=SyncResponseDTO, responses=API_ERROR_RESPONSES
)
def sync_endpoint(request: Request, runtime: AppRuntime = runtime_dependency) -> dict[str, Any]:
    if runtime.broker is None:
        raise AppError(
            "broker_unavailable",
            "Portfolio sync is unavailable unless a read-only broker adapter is configured",
            status_code=503,
            details={"available": False},
        )
    return sync_portfolio(
        runtime.session_factory,
        runtime.broker,
        correlation_id=request.state.correlation_id,
        publication_hook=runtime.publication_hook,
    )


@router.get("/api/v1/portfolio", response_model=PortfolioResponse, responses=API_ERROR_RESPONSES)
def portfolio(
    session: Session = session_dependency,
) -> dict[str, Any]:
    account = session.get(Account, 1)
    state = session.get(SyncState, 1)
    if account is None:
        return {
            "status": "not_synced",
            "account": None,
            "as_of": None,
            "cash_usd": "0",
            "portfolio_total_usd": "0",
            "positions": [],
            "coverage": state.coverage if state else {},
            "sync": _sync_status(state),
            "allocation": {"current": None, "proposed": None, "target": None},
            "us_transition": None,
        }

    active_policy = session.scalar(select(Policy).where(Policy.id == 1))
    proposed_trade_date = resolve_proposed_trade_date(None)
    inputs = load_financial_inputs(
        session,
        account,
        state,
        active_policy,
        proposed_trade_date,
        include_tax_lots=False,
        include_transactions=False,
        require_resolved_assignments=False,
    )
    positions = inputs.positions
    quotes_by_ticker = {row.ticker: row for row in inputs.quotes}

    evaluation = evaluate_portfolio(inputs, allow_unassigned_current_positions=True)
    portfolio_total = evaluation.current.portfolio_total_usd
    total_positions = exact_difference(portfolio_total, account.cash_usd)
    position_rows: list[dict[str, Any]] = []
    unresolved: list[str] = []
    for position in positions:
        quote = quotes_by_ticker.get(position.ticker)
        assignment = position.assignment
        if assignment is None:
            unresolved.append(position.ticker)
        position_rows.append(
            {
                "ticker": position.ticker,
                "asset_type": position.asset_type,
                "shares": str(position.shares),
                "market_value_usd": str(position.market_value_usd),
                "last_price_usd": str(quote.last_usd)
                if quote and quote.last_usd is not None
                else None,
                "quote_source": quote.source if quote else None,
                "quote_as_of": quote.as_of if quote else None,
                "sleeve_key": assignment.sleeve_key if assignment is not None else None,
            }
        )

    allocation: Any = {"current": None, "proposed": None, "target": None}
    us_transition: Any = None
    if active_policy:
        presentation = present_portfolio_evaluation(
            evaluation,
            policy=inputs.policy.allocation,
        )
        allocation = presentation["allocation"]
        us_transition = presentation["us_transition"]
    return {
        "status": "ready",
        "source": account.source,
        "account": {
            "display_name": account.display_name,
            "account_type": account.account_type,
            "tax_treatment": account.tax_treatment,
        },
        "as_of": account.as_of,
        "cash_usd": str(account.cash_usd),
        "settled_buying_power_usd": str(account.settled_buying_power_usd),
        "positions_market_value_usd": str(total_positions),
        "portfolio_total_usd": str(portfolio_total),
        "position_count": len(positions),
        "positions": position_rows,
        "unassigned_tickers": sorted(set(unresolved)),
        "coverage": state.coverage if state else {},
        "sync": _sync_status(state),
        "allocation": allocation,
        "us_transition": us_transition,
    }


def _sync_status(state: SyncState | None) -> dict[str, Any]:
    if state is None:
        return {
            "generation": 0,
            "complete": False,
            "started_at": None,
            "completed_at": None,
            "last_error_code": None,
            "last_error_summary": None,
        }
    return {
        "generation": state.current_generation,
        "complete": state.complete,
        "started_at": state.started_at,
        "completed_at": state.completed_at,
        "last_error_code": state.last_error_code,
        "last_error_summary": state.last_error_summary,
    }
