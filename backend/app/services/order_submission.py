"""Single-use approval, final preflight and committed dispatch."""

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from functools import partial
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.broker.etrade_placement import BoundPost, place_once
from app.broker.etrade_read import EtradeAccountCandidate, EtradeReadAdapter
from app.db.models import OrderIntent, OrderPreview, OrderTicket
from app.dependencies import AppRuntime, PlacementRelease
from app.domain.decimal_math import exact_product, fraction_to_decimal
from app.domain.trade_dates import classify_holding_period, current_eastern_trade_date
from app.schemas import OrderApproval, OrderPreviewResponse, OrderReviewInput
from app.services.errors import AppError
from app.services.optimizer_service import OrderProposal, check_independent_order, resolve_order
from app.services.order_commitments import Exposure
from app.services.order_intent import check_order_account, claim_dispatch, record_receipt
from app.services.order_preview import check_resources, warn_gap


def _invalid(message: str) -> AppError:
    return AppError("order_recheck_failed", message, status_code=409)


def _exposure(
    proposal: OrderProposal,
    result: OrderPreviewResponse,
    price: Decimal,
    available: Fraction,
    release: PlacementRelease,
    warnings: list[str],
) -> Exposure:
    terms = result.broker
    day = proposal.inputs.proposed_trade_date
    last = terms.execution_date or release.latest_execution
    if last and release.latest_execution and last > release.latest_execution:
        raise _invalid("The broker date is outside the authorized execution window.")
    if last is not None and (last < day or last.year != day.year):
        raise _invalid("Execution could fall outside the plan year.")
    if proposal.leg.side == "BUY":
        # Earlier wash restrictions can expire, but future transactions can introduce new ones.
        if any(tx.trade_date > day for tx in proposal.inputs.transactions):
            raise _invalid("Recheck wash history before buying.")
        if last and last != day:
            _, gap = check_independent_order(
                replace(proposal.inputs, proposed_trade_date=last), proposal.leg
            )
            warn_gap(gap, warnings)
        charges = (terms.estimated_commission_usd, terms.estimated_fees_usd)
        extra = Fraction()
        if None in charges:
            if release.omitted_charges_usd is None or release.omitted_charges_usd < 0:
                raise _invalid("Verify omitted BUY charges before placing.")
            extra = Fraction(release.omitted_charges_usd)
        cost = max(
            Fraction(proposal.review.estimated_notional_usd),
            Fraction(proposal.leg.shares) * Fraction(price),
            abs(Fraction(terms.estimated_order_value_usd or "0")),
        )
        # A reported total does not establish inclusion of omitted charges.
        debit = (
            max(
                cost + sum(Fraction(v) for v in charges if v is not None),
                abs(Fraction(terms.estimated_total_usd or "0")),
            )
            + extra
        )
        if debit > available:
            raise _invalid("Insufficient settled or investable funds including charges.")
        return replace(proposal.exposure, buy_debit_usd=fraction_to_decimal(debit))

    if last is None:
        raise _invalid("Verify the possible execution window for sale tax and wash checks.")
    selected = {lot.lot_id for lot in proposal.review.lots}
    if any(
        classify_holding_period(lot.acquired_date, day)
        != classify_holding_period(lot.acquired_date, last)
        for lot in proposal.inputs.lots
        if lot.broker_lot_id in selected
    ):
        raise _invalid("A selected lot could change holding period.")
    if any(tx.trade_date > day for tx in proposal.inputs.transactions):
        raise _invalid("Recheck wash history before selling.")
    # Re-evaluate at the observed price without changing the approved market ticket.
    leg = replace(proposal.leg, estimated_unit_price_usd=price)
    inputs = replace(
        proposal.inputs,
        proposed_trade_date=last,
        positions=tuple(
            replace(row, market_value_usd=exact_product(price, row.shares))
            if row.ticker == leg.ticker
            else row
            for row in proposal.inputs.positions
        ),
        quotes=tuple(
            replace(quote, last_usd=price) if quote.ticker == leg.ticker else quote
            for quote in proposal.inputs.quotes
        ),
    )
    # With no confirmed date the earliest lookback can include acquisitions that age out by last.
    if terms.execution_date is None and day != last:
        _, gap = check_independent_order(replace(inputs, proposed_trade_date=day), leg)
        warn_gap(gap, warnings)
    evaluation, gap = check_independent_order(inputs, leg)
    warn_gap(gap, warnings)
    positive = {"ST": Fraction(), "LT": Fraction()}
    for effect in evaluation.lot_effects:
        if effect.realized_pl_exact_usd is None:
            raise _invalid("Cannot establish lot exposure.")
        positive[effect.term] += max(Fraction(), effect.realized_pl_exact_usd)
    return Exposure(None, positive["ST"], positive["LT"])


def check_approval(
    runtime: AppRuntime,
    release: PlacementRelease,
    proposal: OrderProposal,
    result: OrderPreviewResponse,
    available: Fraction,
) -> None:
    if proposal.review.proposed_trade_date != current_eastern_trade_date():
        raise _invalid("Placement requires a plan dated today in Eastern time.")
    if (
        not result.last_trade_usd
        or not result.quote_as_of
        or not release.quote_not_before <= result.quote_as_of <= datetime.now(UTC)
        or not result.quote_status
        or result.quote_status != release.quote_status
    ):
        raise _invalid("Quote unavailable or outside the authorized scope.")
    warnings: list[str] = []
    _exposure(proposal, result, Decimal(result.last_trade_usd), available, release, warnings)
    result.warnings = list(dict.fromkeys([*result.warnings, *warnings]))
    if (
        runtime.placement is not release
        or not result.expires_at
        or datetime.now(UTC) >= result.expires_at
    ):
        raise _invalid("Placement stopped or preview expired. Review again.")


