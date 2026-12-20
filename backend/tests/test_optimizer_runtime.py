from __future__ import annotations

import asyncio
import multiprocessing
import os
import select
from functools import partial
from pathlib import Path

import pytest

from app.optimizer.runtime import (
    BoundedValidationExecutor,
    ProcessSupervisor,
    StageReporter,
    WorkerCapacityError,
    WorkerExecutionError,
)
from tests.optimizer_process_gate import ProcessGate, gate_worker
from tests.optimizer_transport_worker import blocked_input, partial_result


def _echo(value: str, report: StageReporter) -> str:
    report("sizing")
    return value


def _validate(value: str) -> str:
    return value


def _hang_validator(address: str) -> str:
    gate_worker(address, os.getpid())
    return "released"


def _hang_worker(address: str, report: StageReporter) -> str:
    report("sizing")
    return _hang_validator(address)


def _run_in_owner(address: str) -> None:
    asyncio.run(ProcessSupervisor(max_workers=1).run([], partial(blocked_input, address)))


def test_worker_dies_when_backend_owner_is_killed_during_bootstrap(tmp_path: Path) -> None:
    gate = ProcessGate(tmp_path / "owner.sock")
    owner = multiprocessing.get_context("spawn").Process(target=_run_in_owner, args=(gate.address,))
    owner.start()
    try:
        child_fd = os.pidfd_open(gate.entered())
        try:
            owner.kill()
            owner.join()
            ready, _, _ = select.select([child_fd], (), ())
            assert ready == [child_fd]
        finally:
            os.close(child_fd)
    finally:
        if owner.is_alive():
            owner.kill()
            owner.join()
        owner.close()
        gate.close()


def _error(_value: str, _report: StageReporter) -> str:
    raise ValueError("worker failed")


@pytest.mark.asyncio
async def test_cancel_native_work_reaps_before_reusing_the_slot(tmp_path: Path) -> None:
    runtime = ProcessSupervisor(max_workers=1)
    gate = ProcessGate(tmp_path / "native.sock")
    try:
        reported = asyncio.Event()
        stages: list[str] = []

        def on_stage(stage: str) -> None:
            stages.append(stage)
            reported.set()

        task = asyncio.create_task(runtime.run(gate.address, _hang_worker, on_stage=on_stage))
        pid = await asyncio.to_thread(gate.entered)
        await reported.wait()
        assert stages == ["sizing"]
        with pytest.raises(WorkerCapacityError):
            await runtime.run("second", _echo)
        task.cancel()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        assert await runtime.run("third", _echo) == "third"
    finally:
        await runtime.aclose()
        gate.close()


@pytest.mark.parametrize("boundary", ["input", "frame", "decode"])
@pytest.mark.parametrize("shutdown", [False, True])
@pytest.mark.asyncio
async def test_transport_cancellation_reaps_at_blocked_boundaries(
    tmp_path: Path, boundary: str, shutdown: bool
) -> None:
    runtime = ProcessSupervisor(max_workers=1)
    gate = ProcessGate(tmp_path / "transport.sock")
    try:
        if boundary == "input":
            task = asyncio.create_task(
                runtime.execute(["x" * 65536] * 128, partial(blocked_input, gate.address))
            )
        else:
            task = asyncio.create_task(
                runtime.execute(boundary, partial(partial_result, gate.address))
            )
        pid = await asyncio.to_thread(gate.entered)
        if shutdown:
            await asyncio.gather(runtime.aclose(), runtime.aclose())
        else:
            task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        if shutdown:
            with pytest.raises(RuntimeError, match="closed"):
                await runtime.run("late", _echo)
        else:
            assert await runtime.run("next", _echo) == "next"
    finally:
        await runtime.aclose()
        gate.close()


@pytest.mark.parametrize("shutdown", [False, True])
@pytest.mark.asyncio
async def test_first_cancel_during_completed_result_cleanup_keeps_the_slot(
    monkeypatch: pytest.MonkeyPatch,
    shutdown: bool,
) -> None:
    runtime = ProcessSupervisor(max_workers=1)
    waiting, release, joined, closing = (asyncio.Event() for _ in range(4))
    original_wait = asyncio.subprocess.Process.wait
    child_pid = 0

    async def gated_wait(process: asyncio.subprocess.Process) -> int:
        nonlocal child_pid
        child_pid = process.pid
        waiting.set()
        await release.wait()
        code = await original_wait(process)
        joined.set()
        return code

    async def close() -> None:
        closing.set()
        await runtime.aclose()

    monkeypatch.setattr(asyncio.subprocess.Process, "wait", gated_wait)
    task = asyncio.create_task(runtime.run("complete result", _echo))
    close_task = None
    try:
        await waiting.wait()
        if shutdown:
            close_task = asyncio.create_task(close())
            await closing.wait()
            close_task.cancel()
        else:
            task.cancel()
        checkpoint = asyncio.Event()
        asyncio.get_running_loop().call_soon(checkpoint.set)
        await checkpoint.wait()
        if not shutdown:
            with pytest.raises(WorkerCapacityError):
                await runtime.run("no capacity yet", _echo)
        assert runtime.active_workers == 1
        assert not task.done()
        assert close_task is None or not close_task.done()
    finally:
        release.set()
    if close_task is not None:
        with pytest.raises(asyncio.CancelledError):
            await close_task
        assert joined.is_set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert joined.is_set()
    with pytest.raises(ProcessLookupError):
        os.kill(child_pid, 0)
    assert runtime.active_workers == 0
    if not shutdown:
        assert await runtime.run("slot reusable", _echo) == "slot reusable"
    await runtime.aclose()


@pytest.mark.asyncio
async def test_worker_error_leaves_capacity_available() -> None:
    runtime = ProcessSupervisor(max_workers=1)
    try:
        with pytest.raises(WorkerExecutionError, match="ValueError: worker failed"):
            await runtime.run("bad", _error)
        assert await runtime.run("good", _echo) == "good"
    finally:
        await runtime.aclose()


@pytest.mark.asyncio
async def test_cancel_independent_validation_reaps_and_reuses_capacity(tmp_path: Path) -> None:
    executor = BoundedValidationExecutor(max_workers=1)
    gate = ProcessGate(tmp_path / "validation.sock")
    try:
        task = asyncio.create_task(executor.run(_hang_validator, gate.address))
        pid = await asyncio.to_thread(gate.entered)
        with pytest.raises(WorkerCapacityError):
            await executor.run(_validate, "second")
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        assert await executor.run(_validate, "third") == "third"
    finally:
        await executor.aclose()
        gate.close()
