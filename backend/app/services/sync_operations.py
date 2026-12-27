"""One backend-owned portfolio sync per database; no queue or automatic retry."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.broker.protocol import ReadOnlyBroker
from app.db.models import SyncOperation
from app.schemas import OperationAccepted, SyncOperationResponse, SyncScope
from app.services.errors import AppError
from app.services.operation_admission import OperationAdmission
from app.services.sync import sync_portfolio


def _accepted(request_id: UUID) -> OperationAccepted:
    return OperationAccepted(
        operation_id=request_id, status_url=f"/api/v1/portfolio/sync/operations/{request_id}"
    )


def _interrupt(row: SyncOperation) -> None:
    row.status = "failed"
    row.error = {
        "code": "sync_interrupted",
        "message": "Portfolio sync was interrupted. Check Activity before starting another sync.",
        "correlation_id": row.correlation_id,
        "details": {},
    }


class SyncOperations:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions
        self._admission = OperationAdmission()
        self.active: SyncOperationResponse | None = None
        self._task: asyncio.Task[None] | None = None
        self._closed = False

    def recover_interrupted(self) -> None:
        with self._sessions.begin() as session:
            for row in session.scalars(
                select(SyncOperation).where(SyncOperation.status == "active")
            ):
                _interrupt(row)

    def _reserve(
        self, operation_id: str, scope: SyncScope, correlation_id: str, busy: bool, available: bool
    ) -> bool:
        with self._sessions.begin() as session:
            if not busy and available:
                session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
            existing = session.get(SyncOperation, operation_id)
            if existing is not None:
                if existing.scope != scope:
                    raise AppError(
                        "sync_scope_conflict",
                        "This request ID already belongs to a different sync action.",
                        status_code=409,
                    )
                return False
            if busy:
                raise AppError(
                    "sync_operation_busy", "Portfolio sync is already running.", status_code=409
                )
            if not available:
                raise AppError(
                    "broker_unavailable",
                    "Portfolio sync is unavailable unless a read-only broker adapter is configured",
                    status_code=503,
                    details={"available": False},
                )
            session.add(
                SyncOperation(
                    id=operation_id, scope=scope, correlation_id=correlation_id, status="active"
                )
            )
            return True

    async def start(
        self,
        request_id: UUID,
        scope: SyncScope,
        correlation_id: str,
        broker: ReadOnlyBroker | None,
        publication_hook: Callable[[], None] | None,
    ) -> OperationAccepted:
        return await self._admission.start(
            str(request_id),
            self._accept(request_id, scope, correlation_id, broker, publication_hook),
        )

    async def _accept(
        self,
        request_id: UUID,
        scope: SyncScope,
        correlation_id: str,
        broker: ReadOnlyBroker | None,
        publication_hook: Callable[[], None] | None,
    ) -> OperationAccepted:
        async with self._admission.lock:
            if self._closed:
                raise AppError("sync_unavailable", "The backend is stopping.", status_code=503)
            accepted = _accepted(request_id)
            if await asyncio.to_thread(
                self._reserve,
                str(request_id),
                scope,
                correlation_id,
                self.active is not None,
                broker is not None,
            ):
                assert broker is not None
                self.active = SyncOperationResponse(
                    **accepted.model_dump(), scope=scope, status="active", stage="Reading account"
                )
                self._task = asyncio.create_task(
                    self._run(self.active, correlation_id, broker, publication_hook)
                )
            return accepted

    async def _run(
        self,
        operation: SyncOperationResponse,
        correlation_id: str,
        broker: ReadOnlyBroker,
        publication_hook: Callable[[], None] | None,
    ) -> None:
        loop = asyncio.get_running_loop()

        def report(stage: str) -> None:
            loop.call_soon_threadsafe(setattr, operation, "stage", stage)

        try:
            await asyncio.to_thread(
                sync_portfolio,
                self._sessions,
                broker,
                correlation_id=correlation_id,
                operation_id=str(operation.operation_id),
                publication_hook=publication_hook,
                report=report,
                scope=operation.scope,
            )
        except AppError:
            # The failure and Activity event were committed together by sync_portfolio.
            pass
        except Exception:
            logging.getLogger(__name__).exception("Portfolio sync interrupted: %s", correlation_id)
            await asyncio.to_thread(self.recover_interrupted)
        finally:
            self.active = None

    def _read(self, operation_id: UUID) -> SyncOperationResponse:
        with self._sessions() as session:
            row = session.get(SyncOperation, str(operation_id))
            if row is None:
                raise AppError(
                    "sync_operation_not_found",
                    "Sync status is unavailable. Check Activity before starting another sync.",
                    status_code=404,
                )
            return SyncOperationResponse.model_validate(
                {
                    **_accepted(operation_id).model_dump(),
                    "scope": row.scope,
                    "status": row.status,
                    "result": row.result,
                    "error": row.error,
                }
            )

    async def status(self, operation_id: UUID) -> SyncOperationResponse:
        await self._admission.wait(str(operation_id))
        if self.active is not None and self.active.operation_id == operation_id:
            return self.active
        return await asyncio.to_thread(self._read, operation_id)

    async def aclose(self) -> None:
        async with self._admission.lock:
            self._closed = True
            if self._task is not None:
                await asyncio.shield(self._task)
