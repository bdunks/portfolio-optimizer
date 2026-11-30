from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.dependencies import AppRuntime, get_runtime
from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import EtradeAuthStartResponse, EtradeAuthStatusResponse, EtradeAuthVerifyInput
from app.services.errors import AppError

router = APIRouter()

runtime_dependency = Depends(get_runtime)


@router.get(
    "/api/v1/auth/etrade/status",
    response_model=EtradeAuthStatusResponse,
    responses=API_ERROR_RESPONSES,
)
def etrade_auth_status(runtime: AppRuntime = runtime_dependency) -> dict[str, Any]:
    if runtime.etrade_oauth is not None:
        return runtime.etrade_oauth.status()
    return {
        "status": "disabled",
        "available": False,
        "authenticated": False,
        "account_id_key": None,
        "phase": 3,
        "message": "E*TRADE OAuth is disabled; no broker connection was attempted.",
    }


@router.post(
    "/api/v1/auth/etrade/start",
    response_model=EtradeAuthStartResponse,
    responses=API_ERROR_RESPONSES,
)
def etrade_auth_start(runtime: AppRuntime = runtime_dependency) -> dict[str, str]:
    if runtime.etrade_oauth is None:
        raise AppError(
            "etrade_auth_unavailable",
            "E*TRADE OAuth is disabled; no broker connection was attempted.",
            status_code=503,
            details={"available": False, "phase": 3},
        )
    return runtime.etrade_oauth.start()


@router.post(
    "/api/v1/auth/etrade/verify",
    response_model=EtradeAuthStatusResponse,
    responses=API_ERROR_RESPONSES,
)
def etrade_auth_verify(
    body: EtradeAuthVerifyInput, runtime: AppRuntime = runtime_dependency
) -> dict[str, object]:
    if runtime.etrade_oauth is None:
        raise AppError(
            "etrade_auth_unavailable",
            "E*TRADE OAuth is disabled; no broker connection was attempted.",
            status_code=503,
            details={"available": False, "phase": 3},
        )
    return runtime.etrade_oauth.verify(body.verifier)
