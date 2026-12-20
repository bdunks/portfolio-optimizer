from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session
from starlette.responses import Response

from app.dependencies import AppRuntime, get_runtime, get_session
from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import (
    OptimizerActiveOperationResponse,
    OptimizerExportJSONResponse,
    OptimizerOperationAccepted,
    OptimizerOperationResponse,
    OptimizerRecommendationsResponse,
    OptimizerRunInput,
    OptimizerSelectionInput,
    WashSalesResponse,
)
from app.services.optimizer_service import get_run, real_run_recommendations
from app.services.run_export import export_run
from app.services.wash_sales import wash_sales

router = APIRouter()
session_dependency = Depends(get_session)
runtime_dependency = Depends(get_runtime)

EXPORT_RESPONSES: dict[int | str, dict[str, Any]] = {
    **API_ERROR_RESPONSES,
    200: {
        "model": OptimizerExportJSONResponse,
        "description": "JSON document or CSV download; selected by the format query parameter",
        "content": {"text/csv": {"schema": {"type": "string"}}},
    },
}


@router.post(
    "/api/v1/optimizer/runs",
    status_code=202,
    response_model=OptimizerOperationAccepted,
    responses=API_ERROR_RESPONSES,
)
async def create_optimizer_run(
    payload: OptimizerRunInput,
    request: Request,
    runtime: AppRuntime = runtime_dependency,
) -> OptimizerOperationAccepted:
    return await runtime.optimizer_operations.start(
        payload, correlation_id=request.state.correlation_id
    )


@router.post(
    "/api/v1/optimizer/runs/{run_id}/selection",
    status_code=202,
    response_model=OptimizerOperationAccepted,
    responses=API_ERROR_RESPONSES,
)
async def optimizer_run_selection(
    run_id: str,
    payload: OptimizerSelectionInput,
    request: Request,
    runtime: AppRuntime = runtime_dependency,
) -> OptimizerOperationAccepted:
    return await runtime.optimizer_operations.start(
        payload, run_id=run_id, correlation_id=request.state.correlation_id
    )


@router.get(
    "/api/v1/optimizer/operations/active",
    response_model=OptimizerActiveOperationResponse,
    responses=API_ERROR_RESPONSES,
)
async def active_optimizer_operation(
    runtime: AppRuntime = runtime_dependency,
) -> OptimizerActiveOperationResponse:
    operations = runtime.optimizer_operations
    return OptimizerActiveOperationResponse(
        starts_available=operations.starts_available, operation=operations.active()
    )


@router.get(
    "/api/v1/optimizer/operations/{operation_id}",
    response_model=OptimizerOperationResponse,
    responses=API_ERROR_RESPONSES,
)
async def optimizer_operation_status(
    operation_id: UUID,
    runtime: AppRuntime = runtime_dependency,
) -> OptimizerOperationResponse:
    return await runtime.optimizer_operations.status(str(operation_id))


@router.post(
    "/api/v1/optimizer/operations/{operation_id}/cancel",
    response_model=OptimizerOperationResponse,
    responses=API_ERROR_RESPONSES,
)
async def cancel_optimizer_operation(
    operation_id: UUID,
    runtime: AppRuntime = runtime_dependency,
) -> OptimizerOperationResponse:
    return await runtime.optimizer_operations.cancel(str(operation_id))


@router.get(
    "/api/v1/optimizer/runs/{run_id}/recommendations",
    response_model=OptimizerRecommendationsResponse,
    responses=API_ERROR_RESPONSES,
)
def optimizer_run_recommendations(
    run_id: str,
    basket_revision: int | None = Query(default=None, ge=0),
    session: Session = session_dependency,
) -> dict[str, Any]:
    with session.begin():
        run = get_run(session, run_id, expected_revision=basket_revision)
        return real_run_recommendations(session, run)


@router.get(
    "/api/v1/optimizer/runs/{run_id}/export", response_model=None, responses=EXPORT_RESPONSES
)
def export_optimizer_run(
    run_id: str,
    basket_revision: int = Query(ge=0),
    format: str = Query(default="json", pattern="^(json|csv)$"),
    session: Session = session_dependency,
) -> Response:
    with session.begin():
        run = get_run(session, run_id, expected_revision=basket_revision)
        media_type, content = export_run(session, run, format)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="optimizer-run-{run.id}.{format}"'},
    )


@router.get("/api/v1/wash-sales", response_model=WashSalesResponse, responses=API_ERROR_RESPONSES)
def wash_sales_endpoint(session: Session = session_dependency) -> dict[str, Any]:
    return wash_sales(session)
