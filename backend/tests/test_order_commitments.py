"""Only actual offline intent claims, not previews or status, consume headroom."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from uuid import uuid4

import pytest

from app.db.models import OrderIntent
from app.schemas import OrderLot, OrderReviewResponse
from app.services.errors import AppError
from app.services.order_budget import VerifiedOrderSale, replace_verified_sale
from app.services.order_commitments import Exposure, check_commitments
from tests import test_order_budget, test_order_intent
from tests.test_optimizer_api_integration import TRANSITION, _open_transition
from tests.test_order_intent import Ticket

ticket = test_order_intent.ticket
sale = test_order_budget.sale


def _independent_sale(ticket: Ticket) -> OrderReviewResponse:
    return ticket.result.review.model_copy(
        update={
            "run_id": str(uuid4()),
            "ticker": "XYZ",
            "lots": [OrderLot(lot_id="103", shares="11")],
        }
    )


def test_buy_reflection_is_unverified_even_for_another_plan(ticket: Ticket) -> None:
    other = ticket.result.review.model_copy(update={"run_id": str(uuid4()), "ticker": "XYZ"})
    debit = Exposure(Decimal(1), Fraction(), Fraction())
    before = datetime.now(UTC) - timedelta(minutes=1)
    assert ticket.claim(uuid4()).won
    with ticket.sessions() as session:
        # Only the earlier opening is known not to reflect this debit.
        with pytest.raises(AppError, match="uncommitted opening"):
            check_commitments(session, other, debit, snapshot_at=before)
        after = check_commitments(session, other, debit, snapshot_at=datetime.now(UTC))
        assert after.uncommitted_cash == Fraction(other.settled_buying_power_usd)
        assert after.funding_unknown
        with pytest.raises(AppError, match="Check funding"):
            check_commitments(session, other, debit)


@pytest.mark.parametrize("ticket", ["SELL"], indirect=True)
def test_unresolved_sale_preserves_exact_lot_and_wash_restrictions(ticket: Ticket) -> None:
    assert ticket.claim(uuid4()).won
    prior = ticket.result.review
    other = prior.model_copy(update={"run_id": str(uuid4()), "ticker": "XYZ"})
    opposite = prior.model_copy(update={"side": "BUY", "lots": [], "estimated_gain_usd": None})
    with ticket.sessions() as session:
        with pytest.raises(AppError, match="lot is already committed"):
            check_commitments(session, other, Exposure(None, Fraction(), Fraction()))
        with pytest.raises(AppError, match="wash eligibility"):
            check_commitments(session, opposite, Exposure(Decimal(1), Fraction(), Fraction()))


@pytest.mark.parametrize("ticket", ["SELL"], indirect=True)
def test_independent_sale_fits_only_uncommitted_positive_gain_headroom(ticket: Ticket) -> None:
    assert ticket.claim(uuid4()).won
    other = _independent_sale(ticket)
    # The first sale's 7/12 loss is not available to offset its 5/6 gain.
    gain = 100 - Fraction(5, 6)
    with ticket.sessions() as session:
        check_commitments(session, other, Exposure(None, gain, Fraction()))
        with pytest.raises(AppError, match="gain budget"):
            check_commitments(session, other, Exposure(None, gain, Fraction(1, 10**30)))


@pytest.mark.parametrize("ticket", ["SELL"], indirect=True)
def test_new_transition_renews_budget_not_lot_availability(ticket: Ticket) -> None:
    assert ticket.claim(uuid4()).won
    finished = ticket.client.post(f"{TRANSITION}/lifecycle/finish", json={"expected_revision": 1})
    assert finished.is_success
    assert _open_transition(ticket.client, finished.json()["revision"]).is_success
    with ticket.sessions() as session:
        check_commitments(
            session, _independent_sale(ticket), Exposure(None, Fraction(100), Fraction())
        )
        with pytest.raises(AppError, match="lot is already committed"):
            check_commitments(session, ticket.result.review, Exposure(None, Fraction(), Fraction()))


@pytest.mark.parametrize("ticket", ["SELL"], indirect=True)
def test_partial_sale_replaces_only_its_own_fraction_of_each_lot_hold(
    ticket: Ticket, sale: VerifiedOrderSale
) -> None:
    replace_verified_sale(ticket.sessions, sale, expected_revision=1, correlation_id="partial")
    # 1/10 of the gain lot and half the loss lot filled. The unsold 9/10 gains still count.
    remaining = 100 - Fraction(64, 3) - Fraction(5, 6) * Fraction(9, 10)
    other = _independent_sale(ticket)
    with ticket.sessions() as session:
        check_commitments(session, other, Exposure(None, remaining, Fraction()))
        with pytest.raises(AppError, match="gain budget"):
            check_commitments(session, other, Exposure(None, remaining, Fraction(1, 10**30)))
        with pytest.raises(AppError, match="lot is already committed"):
            check_commitments(session, ticket.result.review, Exposure(None, Fraction(), Fraction()))


def _prior_st_claim(ticket: Ticket, amount: str) -> None:
    with ticket.sessions.begin() as session:
        session.add(
            OrderIntent(
                client_order_id=ticket.client_id,
                request_id=str(uuid4()),
                claimed_at=datetime.now(UTC),
                gross_gain_hold_usd=amount,
                positive_st_hold_usd=amount,
                positive_lt_hold_usd="0",
                tax_hold_usd="0",
            )
        )


@pytest.mark.parametrize("ticket", ["BASKET"], indirect=True)
def test_counted_loss_does_not_expand_the_current_basket_tax_cap(
    ticket: Ticket, sale: VerifiedOrderSale
) -> None:
    loss = sale.lots[1]
    replace_verified_sale(
        ticket.sessions,
        replace(sale, cumulative_shares=loss.shares, lots=(loss,)),
        expected_revision=1,
        correlation_id="loss",
    )
    sibling = _independent_sale(ticket)
    pending = replace(ticket, result=ticket.result.model_copy(update={"review": sibling})).preview()
    _prior_st_claim(pending, "2")
    other = sibling.model_copy(
        update={"leg_id": "another", "ticker": "BBB", "lots": [OrderLot(lot_id="104", shares="11")]}
    )
    # The previous $5 loss absorbs both $2 gains cumulatively, but this basket costs $1.20.
    with ticket.sessions() as session:
        check_commitments(session, other, Exposure(None, Fraction(1), Fraction()))
        with pytest.raises(AppError, match="per-basket"):
            check_commitments(session, other, Exposure(None, Fraction(2), Fraction()))


@pytest.mark.parametrize("ticket", ["LOSS_CARRY"], indirect=True)
def test_tax_cap_re_nets_concurrent_gains_across_retained_loss_threshold(ticket: Ticket) -> None:
    # A prior ST claim exhausted the unvalued part of a $10k carryforward.
    _prior_st_claim(ticket, "7000")
    other = _independent_sale(ticket)
    with ticket.sessions() as session:
        boundary = Fraction(500) / Fraction("0.35")
        assert (
            check_commitments(session, other, Exposure(None, boundary, Fraction())).marginal_tax
            == 500
        )
        # Each $7k ST sale in isolation costs zero; together they cost $2,450.
        with pytest.raises(AppError, match="tax budget"):
            check_commitments(session, other, Exposure(None, Fraction(7000), Fraction()))
