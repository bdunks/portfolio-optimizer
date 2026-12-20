from __future__ import annotations

import os
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, cast, override
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from app.broker.etrade_factory import build_etrade_services_from_env
from app.db.migrate import upgrade_database
from app.db.session import create_database_engine, database_owner, make_session_factory
from app.dependencies import AppOverrides, AppRuntime
from app.routers import (
    activity,
    auth,
    health,
    lots,
    market_data,
    optimizer,
    orders,
    policy,
    portfolio,
)
from app.schemas import SQLITE_INT_MAX, SQLITE_INT_MIN
from app.services.errors import AppError
from app.services.ishares_market_data import DEFAULT_ISHARES_FUNDS, IsharesFundConfig
from app.services.market_data import VanguardFundConfig
from app.services.optimizer_operations import OptimizerOperations, prepare_operation
from app.services.optimizer_review import validate_review

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
DEFAULT_ORIGINS = [
    "http://localhost:9000",
    "http://127.0.0.1:9000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]


def _error_payload(request: Request, code: str, message: str, details: object) -> dict[str, Any]:
    return {
        "code": code,
        "message": message,
        "details": details,
        "correlation_id": getattr(request.state, "correlation_id", str(uuid4())),
    }


def _normalized_local_origin(value: str | None) -> tuple[str, str, int] | None:
    if not value or value != value.strip() or any(char.isspace() for char in value):
        return None
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    hostname = parsed.hostname
    if (
        scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.netloc.endswith(":")
        or "?" in value
        or "#" in value
        or hostname is None
        or hostname.lower() not in LOCAL_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        return None
    normalized_port = port if port is not None else (443 if scheme == "https" else 80)
    return scheme, hostname.lower(), normalized_port


def _local_hostname(value: str | None) -> str | None:
    if value is None:
        return None
    parsed = _normalized_local_origin(f"http://{value}")
    return parsed[1] if parsed else None


def _request_origin(request: Request) -> tuple[str, str, int] | None:
    host = request.headers.get("host")
    if not host:
        return None
    return _normalized_local_origin(f"{request.url.scheme}://{host}")


def _origin_is_allowed(origin: str, allowed_origins: list[str], request: Request) -> bool:
    normalized_origin = _normalized_local_origin(origin)
    if normalized_origin is None:
        return False
    if normalized_origin == _request_origin(request):
        return True
    return normalized_origin in {
        normalized
        for configured in allowed_origins
        if (normalized := _normalized_local_origin(configured))
    }


class _PortfolioOptimizerFastAPI(FastAPI):
    @override
    def openapi(self) -> dict[str, Any]:
        specification = super().openapi()
        for schema_name, property_names in {
            "SleeveInput": ("sort_order",),
            "PolicySettingsInput": (
                "max_sell_tickers_per_batch",
                "max_sell_lots_per_batch",
                "max_total_orders_per_batch",
            ),
        }.items():
            properties = specification["components"]["schemas"][schema_name]["properties"]
            for property_name in property_names:
                properties[property_name]["minimum"] = SQLITE_INT_MIN
                properties[property_name]["maximum"] = SQLITE_INT_MAX
        return specification


def create_app(overrides: AppOverrides | None = None) -> FastAPI:
    """Create an app; environment E*TRADE composition is opt-in except for bare defaults."""
    configuration = overrides or AppOverrides()
    use_environment_etrade = overrides is None or configuration.use_environment_etrade
    db_url = configuration.database_url or os.getenv(
        "PORTFOLIO_DATABASE_URL", "sqlite:///data/portfolio.sqlite3"
    )
    cors_origins = (
        DEFAULT_ORIGINS if configuration.allowed_origins is None else configuration.allowed_origins
    )
    engine = configuration.engine
    broker = configuration.broker
    publication_hook = configuration.publication_hook
    etrade_oauth = configuration.etrade_oauth
    exposure_sources = (
        DEFAULT_ISHARES_FUNDS if overrides is None else configuration.exposure_sources
    )
    exposure_client = configuration.exposure_client
    exposure_clock = configuration.exposure_clock

    owned_engine = engine is None
    db_engine = engine or create_database_engine(db_url)
    sessions = make_session_factory(db_engine)

    def optimizer_owner() -> OptimizerOperations:
        return OptimizerOperations(
            sessions,
            configuration.phase_c_worker,
            db_engine.url.database or "",
            validator=configuration.phase_c_validator or validate_review,
            prepare=configuration.phase_c_prepare or prepare_operation,
        )

    # No optimizer mutations are available until the lifespan holds the database lock.
    operations = OptimizerOperations(sessions, None, db_engine.url.database or "", owned=False)

    owned_exposure_client = False
    if (
        exposure_client is None
        and any(isinstance(source, IsharesFundConfig) for source in exposure_sources)
        and not any(isinstance(source, VanguardFundConfig) for source in exposure_sources)
    ):
        exposure_client = httpx.Client(timeout=10.0, follow_redirects=False)
        owned_exposure_client = True

    runtime = AppRuntime(
        engine=db_engine,
        session_factory=sessions,
        broker=broker,
        broker_mode=getattr(broker, "mode", "unavailable"),
        etrade_oauth=etrade_oauth,
        exposure_sources=exposure_sources,
        exposure_client=exposure_client,
        exposure_clock=exposure_clock,
        publication_hook=publication_hook,
        optimizer_operations=operations,
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncGenerator[None]:
        nonlocal broker, etrade_oauth
        with database_owner(db_engine):
            runtime.optimizer_operations = optimizer_owner()
            try:
                upgrade_database(db_engine)
                runtime.optimizer_operations.recover_interrupted()
                if use_environment_etrade and broker is None and etrade_oauth is None:
                    etrade_services = build_etrade_services_from_env(
                        session_factory=sessions,
                        transport=configuration.etrade_transport,
                        clock=configuration.etrade_clock,
                        oauth_clock=configuration.etrade_oauth_clock,
                    )
                    if etrade_services is not None:
                        etrade_oauth, broker = etrade_services
                        runtime.broker = broker
                        runtime.broker_mode = getattr(broker, "mode", "unavailable")
                        runtime.etrade_oauth = etrade_oauth
                yield
            finally:
                await runtime.optimizer_operations.aclose()
                if etrade_oauth is not None:
                    etrade_oauth.close()
                if owned_exposure_client and exposure_client is not None:
                    exposure_client.close()
                if owned_engine:
                    db_engine.dispose()

    application = _PortfolioOptimizerFastAPI(
        title="Portfolio Optimizer API", version="1.0.0", lifespan=lifespan
    )
    application.state.runtime = runtime

    @application.middleware("http")
    async def correlation_and_local_write_boundary(
        request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        raw_id = request.headers.get("x-correlation-id", "")
        try:
            correlation_id = str(UUID(raw_id))
        except ValueError, TypeError, AttributeError:
            correlation_id = str(uuid4())
        request.state.correlation_id = correlation_id
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            hostname = _local_hostname(request.headers.get("host"))
            if hostname not in LOCAL_HOSTS:
                response = JSONResponse(
                    _error_payload(
                        request, "local_host_required", "Writes are restricted to a local Host", {}
                    ),
                    status_code=403,
                )
                response.headers["X-Correlation-ID"] = correlation_id
                return response
            origin = request.headers.get("origin")
            if origin is not None and not _origin_is_allowed(origin, cors_origins, request):
                response = JSONResponse(
                    _error_payload(
                        request,
                        "local_origin_required",
                        "Writes require a configured or actual same-origin local browser Origin",
                        {},
                    ),
                    status_code=403,
                )
                response.headers["X-Correlation-ID"] = correlation_id
                return response
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = correlation_id
        return response

    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Correlation-ID"],
        expose_headers=["ETag"],
    )

    @application.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            _error_payload(request, exc.code, exc.message, exc.details),
            status_code=exc.status_code,
        )

    @application.exception_handler(RequestValidationError)
    async def request_validation_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        if request.url.path == "/api/v1/policy" and request.method == "PUT":
            errors = cast(list[dict[str, object]], [])
            try:
                request_payload = await request.json()
            except ValueError:
                request_payload = None

            def utf8_context(value: object) -> str | None:
                if not isinstance(value, str):
                    return None
                try:
                    value.encode("utf-8")
                except UnicodeEncodeError:
                    return None
                return value

            for error in exc.errors():
                location = list(error.get("loc", ()))
                section = location[1] if len(location) > 1 else "settings"
                etfs_error = section == "sleeves" and "etfs" in location
                if etfs_error:
                    section = "allowed_securities"
                if section not in {"settings", "sleeves", "allowed_securities"}:
                    section = "settings"
                field = (
                    "etfs"
                    if etfs_error
                    else (str(location[-1]) if len(location) > 1 else "payload")
                )
                sleeve_key = None
                if etfs_error and isinstance(request_payload, dict):
                    sleeve_rows = request_payload.get("sleeves")
                    row_index = location[2] if len(location) > 2 else None
                    if (
                        isinstance(sleeve_rows, list)
                        and isinstance(row_index, int)
                        and row_index < len(sleeve_rows)
                    ):
                        row = sleeve_rows[row_index]
                        if isinstance(row, dict) and isinstance(row.get("sleeve_key"), str):
                            sleeve_key = utf8_context(row["sleeve_key"])
                errors.append(
                    {
                        "code": "invalid_payload",
                        "message": str(error.get("msg", "Invalid policy payload")),
                        "section": section,
                        "field": field,
                        "sleeve_key": sleeve_key,
                        "ticker": utf8_context(error.get("input")) if etfs_error else None,
                    }
                )
            return JSONResponse(
                _error_payload(
                    request,
                    "policy_validation_failed",
                    "Policy validation failed",
                    {"errors": errors},
                ),
                status_code=422,
            )
        details = [
            {"location": list(error.get("loc", ())), "message": error.get("msg", "Invalid request")}
            for error in exc.errors()
        ]
        return JSONResponse(
            _error_payload(
                request, "request_validation_error", "Request payload is invalid", details
            ),
            status_code=422,
        )

    @application.exception_handler(Exception)
    async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
        del exc
        return JSONResponse(
            _error_payload(request, "internal_error", "The request could not be completed", {}),
            status_code=500,
        )

    application.include_router(health.router)
    application.include_router(portfolio.router)
    application.include_router(market_data.router)
    application.include_router(lots.router)
    application.include_router(policy.router)
    application.include_router(activity.router)
    application.include_router(optimizer.router)
    application.include_router(auth.router)
    application.include_router(orders.router)

    return application


def _standard_app(*, exposure_clock: Callable[[], datetime] | None = None) -> FastAPI:
    return create_app(
        AppOverrides(
            exposure_clock=exposure_clock,
            exposure_sources=DEFAULT_ISHARES_FUNDS,
            use_environment_etrade=True,
        )
    )


app = _standard_app()
