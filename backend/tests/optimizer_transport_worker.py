"""Controlled subprocess fixtures; no production transport hooks."""

from __future__ import annotations

import json
import os
import socket
import sys

from app.optimizer.runtime import StageReporter
from tests.optimizer_process_gate import gate_worker


def blocked_input(_address: str, value: list[str], _report: StageReporter) -> int:
    return len(value)


def partial_result(address: str, mode: str, report: StageReporter) -> str:
    report("sizing")
    with socket.socket(fileno=os.dup(int(sys.argv[2]))) as channel:
        if mode == "frame":
            channel.sendall(b'["tuple",2]\n"ok')
        else:
            # Enough bounded tokens to be decoded incrementally, but no end to the result.
            channel.sendall(b'["tuple",2]\n"ok"\n["list",8192]\n' + b"1\n" * 4096)
        gate_worker(address, os.getpid())
    return "released"


if sys.argv[0].endswith("worker_process.py"):
    _, name, bound, _ = json.loads(sys.argv[3])
    if name == "blocked_input":
        gate_worker(bound[0], os.getpid())
