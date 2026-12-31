from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import OrderIntent, OrderLotContribution, Policy
from app.domain.trade_dates import current_eastern_trade_date
from app.domain.transition import ProvisionalTotals
from app.optimizer.core import OptimizerRequest, OptimizerResult
from app.optimizer.runtime import StageReporter
from app.schemas import BrokerPreviewTerms, OrderPreviewResponse, OrderReviewInput
from app.services.errors import AppError
from app.services.managed_transition import read_transition
from app.services.optimizer_service import resolve_order
from app.services.order_budget import VerifiedLotSale, VerifiedOrderSale, replace_verified_sale
from app.services.order_intent import record_receipt
from app.services.sync import refresh_prices
from tests.etrade_snapshot_support import adapter, quote, quote_response, response
from tests.optimizer_operation_support import RUNS, start_selection
from tests.published_plan_support import TRANSITION, PlanTemplates, open_transition
from tests.test_optimizer_api_integration import (
    _fresh,
    _mixed_estimate_app,
    _mixed_partial_stock_basket,
)
from tests.test_order_intent import DEBIT, Ticket
from tests.test_support import AppFactory


@pytest.fixture
def sale(ticket: Ticket) -> VerifiedOrderSale:
    return _record_sale(ticket)


def _record_sale(ticket: Ticket) -> VerifiedOrderSale:
    assert ticket.claim(uuid4()).won
    with ticket.sessions.begin() as session:
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        record_receipt(session, ticket.account, ticket.client_id, "123", datetime.now(UTC))
    day = ticket.result.review.proposed_trade_date
    return VerifiedOrderSale(
        account_key=ticket.account,
        broker_order_id="123",
        transition_id=str(ticket.confirmation["transition_id"]),
        ticker=ticket.result.review.ticker,
        cumulative_shares=Decimal("1.5"),
        lots=(
            VerifiedLotSale(
                lot_id="gain-lt",
                shares=Decimal(1),
                trade_date=day,
                holding_start=day - timedelta(days=540),
                gross_proceeds_usd=Fraction(122),
                adjusted_basis_usd=Fraction(601, 6),
                fees_usd=Fraction(1, 2),
            ),
            VerifiedLotSale(
                lot_id="loss-st",
                shares=Decimal("0.5"),
                trade_date=day,
                holding_start=day - timedelta(days=180),
                gross_proceeds_usd=Fraction(46),
                adjusted_basis_usd=Fraction(605, 12),
                fees_usd=Fraction(7, 12),
            ),
        ),
    )


def test_partial_order_budget_is_exact_replay_safe_and_keeps_all_holds(
    ticket: Ticket, sale: VerifiedOrderSale
) -> None:
    with ticket.sessions() as session:
        original = session.get_one(OrderIntent, ticket.client_id)
        holds = (original.gross_gain_hold_usd, original.tax_hold_usd)
    path = "/api/v1/orders/submissions"
    before = ticket.client.get(path).json()[0]["sale_accounting"]
    assert before["accounted_shares"] == "0"
    assert before["outstanding_gain_hold_usd"] == "0.833333333333"
    assert ticket.client.delete("/api/v1/activity").status_code == 204
    result = replace_verified_sale(
        ticket.sessions, sale, expected_revision=1, correlation_id="partial"
    )
    assert result.revision == 2
    assert result.provisional is not None
    assert result.provisional.budget.counted == ProvisionalTotals(
        gross_gain_usd=Fraction(64, 3),
        realized_st_usd=Fraction(-5),
        realized_lt_usd=Fraction(64, 3),
    )
    assert result.provisional.counted_cumulative_tax_usd == Fraction("4.90")
    assert (
        replace_verified_sale(
            ticket.sessions,
            replace(sale, lots=sale.lots[::-1]),
            expected_revision=1,
            correlation_id="repeat",
        )
        == result
    )
    with ticket.sessions() as session:
        intent = session.get_one(OrderIntent, ticket.client_id)
        assert (intent.gross_gain_hold_usd, intent.tax_hold_usd) == holds
        assert session.get_one(Policy, 1).ytd_realized_st_usd == Decimal("-2999.9")
    accounting = ticket.client.get(path).json()[0]["sale_accounting"]
    assert accounting["accounted_shares"] == "1.5"
    assert accounting["verified_gross_gain_usd"] == "21.333333333333"
    assert accounting["verified_net_gain_usd"] == "16.333333333333"
    assert accounting["outstanding_gain_hold_usd"] == "0.75"


