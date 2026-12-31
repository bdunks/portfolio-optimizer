"""Temporary m-026 diagnostics for broker reads, order previews and placement attempts."""

import json
import os
import re
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from decimal import Decimal
from html import unescape
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode
from uuid import UUID, uuid4

import requests
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

_ACCOUNT_PATH = re.compile(r"^/accounts/([^/?]+)/")
_PRIVATE_TERMS = (
    r"^clientOrderId$|^previewId$|^accountId(Key)?$|"
    r"oauth|token|secret|password|credential|authorization|cookie|consumer.?key|api.?key|signature|bearer\s|marker=|^marker$"
)
_PRIVATE = re.compile(_PRIVATE_TERMS + r"|header", re.IGNORECASE)
_PRIVATE_TEXT = re.compile(
    _PRIVATE_TERMS
    + r"|client.?order.?id|preview.?id|account.?id|marker\b|basic\s+\S+"
    + r"""|\b[\w-]*headers?[\w-]*["']?\s*[:=]|</?(?!header[\s/>])[\w-]*header[\w-]*\b""",
    re.IGNORECASE,
)


def _pretty(value: object, indent: str = "", hidden: tuple[str, ...] = ()) -> str:
    # Keep JSON numbers out of both binary floats and the browser's JSON parser.
    child = indent + "  "
    if isinstance(value, dict):
        items = [
            f"{json.dumps(key)}: {_pretty('[redacted]' if _PRIVATE.search(key) else item, child, hidden)}"
            for key, item in value.items()
        ]
        left, right = "{", "}"
    elif isinstance(value, list):
        items = [_pretty(item, child, hidden) for item in value]
        left, right = "[", "]"
    elif isinstance(value, Decimal):
        return str(value)
    else:
        if isinstance(value, str):
            for identifier in hidden:
                value = value.replace(identifier, "[redacted]")
        if isinstance(value, str) and _PRIVATE.search(value):
            return '"[redacted]"'
        return json.dumps(value)
    if not items:
        return left + right
    return left + "\n" + child + (",\n" + child).join(items) + "\n" + indent + right


def _path(path: str) -> str:
    route, _, query = path.partition("?")
    route = _ACCOUNT_PATH.sub("/accounts/[account]/", route)
    route = re.sub(r"/portfolio/.*", "/portfolio/[position]", route)
    safe = urlencode(
        [
            (key, value if key != "marker" else "[redacted]")
            for key, value in parse_qsl(query)
            if key
            in {
                "count",
                "pageNumber",
                "sortBy",
                "sortOrder",
                "startDate",
                "instType",
                "realTimeNAV",
                "detailFlag",
                "skipMiniOptionsCheck",
                "overrideSymbolCount",
                "status",
                "storeId",
                "marker",
            }
        ]
    )
    return "/v1" + route + ("?" + safe if safe else "")


def _save(path: Path, data: object) -> None:
    stream = os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w")
    try:
        with stream:
            json.dump(data, stream)
    except OSError:
        path.unlink(missing_ok=True)
        raise


