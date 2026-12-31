from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Account, OrderIntent, OrderPreview, OrderTicket
from app.domain.trade_dates import current_eastern_trade_date
from app.schemas import BrokerPreviewTerms, OrderPreviewResponse, OrderReviewInput
from app.services.errors import AppError
from app.services.optimizer_service import resolve_order
from app.services.order_intent import (
    Claim,
    begin_preview,
    claim_dispatch,
    finish_preview,
)
from tests.etrade_snapshot_support import NOW
from tests.policy_fixture import activate_test_policy
from tests.published_plan_support import TRANSITION, PlanTemplates, open_transition
from tests.test_optimizer_api_integration import _app, _mixed_estimate_app
from tests.test_support import AppFactory

DEBIT = Decimal("987.0100000000000000000001")


@dataclass(frozen=True)
class Ticket:
    client: TestClient
    sessions: sessionmaker[Session]
    account: str
    result: OrderPreviewResponse
    confirmation: dict[str, object]
    client_id: str
    binding: str

    def claim(self, request_id: UUID, login: str = "login") -> Claim:

        return claim_dispatch(
            self.sessions,
            request_id=request_id,
            client_order_id=self.client_id,
            account_key=self.account,
            session_id=login,
            approved_binding=self.binding,
        )

    def preview(self) -> Ticket:
        with self.sessions.begin() as session:
            client_id = begin_preview(
                session,
                self.account,
                str(self.confirmation["transition_id"]),
                self.result.review,
                "login",
            )
        with self.sessions.begin() as session:
            finish_preview(session, client_id, str(uuid4().int % 10**18 + 1), self.result)
            binding = session.get_one(OrderPreview, client_id).binding
        return replace(self, client_id=client_id, binding=binding)


@pytest.fixture
def ticket(
    app_factory: AppFactory,
    tmp_path: Path,
    request: pytest.FixtureRequest,
    plan_templates: PlanTemplates,
) -> Iterator[Ticket]:
    today = current_eastern_trade_date()
    scenario = getattr(request, "param", "BUY")

    def build(folder: Path) -> tuple[FastAPI, TestClient]:
        if scenario == "SELL":
            app, client, _ = _mixed_estimate_app(app_factory, folder)
        else:
            app, client = _app(
                app_factory,
                folder,
                "intent.sqlite3",
                holding="AAA",
                snapshot_at=datetime.combine(today, NOW.timetz()),
            )
            activate_test_policy(client, allocation_targets=("100", "0"))
        return app, client

    path = tmp_path / "intent.sqlite3"
    plan = plan_templates.copy_to(path, f"order-{scenario.lower()}", build, trade_date=today)
    opened, run = plan.transition, plan.basket
    app = app_factory(database_url=f"sqlite:///{path}")
    sessions = app.state.runtime.session_factory
    try:
        with TestClient(app, base_url="http://localhost") as client:
            identity = {"run_id": run["run_id"], "basket_revision": run["basket_revision"]}
            leg = run["consolidated_legs"][0]
            with sessions() as session:
                review = resolve_order(
                    session, leg["leg_id"], OrderReviewInput.model_validate(identity)
                ).review
                account = session.get_one(Account, 1).broker_account_id_key
            confirmation = {
                **identity,
                "transition_id": opened["provisional"]["budget"]["transition_id"],
                "expected_transition_revision": opened["revision"],
                "reviewed_policy_save_token": run["policy_revision_id"],
            }
            now = datetime.now(UTC)
            result = OrderPreviewResponse(
                review=review,
                broker=BrokerPreviewTerms(
                    preview_time=now,
                    market_session="REGULAR",
                    execution_date=today,
                    estimated_order_value_usd="987",
                    estimated_commission_usd="0",
                    estimated_fees_usd="0.0100000000000000000001",
                    estimated_net_usd=str(DEBIT),
                    messages=["opening risk"],
                    disclosures=[],
                    blockers=[],
                ),
                observed_at=now,
                expires_at=now + timedelta(minutes=3),
                blockers=[],
            )
            yield Ticket(client, sessions, account, result, confirmation, "", "").preview()
    finally:
        app.state.runtime.engine.dispose()


