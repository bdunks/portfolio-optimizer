from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from urllib.parse import parse_qs, urlencode
from uuid import uuid4
from zoneinfo import ZoneInfo

import requests
from requests.adapters import BaseAdapter, HTTPAdapter
from requests_oauthlib import OAuth1Session

from app.broker.etrade_credentials import AccessStore, AccessToken
from app.services.errors import AppError

logger = logging.getLogger(__name__)

# OAuth dependency DEBUG records include signed headers and verifier parameters.
for _dependency_logger in ("requests_oauthlib", "oauthlib"):
    logging.getLogger(_dependency_logger).setLevel(logging.WARNING)
REQUEST_TOKEN_URL = "https://api.etrade.com/oauth/request_token"
ACCESS_TOKEN_URL = "https://api.etrade.com/oauth/access_token"
RENEW_TOKEN_URL = "https://api.etrade.com/oauth/renew_access_token"
AUTHORIZE_URL = "https://us.etrade.com/e/t/etws/authorize"
PENDING_TOKEN_TTL = timedelta(minutes=5)
RENEW_AFTER_IDLE = timedelta(hours=2)
EASTERN = ZoneInfo("America/New_York")


@dataclass(slots=True)
class _PendingToken:
    token: str
    secret: str
    expires_at: datetime