def _load(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ValueError
    return json.loads(path.read_text())


def _response_text(content: bytes, path: str, hidden: set[str]) -> str | None:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", text):
        return None
    if account := _ACCOUNT_PATH.match(path):
        hidden.add(account[1])
    for identifier in sorted(hidden, key=len, reverse=True):
        text = text.replace(identifier, "[redacted]")
    # Unstructured data has no reliable field boundaries. Withhold ambiguous echoes in full.
    check = unescape(unquote(text))
    if _PRIVATE_TEXT.search(check) or any(identifier in check for identifier in hidden):
        return None
    return text


def _entry(
    number: int,
    at: str,
    operation: str,
    path: str,
    result: requests.Response | BaseException,
    request_body: bytes | None,
) -> dict[str, Any]:
    hidden: set[str] = set()

    def collect_ids(row: dict[str, Any]) -> dict[str, Any]:
        for key, value in row.items():
            if key.lower() in {"clientorderid", "previewid"} and value:
                hidden.add(str(value))
        return row

    entry: dict[str, Any] = {
        "number": number,
        "at": at,
        "operation": operation,
        "request": "GET " + _path(path)
        if request_body is None
        else (
            "POST "
            + _path(path)
            + " "
            + _pretty(json.loads(request_body, parse_float=Decimal, object_hook=collect_ids))
        ),
        "body": "",
    }
    if isinstance(result, BaseException):
        entry["outcome"] = "Timed out" if isinstance(result, requests.Timeout) else "Request failed"
    else:
        entry["outcome"] = f"HTTP {result.status_code}"
        media_type = result.headers.get("Content-Type", "").partition(";")[0].strip().lower()
        if re.fullmatch(r"[a-z0-9.+-]+/[a-z0-9.+-]+", media_type):
            entry["content_type"] = media_type
        if result.content:
            try:
                data = json.loads(result.content, parse_float=Decimal, object_hook=collect_ids)
                entry["body"] = _pretty(data, hidden=tuple(sorted(hidden, key=len, reverse=True)))
            except ValueError:
                text = _response_text(result.content, path, hidden)
                if text is None:
                    entry["body_withheld"] = True
                    entry["body"] = "Sensitive or unreadable response body withheld."
                else:
                    entry["body"] = text
    return entry


class SessionName(BaseModel):
    name: str = Field(min_length=1, max_length=80, pattern=r"\S")


class Recorder:
    def check_storage(self) -> None:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.root.lstat()
        if self.root.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise HTTPException(403, "Private storage required")

    def __init__(self, root: Path) -> None:
        self.root = root

        self.lock = Lock()
        self.active: dict[str, Any] | None = None
        self.pending = 0
        self.inspection: ContextVar[tuple[list[dict[str, Any]], bool] | None] = ContextVar(
            "broker_inspection", default=None
        )
        self.details: dict[tuple[str, str], str] = {}

    def session_id(self) -> str | None:
        with self.lock:
            return self.active["id"] if self.active else None

    @contextmanager
    def inspect(self) -> Generator[list[dict[str, Any]]]:
        entries: list[dict[str, Any]] = []
        with self.lock:
            record = self.active is not None
            if record:
                self.pending += 1
        token = self.inspection.set((entries, record))
        try:
            yield entries
        finally:
            self.inspection.reset(token)
            if record:
                with self.lock:
                    self.pending -= 1

    def begin(self) -> tuple[int | None, str] | None:
        with self.lock:
            inspection = self.inspection.get()
            if inspection is not None and not inspection[1]:
                return None, datetime.now(UTC).isoformat()
            if not self.active:
                return None
            self.active["attempts"] += 1
            self.pending += 1
            return self.active["attempts"], datetime.now(UTC).isoformat()

    def finish(
        self,
        ticket: tuple[int | None, str] | None,
        operation: str,
        path: str,
        result: requests.Response | BaseException,
        *,
        request_body: bytes | None = None,
    ) -> None:
        if ticket is None:
            return
        number, at = ticket
        inspection = self.inspection.get()
        with self.lock:
            session = self.active if number is not None else None
            if session is not None:
                self.pending -= 1
            try:
                entry = _entry(number or 1, at, operation, path, result, request_body)
                if inspection is not None:
                    entries = inspection[0]
                    entries.append({**entry, "number": len(entries) + 1})
                if session is not None:
                    _save(self.root / session["id"] / f"{number}.json", entry)
                    session["saved"] += 1
                    if entry.get("body_withheld"):
                        session["incomplete"] = True
            except Exception:  # noqa: BLE001 - diagnostics must not change the broker outcome
                if session is not None:
                    session["incomplete"] = True

    def start(self, label: SessionName) -> None:
        with self.lock:
            if self.active:
                raise HTTPException(409, "Already recording")
            session = {
                "id": str(uuid4()),
                "name": label.name.strip(),
                "at": datetime.now(UTC).isoformat(),
                "attempts": 0,
                "saved": 0,
                "incomplete": False,
            }
            self.check_storage()
            folder = self.root / session["id"]
            folder.mkdir(mode=0o700)
            _save(folder / "start.json", session)
            self.active = session

    def stop(self, session_id: UUID) -> None:
        with self.lock:
            if not self.active or self.active["id"] != str(session_id) or self.pending:
                raise HTTPException(409, "Session changed or requests still pending")
            try:
                _save(self.directory(session_id) / "stop.json", self.active)
            except OSError:
                raise HTTPException(
                    503, "Could not save session. Check storage and retry."
                ) from None
            self.active = None

    def directory(self, session_id: UUID) -> Path:
        self.check_storage()
        folder = self.root / str(session_id)
        if folder.is_symlink() or not folder.is_dir():
            raise HTTPException(404)
        return folder

    def sessions(self) -> list[dict[str, Any]]:
        if not self.root.exists() and not self.root.is_symlink():
            return []
        self.check_storage()
        results = []
        with self.lock:
            for folder in self.root.iterdir():
                if folder.is_symlink() or not folder.is_dir():
                    continue
                if self.active and folder.name == self.active["id"]:
                    continue
                try:
                    if str(UUID(folder.name)) != folder.name:
                        continue
                    stopped = (folder / "stop.json").exists()
                    session = _load(folder / ("stop.json" if stopped else "start.json"))
                    if session["id"] != folder.name or not isinstance(session["at"], str):
                        continue
                    if not stopped:
                        session.update(
                            incomplete=True,
                            interrupted=True,
                            saved=len(list(folder.glob("[0-9]*.json"))),
                        )
                except OSError, ValueError, KeyError, TypeError:
                    continue
                results.append(session)
        return sorted(results, key=lambda item: item["at"], reverse=True)

    def reads(self, session_id: UUID) -> list[dict[str, Any]]:
        with self.lock:
            if self.active and self.active["id"] == str(session_id):
                raise HTTPException(409, "Stop recording before reviewing this session")
            folder = self.directory(session_id)
        # A stopped or interrupted session is never reopened for writing.
        return sorted(
            (_load(file) for file in folder.glob("[0-9]*.json")), key=lambda item: item["number"]
        )


def debug_router(recorder: Recorder) -> APIRouter:
    # Private, temporary endpoints; not part of the shipped client contract.
    router = APIRouter(prefix="/api/v1/debug", include_in_schema=False)

    @router.get("")
    def status() -> dict[str, Any]:
        with recorder.lock:
            return {"active": dict(recorder.active) if recorder.active else None}

    router.add_api_route("/start", recorder.start, methods=["POST"])
    router.add_api_route("/stop/{session_id}", recorder.stop, methods=["POST"])
    router.add_api_route("/sessions", recorder.sessions, methods=["GET"])
    router.add_api_route("/sessions/{session_id}", recorder.reads, methods=["GET"])
    return router