def test_sale_accounting_does_not_carry_into_a_new_transition(
    ticket: Ticket, sale: VerifiedOrderSale
) -> None:
    client = ticket.client
    path = "/api/v1/orders/submissions"
    result = replace_verified_sale(
        ticket.sessions, sale, expected_revision=1, correlation_id="fill"
    )
    assert client.get(path).json()[0]["sale_accounting"] is not None

    finished = client.post(
        f"{TRANSITION}/lifecycle/finish", json={"expected_revision": result.revision}
    )
    assert finished.is_success
    assert client.get(path).json()[0]["sale_accounting"] is None

    assert open_transition(client, finished.json()["revision"]).is_success
    old = client.get(path).json()[0]
    assert old["broker_order_id"] == sale.broker_order_id
    assert old["sale_accounting"] is None


def test_late_order_fill_and_fee_correction_replace_instead_of_adding(
    ticket: Ticket, sale: VerifiedOrderSale
) -> None:
    replace_verified_sale(ticket.sessions, sale, expected_revision=1, correlation_id="partial")
    gain, loss = sale.lots
    increased = replace(
        gain,
        shares=Decimal(2),
        adjusted_basis_usd=Fraction(601, 3),
        gross_proceeds_usd=Fraction(650),
        fees_usd=Fraction(2, 3),
    )
    late = replace(sale, cumulative_shares=Decimal("2.5"), lots=(increased, loss))
    after = replace_verified_sale(ticket.sessions, late, expected_revision=2, correlation_id="late")
    assert after.provisional is not None
    assert after.provisional.budget.counted.gross_gain_usd == 449
    assert after.provisional.remaining_gain_budget_usd == 0
    assert after.provisional.remaining_cumulative_tax_usd == Fraction("-33.20")
    corrected = replace(late, lots=(replace(increased, fees_usd=Fraction(5, 3)), loss))
    result = replace_verified_sale(
        ticket.sessions, corrected, expected_revision=3, correlation_id="correction"
    )
    assert result.provisional is not None
    assert result.provisional.budget.counted.gross_gain_usd == 448
    assert result.provisional.counted_cumulative_tax_usd == Fraction("132.9")
    with pytest.raises(AppError):
        replace_verified_sale(ticket.sessions, late, expected_revision=2, correlation_id="stale")
    with ticket.sessions() as session:
        assert read_transition(session) == result


def test_app_sale_preserves_other_counted_estimate(ticket: Ticket, sale: VerifiedOrderSale) -> None:
    run = _fresh(ticket.client, trade_date=ticket.result.review.proposed_trade_date).json()
    payload = {
        **ticket.confirmation,
        "run_id": run["run_id"],
        "basket_revision": run["basket_revision"],
    }
    counted = ticket.client.post(f"{TRANSITION}/estimate-confirmation", json=payload)
    assert counted.is_success, counted.text
    with ticket.sessions() as session:
        before = read_transition(session).provisional
    assert before is not None
    prior = before.budget.counted
    assert prior.gross_gain_usd > 0
    after = replace_verified_sale(
        ticket.sessions, sale, expected_revision=2, correlation_id="independent"
    )
    assert after.provisional is not None
    assert after.provisional.budget.counted == ProvisionalTotals(
        gross_gain_usd=prior.gross_gain_usd + Fraction(64, 3),
        realized_st_usd=prior.realized_st_usd - 5,
        realized_lt_usd=prior.realized_lt_usd + Fraction(64, 3),
    )
    assert after.provisional.budget.opening == before.budget.opening
    # An intervening estimate still fences preview resolution even after a verified fill.
    buy = next(leg["leg_id"] for leg in run["consolidated_legs"] if leg["side"] == "BUY")
    identity = OrderReviewInput(run_id=UUID(run["run_id"]), basket_revision=run["basket_revision"])
    with ticket.sessions() as session, pytest.raises(AppError) as blocked:
        resolve_order(session, buy, identity)
    assert blocked.value.code == "stale_optimizer_input"


