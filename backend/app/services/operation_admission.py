"""Keep operation acceptance alive across HTTP disconnects and racing status reads."""

import asyncio
from collections.abc import Coroutine
from typing import Any

from app.schemas import OperationAccepted


class OperationAdmission:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self._reservations: dict[str, set[asyncio.Task[OperationAccepted]]] = {}

    async def start(
        self, operation_id: str, accept: Coroutine[Any, Any, OperationAccepted]
    ) -> OperationAccepted:
        reservations = self._reservations.setdefault(operation_id, set())
        task = asyncio.create_task(accept)
        reservations.add(task)

        def settled(done: asyncio.Task[OperationAccepted]) -> None:
            reservations.remove(done)
            if not reservations:
                del self._reservations[operation_id]
            if not done.cancelled():
                done.exception()

        task.add_done_callback(settled)
        return await asyncio.shield(task)

    async def wait(self, operation_id: str) -> None:
        # Wait through installation, not merely until SQLite can see the row.
        if pending := self._reservations.get(operation_id):
            await asyncio.wait(tuple(pending))
