from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import cast


class ProcessGate[T = int]:
    def __init__(self, path: Path) -> None:
        self.address = str(path)
        self._listener = socket.socket(socket.AF_UNIX)
        self._listener.bind(self.address)
        self._listener.listen()
        self._target: socket.socket | None = None

    def entered(self) -> T:
        self._target, _ = self._listener.accept()
        with self._target.makefile("rb") as stream:
            return cast(T, json.loads(stream.readline()))

    def release(self) -> None:
        assert self._target is not None
        self._target.sendall(b"+")

    def close(self) -> None:
        if self._target is not None:
            self._target.close()
        self._listener.close()


def gate_worker(address: str, observation: object) -> None:
    with socket.socket(socket.AF_UNIX) as peer:
        peer.connect(address)
        peer.sendall(json.dumps(observation).encode() + b"\n")
        if peer.recv(1) != b"+":
            raise RuntimeError("Test process gate closed")