def test_order_preview_is_bound_once_but_does_not_reserve(ticket: Ticket) -> None:
    with pytest.raises(AppError), ticket.sessions.begin() as session:
        finish_preview(session, ticket.client_id, "new", ticket.result)
    with pytest.raises(AppError):
        replace(ticket, binding="tampered").claim(uuid4())
    with pytest.raises(AppError):
        ticket.claim(uuid4(), login="reconnected")
    ticket.result.broker.preview_time = datetime.now(UTC) - timedelta(minutes=3)
    expired = ticket.preview()
    with pytest.raises(AppError):
        expired.claim(uuid4())
    with ticket.sessions() as session:
        assert session.scalar(select(OrderIntent)) is None
    assert ticket.client.post(
        f"{TRANSITION}/estimate-confirmation", json=ticket.confirmation
    ).is_success
    with pytest.raises(AppError):
        ticket.claim(uuid4())


def test_order_concurrent_claim_is_single_use_and_survives_activity_reset(ticket: Ticket) -> None:
    request_id = uuid4()
    other = ticket.preview()
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(ticket.claim, [request_id, request_id]))
    assert sorted(c.won for c in claims) == [False, True]
    with pytest.raises(AppError):
        other.claim(request_id)
    with pytest.raises(AppError):
        other.claim(uuid4())
    assert (
        ticket.client.post(f"{TRANSITION}/estimate-confirmation", json=ticket.confirmation).json()[
            "code"
        ]
        == "order_intent_exists"
    )
    assert ticket.client.delete("/api/v1/activity").status_code == 204
    with ticket.sessions() as session:
        engine = session.get_bind().engine
    engine.dispose()
    assert ticket.claim(request_id) == Claim(False, None)
    with ticket.sessions() as session:
        intent = session.scalars(select(OrderIntent)).one()
        assert (
            session.get_one(OrderTicket, intent.client_order_id).run_id
            == ticket.confirmation["run_id"]
        )


def test_order_estimate_and_claim_cannot_both_win(ticket: Ticket) -> None:
    barrier = Barrier(2)

    def count() -> bool:
        barrier.wait()
        response = ticket.client.post(
            f"{TRANSITION}/estimate-confirmation", json=ticket.confirmation
        )
        assert response.status_code in (200, 409)
        return response.is_success

    with ThreadPoolExecutor(max_workers=1) as pool:
        counted = pool.submit(count)
        barrier.wait()
        try:
            claimed = ticket.claim(uuid4()).won
        except AppError:
            claimed = False
        assert claimed != counted.result()


@pytest.mark.parametrize("ticket", ["SELL"], indirect=True)
@pytest.mark.parametrize("renew", [False, True])
def test_another_plan_cannot_reuse_a_reserved_sell_lot(ticket: Ticket, renew: bool) -> None:
    assert ticket.claim(uuid4()).won
    transition_id = str(ticket.confirmation["transition_id"])
    if renew:
        finished = ticket.client.post(
            f"{TRANSITION}/lifecycle/finish", json={"expected_revision": 1}
        )
        opened = open_transition(ticket.client, finished.raise_for_status().json()["revision"])
        transition_id = opened.raise_for_status().json()["provisional"]["budget"]["transition_id"]

    review = ticket.result.review
    lot = review.lots[0].model_copy(update={"shares": "0.001"})
    other = review.model_copy(
        update={"run_id": str(uuid4()), "leg_id": str(uuid4()), "shares": lot.shares, "lots": [lot]}
    )
    with ticket.sessions.begin() as session:
        with pytest.raises(AppError) as blocked:
            begin_preview(session, ticket.account, transition_id, other, "login")
        assert blocked.value.code == "order_intent_conflict"
        lot.lot_id = "unreserved"
        begin_preview(session, ticket.account, transition_id, other, "login")
