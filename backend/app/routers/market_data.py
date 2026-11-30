from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime

from fastapi import APIRouter, Depends

from app.dependencies import AppRuntime, get_runtime
from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import ExposureCacheTickerResponse
from app.services.errors import AppError
from app.services.exposure_cache import (
    ExposureCacheTickerStatus,
    get_exposure_cache_status,
    refresh_exposure_cache,
)

router = APIRouter()

runtime_dependency = Depends(get_runtime)


@router.post(
    "/api/v1/market-data/exposures/refresh",
    response_model=list[ExposureCacheTickerResponse],
    responses=API_ERROR_RESPONSES,
)
def refresh_exposure_cache_endpoint(
    runtime: AppRuntime = runtime_dependency,
) -> list[ExposureCacheTickerResponse]:
    clock = runtime.exposure_clock or (lambda: datetime.now(UTC))
    statuses = refresh_exposure_cache(
        runtime.session_factory,
        runtime.exposure_sources,
        clock=clock,
        client=runtime.exposure_client,
    )
    return [_exposure_cache_response(status) for status in statuses]


@router.get(
    "/api/v1/market-data/exposures/cache",
    response_model=list[ExposureCacheTickerResponse],
    responses=API_ERROR_RESPONSES,
)
def exposure_cache_status(
    runtime: AppRuntime = runtime_dependency,
) -> list[ExposureCacheTickerResponse]:
    if not runtime.exposure_sources:
        return []
    clock = runtime.exposure_clock or (lambda: datetime.now(UTC))
    evaluation_time = clock()
    if evaluation_time.tzinfo is None or evaluation_time.utcoffset() is None:
        raise AppError("exposure_clock_invalid", "Exposure cache clock must be timezone-aware")
    with runtime.session_factory() as session:
        statuses = get_exposure_cache_status(
            session,
            runtime.exposure_sources,
            evaluation_date=evaluation_time.astimezone(UTC).date(),
        )
    return [_exposure_cache_response(status) for status in statuses]


def _exposure_cache_response(status: ExposureCacheTickerStatus) -> ExposureCacheTickerResponse:
    value = asdict(status)
    value["dimensions"] = tuple(
        {**dimension, "covered_weight": str(dimension["covered_weight"])}
        for dimension in value["dimensions"]
    )
    return ExposureCacheTickerResponse.model_validate(value)
