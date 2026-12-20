"""Data-only, incrementally framed transport for the optimizer's frozen records."""

from __future__ import annotations

import importlib
import json
import re
from collections.abc import Iterator
from dataclasses import fields, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from functools import cache
from typing import Any

FRAME_LIMIT = 256 * 1024
_TOKEN_LIMIT = 4_000_000
_DEPTH_LIMIT = 64
_RECORD_MODULES = frozenset(
    {
        "app.domain.allocation",
        "app.domain.financial_inputs",
        "app.domain.portfolio_accounting",
        "app.domain.tax",
        "app.domain.transition",
        "app.domain.us_exposure",
        "app.domain.wash",
        "app.optimizer.core",
        "app.optimizer.validation",
        "app.services.optimizer_service",
        "app.services.optimizer_operations",
    }
)
_SCALARS = {
    "decimal": Decimal,
    "fraction": Fraction,
    "date": date.fromisoformat,
    "datetime": datetime.fromisoformat,
}
_SCALAR_TAGS: dict[type[object], str] = {
    Decimal: "decimal",
    Fraction: "fraction",
    date: "date",
    datetime: "datetime",
}


@cache
def _record_type(name: str) -> type[Any]:
    module, _, symbol = name.rpartition(":")
    if module not in _RECORD_MODULES:
        raise ValueError("Unknown optimizer transport record")
    cls = getattr(importlib.import_module(module), symbol, None)
    if not isinstance(cls, type) or not is_dataclass(cls) or cls.__module__ != module:
        raise ValueError("Unknown optimizer transport record")
    return cls


def _tokens(value: object, depth: int = 0) -> Iterator[object]:
    if depth > _DEPTH_LIMIT:
        raise ValueError("Optimizer transport nested too deeply")
    if value is None or type(value) in (str, int, bool, float):
        yield value
    elif type(value) in _SCALAR_TAGS:
        yield [_SCALAR_TAGS[type(value)], str(value)]
    elif isinstance(value, (tuple, list, dict, frozenset)):
        yield [type(value).__name__, len(value)]
        if isinstance(value, dict):
            for key, item in value.items():
                yield from _tokens(key, depth + 1)
                yield from _tokens(item, depth + 1)
        else:
            for item in value:
                yield from _tokens(item, depth + 1)
    elif is_dataclass(value) and not isinstance(value, type):
        cls = type(value)
        name = f"{cls.__module__}:{cls.__name__}"
        _record_type(name)
        yield ["record", name]
        for field in fields(value):
            yield from _tokens(getattr(value, field.name), depth + 1)
    else:
        raise ValueError("Unsupported optimizer transport value")


def frames(value: object) -> Iterator[bytes]:
    batch = bytearray()
    for i, token in enumerate(_tokens(value), start=1):
        if isinstance(token, str) and len(token) >= FRAME_LIMIT:
            raise ValueError("Optimizer transport scalar is too large")
        line = json.dumps(token, ensure_ascii=True, allow_nan=False).encode() + b"\n"
        if len(line) > FRAME_LIMIT or i > _TOKEN_LIMIT:
            raise ValueError("Optimizer transport payload exceeded its safety bounds")
        if len(batch) + len(line) > 65536 or i % 256 == 0:
            if batch:
                yield bytes(batch)
            batch.clear()
        batch.extend(line)
    if batch:
        yield bytes(batch)


class Decoder:
    """Only bounded tokens from the fixed financial record vocabulary can be decoded."""

    def __init__(self) -> None:
        self._stack: list[tuple[str | type[Any], int, list[Any]]] = []
        self._count = 0
        self.done = False
        self.value: Any = None

    def feed(self, line: bytes) -> None:
        self._count += 1
        if (
            self.done
            or not line.endswith(b"\n")
            or len(line) > FRAME_LIMIT
            or self._count > _TOKEN_LIMIT
        ):
            raise ValueError("Invalid optimizer transport frame")
        value = json.loads(line)
        if isinstance(value, list):
            tag, info = value
            if tag in _SCALARS:
                if not isinstance(info, str) or len(info) > 8192:
                    raise ValueError("Invalid optimizer transport scalar")
                if tag == "fraction" and re.fullmatch(r"-?[0-9]+(?:/[1-9][0-9]*)?", info) is None:
                    raise ValueError("Expected an exact integer ratio")
                value = _SCALARS[tag](info)
            else:
                if tag == "record":
                    cls = _record_type(info)
                    kind, length = cls, len(fields(cls))
                elif (
                    tag in {"tuple", "list", "dict", "frozenset"}
                    and type(info) is int
                    and 0 <= info <= _TOKEN_LIMIT
                ):
                    kind, length = tag, info * (2 if tag == "dict" else 1)
                else:
                    raise ValueError("Unknown optimizer transport token")
                if length:
                    if len(self._stack) >= _DEPTH_LIMIT:
                        raise ValueError("Optimizer transport nested too deeply")
                    self._stack.append((kind, length, []))
                    return
                value = self._finish(kind, [])
        elif value is not None and type(value) not in (int, bool, float, str):
            raise ValueError("Unknown optimizer transport scalar")
        while self._stack:
            kind, length, items = self._stack[-1]
            items.append(value)
            if len(items) < length:
                return
            self._stack.pop()
            value = self._finish(kind, items)
        self.value = value
        self.done = True

    @staticmethod
    def _finish(kind: str | type[Any], items: list[Any]) -> object:
        if isinstance(kind, type):
            return kind(**dict(zip((field.name for field in fields(kind)), items, strict=True)))
        if kind == "tuple":
            return tuple(items)
        if kind == "frozenset":
            return frozenset(items)
        if kind == "dict":
            return dict(zip(items[::2], items[1::2], strict=True))
        return items
