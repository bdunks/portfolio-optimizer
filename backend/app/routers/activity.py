from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import Session
from starlette.responses import Response

from app.db.models import ActivityEvent, OptimizerRun
from app.dependencies import get_session
from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import ActivityPageResponse
from app.services.optimizer_service import current_saved_run_criterion

router = APIRouter()
session_dependency = Depends(get_session)


@router.get("/api/v1/activity", response_model=ActivityPageResponse, responses=API_ERROR_RESPONSES)
def activity(
    session: Session = session_dependency,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    event_type: str | None = Query(default=None, max_length=48),
    status: str | None = Query(default=None, max_length=24),
    correlation_id: str | None = Query(default=None, max_length=64),
    since: datetime | None = None,
    until: datetime | None = None,
) -> dict[str, Any]:
    current_run = (
        select(OptimizerRun.id)
        .where(
            OptimizerRun.id == func.json_extract(ActivityEvent.details, "$.run_id"),
            current_saved_run_criterion(),
        )
        .exists()
    )
    query = select(ActivityEvent).where(
        or_(
            ActivityEvent.event_type.in_(("sync", "policy_saved")),
            and_(
                ActivityEvent.event_type.in_(
                    ("production_optimizer_run", "production_recommendation_selection")
                ),
                current_run,
            ),
        ),
    )
    if event_type:
        query = query.where(ActivityEvent.event_type == event_type)
    if status:
        query = query.where(ActivityEvent.status == status)
    if correlation_id:
        query = query.where(ActivityEvent.correlation_id == correlation_id)
    if since:
        query = query.where(ActivityEvent.created_at >= since)
    if until:
        query = query.where(ActivityEvent.created_at <= until)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    events = session.scalars(
        query.order_by(ActivityEvent.created_at.desc()).offset(offset).limit(limit)
    ).all()
    return {
        "items": [
            {
                "id": event.id,
                "created_at": event.created_at,
                "event_type": event.event_type,
                "status": event.status,
                "correlation_id": event.correlation_id,
                "details": event.details,
            }
            for event in events
        ],
        "total": total,
        "offset": offset,
        "limit": limit,
    }


@router.delete(
    "/api/v1/activity",
    status_code=204,
    response_class=Response,
    responses=API_ERROR_RESPONSES,
)
def delete_activity(session: Session = session_dependency) -> Response:
    with session.begin():
        session.execute(delete(ActivityEvent))
        session.execute(delete(OptimizerRun))
    return Response(status_code=204)
