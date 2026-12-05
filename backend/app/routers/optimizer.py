from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session
from starlette.responses import Response

from app.broker.etrade_read import EtradeReadAdapter
from app.dependencies import AppRuntime, get_runtime, get_session
from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import (
    OptimizerExportJSONResponse,
    OptimizerLotReviewIntentInput,
    OptimizerRecommendationsResponse,
    OptimizerRunInput,
    OptimizerSelectionInput,
    WashSalesResponse,
)
from app.services.optimizer_service import (
    apply_real_lot_review_intent,
    apply_real_selection,
    create_production_run,
    get_run,
    real_run_recommendations,
)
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
    status_code=201,
    response_model=OptimizerRecommendationsResponse,
    responses=API_ERROR_RESPONSES,
)
async def create_optimizer_run(
    payload: OptimizerRunInput,
    request: Request,
    session: Session = session_dependency,
    runtime: AppRuntime = runtime_dependency,
) -> dict[str, Any]:
    run = await create_production_run(
        session,
        payload,
        runtime.optimizer_supervisor,
        runtime.optimizer_validation_executor,
        correlation_id=request.state.correlation_id,
        quote_reader=(runtime.broker if isinstance(runtime.broker, EtradeReadAdapter) else None),
    )
    return real_run_recommendations(session, get_run(session, run.id))


@router.get(
    "/api/v1/optimizer/runs/{run_id}/recommendations",
    response_model=OptimizerRecommendationsResponse,
    responses=API_ERROR_RESPONSES,
)
def optimizer_run_recommendations(
    run_id: str, session: Session = session_dependency
) -> dict[str, Any]:
    return real_run_recommendations(session, get_run(session, run_id))


@router.post(
    "/api/v1/optimizer/runs/{run_id}/selection",
    response_model=OptimizerRecommendationsResponse,
    responses=API_ERROR_RESPONSES,
)
async def optimizer_run_selection(
    run_id: str,
    payload: OptimizerSelectionInput,
    request: Request,
    session: Session = session_dependency,
    runtime: AppRuntime = runtime_dependency,
) -> dict[str, Any]:
    run = await apply_real_selection(
        session,
        run_id,
        payload,
        runtime.optimizer_supervisor,
        runtime.optimizer_validation_executor,
        correlation_id=request.state.correlation_id,
    )
    return real_run_recommendations(session, get_run(session, run.id))


@router.post(
    "/api/v1/optimizer/runs/{run_id}/lot-review-intent",
    response_model=OptimizerRecommendationsResponse,
    responses=API_ERROR_RESPONSES,
    description=(
        "Atomically replace the real optimizer basket with the requested broker lots. "
        "The source generation must match; requests are rejected without mutation when unsupported "
        "or infeasible. This request does not approve or place orders."
    ),
)
async def optimizer_run_lot_review_intent(
    run_id: str,
    payload: OptimizerLotReviewIntentInput,
    request: Request,
    session: Session = session_dependency,
    runtime: AppRuntime = runtime_dependency,
) -> dict[str, Any]:
    run = await apply_real_lot_review_intent(
        session,
        run_id,
        payload,
        runtime.optimizer_supervisor,
        runtime.optimizer_validation_executor,
        correlation_id=request.state.correlation_id,
    )
    return real_run_recommendations(session, get_run(session, run.id))


@router.get(
    "/api/v1/optimizer/runs/{run_id}/export", response_model=None, responses=EXPORT_RESPONSES
)
def export_optimizer_run(
    run_id: str,
    format: str = Query(default="json", pattern="^(json|csv)$"),
    session: Session = session_dependency,
) -> Response:
    run = get_run(session, run_id)
    media_type, content = export_run(session, run, format)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="optimizer-run-{run.id}.{format}"'},
    )


@router.get("/api/v1/wash-sales", response_model=WashSalesResponse, responses=API_ERROR_RESPONSES)
def wash_sales_endpoint(session: Session = session_dependency) -> dict[str, Any]:
    return wash_sales(session)
