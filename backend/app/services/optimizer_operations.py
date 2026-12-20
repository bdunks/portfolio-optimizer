"""The backend owns a single planning slot across preparation, solving and publication."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from threading import Lock
from typing import Any, Literal

from sqlalchemy import create_engine, delete, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    ActivityEvent,
    ExposureCacheState,
    OptimizerOperation,
    OptimizerRun,
    Policy,
    SyncState,
)
from app.domain.trade_dates import resolve_proposed_trade_date
from app.optimizer.core import OptimizerRequest, OptimizerResult
from app.optimizer.runtime import BoundedValidationExecutor, ProcessSupervisor, StageReporter
from app.schemas import (
    OptimizerMode,
    OptimizerOperationAccepted,
    OptimizerOperationResponse,
    OptimizerOutcome,
    OptimizerRunInput,
    OptimizerSelectionInput,
    OptimizerStage,
)
from app.services.errors import AppError
from app.services.managed_transition import assert_transition_current, transition_revision
from app.services.optimizer_review import validate_review
from app.services.optimizer_service import (
    FROZEN_BASKET_PROOF,
    PreparedOptimizerRun,
    PreparedSelection,
    ValidatedOptimizerCandidate,
    assert_selection_result,
    basket_revision,
    prepare_optimizer_run,
    prepare_result_publication,
    prepare_selection,
    publish_optimizer_result,
    run_validated_candidate,
    seal_frozen_basket,
)

logger = logging.getLogger(__name__)
type SearchWorker = Callable[[OptimizerRequest, StageReporter], OptimizerResult]
type Validator = Callable[..., object]
type PreparationResult = tuple[
    PreparedOptimizerRun | None, PreparedSelection | None, tuple[str, str, int, object] | None
]
type PreparationWorker = Callable[[Preparation, StageReporter], PreparationResult]
type Stop = Literal["cancelled", "interrupted", "superseded"]


def _status_url(operation_id: str) -> str:
    return f"/api/v1/optimizer/operations/{operation_id}"


def _response(row: OptimizerOperation) -> OptimizerOperationResponse:
    return OptimizerOperationResponse.model_validate(
        {
            "operation_id": row.id,
            "status_url": _status_url(row.id),
            "kind": row.request["kind"],
            "status": row.status,
            "stage": row.stage,
            "mode": row.mode,
            "proposed_trade_date": row.proposed_trade_date,
            "source_run_id": row.request.get("run_id"),
            "result_run_id": row.result_run_id,
            "basket_revision": row.basket_revision,
            "outcome": row.outcome,
            "reason": row.reason,
            "message": row.message,
            "details": {
                key: value for key, value in row.details.items() if key != FROZEN_BASKET_PROOF
            }
            if isinstance(row.details, dict)
            else row.details,
        }
    )


def _not_found() -> AppError:
    return AppError(
        "optimizer_operation_not_found", "Optimizer operation was not found", status_code=404
    )


@dataclass(frozen=True, slots=True)
class SourceVersion:
    generation: int | None
    prices: datetime | None
    policy: str | None
    exposures: tuple[tuple[str, int], ...]
    transition_revision: int


def _source_version(session: Session) -> SourceVersion:
    sync = session.execute(
        select(SyncState.current_generation, SyncState.prices_updated_at).where(SyncState.id == 1)
    ).one_or_none()
    policy = session.scalar(select(Policy.save_token).where(Policy.id == 1))
    exposures = session.execute(
        select(ExposureCacheState.ticker, ExposureCacheState.publication_revision)
        .where(ExposureCacheState.publication_revision > 0)
        .order_by(ExposureCacheState.ticker)
    )
    return SourceVersion(
        sync[0] if sync else None,
        sync[1] if sync else None,
        policy,
        tuple((ticker, revision) for ticker, revision in exposures),
        transition_revision(session),
    )


def _assert_source_version(session: Session, pinned: SourceVersion) -> None:
    if _source_version(session) != pinned:
        raise AppError(
            "stale_optimizer_input",
            "Portfolio inputs or active policy changed while recommendations were being computed",
            status_code=409,
            details={"basket_unchanged": True},
        )


@dataclass(frozen=True, slots=True)
class Preparation:
    database_path: str
    source: SourceVersion
    operation_id: str
    request: dict[str, Any]
    mode: OptimizerMode
    trade_date: date


def prepare_operation(pin: Preparation, _report: StageReporter) -> PreparationResult:
    """Materialize a pinned read snapshot in a killable worker, never a writer."""
    location = Path(pin.database_path).resolve().as_uri() + "?mode=ro"
    engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(location, uri=True))
    try:
        with Session(engine) as session, session.begin():
            session.connection().exec_driver_sql("BEGIN")
            _assert_source_version(session, pin.source)
            if pin.request["kind"] == "selection":
                selection = prepare_selection(
                    session,
                    pin.request["run_id"],
                    OptimizerSelectionInput.model_validate(
                        {
                            "request_id": pin.operation_id,
                            "basket_revision": pin.request["basket_revision"],
                            "selected_group_ids": pin.request["selected_group_ids"],
                        }
                    ),
                )
                return selection.state.prepared, selection, None
            return prepare_optimizer_run(session, pin.mode, pin.trade_date), None, None
    except AppError as error:
        return None, None, (error.code, error.message, error.status_code, error.details)
    finally:
        engine.dispose()


@dataclass(slots=True)
class _Job:
    view: OptimizerOperationResponse
    pin: Preparation
    correlation_id: str
    task: asyncio.Task[None] | None = None
    cancellable: bool = False
    stop: Stop | None = None
    committing: bool = False
    forgotten: bool = False
    final: OptimizerOperationResponse | None = None
    fence: Lock = field(default_factory=Lock)

    @property
    def id(self) -> str:
        return self.pin.operation_id


class OptimizerOperations:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        worker: SearchWorker | None,
        database_path: str,
        *,
        validator: Validator = validate_review,
        prepare: PreparationWorker = prepare_operation,
        owned: bool = True,
    ) -> None:
        self._sessions = sessions
        self._worker = worker
        self._database_path = database_path
        self._validate = validator
        self._prepare = prepare
        self._supervisor = ProcessSupervisor(max_workers=1)
        self._validation = BoundedValidationExecutor(max_workers=1)
        self._admission = asyncio.Lock()
        self._reservations: dict[str, set[asyncio.Task[OptimizerOperationAccepted]]] = {}
        self._active: _Job | None = None
        self._closed = not owned
        self._closing: asyncio.Task[None] | None = None

    @property
    def starts_available(self) -> bool:
        return (
            self._worker is not None
            and not self._closed
            and self._database_path not in ("", ":memory:")
        )

    def recover_interrupted(self) -> None:
        with self._sessions.begin() as session:
            session.execute(
                update(OptimizerOperation)
                .where(OptimizerOperation.status.in_(("active", "stopping")))
                .values(
                    status="failed",
                    stage=None,
                    reason="interrupted",
                    message="The backend stopped before the optimizer operation finished.",
                )
            )

    def _read(self, operation_id: str) -> OptimizerOperationResponse:
        with self._sessions() as session:
            row = session.get(OptimizerOperation, operation_id)
            if row is None:
                raise _not_found()
            return _response(row)

    def _reserve(
        self,
        payload: OptimizerRunInput | OptimizerSelectionInput,
        run_id: str | None,
        correlation: str,
        busy_id: str | None,
    ) -> _Job | None:
        operation_id = str(payload.request_id)
        request = payload.model_dump(mode="json", exclude={"request_id"})
        if isinstance(payload, OptimizerSelectionInput):
            request.update(
                kind="selection",
                run_id=run_id,
                selected_group_ids=sorted(payload.selected_group_ids),
            )
        else:
            request["kind"] = "fresh"
        with self._sessions.begin() as session:
            session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
            existing = session.get(OptimizerOperation, operation_id)
            if existing is not None:
                if existing.request != request:
                    raise AppError(
                        "optimizer_request_conflict",
                        "This optimizer request ID was already used for different input",
                        status_code=409,
                    )
                return None
            if busy_id is not None:
                raise AppError(
                    "optimizer_operation_busy",
                    "An optimizer operation already owns the planning slot",
                    status_code=409,
                    details={"operation_id": busy_id},
                )
            if isinstance(payload, OptimizerSelectionInput):
                saved = session.execute(
                    select(
                        OptimizerRun.proposed_trade_date,
                        func.json_extract(OptimizerRun.batch_settings, "$.mode"),
                        func.json_extract(OptimizerRun.metrics, "$.basket_revision"),
                        OptimizerRun.source_generation,
                        OptimizerRun.policy_revision_id,
                        func.json_extract(
                            OptimizerRun.frozen_input_bundle, "$.transition_revision"
                        ),
                    ).where(OptimizerRun.id == run_id)
                ).one_or_none()
                if saved is None:
                    raise AppError("run_not_found", "Optimizer run was not found", status_code=404)
                trade_date, mode, revision, generation, policy, expected_transition = saved
                if revision != payload.basket_revision:
                    raise AppError(
                        "stale_optimizer_basket",
                        "The saved recommendation basket revision has changed",
                        status_code=409,
                        details={"basket_revision": revision, "basket_unchanged": True},
                    )
                if mode not in ("orders_20", "full_portfolio") or trade_date is None:
                    raise AppError(
                        "optimizer_run_not_editable",
                        "This saved basket is read-only",
                        status_code=409,
                    )
                source = _source_version(session)
                if generation != source.generation:
                    raise AppError(
                        "stale_run_source",
                        "The saved optimizer run no longer matches the current portfolio source",
                        status_code=409,
                        details={"basket_unchanged": True},
                    )
                if policy != source.policy:
                    raise AppError(
                        "stale_optimizer_input",
                        "The saved optimizer run no longer matches current policy",
                        status_code=409,
                        details={"basket_unchanged": True},
                    )
            else:
                trade_date, mode = (
                    resolve_proposed_trade_date(payload.proposed_trade_date),
                    payload.mode,
                )
                source = _source_version(session)
                expected_transition = source.transition_revision
            assert_transition_current(session, expected_transition, trade_date)
            pin = Preparation(self._database_path, source, operation_id, request, mode, trade_date)
            row = OptimizerOperation(
                id=operation_id,
                request=request,
                status="active",
                stage="preparing",
                mode=mode,
                proposed_trade_date=trade_date,
                source_fingerprint=hashlib.sha256(repr(source).encode()).hexdigest(),
                correlation_id=correlation,
            )
            session.add(row)
            return _Job(_response(row), pin, correlation)

    async def start(
        self,
        payload: OptimizerRunInput | OptimizerSelectionInput,
        *,
        correlation_id: str,
        run_id: str | None = None,
    ) -> OptimizerOperationAccepted:
        worker = self._worker
        if worker is None or not self.starts_available:
            raise AppError(
                "optimizer_starts_unavailable",
                "Optimizer starts are unavailable. Saved baskets can still be reviewed and exported.",
                status_code=503,
            )
        # The acceptance task owns the small transaction even if its HTTP waiter disconnects.
        operation_id = str(payload.request_id)
        reservations = self._reservations.setdefault(operation_id, set())
        task = asyncio.create_task(self._accept(payload, worker, run_id, correlation_id))
        reservations.add(task)

        def settled(done: asyncio.Task[OptimizerOperationAccepted]) -> None:
            reservations.remove(done)
            if not reservations:
                del self._reservations[operation_id]
            if not done.cancelled():
                done.exception()

        task.add_done_callback(settled)
        return await asyncio.shield(task)

    async def _wait_for_reservation(self, operation_id: str) -> None:
        # Wait through installation, not merely until SQLite can see the row.
        while self._active is None or self._active.id != operation_id:
            pending = tuple(
                task for task in self._reservations.get(operation_id, ()) if not task.done()
            )
            if not pending:
                return
            await asyncio.wait(pending)

    async def _accept(
        self,
        payload: OptimizerRunInput | OptimizerSelectionInput,
        worker: SearchWorker,
        run_id: str | None,
        correlation: str,
    ) -> OptimizerOperationAccepted:
        async with self._admission:
            if self._closed:
                raise AppError(
                    "optimizer_starts_unavailable",
                    "The optimizer backend is stopping",
                    status_code=503,
                )
            if (job := self._active) is not None and job.task is not None and job.task.done():
                await self._reconcile(job)
            busy_id = self._active.id if self._active else None
            accepted = await asyncio.to_thread(self._reserve, payload, run_id, correlation, busy_id)
            if accepted is not None:
                self._active = accepted
                accepted.task = asyncio.create_task(self._run(accepted, worker))
        return OptimizerOperationAccepted(
            operation_id=payload.request_id, status_url=_status_url(str(payload.request_id))
        )

    async def status(self, operation_id: str) -> OptimizerOperationResponse:
        await self._wait_for_reservation(operation_id)
        if (job := self._active) is not None and job.id == operation_id and not job.forgotten:
            if not job.committing:
                return job.view
            durable = await asyncio.to_thread(self._read, operation_id)
            return job.view if durable.status == "active" else durable
        return await asyncio.to_thread(self._read, operation_id)

    def active(self) -> OptimizerOperationResponse | None:
        job = self._active
        if job is None or job.forgotten or job.view.status not in ("active", "stopping"):
            return None
        return job.view

    async def cancel(self, operation_id: str) -> OptimizerOperationResponse:
        await self._wait_for_reservation(operation_id)
        if (
            (job := self._active) is not None
            and job.id == operation_id
            and not job.forgotten
            and job.view.status == "active"
            and job.final is None
        ):
            self._stop(job, "cancelled")
        return await self.status(operation_id)

    def _delete_history(self) -> None:
        with self._sessions.begin() as session:
            session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
            session.execute(delete(OptimizerOperation))
            session.execute(delete(ActivityEvent))
            session.execute(delete(OptimizerRun))

    async def reset_activity(self) -> None:
        await asyncio.shield(self._reset_activity())

    async def _reset_activity(self) -> None:
        async with self._admission:
            if self._closed:
                raise AppError(
                    "optimizer_backend_stopping", "The backend is stopping", status_code=503
                )
            if (job := self._active) is not None:
                self._stop(job, "superseded")
            await asyncio.to_thread(self._delete_history)
            if job is not None:
                job.forgotten = True
                if job.task is not None and job.task.done() and self._active is job:
                    self._active = None

    @staticmethod
    def _stop(job: _Job, reason: Stop) -> None:
        with job.fence:
            if job.committing or job.stop is not None:
                return
            job.stop = reason
            if job.view.status == "active":
                job.view = job.view.model_copy(update={"status": "stopping", "stage": "stopping"})
        if job.cancellable and job.task is not None:
            job.task.cancel()

    async def aclose(self) -> None:
        self._closed = True
        if self._closing is None:
            self._closing = asyncio.create_task(self._shutdown())
        while not self._closing.done():
            try:
                await asyncio.shield(self._closing)
            except asyncio.CancelledError:
                continue
        self._closing.result()

    async def _shutdown(self) -> None:
        async with self._admission:
            if (job := self._active) is not None:
                self._stop(job, "interrupted")
                if job.task is not None:
                    await asyncio.shield(job.task)
                if self._active is job:
                    await self._reconcile(job)
        await self._validation.aclose()
        await self._supervisor.aclose()

    @staticmethod
    def _stage(job: _Job, stage: OptimizerStage) -> None:
        if job.stop is None:
            job.view = job.view.model_copy(update={"stage": stage})

    def _write_terminal(self, job: _Job, terminal: OptimizerOperationResponse) -> None:
        with self._sessions.begin() as session:
            session.execute(
                update(OptimizerOperation)
                .where(
                    OptimizerOperation.id == job.id,
                    OptimizerOperation.status.in_(("active", "stopping")),
                )
                .values(
                    status=terminal.status,
                    stage=None,
                    outcome=terminal.outcome,
                    reason=terminal.reason,
                    message=terminal.message,
                    details=terminal.details,
                )
            )

    async def _reconcile(self, job: _Job) -> None:
        terminal = job.final
        if terminal is None:
            return
        try:
            await asyncio.to_thread(self._write_terminal, job, terminal)
        except SQLAlchemyError:
            job.view = terminal
            # Keep the terminal view and slot until the durable state is reconciled.
            logger.exception("Could not persist terminal optimizer operation %s", job.id)
            return
        job.view = terminal
        if self._active is job:
            self._active = None

    def _publish(
        self,
        job: _Job,
        prepared: PreparedOptimizerRun,
        selection: PreparedSelection | None,
        result: ValidatedOptimizerCandidate,
    ) -> OptimizerOperationResponse | None:
        metadata = result.candidate.metadata
        result_status = result.candidate.status
        outcome: OptimizerOutcome
        plan = None
        if result_status == "configuration_required":
            raise AppError(
                "optimizer_configuration_required",
                "Optimizer configuration is incomplete",
                status_code=409,
                details={"warnings": list(metadata.warnings)},
            )
        if result.status in {"ready", "no_trade"}:
            with self._sessions() as session, session.begin():
                plan = prepare_result_publication(session, prepared, result, selection=selection)
            outcome = (
                "no_beneficial_trades"
                if result_status == "no_trade"
                else (
                    "validated_with_omissions"
                    if result_status == "search_incomplete"
                    else "validated"
                )
            )
        else:
            outcome = "infeasible" if result.status == "infeasible" else "inconclusive"
        with self._sessions.begin() as session:
            session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
            row = session.get(OptimizerOperation, job.id)
            if row is None or row.status != "active" or job.stop is not None:
                return None
            _assert_source_version(session, job.pin.source)
            run: OptimizerRun | None = None
            if plan is None:
                assert_transition_current(
                    session, prepared.inputs.transition_revision, prepared.proposed_trade_date
                )
            if plan is not None:
                run = publish_optimizer_result(
                    session,
                    prepared,
                    result,
                    selection=selection,
                    correlation_id=job.correlation_id,
                    publication=plan,
                )
                row.result_run_id = run.id
                row.basket_revision = basket_revision(run)
            row.outcome, row.status, row.stage = outcome, "completed", None
            if outcome in {"inconclusive", "infeasible"}:
                row.reason = metadata.fixed_scope_proof or "comparison_inconclusive"
            row.source_fingerprint = prepared.input_fingerprint
            row.details = {
                "optimizer_status": result_status,
                "comparisons": dict(metadata.comparisons),
                "warnings": list(metadata.warnings),
                "tax_region_search_complete": metadata.tax_region_search_complete,
                "quantity_grid_search_complete": metadata.quantity_grid_search_complete,
            }
            if run is not None:
                seal_frozen_basket(session, run, row, prepared.inputs, result)
            response = _response(row)
            session.flush()
            with job.fence:
                publish = job.stop is None
                job.committing = publish
            if not publish:
                session.rollback()
                return None
        return response

    async def _run(self, job: _Job, worker: SearchWorker) -> None:
        try:
            if job.stop is not None:
                return
            job.cancellable = True
            prepared, selection, error = await self._supervisor.run(job.pin, self._prepare)
            if error:
                code, message, status, details = error
                raise AppError(code, message, status_code=status, details=details)
            if not isinstance(prepared, PreparedOptimizerRun):
                raise TypeError("Optimizer preparation returned no snapshot")
            self._stage(job, "comparing")
            result = await run_validated_candidate(
                prepared.inputs,
                self._supervisor,
                mode=prepared.mode,
                worker=worker,
                validation_executor=self._validation,
                validator=self._validate,
                on_stage=lambda stage: self._stage(job, stage),
                sell_lot_ids=selection.lot_ids if selection is not None else None,
            )
            if selection is not None and result.status in {"ready", "no_trade"}:
                assert_selection_result(selection, result)
            job.cancellable = False
            self._stage(job, "publishing")
            response = await asyncio.to_thread(self._publish, job, prepared, selection, result)
            if response is not None:
                job.view = response
                self._active = None
                return
        except asyncio.CancelledError:
            if job.stop is None:
                job.stop = "interrupted"
        except AppError as error:
            job.final = job.view.model_copy(
                update={
                    "status": "stale" if error.code.startswith("stale_") else "failed",
                    "stage": None,
                    "reason": error.code,
                    "message": error.message,
                    "details": error.details,
                }
            )
        except Exception:
            logger.exception("Optimizer operation %s failed", job.id)
            job.final = job.view.model_copy(
                update={
                    "status": "failed",
                    "stage": None,
                    "reason": "optimizer_operation_failed",
                    "message": "The optimizer operation failed; the confirmed basket is unchanged.",
                }
            )
        finally:
            job.cancellable = False
            if self._active is job:
                if job.stop is not None:
                    job.final = job.view.model_copy(
                        update={
                            "status": "failed" if job.stop == "interrupted" else job.stop,
                            "stage": None,
                            "reason": job.stop,
                            "message": "The optimizer operation was stopped.",
                        }
                    )
                elif job.final is None:
                    job.final = job.view.model_copy(
                        update={"status": "superseded", "stage": None, "reason": "superseded"}
                    )
                await self._reconcile(job)
