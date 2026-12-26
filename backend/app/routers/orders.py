from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.broker.etrade_read import EtradeReadAdapter
from app.dependencies import AppRuntime, get_runtime, get_session
from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import (
    ErrorEnvelope,
    FundingCheckResponse,
    OrderActivityResponse,
    OrderCheckResponse,
    OrderPreviewResponse,
    OrderReviewInput,
    OrderReviewResponse,
    OrderSubmission,
    PositionCheckResponse,
)
from app.services.errors import AppError
from app.services.optimizer_service import resolve_order
from app.services.order_preview import request_preview
from app.services.order_recovery import list_submissions, observe_orders

router = APIRouter()
debug_router = APIRouter(include_in_schema=False)
runtime_dependency = Depends(get_runtime)
session_dependency = Depends(get_session)


@debug_router.post("/api/v1/debug/individual-fills/{session_id}")
def individual_fills(session_id: UUID, runtime: AppRuntime = runtime_dependency) -> str:
    if not isinstance(runtime.broker, EtradeReadAdapter):
        raise AppError("broker_unavailable", "Order checks require E*TRADE.", status_code=503)
    return runtime.broker.record_order_probe(session_id, None)


@debug_router.post("/api/v1/debug/transaction-details/{session_id}")
def transaction_details(
    session_id: UUID, transaction_id: str, runtime: AppRuntime = runtime_dependency
) -> str:
    if not isinstance(runtime.broker, EtradeReadAdapter):
        raise AppError("broker_unavailable", "Transaction checks require E*TRADE.", status_code=503)
    return runtime.broker.record_order_probe(session_id, transaction_id)


@router.get("/api/v1/orders/submissions", responses=API_ERROR_RESPONSES)
def submissions(session: Session = session_dependency) -> list[OrderSubmission]:
    with session.begin():
        return list_submissions(session)


@router.post("/api/v1/orders/check", responses=API_ERROR_RESPONSES)
def check_orders(
    runtime: AppRuntime = runtime_dependency, session: Session = session_dependency
) -> OrderCheckResponse:
    if not isinstance(runtime.broker, EtradeReadAdapter):
        raise AppError("broker_unavailable", "Order checks require E*TRADE.", status_code=503)
    listing = runtime.broker.check_orders()
    with session.begin():
        observe_orders(session, listing)
    return listing


@router.post("/api/v1/orders/check-funding", responses=API_ERROR_RESPONSES)
def check_funding(
    request: Request, ticker: str, runtime: AppRuntime = runtime_dependency
) -> FundingCheckResponse:
    if not isinstance(runtime.broker, EtradeReadAdapter):
        raise AppError("broker_unavailable", "Funding checks require E*TRADE.", status_code=503)
    if len(request.query_params.getlist("ticker")) != 1:
        raise AppError(
            "etrade_funding_ticker_invalid", "Enter one stock or ETF ticker.", status_code=422
        )
    return runtime.broker.check_funding(ticker)


@router.post("/api/v1/orders/check-activity", responses=API_ERROR_RESPONSES)
def check_activity(
    order_id: str, runtime: AppRuntime = runtime_dependency, session: Session = session_dependency
) -> OrderActivityResponse:
    if not isinstance(runtime.broker, EtradeReadAdapter):
        raise AppError("broker_unavailable", "Activity checks require E*TRADE.", status_code=503)
    activity = runtime.broker.check_activity(order_id)
    with session.begin():
        observe_orders(session, activity.listing, activity)
    return activity


@router.post("/api/v1/orders/check-position", responses=API_ERROR_RESPONSES)
def check_position(ticker: str, runtime: AppRuntime = runtime_dependency) -> PositionCheckResponse:
    if not isinstance(runtime.broker, EtradeReadAdapter):
        raise AppError("broker_unavailable", "Position checks require E*TRADE.", status_code=503)
    return runtime.broker.check_position(ticker.strip().upper())


@router.post("/api/v1/orders/{leg_id}/review", responses=API_ERROR_RESPONSES)
def review_order(
    leg_id: str, payload: OrderReviewInput, session: Session = session_dependency
) -> OrderReviewResponse:
    with session.begin():
        return resolve_order(session, leg_id, payload).review


@router.post("/api/v1/orders/{leg_id}/preview", responses=API_ERROR_RESPONSES)
def preview_order(
    leg_id: str,
    payload: OrderReviewInput,
    runtime: AppRuntime = runtime_dependency,
    session: Session = session_dependency,
) -> OrderPreviewResponse:

    if not isinstance(runtime.broker, EtradeReadAdapter):
        raise AppError("broker_unavailable", "Order preview requires E*TRADE.", status_code=503)
    return request_preview(session, runtime.broker, leg_id, payload)


@router.post(
    "/api/v1/orders/{leg_id}/submit",
    status_code=503,
    response_model=ErrorEnvelope,
    responses=API_ERROR_RESPONSES,
)
def disabled_order_submit(leg_id: str) -> None:
    del leg_id
    raise AppError(
        "order_workflow_unavailable",
        "Order submission is disabled until the final implementation phase",
        status_code=503,
        details={"available": False, "actionable": False, "phase": 5},
    )
