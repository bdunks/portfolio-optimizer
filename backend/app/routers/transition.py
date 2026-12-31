from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.dependencies import get_session
from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import (
    ManagedTransitionResponse,
    TransitionEstimateConfirmationInput,
    TransitionEstimateConfirmationResponse,
    TransitionEstimatePreviewInput,
    TransitionEstimatePreviewResponse,
    TransitionRevisionInput,
    TransitionStartInput,
)
from app.services.gain_reconciliation import GainReview, GainReviewInput, reconcile
from app.services.managed_transition import (
    TransitionAction,
    change_transition,
    read_transition,
    start_transition,
)
from app.services.transition_estimate import (
    confirm_transition_estimate,
    preview_transition_estimate,
)

router = APIRouter(prefix="/api/v1/transition", responses=API_ERROR_RESPONSES)
session_dependency = Depends(get_session)


@router.get("")
def managed_transition(session: Session = session_dependency) -> ManagedTransitionResponse:
    with session.begin():
        return read_transition(session)


@router.post("/estimate-preview", summary="Preview a whole frozen basket without counting it")
def estimate_preview(
    payload: TransitionEstimatePreviewInput,
    session: Session = session_dependency,
) -> TransitionEstimatePreviewResponse:
    with session.begin():
        return preview_transition_estimate(session, payload)


@router.post("/estimate-confirmation", summary="Count a whole frozen estimate after a full sync")
def estimate_confirmation(
    payload: TransitionEstimateConfirmationInput,
    request: Request,
    session: Session = session_dependency,
) -> TransitionEstimateConfirmationResponse:
    """A consumed transition revision returns a conflict on retry, without counting again."""
    with session.begin():
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        return confirm_transition_estimate(session, payload, request.state.correlation_id)


@router.post("/start")
def open_transition(
    payload: TransitionStartInput,
    request: Request,
    session: Session = session_dependency,
) -> ManagedTransitionResponse:
    with session.begin():
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        return start_transition(session, payload, request.state.correlation_id)


@router.post("/lifecycle/{action}")
def update_transition_lifecycle(
    action: TransitionAction,
    payload: TransitionRevisionInput,
    request: Request,
    session: Session = session_dependency,
) -> ManagedTransitionResponse:
    with session.begin():
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        return change_transition(
            session, action, payload.expected_revision, request.state.correlation_id
        )


@router.post("/gains")
def reconcile_gains(
    payload: GainReviewInput, request: Request, session: Session = session_dependency
) -> GainReview:
    with session.begin():
        if payload.accept:
            session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        return reconcile(session, payload, request.state.correlation_id)