def place_approved(runtime: AppRuntime, leg_id: str, approval: OrderApproval) -> str | None:
    release = runtime.placement
    broker = runtime.broker
    if (
        not release
        or not isinstance(broker, EtradeReadAdapter)
        or not approval.confirm
        or release.leg_id != leg_id
    ):
        raise _invalid("This order is not approved for placement.")
    factory = runtime.session_factory
    identity = OrderReviewInput(
        run_id=UUID(release.run_id), basket_revision=release.basket_revision
    )
    with factory.begin() as session:
        row = session.execute(
            select(OrderTicket, OrderPreview)
            .join(OrderPreview)
            .where(
                OrderPreview.binding == approval.approval_token,
                OrderTicket.leg_id == leg_id,
                OrderTicket.run_id == release.run_id,
                OrderTicket.basket_revision == release.basket_revision,
            )
        ).one_or_none()
        if row is None:
            raise _invalid("Review the exact order again.")
        ticket, preview = row
        client_id, login = ticket.client_order_id, ticket.session_id
        check_order_account(session, ticket.account_key)
        if broker.preview_session_id() != login or runtime.placement is not release:
            raise _invalid("Placement stopped or login changed. Review again.")
        previous = session.get(OrderIntent, client_id)
        if previous is not None:
            if previous.request_id == str(approval.request_id):
                return previous.broker_order_id
            raise AppError(
                "order_already_submitted", "Already submitted. Check order status.", status_code=409
            )
        if session.scalar(
            select(OrderIntent).where(OrderIntent.request_id == str(approval.request_id))
        ):
            raise _invalid("This request ID belongs to another preview.")
        if not preview.expires_at or datetime.now(UTC) >= preview.expires_at:
            raise _invalid("Preview expired. Review again.")
        proposal = resolve_order(session, leg_id, identity)
        if proposal.review.proposed_trade_date != current_eastern_trade_date():
            raise _invalid("Placement requires a plan dated today in Eastern time.")

    def authorized() -> str:
        if runtime.placement is not release or broker.preview_session_id() != login:
            raise _invalid("Placement stopped or login changed. Review again.")
        return login

    authorized()
    blockers: list[str] = []
    warnings: list[str] = []
    funding, _, available = check_resources(proposal, broker, authorized, blockers, warnings)
    if blockers:
        raise _invalid(" ".join(blockers))
    account = broker.placement_account(login)

    def revalidate(session: Session, result: OrderPreviewResponse) -> Exposure:
        authorized()
        if resolve_order(session, leg_id, identity) != proposal:
            raise _invalid("Order evidence changed. Review again.")
        if (
            not funding.last_trade_usd
            or not funding.quote_as_of
            or not result.quote_as_of
            or result.quote_as_of < release.quote_not_before
            or funding.quote_as_of < result.quote_as_of
            or funding.quote_as_of > datetime.now(UTC)
            or funding.quote_status != release.quote_status
            or funding.quote_status != result.quote_status
            or not funding.quote_status
        ):
            raise _invalid("Quote changed or unavailable. Review again.")
        exposure = _exposure(
            proposal, result, Decimal(funding.last_trade_usd), available, release, warnings
        )
        if not set(warnings).issubset(result.warnings):
            raise _invalid("New order or wash history warnings. Request a fresh preview.")
        return exposure

    return submit_approved_order(
        factory,
        request_id=approval.request_id,
        client_order_id=client_id,
        approved_binding=approval.approval_token,
        account=account,
        authorized_session=authorized,
        revalidate=revalidate,
        post=partial(broker.post_placement, login, proposal.account_key),
    )


def submit_approved_order(
    factory: sessionmaker[Session],
    *,
    request_id: UUID,
    client_order_id: str,
    approved_binding: str,
    account: EtradeAccountCandidate,
    authorized_session: Callable[[], str],
    revalidate: Callable[[Session, OrderPreviewResponse], Exposure],
    post: BoundPost,
) -> str | None:
    """Return a pending receipt ID, or None for possibly placed. Never resend.

    The caller must authenticate the individual action and obtain fresh evidence first.
    authorized_session must reject disabled dispatch or logout; post must use that login.
    Only the committed winner obtains the exact server-side ticket, never a replay.
    """
    login = authorized_session()
    if not login or not account.is_brokerage or not account.account_id:
        raise AppError("order_not_authorized", "Check the managed account.", status_code=409)
    claim = claim_dispatch(
        factory,
        request_id=request_id,
        client_order_id=client_order_id,
        account_key=account.account_id_key,
        session_id=login,
        approved_binding=approved_binding,
        margin=timedelta(seconds=10),
        revalidate=revalidate,
    )
    if not claim.won:
        return claim.broker_order_id
    try:
        current_login = authorized_session()
    except AppError:
        return None
    if (
        claim.review is None
        or claim.preview_id is None
        or claim.send_before is None
        or current_login != login
        or datetime.now(UTC) >= claim.send_before
    ):
        return None
    receipt = place_once(
        post,
        account=account,
        account_key=account.account_id_key,
        review=claim.review,
        client_order_id=client_order_id,
        preview_id=claim.preview_id,
    )
    if receipt is None:
        return None
    try:
        with factory.begin() as session:
            session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
            record_receipt(
                session,
                account.account_id_key,
                client_order_id,
                receipt.broker_order_id,
                receipt.received_at,
            )
    except SQLAlchemyError, AppError:
        # The durable intent remains unresolved. Keep the authoritative ID for manual recovery.
        logging.getLogger(__name__).exception(
            "Could not save verified E*TRADE receipt for request %s: %r. Do not resubmit.",
            request_id,
            receipt,
        )
        return None
    return receipt.broker_order_id
