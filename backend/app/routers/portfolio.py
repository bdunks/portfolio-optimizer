from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.broker.etrade_read import EtradeReadAdapter
from app.db.models import Account, Policy, SyncState
from app.dependencies import AppRuntime, get_runtime, get_session
from app.domain.decimal_math import exact_difference
from app.domain.financial_inputs import configured_buy_candidates
from app.domain.portfolio_accounting import (
    evaluate_portfolio,
    planning_mark_fraction_from_inputs,
    position_market_value,
)
from app.domain.trade_dates import resolve_proposed_trade_date
from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import (
    ActiveSyncResponse,
    OperationAccepted,
    PortfolioResponse,
    PriceRefreshResponse,
    SyncOperationResponse,
    SyncRequest,
)
from app.services.errors import AppError
from app.services.financial_input_loader import load_financial_inputs
from app.services.portfolio_presentation import (
    present_current_sleeves,
    present_portfolio_evaluation,
)
from app.services.sync import refresh_prices

router = APIRouter()
session_dependency = Depends(get_session)
runtime_dependency = Depends(get_runtime)


@router.post(
    "/api/v1/portfolio/sync",
    status_code=202,
    response_model=OperationAccepted,
    responses=API_ERROR_RESPONSES,
)
async def sync_endpoint(
    payload: SyncRequest, request: Request, runtime: AppRuntime = runtime_dependency
) -> OperationAccepted:
    return await runtime.sync_operations.start(
        payload.request_id,
        payload.scope,
        request.state.correlation_id,
        runtime.broker,
        runtime.publication_hook,
    )


@router.get("/api/v1/portfolio/sync/operations/active", responses=API_ERROR_RESPONSES)
async def active_sync(runtime: AppRuntime = runtime_dependency) -> ActiveSyncResponse:
    return ActiveSyncResponse(operation=runtime.sync_operations.active)


@router.get("/api/v1/portfolio/sync/operations/{operation_id}", responses=API_ERROR_RESPONSES)
async def sync_status(
    operation_id: UUID, runtime: AppRuntime = runtime_dependency
) -> SyncOperationResponse:
    return await runtime.sync_operations.status(operation_id)


@router.post(
    "/api/v1/portfolio/refresh-prices",
    response_model=PriceRefreshResponse,
    responses=API_ERROR_RESPONSES,
)
def refresh_prices_endpoint(runtime: AppRuntime = runtime_dependency) -> PriceRefreshResponse:
    if not isinstance(runtime.broker, EtradeReadAdapter):
        raise AppError(
            "broker_unavailable",
            "Refresh Prices requires a configured E*TRADE read adapter",
            status_code=503,
        )
    return refresh_prices(runtime.session_factory, runtime.broker)


@router.get("/api/v1/portfolio", response_model=PortfolioResponse, responses=API_ERROR_RESPONSES)
def portfolio(
    session: Session = session_dependency,
) -> dict[str, Any]:
    account = session.get(Account, 1)
    state = session.get(SyncState, 1)
    coverage = (
        {key: value for key, value in state.coverage.items() if key != "unrefreshed_tickers"}
        if state
        else {}
    )
    if account is None:
        return {
            "status": "not_synced",
            "account": None,
            "as_of": None,
            "cash_usd": "0",
            "portfolio_total_usd": "0",
            "positions": [],
            "coverage": coverage,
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

    unpriced: list[str] = []
    position_rows: list[dict[str, Any]] = []
    unresolved: list[str] = []
    for position in positions:
        market_value = position_market_value(inputs, position)
        quote = quotes_by_ticker.get(position.ticker)
        if market_value is None:
            unpriced.append(position.ticker)
            quote = None
        assignment = position.assignment
        if assignment is None:
            unresolved.append(position.ticker)
        position_rows.append(
            {
                "ticker": position.ticker,
                "asset_type": position.asset_type,
                "shares": str(position.shares),
                "market_value_usd": str(market_value) if market_value is not None else None,
                "quote_status": quote.quote_status if quote else None,
                "last_price_usd": str(quote.last_usd)
                if quote and quote.last_usd is not None
                else None,
                "quote_source": quote.source if quote else None,
                "quote_as_of": quote.as_of if quote else None,
                "sleeve_key": assignment.sleeve_key if assignment is not None else None,
            }
        )

    allocation: Any = {"current": None, "proposed": None, "target": None}
    current_sleeves = None
    us_transition: Any = None
    evaluation = (
        None if unpriced else evaluate_portfolio(inputs, allow_unassigned_current_positions=True)
    )
    portfolio_total = evaluation.current.portfolio_total_usd if evaluation else None
    if active_policy and evaluation is not None:
        presentation = present_portfolio_evaluation(
            evaluation,
            policy=inputs.policy.allocation,
        )
        allocation = presentation["allocation"]
        current_sleeves = present_current_sleeves(
            evaluation.current_exact, policy=inputs.policy.allocation
        )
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
        "positions_market_value_usd": (
            str(exact_difference(portfolio_total, account.cash_usd))
            if portfolio_total is not None
            else None
        ),
        "portfolio_total_usd": str(portfolio_total) if portfolio_total is not None else None,
        "unpriced_tickers": sorted(unpriced),
        "unpriced_candidates": sorted(
            candidate.ticker
            for candidate in configured_buy_candidates(inputs)
            if inputs.position_for(candidate.ticker) is None
            and planning_mark_fraction_from_inputs(inputs, candidate.ticker) is None
        )
        if inputs.uses_etrade_market_quotes
        else [],
        "prices_updated_at": state.prices_updated_at if state else None,
        "unrefreshed_tickers": list(state.unrefreshed_tickers) if state else [],
        "position_count": len(positions),
        "positions": position_rows,
        "unassigned_tickers": sorted(set(unresolved)),
        "coverage": coverage,
        "sync": _sync_status(state),
        "allocation": allocation,
        "current_sleeves": current_sleeves,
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
        "omitted_tickers": state.omitted_tickers,
        "complete": state.complete,
        "started_at": state.started_at,
        "completed_at": state.completed_at,
        "last_error_code": state.last_error_code,
        "last_error_summary": state.last_error_summary,
    }
