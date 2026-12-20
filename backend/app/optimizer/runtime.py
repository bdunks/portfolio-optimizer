"""Killable optimizer processes with an async, data-only transport."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
from collections.abc import Callable
from contextlib import suppress
from functools import partial
from inspect import isfunction
from typing import Literal, cast

from app.optimizer.wire import FRAME_LIMIT, Decoder, frames
from app.schemas import OptimizerStage

type SearchStage = Literal["comparing", "sizing"]
type StageReporter = Callable[[SearchStage], None]


class WorkerCapacityError(RuntimeError):
    """Raised immediately when all worker slots are occupied."""


class WorkerExecutionError(RuntimeError):
    """Raised when the child callable fails or cannot return a result."""


def _worker_specification(worker: Callable[..., object], spread: bool) -> str:
    bound: tuple[object, ...] = ()
    if isinstance(worker, partial):
        if worker.keywords:
            raise ValueError("Optimizer worker bootstrap takes positional scalar arguments only")
        bound, worker = worker.args, worker.func
    if (
        not isfunction(worker)
        or worker.__name__ != worker.__qualname__
        or worker.__module__ == "__main__"
    ):
        raise ValueError("Optimizer workers must be importable module-level functions")
    if any(type(value) not in (str, int, bool, type(None)) for value in bound):
        raise ValueError("Optimizer worker bootstrap takes positional scalar arguments only")
    specification = json.dumps((worker.__module__, worker.__name__, bound, spread))
    if len(specification) > 4096:
        raise ValueError("Optimizer worker bootstrap is too large")
    return specification


class ProcessSupervisor:
    def __init__(self, max_workers: int = 2) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be at least 1")
        self._max_workers = max_workers
        self._active: set[asyncio.Task[object]] = set()
        self._closed = False

    @property
    def active_workers(self) -> int:
        return len(self._active)

    async def run[InputT, ResultT](
        self,
        worker_input: InputT,
        worker: Callable[[InputT, StageReporter], ResultT],
        *,
        on_stage: Callable[[OptimizerStage], None] | None = None,
    ) -> ResultT:
        return cast(ResultT, await self.execute(worker_input, worker, on_stage=on_stage))

    async def execute(
        self,
        worker_input: object,
        worker: Callable[..., object],
        *,
        spread: bool = False,
        on_stage: Callable[[OptimizerStage], None] | None = None,
    ) -> object:
        if self._closed:
            raise RuntimeError("ProcessSupervisor is closed")
        if len(self._active) >= self._max_workers:
            raise WorkerCapacityError("optimizer worker capacity is full")
        specification = _worker_specification(worker, spread)
        task = asyncio.create_task(self._exchange(worker_input, specification, on_stage))
        self._active.add(task)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if not task.cancelling():
                task.cancel()
            await self._join(task)
            raise
        finally:
            self._active.discard(task)

    @staticmethod
    async def _join(task: asyncio.Task[object]) -> None:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:  # noqa: BLE001 - cancellation owns the worker outcome
                break
        if not task.cancelled():
            task.exception()

    async def aclose(self) -> None:
        self._closed = True
        caller = asyncio.current_task()
        assert caller is not None
        cancelling = caller.cancelling()
        jobs = tuple(self._active)
        for task in jobs:
            if not task.cancelling():
                task.cancel()
        for task in jobs:
            await self._join(task)
            self._active.discard(task)
        if caller.cancelling() > cancelling:
            raise asyncio.CancelledError

    @staticmethod
    async def _exchange(
        inputs: object,
        specification: str,
        on_stage: Callable[[OptimizerStage], None] | None,
    ) -> object:
        parent, child = socket.socketpair()
        process = None
        writer = None
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "app.optimizer.worker_process",
                str(os.getpid()),
                str(child.fileno()),
                specification,
                pass_fds=(child.fileno(),),
            )
            child.close()
            reader, writer = await asyncio.open_connection(sock=parent, limit=FRAME_LIMIT)
            for frame in frames(inputs):
                writer.write(frame)
                await writer.drain()
                await asyncio.sleep(0)  # cooperative even with an empty socket buffer
            while True:
                decoder = Decoder()
                i = 0
                while not decoder.done:
                    line = await reader.readline()
                    if not line:
                        raise WorkerExecutionError("worker exited without a result")
                    decoder.feed(line)
                    i += 1
                    if i % 128 == 0:
                        await asyncio.sleep(0)
                status, value = decoder.value
                if status == "ok":
                    return value
                if status == "stage" and value in ("comparing", "sizing"):
                    if on_stage is not None:
                        on_stage(value)
                else:
                    raise WorkerExecutionError(str(value))
        except (OSError, ValueError, TypeError) as error:
            raise WorkerExecutionError("optimizer transport failed") from error
        finally:

            async def cleanup() -> None:
                child.close()
                if writer is not None:
                    writer.transport.abort()
                else:
                    parent.close()
                if process is not None:
                    with suppress(ProcessLookupError):
                        process.kill()
                    await process.wait()
                if writer is not None:
                    with suppress(OSError):
                        await writer.wait_closed()

            cleanup_task = asyncio.create_task(cleanup())
            try:
                await asyncio.shield(cleanup_task)
            except asyncio.CancelledError:
                await ProcessSupervisor._join(cleanup_task)
                raise


class BoundedValidationExecutor:
    """Run independent validation as a separately killable job."""

    def __init__(self, max_workers: int = 2) -> None:
        self._supervisor = ProcessSupervisor(max_workers=max_workers)

    async def run(self, validator: Callable[..., object], *args: object) -> object:
        return await self._supervisor.execute(args, validator, spread=True)

    async def aclose(self) -> None:
        await self._supervisor.aclose()
