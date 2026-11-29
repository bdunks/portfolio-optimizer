from __future__ import annotations

import asyncio
import os
import time
from dataclasses import replace
from pathlib import Path

import pytest

from app.optimizer.runtime import BoundedValidationExecutor, WorkerTimeoutError
from app.schemas import OptimizerRunInput
from app.services import optimizer_service
from app.services.errors import AppError
from tests.optimizer_test_support import inputs as _inputs


def _batch_inputs() -> optimizer_service.FinancialInputs:
    inputs = _inputs()
    settings = replace(
        inputs.policy.settings,
        max_sell_tickers_per_batch=5,
        max_sell_lots_per_batch=8,
        max_total_orders_per_batch=6,
    )
    return replace(inputs, policy=replace(inputs.policy, settings=settings))


def test_batch_overrides_are_immutable_tightenings() -> None:
    inputs = _batch_inputs()
    request = OptimizerRunInput(
        max_sell_tickers_per_batch=3,
        max_sell_lots_per_batch=None,
        max_total_orders_per_batch=4,
    )

    limited, settings = optimizer_service.apply_run_batch_limits(inputs, request)

    assert settings["max_sell_tickers_per_batch"] == 3
    assert settings["max_sell_lots_per_batch"] == 8
    assert settings["max_total_orders_per_batch"] == 4
    assert limited.policy.settings.max_sell_tickers_per_batch == 3
    assert inputs.policy.settings.max_sell_tickers_per_batch == 5


def test_batch_override_cannot_widen_active_policy() -> None:
    inputs = _batch_inputs()
    request = OptimizerRunInput(max_sell_tickers_per_batch=6)

    with pytest.raises(AppError, match="tighten but cannot widen") as error:
        optimizer_service.apply_run_batch_limits(inputs, request)

    assert error.value.code == "batch_override_exceeds_policy"


def _owner_validation_hang(marker_path: str, *, deadline: float) -> str:
    del deadline
    Path(marker_path).write_text(str(os.getpid()), encoding="utf-8")
    while True:
        time.sleep(0.01)


def _owner_validation_sleep(
    marker_path: str, seconds: float, value: str, *, deadline: float
) -> str:
    del deadline
    Path(marker_path).write_text(str(os.getpid()), encoding="utf-8")
    time.sleep(seconds)
    return value


def _owner_validation_echo(value: str, *, deadline: float) -> str:
    del deadline
    return value


async def _wait_for_child_pid(marker_path: Path) -> int:
    loop = asyncio.get_running_loop()
    wait_until = loop.time() + 8
    while not marker_path.exists():
        if loop.time() >= wait_until:
            raise AssertionError("owner validation child did not start")
        await asyncio.sleep(0.01)
    return int(marker_path.read_text(encoding="utf-8"))


def _assert_process_reaped(pid: int) -> None:
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


@pytest.mark.asyncio
async def test_bounded_validation_executor_kills_timeout_reaps_and_releases_capacity(
    tmp_path: Path,
) -> None:
    marker_path = tmp_path / "owner-validation-child.pid"
    executor = BoundedValidationExecutor(max_workers=1)
    pulse_stop = asyncio.Event()
    pulse_count = 0

    async def event_loop_pulse() -> None:
        nonlocal pulse_count
        while not pulse_stop.is_set():
            pulse_count += 1
            await asyncio.sleep(0.01)

    pulse_task = asyncio.create_task(event_loop_pulse())
    deadline = time.monotonic() + 1.5
    run_started = time.monotonic()
    validation_task = asyncio.create_task(
        executor.run(_owner_validation_hang, str(marker_path), deadline=deadline)
    )
    try:
        child_pid = await _wait_for_child_pid(marker_path)
        with pytest.raises(WorkerTimeoutError):
            await validation_task
        assert time.monotonic() - run_started < 2.5
        assert pulse_count > 20
        _assert_process_reaped(child_pid)
        reclaimed = await executor.run(
            _owner_validation_echo, "capacity-reclaimed", deadline=time.monotonic() + 3
        )
        assert reclaimed == "capacity-reclaimed"
    finally:
        pulse_stop.set()
        await asyncio.gather(pulse_task, return_exceptions=True)
        if not validation_task.done():
            validation_task.cancel()
        await asyncio.gather(validation_task, return_exceptions=True)
        await executor.aclose()


@pytest.mark.asyncio
async def test_bounded_validation_executor_keeps_original_absolute_deadline(
    tmp_path: Path,
) -> None:
    marker_path = tmp_path / "owner-validation-deadline-child.pid"
    executor = BoundedValidationExecutor(max_workers=1)
    deadline = time.monotonic() + 2.5
    await asyncio.sleep(1)
    run_started = time.monotonic()
    validation_task = asyncio.create_task(
        executor.run(
            _owner_validation_sleep,
            str(marker_path),
            4,
            "too-late",
            deadline=deadline,
        )
    )
    try:
        child_pid = await _wait_for_child_pid(marker_path)
        with pytest.raises(WorkerTimeoutError):
            await validation_task
        assert time.monotonic() - run_started < 2.2
        _assert_process_reaped(child_pid)
    finally:
        if not validation_task.done():
            validation_task.cancel()
        await asyncio.gather(validation_task, return_exceptions=True)
        await executor.aclose()
