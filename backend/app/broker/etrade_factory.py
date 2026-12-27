"""Explicit environment-based composition for E*TRADE read services.

Composition is inert until an explicit OAuth or sync request. Supplying a
session factory enables snapshots with request-time rolling history bounds.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime

from requests.adapters import BaseAdapter
from sqlalchemy.orm import Session, sessionmaker

from app.broker.etrade_credentials import AccessStore, system_keyring
from app.broker.etrade_oauth import EtradeOAuthService
from app.broker.etrade_read import EtradeReadAdapter


def build_etrade_services_from_env(
    *,
    session_factory: sessionmaker[Session] | None = None,
    transport: BaseAdapter | None = None,
    clock: Callable[[], datetime] | None = None,
    oauth_clock: Callable[[], datetime] | None = None,
) -> tuple[EtradeOAuthService, EtradeReadAdapter] | None:
    """Compose production read services from the backend process environment."""
    consumer_key = os.getenv("ETRADE_CONSUMER_KEY")
    consumer_secret = os.getenv("ETRADE_CONSUMER_SECRET")
    if (
        not consumer_key
        or not consumer_key.strip()
        or not consumer_secret
        or not consumer_secret.strip()
    ):
        return None

    account_id_key = os.getenv("ETRADE_ACCOUNT_ID_KEY")
    if account_id_key is not None and not account_id_key.strip():
        account_id_key = None

    backend = system_keyring()
    oauth = EtradeOAuthService(
        consumer_key,
        consumer_secret,
        transport=transport,
        clock=oauth_clock,
        store=AccessStore(backend, consumer_key, account_id_key) if backend is not None else None,
    )

    try:
        reader = EtradeReadAdapter(
            oauth,
            session_factory=session_factory,
            environment="production",
            configured_account_id_key=account_id_key,
            clock=clock,
        )
    except Exception:
        oauth.close()
        raise

    return oauth, reader
