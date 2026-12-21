from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session
from starlette.responses import Response

from app.db.models import ActivityEvent, Policy
from app.dependencies import get_session
from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import PolicyResponse, PolicySaveResponse, PolicyUpdateInput
from app.services.policy import canonical_policy_defaults, policy_to_dict, validate_and_save_policy

router = APIRouter()
session_dependency = Depends(get_session)


@router.get(
    "/api/v1/policy",
    response_model=PolicyResponse,
    responses={
        **API_ERROR_RESPONSES,
        200: {
            "description": "Policy and defaults",
            "headers": {
                "ETag": {
                    "description": "Quoted policy save token, present when a saved policy exists",
                    "schema": {"type": "string"},
                }
            },
        },
    },
)
def policy(
    response: Response,
    session: Session = session_dependency,
) -> dict[str, Any]:
    saved = session.get(Policy, 1)
    if saved is not None:
        response.headers["ETag"] = f'"{saved.save_token}"'
    return {
        "policy": policy_to_dict(session, saved) if saved is not None else None,
        "policy_revision_id": saved.save_token if saved is not None else None,
        "defaults": canonical_policy_defaults(),
    }


@router.put(
    "/api/v1/policy",
    response_model=PolicySaveResponse,
    responses={
        **API_ERROR_RESPONSES,
        200: {
            "description": "Policy saved",
            "headers": {
                "ETag": {
                    "description": "Quoted policy save token",
                    "schema": {"type": "string"},
                }
            },
        },
    },
)
def save_policy(
    payload: PolicyUpdateInput,
    request: Request,
    response: Response,
    session: Session = session_dependency,
) -> dict[str, Any]:
    with session.begin():
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        saved = validate_and_save_policy(session, payload)
        result = policy_to_dict(session, saved)
        revision = saved.save_token
        session.add(
            ActivityEvent(
                id=str(uuid4()),
                created_at=datetime.now(UTC),
                event_type="policy_saved",
                status="complete",
                correlation_id=request.state.correlation_id,
                details={},
            )
        )
    response.headers["ETag"] = f'"{revision}"'
    return {"policy": result, "policy_revision_id": revision}
