from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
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
    OrderReceiptLink,
    OrderReservationDeletion,
    OrderReviewInput,
    OrderSubmission,
    PositionCheckResponse,
)
from app.services.errors import AppError
from app.services.order_preview import request_preview
from app.services.order_recovery import (
    delete_reservation,
    link_receipt,
    list_submissions,
    observe_orders,
    sale_targets,
)
from app.services.order_submission import place_approved

SNAPSHOT_BLOCKER = "Live order placement is disabled in worktree snapshots."
router = APIRouter()
debug_router = APIRouter(include_in_schema=False)
runtime_dependency = Depends(get_runtime)
session_dependency = Depends(get_session)


@debug_router.post("/api/v1/debug/inspect/{action}")
def inspect_order(
    action: Literal["orders", "position", "funding", "activity", "transaction"],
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
                        result = check_orders(request, runtime, session)
                case "position":
                    result = check_position(value, runtime)
                case "funding":
                    result = broker.check_funding(value)
                case "activity":
                    with runtime.session_factory() as session:
                        result = check_activity(value, runtime, session)
                case "transaction":
                    result = broker.inspect_order_probe(value)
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
def submissions(
    session: Session = session_dependency, runtime: AppRuntime = runtime_dependency
) -> list[OrderSubmission]:
    with session.begin():
        return list_submissions(session, allow_deletion=not runtime.active_placements)


@router.post(
    "/api/v1/orders/delete-reservation",
    status_code=204,
    response_class=Response,
    responses=API_ERROR_RESPONSES,
)
def delete_order_reservation(
    payload: OrderReservationDeletion, runtime: AppRuntime = runtime_dependency
) -> Response:
    with runtime.session_factory.begin() as session:
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        if runtime.active_placements:
            raise AppError(
                "order_placement_pending",
                "Wait for order submission to finish, then refresh submissions.",
                status_code=409,
            )
        delete_reservation(session, payload)
    return Response(status_code=204)


@router.post(
    "/api/v1/orders/link-receipt",
    status_code=204,
    response_class=Response,
    responses=API_ERROR_RESPONSES,
)
def link_order_receipt(
    payload: OrderReceiptLink, runtime: AppRuntime = runtime_dependency
) -> Response:
    if not payload.confirmed_placement or runtime.active_placements:
        raise AppError(
            "order_link_conflict",
            "Wait for placement and confirm the original receipt.",
            status_code=409,
        )
    if not isinstance(runtime.broker, EtradeReadAdapter):
        raise AppError("broker_unavailable", "Order checks require E*TRADE.", status_code=503)
    account_key, listing, _ = runtime.broker.check_sales(set())
    with runtime.session_factory.begin() as session:
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        if runtime.active_placements:
            raise AppError(
                "order_placement_pending", "Wait for submission to finish.", status_code=409
            )
        link_receipt(session, payload, account_key, listing)
    return Response(status_code=204)


@router.post("/api/v1/orders/check", responses=API_ERROR_RESPONSES)
def check_orders(
    request: Request,
    runtime: AppRuntime = runtime_dependency,
    session: Session = session_dependency,
) -> OrderCheckResponse:
    if not isinstance(runtime.broker, EtradeReadAdapter):
        raise AppError("broker_unavailable", "Order checks require E*TRADE.", status_code=503)
    with session.begin():
        revision, sale_ids = sale_targets(session)
    account_key, listing, fills = runtime.broker.check_sales(sale_ids)
    with session.begin():
        observe_orders(
            session,
            listing,
            fills=fills,
            expected_revision=revision,
            account_key=account_key,
            correlation_id=request.state.correlation_id,
        )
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


@router.post("/api/v1/orders/{leg_id}/preview", responses=API_ERROR_RESPONSES)
def preview_order(
    leg_id: str,
    payload: OrderReviewInput,
    runtime: AppRuntime = runtime_dependency,
    session: Session = session_dependency,
) -> OrderPreviewResponse:

    if not isinstance(runtime.broker, EtradeReadAdapter):
        raise AppError("broker_unavailable", "Order preview requires E*TRADE.", status_code=503)
    result, binding = request_preview(session, runtime.broker, leg_id, payload)
    if runtime.worktree_snapshot:
        result.blockers.append(SNAPSHOT_BLOCKER)
    if not result.blockers and not result.broker.blockers:
        result.approval_token = binding
    return result


@router.post("/api/v1/orders/{leg_id}/submit", responses=API_ERROR_RESPONSES)
def submit_order(
    leg_id: str,
    payload: OrderApproval,
    runtime: AppRuntime = runtime_dependency,
) -> OrderReceipt:
    # A committed intent is visible while the single broker POST can still be in flight.
    if runtime.worktree_snapshot:
        raise AppError("worktree_placement_disabled", SNAPSHOT_BLOCKER, status_code=403)
    attempt = object()
    runtime.active_placements.add(attempt)
    try:
        return OrderReceipt(broker_order_id=place_approved(runtime, leg_id, payload))
    finally:
        runtime.active_placements.remove(attempt)
