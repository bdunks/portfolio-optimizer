"""Linux process entry: bind to the owner before importing or receiving a job."""

from __future__ import annotations

import ctypes
import importlib
import json
import os
import signal
import socket
import sys
from io import BufferedRWPair


def _bind_owner(pid: int) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
        raise OSError(ctypes.get_errno(), "Could not bind optimizer process to its owner")
    if os.getppid() != pid:
        os._exit(1)


def serve(stream: BufferedRWPair, specification: str) -> None:
    from app.optimizer.wire import FRAME_LIMIT, Decoder, frames

    def send(kind: str, value: object) -> None:
        stream.writelines(frames((kind, value)))
        stream.flush()

    module, name, bound, spread = json.loads(specification)
    worker = getattr(importlib.import_module(module), name)
    decoder = Decoder()
    while not decoder.done:
        decoder.feed(stream.readline(FRAME_LIMIT + 1))
    try:

        def report(value: str) -> None:
            send("stage", value)

        result = worker(*bound, *decoder.value) if spread else worker(*bound, decoder.value, report)
        send("ok", result)
    except Exception as error:  # noqa: BLE001 - local worker exception envelope
        send("error", f"{type(error).__name__}: {error}"[:8192])


if __name__ == "__main__":
    _bind_owner(int(sys.argv[1]))
    with socket.socket(fileno=int(sys.argv[2])) as channel, channel.makefile("rwb") as stream:
        serve(stream, sys.argv[3])
