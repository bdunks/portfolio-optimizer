from __future__ import annotations

from fastapi import APIRouter

from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import ErrorEnvelope
from app.services.errors import AppError

router = APIRouter()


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