def test_unverified_or_misbound_order_cannot_supply_a_loss(
    ticket: Ticket, sale: VerifiedOrderSale
) -> None:
    gain, loss = sale.lots
    for invalid in (
        replace(sale, account_key="unrelated"),
        replace(sale, broker_order_id="999"),
        replace(sale, transition_id="other"),
        replace(sale, lots=(loss,)),
        replace(sale, lots=(gain, replace(loss, lot_id="other"))),
        replace(sale, lots=(gain, replace(loss, trade_date=loss.trade_date - timedelta(days=1)))),
        replace(sale, lots=(loss, loss), cumulative_shares=Decimal(1)),
        replace(sale, lots=(), cumulative_shares=Decimal(0)),
    ):
        with pytest.raises(AppError):
            replace_verified_sale(
                ticket.sessions, invalid, expected_revision=1, correlation_id="invalid"
            )
    with ticket.sessions() as session:
        assert session.scalar(select(OrderLotContribution)) is None
        assert read_transition(session).revision == 1


def _independent_basket(request: OptimizerRequest, report: StageReporter) -> OptimizerResult:
    result = _mixed_partial_stock_basket(request, report)
    sell, buy = result.legs
    return replace(
        result,
        legs=(
            replace(buy, sequence=0, shares=Decimal("98.5"), depends_on_leg_ids=()),
            replace(sell, sequence=1),
        ),
    )


@pytest.fixture
def ticket(
    app_factory: AppFactory, tmp_path: Path, plan_templates: PlanTemplates
) -> Iterator[Ticket]:
    day = current_eastern_trade_date()

    def build(folder: Path) -> tuple[FastAPI, TestClient]:
        app, client, _ = _mixed_estimate_app(app_factory, folder, worker=_independent_basket)
        policy = client.get("/api/v1/policy").json()["policy"]
        for sleeve in policy["sleeves"]:
            sleeve["target_pct"] = "40" if sleeve["is_cash_sleeve"] else "60"
        assert client.put("/api/v1/policy", json=policy).is_success
        return app, client

    path = tmp_path / "transition-preview.sqlite3"
    plan = plan_templates.copy_to(path, "order-budget", build, trade_date=day)
    opened, run = plan.transition, plan.basket
    app = app_factory(database_url=f"sqlite:///{path}", phase_c_worker=_independent_basket)
    sessions = app.state.runtime.session_factory
    try:
        with TestClient(app, base_url="http://localhost") as client:
            payload = OrderReviewInput(
                run_id=UUID(run["run_id"]), basket_revision=run["basket_revision"]
            )
            ids = {leg["side"]: leg["leg_id"] for leg in run["consolidated_legs"]}
            with sessions() as session:
                proposal = resolve_order(session, ids["SELL"], payload)
            now = datetime.now(UTC)
            terms = BrokerPreviewTerms(
                preview_time=now,
                market_session="REGULAR",
                execution_date=day,
                estimated_order_value_usd="987",
                estimated_net_usd=str(DEBIT),
                estimated_fees_usd="0.0100000000000000000001",
                estimated_commission_usd="0",
                messages=[],
                disclosures=[],
                blockers=[],
            )
            preview = OrderPreviewResponse(
                review=proposal.review,
                broker=terms,
                observed_at=now,
                expires_at=now + timedelta(minutes=3),
                blockers=[],
            )
            confirmation = {
                **payload.model_dump(mode="json"),
                "transition_id": proposal.transition_id,
                "expected_transition_revision": opened["revision"],
                "reviewed_policy_save_token": run["policy_revision_id"],
            }
            yield Ticket(
                client, sessions, proposal.account_key, preview, confirmation, "", ""
            ).preview()
    finally:
        app.state.runtime.engine.dispose()


