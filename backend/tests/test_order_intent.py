import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.broker.etrade_read import EtradeAccountCandidate
from app.db.models import (
    Account,
    OrderFillObservation,
    OrderIntent,
    OrderObservation,
    OrderPreview,
    OrderTicket,
    OrderTicketLot,
)
from app.domain.trade_dates import current_eastern_trade_date
from app.schemas import (
    BrokerOrder,
    BrokerOrderDetail,
    BrokerPreviewTerms,
    ObservedFill,
    OrderPreviewResponse,
    OrderReviewResponse,
)
from app.services.errors import AppError
from app.services.order_intent import (
    Claim,
    Exposure,
    begin_preview,
    claim_dispatch,
    finish_preview,
    record_observation,
    record_receipt,
)
from app.services.order_submission import submit_approved_order
from tests.etrade_read_support import response
from tests.etrade_snapshot_support import NOW
from tests.policy_fixture import activate_test_policy
from tests.published_plan_support import TRANSITION, PlanTemplates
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
        def revalidate(_session: Session, preview: OrderPreviewResponse) -> Exposure:
            assert preview == self.result
            if preview.review.side == "SELL":
                # Caller underestimates: admission must still reserve every planned gain lot.
                return Exposure(None, Fraction(), Fraction())
            return Exposure(DEBIT, Fraction(0), Fraction(0))

        return claim_dispatch(
            self.sessions,
            request_id=request_id,
            client_order_id=self.client_id,
            account_key=self.account,
            session_id=login,
            approved_binding=self.binding,
            margin=timedelta(seconds=1),
            revalidate=revalidate,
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
    sell = scenario in {"SELL", "LOSS_CARRY", "BASKET"}

    def build(folder: Path) -> tuple[FastAPI, TestClient]:
        if sell:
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
        if scenario == "LOSS_CARRY":
            policy = client.get("/api/v1/policy").json()["policy"]
            policy["settings"].update(
                ytd_realized_st_usd="0",
                st_loss_carryforward_usd="10000",
                target_retained_net_loss_usd="3000",
                short_term_tax_rate="0.35",
                gain_budget_usd="20000",
                max_incremental_tax_cost_usd="500",
            )
            assert client.put("/api/v1/policy", json=policy).is_success
        if scenario == "BASKET":
            policy = client.get("/api/v1/policy").json()["policy"]
            policy["settings"].update(ytd_realized_st_usd="0", max_incremental_tax_cost_usd="1")
            assert client.put("/api/v1/policy", json=policy).is_success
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
            review = OrderReviewResponse.model_validate(
                client.post(f"/api/v1/orders/{leg['leg_id']}/review", json=identity).json()
            )
            confirmation = {
                **identity,
                "transition_id": opened["provisional"]["budget"]["transition_id"],
                "expected_transition_revision": opened["revision"],
                "reviewed_policy_save_token": run["policy_revision_id"],
            }
            with sessions() as session:
                account = session.get_one(Account, 1).broker_account_id_key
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
                    echoed_lots=review.lots or None,
                    messages=["opening risk"],
                    disclosures=[],
                    blockers=[],
                ),
                observed_at=now,
                expires_at=now + timedelta(minutes=3),
                quote_as_of=now,
                quote_status="REALTIME",
                last_trade_usd="100",
                investable_cash_usd=review.cash_usd,
                settled_buying_power_usd=review.settled_buying_power_usd,
                blockers=[],
            )
            yield Ticket(client, sessions, account, result, confirmation, "", "").preview()
    finally:
        app.state.runtime.engine.dispose()


@pytest.mark.parametrize("lost", [False, True])
def test_submission_claim_precedes_single_attempt_and_replay(ticket: Ticket, lost: bool) -> None:
    request_id = uuid4()
    account = EtradeAccountCandidate(ticket.account, "Synthetic", "CASH", "BROKERAGE", None, "110")

    def attempt(path: str, *, data: bytes, **_options: object) -> requests.Response:
        assert path.endswith("/orders/place")
        body = json.loads(data)["PlaceOrderRequest"]
        with ticket.sessions.begin() as session:
            session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
            assert session.get_one(OrderIntent, ticket.client_id).request_id == str(request_id)
            assert body["clientOrderId"] == ticket.client_id
            assert (
                str(body["PreviewIds"][0]["previewId"])
                == session.get_one(OrderPreview, ticket.client_id).preview_id
            )
        if lost:
            raise requests.Timeout
        return response(
            {
                "PlaceOrderResponse": {
                    "Order": body["Order"],
                    "orderType": "EQ",
                    "accountId": "110",
                    "OrderIds": [{"orderId": 12345}],
                }
            }
        )

    post = Mock(side_effect=attempt)
    for _ in range(2):
        receipt = submit_approved_order(
            ticket.sessions,
            request_id=request_id,
            client_order_id=ticket.client_id,
            approved_binding=ticket.binding,
            account=account,
            authorized_session=lambda: "login",
            revalidate=lambda _session, _result: Exposure(DEBIT, Fraction(), Fraction()),
            post=post,
        )
        assert receipt == (None if lost else "12345")
    post.assert_called_once()


def test_order_claim_rejects_a_debit_above_the_reviewed_net(ticket: Ticket) -> None:
    broker = ticket.result.broker.model_copy(update={"estimated_net_usd": "987"})
    lower = replace(ticket, result=ticket.result.model_copy(update={"broker": broker})).preview()
    with pytest.raises(AppError, match="order evidence"):
        lower.claim(uuid4())


def test_order_preview_is_bound_once_but_does_not_reserve(ticket: Ticket) -> None:
    assert len(ticket.client_id) == 20
    assert ticket.client_id.isalnum()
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
        assert intent.buy_debit_usd == DEBIT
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
def test_order_receipt_and_repeated_fill_observations_keep_lot_and_budget_holds(
    ticket: Ticket,
) -> None:
    request_id = uuid4()
    assert ticket.claim(request_id).won
    now = datetime.now(UTC)
    order = BrokerOrder(
        order_id="synthetic",
        order_type="EQ",
        messages=[],
        details=[BrokerOrderDetail(status="OPEN", messages=[], legs=[])],
    )
    fill = ObservedFill(executed_at=now, shares="0.001", price="10.123456789012345678901")
    with ticket.sessions.begin() as session:
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        record_receipt(session, ticket.account, ticket.client_id, order.order_id, now)
    assert ticket.claim(request_id) == Claim(False, order.order_id)
    for _ in range(2):
        with ticket.sessions.begin() as session:
            record_observation(
                session, ticket.account, order, now, fills=[fill, fill], fills_observed_at=now
            )
    assert ticket.client.delete("/api/v1/activity").status_code == 204
    with ticket.sessions() as session:
        intent = session.get_one(OrderIntent, ticket.client_id)
        assert intent.buy_debit_usd is None
        assert intent.positive_st_hold_usd == "0"
        assert intent.positive_lt_hold_usd == "5/6"
        assert (intent.gross_gain_hold_usd, intent.tax_hold_usd) == ("5/6", "1/4")
        assert {lot.lot_id: lot.shares for lot in session.scalars(select(OrderTicketLot))} == {
            "gain-lt": Decimal(10),
            "loss-st": Decimal(1),
        }
        assert len(session.scalars(select(OrderObservation)).all()) == 2
        assert (
            session.scalars(select(OrderFillObservation.price)).all()
            == [Decimal("10.123456789012345678901")] * 4
        )
