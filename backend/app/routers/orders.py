from __future__ import annotations

from fastapi import APIRouter, Depends

from app.broker.etrade_read import EtradeReadAdapter
from app.dependencies import AppRuntime, get_runtime
from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import ErrorEnvelope, OrderCheckResponse, PositionCheckResponse
from app.services.errors import AppError

router = APIRouter()
runtime_dependency = Depends(get_runtime)


@router.post("/api/v1/orders/check", responses=API_ERROR_RESPONSES)
def check_orders(runtime: AppRuntime = runtime_dependency) -> OrderCheckResponse:
    if not isinstance(runtime.broker, EtradeReadAdapter):
        raise AppError("broker_unavailable", "Order checks require E*TRADE.", status_code=503)
    return runtime.broker.check_orders()


@router.post("/api/v1/orders/check-position", responses=API_ERROR_RESPONSES)
def check_position(ticker: str, runtime: AppRuntime = runtime_dependency) -> PositionCheckResponse:
    if not isinstance(runtime.broker, EtradeReadAdapter):
        raise AppError("broker_unavailable", "Position checks require E*TRADE.", status_code=503)
    return runtime.broker.check_position(ticker.strip().upper())


@router.post(
    "/api/v1/orders/{leg_id}/preview",
    status_code=503,
    response_model=ErrorEnvelope,
    responses=API_ERROR_RESPONSES,
)
def disabled_order_preview(leg_id: str) -> None:
    del leg_id
    raise AppError(
        "order_workflow_unavailable",
        "Order preview is disabled until the final implementation phase",
        status_code=503,
        details={"available": False, "actionable": False, "phase": 5},
    )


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
