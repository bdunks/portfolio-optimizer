from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.broker.fake import FakeBroker
from app.broker.protocol import ReadOnlyBroker
from app.db.migrate import upgrade_database
from app.db.models import Account, PolicyRevision
from app.main import create_app as create_production_app
from app.schemas import PolicyDraftInput
from app.services.policy import activate_policy, create_policy_draft
from app.services.sync import sync_portfolio

_FIXTURE_POLICY = Path(__file__).parent / "fixtures" / "single_account_policy.json"


def create_app(
    database_url: str | None = None,
    broker: ReadOnlyBroker | None = None,
    *,
    seed_demo_data: bool = False,
    **kwargs: Any,  # noqa: ANN401
) -> FastAPI:
    """Build an app and optionally seed its database with offline test fixtures."""
    broker_fixture = broker or FakeBroker()
    application = create_production_app(
        database_url=database_url,
        broker=broker_fixture,
        **kwargs,
    )
    if seed_demo_data:
        upgrade_database(application.state.engine)
        sessions: sessionmaker[Session] = application.state.session_factory
        with sessions() as session:
            has_account = session.get(Account, 1) is not None
            has_active_policy = (
                session.scalar(
                    select(PolicyRevision.id).where(PolicyRevision.status == "ACTIVE").limit(1)
                )
                is not None
            )
        if not has_account:
            sync_portfolio(
                sessions,
                broker_fixture,
                correlation_id="test-fixture-sync",
            )
        if not has_active_policy:
            payload = PolicyDraftInput.model_validate(
                json.loads(_FIXTURE_POLICY.read_text(encoding="utf-8"))
            )
            with sessions.begin() as session:
                revision = create_policy_draft(session, payload)
                activated, errors = activate_policy(session, revision.id)
                if errors:
                    raise AssertionError(f"test policy fixture is invalid: {errors}")
                activated.status = "ACTIVE"
    return application
