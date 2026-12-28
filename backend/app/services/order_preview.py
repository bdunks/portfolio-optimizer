"""One explicit broker preview; never place, reserve, retry or publish portfolio data."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from time import monotonic

from sqlalchemy.orm import Session

from app.broker.etrade_preview import validate_equity_order
from app.broker.etrade_read import EtradeReadAdapter
from app.domain.trade_dates import classify_holding_period
from app.domain.wash import WashHistoryReview
from app.schemas import (
    BrokerPreviewTerms,
    FundingCheckResponse,
    OrderCheckResponse,
    OrderPreviewResponse,
    OrderReviewInput,
    PositionCheckResponse,
)
from app.services.errors import AppError
from app.services.optimizer_service import OrderProposal, check_independent_order, resolve_order
from app.services.order_commitments import FUNDING_UNKNOWN
from app.services.order_intent import begin_preview, finish_preview

# Shorten the documented window for transport and clock uncertainty, never extend it.
_WINDOW = timedelta(minutes=3) - timedelta(seconds=15)


def warn_gap(gap: WashHistoryReview | None, warnings: list[str]) -> None:
    if gap:
        for start, end in gap.missing_intervals:
            warnings.append(f"Check missing wash history from {start} through {end}.")


def _check_orders(
    proposal: OrderProposal, listing: OrderCheckResponse, blockers: list[str], warnings: list[str]
) -> None:
    messages = bool(listing.messages)
    for order in listing.orders:
        messages |= bool(order.messages)
        for detail in order.details:
            messages |= bool(detail.messages)
            for instrument in detail.legs:
                same_symbol = instrument.symbol.upper() == proposal.leg.ticker.upper()
                if detail.status in {"CANCELLED", "EXPIRED", "REJECTED", "EXECUTED"}:
                    if not same_symbol:
                        continue
                    if instrument.progress not in {
                        "Filled",
                        "Partially filled",
                        "No fills reported",
                    }:
                        blockers.append(
                            "A prior fill is unknown or conflicting. Check status and wash history."
                        )
                    elif instrument.filled is None or (
                        (detail.status == "EXECUTED" or Decimal(instrument.filled) > 0)
                        and (
                            detail.executed_at is None
                            or detail.executed_at > proposal.inputs.account.as_of
                        )
                    ):
                        warnings.append(
                            "Check the possible new fill against positions and wash history."
                        )
                    continue
                if same_symbol:
                    raise AppError(
                        "order_conflict",
                        "Check the existing order for this security at E*TRADE before previewing.",
                        status_code=409,
                    )
                if proposal.leg.side == "BUY" and instrument.action != "SELL":
                    blockers.append(
                        "Other open orders may commit cash. Their effect on both balances is unverified."
                    )
    if messages:
        blockers.append(
            "Review E*TRADE order-list messages in Activity before relying on commitments."
        )


def _check_lots(proposal: OrderProposal, position: PositionCheckResponse) -> None:
    expected = {
        row.broker_lot_id: (row.acquired_date, row.shares)
        for row in proposal.inputs.lots
        if row.ticker == proposal.leg.ticker
    }
    actual = {row.lot_id: (row.acquired_date, Decimal(row.remaining)) for row in position.lots}
    if (
        position.ticker != proposal.leg.ticker
        or len(actual) != len(position.lots)
        or actual != expected
        or sum((Fraction(row.remaining) for row in position.lots), Fraction())
        != Fraction(position.position_quantity)
    ):
        raise AppError(
            "order_lots_changed",
            "The current position or lots differ from the plan. Check E*TRADE and sync again.",
            status_code=409,
        )


def _check_funding(
    proposal: OrderProposal, funding: FundingCheckResponse, blockers: list[str], warnings: list[str]
) -> Fraction:
    if funding.ticker != proposal.leg.ticker:
        raise AppError(
            "order_quote_mismatch", "The quote does not match this order.", status_code=409
        )
    _check_orders(proposal, funding.listing, blockers, warnings)
    if (
        funding.quote_quality != "good"
        or funding.last_trade_usd is None
        or Decimal(funding.last_trade_usd) <= 0
        or funding.quote_as_of is None
    ):
        blockers.append("No usable dated last trade was reported.")
    available = min(
        proposal.commitments.uncommitted_cash,
        Fraction(funding.investable_cash_usd),
        Fraction(funding.settled_buying_power_usd),
    )
    if proposal.leg.side == "BUY":
        if available < Fraction(proposal.review.estimated_notional_usd):
            raise AppError(
                "insufficient_order_funding",
                "The proposed BUY exceeds current investable cash or settled buying power.",
                status_code=409,
            )
        holds = (
            funding.open_order_cash_usd,
            funding.withheld_purchase_power_usd,
            funding.unsettled_cash_usd,
            funding.cash_call_usd,
        )
        # Neither balance's treatment of holds is established. Do not net them twice.
        if any(value is None or Decimal(value) != 0 for value in holds):
            blockers.append(
                "Cash holds, unsettled funds or calls are nonzero or unknown. Verify both balances."
            )
    return available


def _check_terms(
    proposal: OrderProposal,
    terms: BrokerPreviewTerms,
    available: Fraction,
    blockers: list[str],
    warnings: list[str],
) -> None:
    if proposal.leg.side == "BUY":
        value, commission, fees = (
            terms.estimated_order_value_usd,
            terms.estimated_commission_usd,
            terms.estimated_fees_usd,
        )
        estimate = abs(Fraction(value)) if value is not None else Fraction()
        estimate += sum(Fraction(amount) for amount in (commission, fees) if amount is not None)
        if estimate > available or any(
            abs(Fraction(total)) > available
            for total in (terms.estimated_total_usd, terms.estimated_net_usd)
            if total is not None
        ):
            blockers.append(
                "The estimate with possible additional fees exceeds investable cash or settled buying power."
            )
    day = terms.execution_date
    planned = proposal.inputs.proposed_trade_date
    if day is None:
        return
    if day < planned or day.year != planned.year:
        blockers.append("The broker date is outside the plan's remaining tax year.")
        return
    selected = {lot.lot_id for lot in proposal.review.lots}
    if any(
        classify_holding_period(lot.acquired_date, planned)
        != classify_holding_period(lot.acquired_date, day)
        for lot in proposal.inputs.lots
        if lot.broker_lot_id in selected
    ):
        blockers.append(
            "A selected lot changes holding period on the broker date. Recheck tax effects."
        )
    try:
        _, gap = check_independent_order(
            replace(proposal.inputs, proposed_trade_date=day), proposal.leg
        )
    except AppError as exc:
        blockers.append(exc.message)
    else:
        warn_gap(gap, warnings)


def check_resources(
    proposal: OrderProposal,
    broker: EtradeReadAdapter,
    check_login: Callable[[], object],
    blockers: list[str],
    warnings: list[str],
) -> tuple[FundingCheckResponse, datetime | None, Fraction]:
    warn_gap(proposal.wash_history_gap, warnings)
    funding = broker.check_funding(proposal.leg.ticker)
    lots_observed_at = None
    check_login()
    available = _check_funding(proposal, funding, blockers, warnings)
    if proposal.leg.side == "SELL":
        position = broker.check_position(proposal.leg.ticker)
        lots_observed_at = position.lots_observed_at
        check_login()
        _check_orders(proposal, position.open_orders, blockers, warnings)
        _check_lots(proposal, position)
    return funding, lots_observed_at, available


def request_preview(
    session: Session,
    broker: EtradeReadAdapter,
    leg_id: str,
    payload: OrderReviewInput,
    *,
    approval_check: Callable[[OrderProposal, OrderPreviewResponse, Fraction], None] | None = None,
) -> OrderPreviewResponse:
    with session.begin():
        proposal = resolve_order(session, leg_id, payload)
        validate_equity_order(proposal.review)
        blockers = [FUNDING_UNKNOWN] if proposal.commitments.funding_unknown else []
    login = broker.preview_session_id()

    def check_login() -> None:
        if broker.preview_session_id() != login:
            raise AppError(
                "order_session_changed", "E*TRADE session changed. Review again.", status_code=409
            )

    def revalidate() -> None:
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        session.expire_all()
        if resolve_order(session, leg_id, payload) != proposal:
            raise AppError("order_changed", "The order changed. Review again.", status_code=409)
        check_login()

    warnings: list[str] = []
    funding, lots_observed_at, available = check_resources(
        proposal, broker, check_login, blockers, warnings
    )
    with session.begin():
        revalidate()
        client_id = begin_preview(
            session, proposal.account_key, proposal.transition_id, proposal.review, login
        )

    check_login()
    start = datetime.now(UTC)
    tick = monotonic()
    preview_id, terms = broker.preview_order(
        proposal.review, client_id, proposal.account_key, login
    )
    observed = datetime.now(UTC)
    check_login()
    _check_terms(proposal, terms, available, blockers, warnings)
    if terms.preview_time is not None and terms.preview_time > observed:
        blockers.append("Broker preview time is later than receipt. Check the local clock.")
    deadline = min(start, terms.preview_time or start) + _WINDOW
    with session.begin():
        revalidate()
        now = datetime.now(UTC)
        if (
            now < observed
            or observed < start
            or max(now, start + timedelta(seconds=monotonic() - tick)) >= deadline
        ):
            raise AppError(
                "order_preview_expired", "Preview expired. Request a new preview.", status_code=409
            )
        result = OrderPreviewResponse(
            review=proposal.review,
            broker=terms,
            observed_at=observed,
            expires_at=deadline,
            orders_observed_at=funding.listing.observed_at,
            lots_observed_at=lots_observed_at,
            quote_observed_at=funding.quote_observed_at,
            balance_as_of=funding.balance_as_of,
            balance_observed_at=funding.balance_observed_at,
            open_order_cash_usd=funding.open_order_cash_usd,
            withheld_purchase_power_usd=funding.withheld_purchase_power_usd,
            unsettled_cash_usd=funding.unsettled_cash_usd,
            cash_call_usd=funding.cash_call_usd,
            quote_as_of=funding.quote_as_of,
            quote_status=funding.quote_status,
            last_trade_usd=funding.last_trade_usd,
            investable_cash_usd=funding.investable_cash_usd,
            settled_buying_power_usd=funding.settled_buying_power_usd,
            blockers=list(dict.fromkeys(blockers)),
            warnings=list(dict.fromkeys(warnings)),
        )
        if approval_check and not result.blockers and not terms.blockers and terms.preview_time:
            # Publish the actual dispatch cutoff to the dialog, including the send margin.
            result.expires_at = deadline - timedelta(seconds=10)
            try:
                approval_check(proposal, result, available)
            except AppError as exc:
                result.blockers.append(exc.message)
        binding = finish_preview(session, client_id, preview_id, result)
        if approval_check and not result.blockers and not terms.blockers and terms.preview_time:
            result.approval_token = binding
    return result