class EtradeOAuthService:
    """Own the HTTP transport and serialize access to the current OAuth grant."""

    def __init__(
        self,
        consumer_key: str | None,
        consumer_secret: str | None,
        *,
        transport: BaseAdapter | None = None,
        clock: Callable[[], datetime] | None = None,
        store: AccessStore | None = None,
    ) -> None:
        self._consumer_key = consumer_key if consumer_key and consumer_key.strip() else None
        self._consumer_secret = (
            consumer_secret if consumer_secret and consumer_secret.strip() else None
        )
        self._transport = transport if transport is not None else HTTPAdapter()
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        self._pending: _PendingToken | None = None
        self._store = store if self.available else None
        self._session_id = uuid4().hex
        self._expired_access: tuple[datetime, datetime] | None = None
        self._access: AccessToken | None = None
        if self._store is not None and (saved := self._store.load()) is not None:
            now = self._now()
            midnight = now.astimezone(EASTERN).replace(hour=0, minute=0, second=0, microsecond=0)
            if (
                midnight <= saved.last_activity_at <= now
                and saved.expires_at == self._next_eastern_midnight(now)
            ):
                self._access = saved
            else:
                self._store.clear()

    @property
    def available(self) -> bool:
        return self._consumer_key is not None and self._consumer_secret is not None

    def close(self) -> None:
        with self._lock:
            self._pending = None
            self._access = None
            self._expired_access = None
            self._transport.close()

    def start(self) -> dict[str, str]:
        with self._lock:
            self._require_available()
            # A new start replaces pending state; active access remains until a successful exchange.
            self._pending = None
            response = self._request(
                "request-token",
                REQUEST_TOKEN_URL,
                redirect_uri="oob",
            )
            token, secret = self._parse_token_pair(response.text, "request-token")
            now = self._now()
            self._pending = _PendingToken(token, secret, now + PENDING_TOKEN_TTL)
            authorize_url = (
                f"{AUTHORIZE_URL}?{urlencode({'key': self._consumer_key, 'token': token})}"
            )
            return {"authorize_url": authorize_url}

    def verify(self, verifier: str) -> dict[str, object]:
        with self._lock:
            self._require_available()
            normalized_verifier = verifier.strip() if isinstance(verifier, str) else ""
            if not 5 <= len(normalized_verifier) <= 6:
                raise AppError(
                    "etrade_verifier_invalid",
                    "The E*TRADE verifier must contain 5 or 6 characters.",
                    status_code=422,
                )
            now = self._now()
            pending = self._pending
            if pending is None:
                raise AppError(
                    "etrade_pending_authorization_missing",
                    "Start a new E*TRADE authorization before verifying.",
                    status_code=409,
                )
            if pending.expires_at <= now:
                self._pending = None
                raise AppError(
                    "etrade_pending_authorization_expired",
                    "The E*TRADE authorization request expired; start again.",
                    status_code=409,
                )

            # Consume before exchanging so a failed exchange cannot be replayed.
            self._pending = None
            response = self._request(
                "access-token",
                ACCESS_TOKEN_URL,
                token=pending.token,
                token_secret=pending.secret,
                verifier=normalized_verifier,
            )
            token, secret = self._parse_token_pair(response.text, "access-token")
            issued_at = self._now()
            self._session_id = uuid4().hex
            self._access = AccessToken(
                token=token,
                secret=secret,
                last_activity_at=issued_at,
                expires_at=self._next_eastern_midnight(issued_at),
            )
            self._expired_access = None
            self._save_access_locked(self._access)
            return self._status_locked(issued_at)

    def status(self) -> dict[str, object]:
        """Return status without counting the poll as broker activity."""
        with self._lock:
            return self._status_locked(self._now())

    def _save_access_locked(self, access: AccessToken) -> None:
        if self._store is not None:
            self._store.save(access)

    def _active_access(self, now: datetime, expected_session_id: str | None = None) -> AccessToken:
        self._require_available()
        if self._access is None:
            raise self._auth_required_error()
        if now >= self._access.expires_at:
            self._expire_access_locked()
            raise self._auth_expired_error()
        if expected_session_id is not None and self._session_id != expected_session_id:
            raise AppError(
                "etrade_preview_session", "E*TRADE session changed. Review again.", status_code=409
            )
        return self._access

    def preview_session_id(self) -> str:
        """Opaque login epoch, not a credential. Checking never renews access."""
        with self._lock:
            self._active_access(self._now())
            return self._session_id

    def auth_for_placement(self, login: str) -> OAuth1Session:
        """Sign a single attempt without renewal or replay."""
        with self._lock:
            now = self._now()
            access = self._active_access(now, login)
            if now - access.last_activity_at >= RENEW_AFTER_IDLE:
                raise self._auth_expired_error()
            return self._auth(token=access.token, token_secret=access.secret)

    def auth_for_read(self, *, expected_session_id: str | None = None) -> OAuth1Session:
        """Return an OAuth signer for a broker read or explicit preview."""
        with self._lock:
            now = self._now()
            access = self._active_access(now, expected_session_id)
            if now - access.last_activity_at >= RENEW_AFTER_IDLE:
                try:
                    response = self._request(
                        "renew-access-token",
                        RENEW_TOKEN_URL,
                        token=access.token,
                        token_secret=access.secret,
                    )
                    token, secret = self._parse_renewal_pair(
                        response.text, access.token, access.secret
                    )
                except AppError:
                    self._expire_access_locked()
                    raise
                renewed_at = self._now()
                if renewed_at >= access.expires_at:
                    self._expire_access_locked()
                    raise self._auth_expired_error()
                access = AccessToken(
                    token=token,
                    secret=secret,
                    last_activity_at=renewed_at,
                    expires_at=access.expires_at,
                )
                self._access = access
                self._save_access_locked(access)

            session = self._auth(token=access.token, token_secret=access.secret)

            def invalidate_rejected_grant(response: requests.Response, **_: object) -> None:
                if response.status_code == 401:
                    with self._lock:
                        # A late rejection must not sign out a renewed or replacement grant.
                        if self._access is access:
                            self._expire_access_locked()

            session.hooks["response"].append(invalidate_rejected_grant)
            return session

    def record_activity(self, *, expected_session_id: str | None = None) -> None:
        """Record successful broker activity, not status or auth preparation."""
        with self._lock:
            now = self._now()
            access = self._active_access(now, expected_session_id)
            access.last_activity_at = now
            self._save_access_locked(access)

    def _request(
        self,
        operation: str,
        url: str,
        *,
        token: str | None = None,
        token_secret: str | None = None,
        redirect_uri: str | None = None,
        verifier: str | None = None,
    ) -> requests.Response:
        auth = self._auth(
            token=token,
            token_secret=token_secret,
            redirect_uri=redirect_uri,
            verifier=verifier,
        )
        try:
            response = auth.get(url, timeout=10, allow_redirects=False)
        except requests.RequestException:
            logger.warning("E*TRADE OAuth %s request failed (transport error)", operation)
            raise AppError(
                "etrade_oauth_transport_error",
                "E*TRADE OAuth could not complete the request.",
                status_code=502,
                details={"operation": operation},
            ) from None
        finally:
            auth.close()
        if response.status_code != 200:
            logger.warning(
                "E*TRADE OAuth %s request failed (HTTP %d)", operation, response.status_code
            )
            raise AppError(
                "etrade_oauth_broker_error",
                f"E*TRADE OAuth {operation} failed (HTTP {response.status_code}).",
                status_code=502,
                details={"operation": operation, "upstream_status": response.status_code},
            )
        logger.debug("E*TRADE OAuth %s request completed (HTTP 200)", operation)
        return response

    def _auth(
        self,
        *,
        token: str | None = None,
        token_secret: str | None = None,
        redirect_uri: str | None = None,
        verifier: str | None = None,
    ) -> OAuth1Session:
        self._require_available()
        session = OAuth1Session(
            client_key=self._consumer_key,
            client_secret=self._consumer_secret,
            resource_owner_key=token,
            resource_owner_secret=token_secret,
            callback_uri=redirect_uri,
            verifier=verifier,
            signature_method="HMAC-SHA1",
            signature_type="AUTH_HEADER",
        )
        session.mount("https://", self._transport)
        session.mount("http://", self._transport)
        return session

    def _parse_token_pair(self, body: str, operation: str) -> tuple[str, str]:
        try:
            fields = parse_qs(body, keep_blank_values=True, strict_parsing=True, max_num_fields=20)
        except ValueError:
            fields: dict[str, list[str]] = {}
        tokens = fields.get("oauth_token", [])
        secrets = fields.get("oauth_token_secret", [])
        if len(tokens) != 1 or not tokens[0] or len(secrets) != 1 or not secrets[0]:
            logger.warning("E*TRADE OAuth %s response was invalid", operation)
            raise AppError(
                "etrade_oauth_invalid_response",
                f"E*TRADE returned an invalid {operation} response.",
                status_code=502,
                details={"operation": operation},
            )
        return tokens[0], secrets[0]

    def _parse_renewal_pair(
        self, body: str, current_token: str, current_secret: str
    ) -> tuple[str, str]:
        if body.strip() in {"", "Access Token has been renewed"}:
            return current_token, current_secret
        return self._parse_token_pair(body, "renew-access-token")

    def _status_locked(self, now: datetime) -> dict[str, object]:
        if not self.available:
            return self._status_payload(
                status="unavailable",
                available=False,
                authenticated=False,
                message="E*TRADE OAuth credentials are not configured.",
            )

        pending = self._pending
        if pending is not None and pending.expires_at <= now:
            self._pending = None
            pending = None

        access = self._access
        if access is not None and now >= access.expires_at:
            self._expire_access_locked()
            access = None

        if access is not None:
            return self._status_payload(
                status="authenticated",
                available=True,
                authenticated=True,
                message="E*TRADE authorization is available.",
                expires_at=access.expires_at,
                idle_expires_at=access.last_activity_at + RENEW_AFTER_IDLE,
                last_activity_at=access.last_activity_at,
                renewal_due=now - access.last_activity_at >= RENEW_AFTER_IDLE,
                pending_expires_at=pending.expires_at if pending is not None else None,
            )
        if pending is not None:
            return self._status_payload(
                status="pending",
                available=True,
                authenticated=False,
                message="E*TRADE authorization is pending verifier exchange.",
                pending_expires_at=pending.expires_at,
            )
        if self._expired_access is not None:
            expires_at, last_activity_at = self._expired_access
            return self._status_payload(
                status="expired",
                available=True,
                authenticated=False,
                message="E*TRADE OAuth tokens expired; start a new authorization.",
                expires_at=expires_at,
                idle_expires_at=last_activity_at + RENEW_AFTER_IDLE,
                last_activity_at=last_activity_at,
            )
        return self._status_payload(
            status="unauthenticated",
            available=True,
            authenticated=False,
            message="E*TRADE OAuth is available but no tokens are active.",
        )

    @staticmethod
    def _status_payload(
        *,
        status: str,
        available: bool,
        authenticated: bool,
        message: str,
        expires_at: datetime | None = None,
        idle_expires_at: datetime | None = None,
        pending_expires_at: datetime | None = None,
        last_activity_at: datetime | None = None,
        renewal_due: bool = False,
    ) -> dict[str, object]:
        return {
            "status": status,
            "available": available,
            "authenticated": authenticated,
            "account_id_key": None,
            "phase": 3,
            "message": message,
            "expires_at": expires_at,
            "idle_expires_at": idle_expires_at,
            "pending_expires_at": pending_expires_at,
            "last_activity_at": last_activity_at,
            "renewal_due": renewal_due,
        }

    def _require_available(self) -> None:
        if not self.available:
            raise AppError(
                "etrade_auth_unavailable",
                "E*TRADE OAuth credentials are not configured.",
                status_code=503,
                details={"available": False},
            )

    def _expire_access_locked(self) -> None:
        if self._access is not None:
            self._expired_access = (self._access.expires_at, self._access.last_activity_at)
            self._access = None
            if self._store is not None:
                self._store.clear()

    def _auth_required_error(self) -> AppError:
        if self._expired_access is not None:
            return self._auth_expired_error()
        return AppError(
            "etrade_auth_required",
            "E*TRADE OAuth is not authenticated.",
            status_code=401,
            details={"authenticated": False},
        )

    @staticmethod
    def _auth_expired_error() -> AppError:
        return AppError(
            "etrade_auth_expired",
            "E*TRADE OAuth tokens expired; start a new authorization.",
            status_code=401,
            details={"authenticated": False},
        )

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("OAuth clock must return a timezone-aware datetime")
        return value.astimezone(UTC)

    @staticmethod
    def _next_eastern_midnight(now: datetime) -> datetime:
        local_now = now.astimezone(EASTERN)
        next_day = local_now.date() + timedelta(days=1)
        return datetime.combine(next_day, time.min, tzinfo=EASTERN)
