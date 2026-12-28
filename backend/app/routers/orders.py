from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.broker.etrade_read import EtradeReadAdapter
from app.dependencies import AppRuntime, get_runtime, get_session
from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import (
    FundingCheckResponse,
    OrderActivityResponse,
    OrderApproval,
    OrderCheckResponse,
    OrderPreviewResponse,
    OrderReceipt,
    OrderReviewInput,
    OrderReviewResponse,
    OrderSubmission,
    PositionCheckResponse,
)
from app.services.errors import AppError
from app.services.optimizer_service import read_order_ticket
from app.services.order_preview import request_preview
from app.services.order_recovery import list_submissions, observe_orders
from app.services.order_submission import place_approved

router = APIRouter()
debug_router = APIRouter(include_in_schema=False)
runtime_dependency = Depends(get_runtime)
session_dependency = Depends(get_session)


@debug_router.post("/api/v1/debug/inspect/{action}")
def inspect_order(
    action: Literal["orders", "position", "funding", "activity", "fills", "transaction"],
    request: Request,
    value: str = Query(default="", max_length=128),
    runtime: AppRuntime = runtime_dependency,
) -> dict[str, object]:
    broker = runtime.broker
    if not isinstance(broker, EtradeReadAdapter) or broker.recorder is None:
        raise AppError("broker_unavailable", "Order checks require E*TRADE.", status_code=503)
    value = value.strip()
    if action in {"position", "funding", "activity", "transaction"} and not value:
        raise AppError(
            "inspection_input_required", "Enter a ticker or select a record.", status_code=422
        )

    result: (
        OrderCheckResponse
        | OrderActivityResponse
        | PositionCheckResponse
        | FundingCheckResponse
        | str
    )
    with broker.recorder.inspect() as reads:
        try:
            match action:
                case "orders":
                    with runtime.session_factory() as session:
                        result = check_orders(runtime, session)
                case "position":
                    result = check_position(value, runtime)
                case "funding":
                    result = broker.check_funding(value)
                case "activity":
                    with runtime.session_factory() as session:
                        result = check_activity(value, runtime, session)
                case "fills" | "transaction":
                    result = broker.inspect_order_probe(value if action == "transaction" else None)
        except AppError as exc:
            return {
                "reads": reads,
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                    "status": exc.status_code,
                    "correlation_id": getattr(request.state, "correlation_id", None),
                },
            }
    return {"reads": reads, "result": result}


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
        return read_order_ticket(session, leg_id, payload)


@router.post("/api/v1/orders/{leg_id}/preview", responses=API_ERROR_RESPONSES)
def preview_order(
    leg_id: str,
    payload: OrderReviewInput,
    runtime: AppRuntime = runtime_dependency,
    session: Session = session_dependency,
) -> OrderPreviewResponse:

    if not isinstance(runtime.broker, EtradeReadAdapter):
        raise AppError("broker_unavailable", "Order preview requires E*TRADE.", status_code=503)
    release = runtime.placement
    result, binding = request_preview(session, runtime.broker, leg_id, payload)
    if (
        release
        and runtime.placement is release
        and (release.run_id, release.basket_revision, release.leg_id)
        == (str(payload.run_id), payload.basket_revision, leg_id)
        and not result.blockers
        and not result.broker.blockers
    ):
        result.approval_token = binding
    return result


@router.post("/api/v1/orders/stop", status_code=204, responses=API_ERROR_RESPONSES)
def stop_placement(runtime: AppRuntime = runtime_dependency) -> None:
    runtime.placement = None


def require_placement(request: Request, runtime: AppRuntime = runtime_dependency) -> None:
    if runtime.placement is None:
        raise AppError(
            "order_workflow_unavailable", "Order placement is disabled.", status_code=503
        )
    if len(request.headers.getlist("origin")) != 1:
        raise AppError("origin_not_allowed", "A browser Origin is required.", status_code=403)


@router.post(
    "/api/v1/orders/{leg_id}/submit",
    dependencies=[Depends(require_placement)],
    responses=API_ERROR_RESPONSES,
)
def submit_order(
    leg_id: str,
    payload: OrderApproval,
    runtime: AppRuntime = runtime_dependency,
) -> OrderReceipt:
    return OrderReceipt(broker_order_id=place_approved(runtime, leg_id, payload))