def test_order_review_after_verified_fills_requires_fresh_preview(ticket: Ticket) -> None:
    client = ticket.client
    run_id = ticket.result.review.run_id
    path = f"{RUNS}/{run_id}/recommendations"
    run = client.get(path).json()
    buy = next(leg["leg_id"] for leg in run["consolidated_legs"] if leg["side"] == "BUY")
    payload = OrderReviewInput(run_id=UUID(run_id), basket_revision=run["basket_revision"])
    with ticket.sessions() as session:
        before = resolve_order(session, buy, payload)
    old = replace(
        ticket, result=ticket.result.model_copy(update={"review": before.review})
    ).preview()
    sale = _record_sale(ticket)
    replace_verified_sale(ticket.sessions, sale, expected_revision=1, correlation_id="fill")
    gain, loss = sale.lots
    correction = replace(sale, lots=(replace(gain, fees_usd=Fraction(1)), loss))
    after = replace_verified_sale(
        ticket.sessions, correction, expected_revision=2, correlation_id="correct"
    )
    with ticket.sessions() as session:
        current = resolve_order(session, buy, payload)
    assert current.review == before.review
    assert after.provisional is not None
    assert current.transition_revision == after.revision
    assert client.get(path).json() == run
    assert start_selection(client, run, []).status_code == 409
    with pytest.raises(AppError):
        old.claim(uuid4())
    assert old.preview().claim(uuid4()).won


@pytest.mark.parametrize("change", ["pause_resume", "new_quote"])
def test_order_fill_does_not_mask_other_stale_inputs(
    ticket: Ticket, sale: VerifiedOrderSale, change: str
) -> None:
    client = ticket.client
    review = ticket.result.review
    run = client.get(f"{RUNS}/{review.run_id}/recommendations").json()
    buy = next(leg["leg_id"] for leg in run["consolidated_legs"] if leg["side"] == "BUY")
    replace_verified_sale(ticket.sessions, sale, expected_revision=1, correlation_id="fill")
    if change == "pause_resume":
        for revision, action in enumerate(("pause", "resume"), start=2):
            assert client.post(
                f"{TRANSITION}/lifecycle/{action}", json={"expected_revision": revision}
            ).is_success
    else:
        changed = quote(
            review.ticker, timestamp=int(datetime.now(UTC).timestamp()), last=Decimal(150)
        )
        broker, _, _ = adapter(
            [response(quote_response(changed))],
            session_factory=ticket.sessions,
            clock=lambda: datetime.now(UTC),
        )
        refresh_prices(ticket.sessions, broker)
    identity = OrderReviewInput(run_id=UUID(review.run_id), basket_revision=review.basket_revision)
    if change == "new_quote":
        with ticket.sessions() as session:
            assert resolve_order(session, buy, identity).review.leg_id == buy
    else:
        with ticket.sessions() as session, pytest.raises(AppError) as blocked:
            resolve_order(session, buy, identity)
        assert blocked.value.code == "stale_optimizer_input"


def _expanded_report(ticker: str) -> str:
    day = current_eastern_trade_date()
    return f"""Account Summary
Account
Sample -0000

Report Filters
Account,Start Date,End  Date,Symbol,Security Type,Covered,Term
Sample -0000,01/01/{day.year},{day:%m/%d/%Y},All,Stocks Options Mutual Funds Bonds ETFs,All,All,




Symbol,Quantity,Date,Cost/Share $,Total Cost $,Date,Price/Share $,Proceeds $,Gain $,Deferred Loss $,Term,Lot Selection
{ticker},1.5,--,--,150,--,--,165,15,--,Long,--
    Sell,1,01/01/{day.year - 2},100,100,{day:%m/%d/%Y},120,120,20,--,Long,Specific Lot,
    Sell,.5000000000000000000001,12/31/{day.year - 1},100,50,{day:%m/%d/%Y},90,45,-5,.00,Short,Specific Lot,
Total,,,,150,,,165,15,.00,,
"""


