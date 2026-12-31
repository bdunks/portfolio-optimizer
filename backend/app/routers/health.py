from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.dependencies import AppRuntime, get_runtime, get_session
from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import HealthResponse

router = APIRouter()
session_dependency = Depends(get_session)
runtime_dependency = Depends(get_runtime)


@router.get("/health", response_model=HealthResponse, responses=API_ERROR_RESPONSES)
def health(
    session: Session = session_dependency, runtime: AppRuntime = runtime_dependency
) -> dict[str, Any]:
    ready = False
    try:
        session.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
        ready = True
    except Exception:  # noqa: BLE001 - health reports migration readiness without exposing DB errors
        ready = False
    return {
        "status": "ok" if ready else "not_ready",
        "schema_ready": ready,
        "broker_mode": runtime.broker_mode,
        "live_broker_enabled": False,
        "order_submission_enabled": False,
        "worktree_snapshot": runtime.worktree_snapshot,
    }
