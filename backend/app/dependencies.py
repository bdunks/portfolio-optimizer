from __future__ import annotations

from collections.abc import Callable, Generator
from dataclasses import dataclass
from datetime import datetime
from typing import cast

import httpx
from fastapi import Request
from requests.adapters import BaseAdapter
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.broker.etrade_oauth import EtradeOAuthService
from app.broker.protocol import ReadOnlyBroker
from app.services.exposure_cache import ExposureSourceConfig
from app.services.optimizer_operations import (
    OptimizerOperations,
    PreparationWorker,
    SearchWorker,
    Validator,
)


@dataclass
class AppOverrides:
    database_url: str | None = None
    broker: ReadOnlyBroker | None = None
    engine: Engine | None = None
    publication_hook: Callable[[], None] | None = None
    allowed_origins: list[str] | None = None
    etrade_oauth: EtradeOAuthService | None = None
    exposure_sources: tuple[ExposureSourceConfig, ...] = ()
    exposure_client: httpx.Client | None = None
    exposure_clock: Callable[[], datetime] | None = None
    use_environment_etrade: bool = False
    etrade_transport: BaseAdapter | None = None
    etrade_clock: Callable[[], datetime] | None = None
    etrade_oauth_clock: Callable[[], datetime] | None = None
    # No environment or policy setting enables this pre-activation composition.
    phase_c_worker: SearchWorker | None = None
    phase_c_validator: Validator | None = None
    phase_c_prepare: PreparationWorker | None = None


@dataclass
class AppRuntime:
    engine: Engine
    session_factory: sessionmaker[Session]
    broker: ReadOnlyBroker | None
    broker_mode: str
    etrade_oauth: EtradeOAuthService | None
    exposure_sources: tuple[ExposureSourceConfig, ...]
    exposure_client: httpx.Client | None
    exposure_clock: Callable[[], datetime] | None
    publication_hook: Callable[[], None] | None
    optimizer_operations: OptimizerOperations


def get_runtime(request: Request) -> AppRuntime:
    return cast(AppRuntime, request.app.state.runtime)


def get_session(request: Request) -> Generator[Session]:
    with get_runtime(request).session_factory() as session:
        yield session
