"""Explicit environment-based composition for E*TRADE read services.

This creates an OAuth service and a read adapter only; it does not enable
application startup integration or configure snapshot history/persistence.
"""

from __future__ import annotations

import os

from app.broker.etrade_oauth import EtradeOAuthService
from app.broker.etrade_read import EtradeReadAdapter


def build_etrade_services_from_env() -> tuple[EtradeOAuthService, EtradeReadAdapter] | None:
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

    oauth = EtradeOAuthService(consumer_key, consumer_secret)

    try:
        reader = EtradeReadAdapter(
            oauth,
            environment="production",
            configured_account_id_key=account_id_key,
        )
    except Exception:
        oauth.close()
        raise

    return oauth, reader
