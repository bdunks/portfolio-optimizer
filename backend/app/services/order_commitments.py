"""Local account-wide holds. Neither a receipt nor a status observation releases exposure."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from fractions import Fraction

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Account,
    OrderIntent,
    OrderLotContribution,
    OrderTicket,
    OrderTicketLot,
    Policy,
)
from app.domain.tax import evaluate_tax, opening_tax_profile
from app.domain.trade_dates import classify_holding_period
from app.schemas import OrderReviewResponse
from app.services.errors import AppError
from app.services.managed_transition import read_transition


def _conflict(message: str) -> AppError:
    return AppError("order_conflict", message, status_code=409)


@dataclass(frozen=True)
class Exposure:
    """Positive gains by term, never signed net P/L. A BUY debit includes all fees."""

    buy_debit_usd: Decimal | None
    positive_st_usd: Fraction
    positive_lt_usd: Fraction

    def __post_init__(self) -> None:
        if self.positive_st_usd < 0 or self.positive_lt_usd < 0:
            raise _conflict("A pending order cannot supply gain or tax credit.")

    @property
    def gross_gain_usd(self) -> Fraction:
        return self.positive_st_usd + self.positive_lt_usd

    def floored_by(self, planned: Exposure) -> Exposure:
        return Exposure(
            self.buy_debit_usd,
            max(self.positive_st_usd, planned.positive_st_usd),
            max(self.positive_lt_usd, planned.positive_lt_usd),
        )


@dataclass(frozen=True)
class Commitments:
    uncommitted_cash: Fraction
    funding_unknown: bool
    marginal_tax: Fraction


FUNDING_UNKNOWN = "Another app BUY is committed. Check funding: its effect on investable cash and settled buying power is unverified."


def _pending_sales(
    session: Session,
    review: OrderReviewResponse,
    transition_id: str,
    sales: list[tuple[OrderTicket, OrderIntent]],
) -> tuple[dict[str, Fraction], dict[str, Fraction], dict[str, Fraction]]:
    pending: dict[str, dict[str, Fraction]] = {}
    same_basket: set[str] = set()
    for ticket, intent in sales:
        if ticket.transition_id != transition_id:
            continue
        st, lt = Fraction(intent.positive_st_hold_usd), Fraction(intent.positive_lt_hold_usd)
        if st < 0 or lt < 0 or st + lt != Fraction(intent.gross_gain_hold_usd):
            raise _conflict("An outstanding budget hold cannot be verified. Check status first.")
        pending[ticket.client_order_id] = {"ST": st, "LT": lt}
        if (ticket.run_id, ticket.basket_revision) == (review.run_id, review.basket_revision):
            same_basket.add(ticket.client_order_id)

    actual = {"ST": Fraction(), "LT": Fraction()}
    if pending:
        attributed = session.execute(
            select(OrderTicketLot, OrderLotContribution)
            .join(OrderLotContribution)
            .where(OrderTicketLot.client_order_id.in_(pending))
        )
        for lot, fill in attributed:
            if not 0 < fill.shares <= lot.shares:
                raise _conflict("Verified shares do not match the reserved lot.")
            # Only remove the exact planned slice already replaced by verified actuals.
            # Unattributed excess from admission and all share reservations stay intact.
            if lot.planned_positive_usd is not None and lot.planned_term is not None:
                planned = Fraction(lot.planned_positive_usd)
                terms = pending[lot.client_order_id]
                if planned < 0 or lot.planned_term not in terms:
                    raise _conflict("Invalid planned lot exposure.")
                terms[lot.planned_term] -= planned * Fraction(fill.shares) / Fraction(lot.shares)
                if terms[lot.planned_term] < 0:
                    raise _conflict("Verified lot exposure exceeds the original hold.")
            if lot.client_order_id in same_basket:
                term = classify_holding_period(fill.holding_start, fill.trade_date)
                actual[term] += (
                    Fraction(fill.gross_proceeds_usd)
                    - Fraction(fill.adjusted_basis_usd)
                    - Fraction(fill.fees_usd)
                )

    held = {"ST": Fraction(), "LT": Fraction()}
    basket = held.copy()
    for client_id, terms in pending.items():
        for term, gain in terms.items():
            held[term] += gain
            if client_id in same_basket:
                basket[term] += gain
    return held, basket, actual


def _check_budget(
    session: Session,
    review: OrderReviewResponse,
    exposure: Exposure,
    sales: list[tuple[OrderTicket, OrderIntent]],
) -> Fraction:
    if not exposure.gross_gain_usd:
        return Fraction()
    transition = read_transition(session)
    limits = transition.provisional
    if transition.status != "active" or transition.planning_block_reason or limits is None:
        raise _conflict("The active transition budget is unavailable.")
    held, basket, actual = _pending_sales(session, review, limits.budget.transition_id, sales)
    held_st, held_lt = held["ST"], held["LT"]
    gain_left = limits.remaining_gain_budget_usd
    if gain_left is not None and held_st + held_lt + exposure.gross_gain_usd > gain_left:
        raise _conflict(
            "Check status: committed and proposed gains exceed the remaining gain budget."
        )

    # Standalone costs are not additive across netting and retained-loss thresholds.
    profile = opening_tax_profile(limits.budget)
    counted = limits.budget.counted
    st = counted.realized_st_usd + held_st
    lt = counted.realized_lt_usd + held_lt
    before = evaluate_tax(profile, st, lt).incremental_tax_cost_exact_usd
    after = evaluate_tax(
        profile, st + exposure.positive_st_usd, lt + exposure.positive_lt_usd
    ).incremental_tax_cost_exact_usd
    cap = limits.effective_cumulative_tax_cap_usd
    if before is None or after is None or (cap is not None and after > cap):
        raise _conflict(
            "Check status: the remaining tax budget cannot cover this order and existing holds."
        )
    # The current per-basket ceiling is independent of accumulated tax credits.
    policy = session.get_one(Policy, 1)
    if policy.max_incremental_tax_cost_usd is not None:
        prior = evaluate_tax(
            profile, counted.realized_st_usd - actual["ST"], counted.realized_lt_usd - actual["LT"]
        ).incremental_tax_cost_exact_usd
        combined = evaluate_tax(
            profile,
            counted.realized_st_usd + basket["ST"] + exposure.positive_st_usd,
            counted.realized_lt_usd + basket["LT"] + exposure.positive_lt_usd,
        ).incremental_tax_cost_exact_usd
        if (
            prior is None
            or combined is None
            or combined - prior > policy.max_incremental_tax_cost_usd
        ):
            raise _conflict("Pending gains would exceed the current per-basket tax budget.")
    return max(Fraction(), after - before)


def check_commitments(
    session: Session,
    review: OrderReviewResponse,
    exposure: Exposure,
    *,
    snapshot_at: datetime | None = None,
) -> Commitments:
    """Review against a frozen opening, or admit under the write lock using verified exposure."""
    account = session.get(Account, 1)
    if account is None or not account.broker_account_id_key:
        raise _conflict("Check the managed account before continuing.")
    overlap = (
        select(OrderTicketLot.client_order_id)
        .where(
            OrderTicketLot.client_order_id == OrderIntent.client_order_id,
            OrderTicketLot.lot_id.in_([lot.lot_id for lot in review.lots]),
        )
        .exists()
    )
    claims = session.execute(
        select(OrderTicket, OrderIntent, overlap)
        .join(OrderIntent, OrderIntent.client_order_id == OrderTicket.client_order_id)
        .where(
            OrderIntent.rejection.is_(None),
            OrderTicket.account_key == account.broker_account_id_key,
        )
    )
    available = min(Fraction(review.cash_usd), Fraction(review.settled_buying_power_usd))
    funding_unknown = False
    sales: list[tuple[OrderTicket, OrderIntent]] = []
    for ticket, intent, shared_lot in claims:
        ticker, side = ticket.ticker, ticket.side
        if shared_lot:
            raise _conflict("A selected lot is already committed. Check status before continuing.")
        if ticker.upper() == review.ticker.upper():
            if side != review.side:
                raise _conflict(
                    "An opposite order may change wash eligibility. Check status first."
                )
            raise _conflict("An order for this security is unresolved. Check status first.")
        if review.side == "BUY" and side == "BUY":
            if snapshot_at is None:
                raise _conflict(FUNDING_UNKNOWN)
            funding_unknown = True
            # An older debit might already be reflected in either opening balance.
            if intent.claimed_at > snapshot_at:
                if intent.buy_debit_usd is None or intent.buy_debit_usd <= 0:
                    raise _conflict("An outstanding BUY debit is unknown. Check funding first.")
                available -= Fraction(intent.buy_debit_usd)
        if review.side == "SELL" and side == "SELL":
            sales.append((ticket, intent))
    if review.side == "BUY":
        debit = exposure.buy_debit_usd
        if debit is None or not debit.is_finite() or debit <= 0 or debit > available:
            raise AppError(
                "insufficient_order_funding",
                "Check funding: the total debit must fit both uncommitted opening balances.",
                status_code=409,
            )
    return Commitments(available, funding_unknown, _check_budget(session, review, exposure, sales))