def test_confirmed_report_survives_late_fill_and_reimport(
    ticket: Ticket, sale: VerifiedOrderSale
) -> None:
    path = "/api/v1/transition/gains"
    report = _expanded_report(sale.ticker)
    review = ticket.client.post(path, json={"report": report}).raise_for_status().json()
    (difference,) = review["differences"]
    assert difference["counted"] is None
    payload = {
        "report": report,
        "expected_revision": review["revision"],
        "selected": [difference["key"]],
    }
    preview = ticket.client.post(path, json=payload).raise_for_status().json()
    assert preview["projected"]["budget"]["counted"] == {
        "gross_gain_usd": "20",
        "realized_st_usd": "-5",
        "realized_lt_usd": "20",
    }
    accepted = ticket.client.post(path, json={**payload, "accept": True}).raise_for_status().json()
    assert accepted["differences"] == []
    assert ticket.client.post(path, json={**payload, "accept": True}).status_code == 409
    updated = replace_verified_sale(
        ticket.sessions, sale, expected_revision=accepted["revision"], correlation_id="late"
    )
    assert updated.provisional is not None
    assert updated.provisional.budget.counted.gross_gain_usd == 20
    assert ticket.client.post(path, json={"report": report}).json()["differences"] == []


def test_report_correction_replaces_verified_result(
    ticket: Ticket, sale: VerifiedOrderSale
) -> None:
    replace_verified_sale(ticket.sessions, sale, expected_revision=1, correlation_id="fill")
    path = "/api/v1/transition/gains"
    report = _expanded_report(sale.ticker)
    review = ticket.client.post(path, json={"report": report}).raise_for_status().json()
    (difference,) = review["differences"]
    assert difference["counted"] is not None
    accepted = (
        ticket.client.post(
            path,
            json={
                "report": report,
                "expected_revision": review["revision"],
                "selected": [difference["key"]],
                "accept": True,
            },
        )
        .raise_for_status()
        .json()
    )
    assert accepted["projected"]["budget"]["counted"]["realized_st_usd"] == "-5"
    assert (
        ticket.client.post(path, json={"report": report.split("    Sell")[0] + "Total"}).status_code
        == 422
    )


@pytest.mark.parametrize(("difference", "matched"), [("0.01", 1), ("-0.01", 1), ("0.011", 0)])
def test_report_matches_differences_up_to_one_cent(
    ticket: Ticket, sale: VerifiedOrderSale, difference: str, matched: int
) -> None:
    gain, loss = sale.lots
    gain = replace(
        gain,
        gross_proceeds_usd=gain.adjusted_basis_usd + gain.fees_usd + 20 + Fraction(difference),
    )
    replace_verified_sale(
        ticket.sessions,
        replace(sale, lots=(gain, loss)),
        expected_revision=1,
        correlation_id="fill",
    )
    review = (
        ticket.client.post(
            "/api/v1/transition/gains", json={"report": _expanded_report(sale.ticker)}
        )
        .raise_for_status()
        .json()
    )
    assert review["matched"] == matched
    assert len(review["differences"]) == 1 - matched


def test_report_compares_split_and_reassigned_lots(ticket: Ticket, sale: VerifiedOrderSale) -> None:
    gain, loss = sale.lots
    day = current_eastern_trade_date()
    gain = replace(
        gain,
        holding_start=day.replace(year=day.year - 2, month=1, day=1),
        adjusted_basis_usd=Fraction(100),
    )
    replace_verified_sale(
        ticket.sessions,
        replace(sale, lots=(gain, loss)),
        expected_revision=1,
        correlation_id="fill",
    )
    report = _expanded_report(sale.ticker)
    first = next(line for line in report.splitlines() if line.startswith("    Sell,1,"))
    report = report.replace(
        first,
        first.replace("Sell,1,", "Sell,.75,").replace(",20,--", ",15,--")
        + "\n"
        + first.replace("Sell,1,", "Sell,.25,").replace(",20,--", ",5,--"),
    )
    review = (
        ticket.client.post("/api/v1/transition/gains", json={"report": report})
        .raise_for_status()
        .json()
    )
    rows = review["differences"][0]["comparison"]
    assert [
        (r["acquired"], r["app_shares"], r["broker_shares"], r["difference"]) for r in rows
    ] == [
        (gain.holding_start.isoformat(), "1.000", "1.000", "0.000"),
        (loss.holding_start.isoformat(), "0.500", "0.000", "-0.500"),
        (f"{day.year - 1}-12-31", "0.000", "0.500", "0.500"),
        (None, "1.500", "1.500", "0.000"),
    ]
