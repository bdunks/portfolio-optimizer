"""Review and count whole-basket estimates; never execution or matching evidence."""

from dataclasses import replace
from datetime import UTC, datetime
from fractions import Fraction

from sqlalchemy.orm import Session

from app.db.models import Account, ManagedTransition, Policy, SyncState
from app.domain.financial_inputs import lot_basis_per_share_fraction
from app.domain.portfolio_accounting import planning_mark_fraction_from_inputs
from app.domain.transition import ProvisionalTotals
from app.schemas import (
    TransitionEstimateConfirmationInput,
    TransitionEstimateConfirmationResponse,
    TransitionEstimateLotResponse,
    TransitionEstimatePreviewInput,
    TransitionEstimatePreviewResponse,
)
from app.services.errors import AppError
from app.services.managed_transition import (
    assert_transition_current,
    describe_budget,
    record_transition_advance,
    transition_budget,
)
from app.services.optimizer_service import get_run, read_frozen_basket


def _invalid_evidence() -> AppError:
    return AppError(
        "invalid_transition_estimate_evidence",
        "The saved basket does not establish an estimate for this active transition",
        status_code=409,
    )


def preview_transition_estimate(
    session: Session, payload: TransitionEstimatePreviewInput
) -> TransitionEstimatePreviewResponse:
    """Use one caller-owned snapshot; safe before or after a new local sync publication."""
    row = session.get(ManagedTransition, 1)
    if row is None or row.status != "active" or row.transition_id != str(payload.transition_id):
        raise _invalid_evidence()
    if row.revision != payload.expected_transition_revision:
        raise AppError(
            "stale_transition_revision",
            "The managed transition revision has changed",
            status_code=409,
            details={"revision": row.revision},
        )
    account, policy = session.get(Account, 1), session.get(Policy, 1)
    if account is None or policy is None:
        raise _invalid_evidence()
    run = get_run(session, str(payload.run_id), expected_revision=payload.basket_revision)
    inputs, legs, validated, published_at = read_frozen_basket(session, run, account)
    try:
        budget = transition_budget(row)
    except ValueError as exc:
        raise _invalid_evidence() from exc
    if inputs.transition_revision != row.revision or inputs.transition_budget != budget:
        raise _invalid_evidence()
    assert_transition_current(session, row.revision, inputs.proposed_trade_date)

    evaluation, tax = validated.evaluation, validated.tax
    if (
        evaluation is None
        or tax is None
        or evaluation.realized_st_exact_usd is None
        or evaluation.realized_lt_exact_usd is None
    ):
        raise _invalid_evidence()
    proposed = ProvisionalTotals(
        gross_gain_usd=evaluation.gross_gain_usd,
        realized_st_usd=evaluation.realized_st_exact_usd,
        realized_lt_usd=evaluation.realized_lt_exact_usd,
    )
    counted = budget.counted
    combined = ProvisionalTotals(
        gross_gain_usd=counted.gross_gain_usd + proposed.gross_gain_usd,
        realized_st_usd=counted.realized_st_usd + proposed.realized_st_usd,
        realized_lt_usd=counted.realized_lt_usd + proposed.realized_lt_usd,
    )
    current_gain, current_tax = policy.gain_budget_usd, policy.max_incremental_tax_cost_usd
    before = describe_budget(budget, current_gain, current_tax)
    after = describe_budget(replace(budget, counted=combined), current_gain, current_tax)
    incremental = tax.incremental_tax_cost_exact_usd
    fits = (
        (
            before.remaining_gain_budget_usd is None
            or proposed.gross_gain_usd <= before.remaining_gain_budget_usd
        )
        and (
            current_tax is None
            or (incremental is not None and incremental <= Fraction(current_tax))
        )
        and (
            after.effective_cumulative_tax_cap_usd is None
            or (
                after.remaining_cumulative_tax_usd is not None
                and after.remaining_cumulative_tax_usd >= 0
            )
        )
    )

    lots = {lot.broker_lot_id: lot for lot in inputs.lots}
    effects = {effect.broker_lot_id: effect for effect in evaluation.lot_effects}
    sells: list[TransitionEstimateLotResponse] = []
    for leg in legs:
        for allocation in leg.selected_lots:
            lot = lots[allocation.broker_lot_id]
            effect = effects[allocation.broker_lot_id]
            mark = planning_mark_fraction_from_inputs(inputs, leg.ticker)
            gain = effect.realized_pl_exact_usd
            if mark is None or gain is None:
                raise _invalid_evidence()
            sells.append(
                TransitionEstimateLotResponse(
                    leg_id=leg.leg_id,
                    broker_lot_id=effect.broker_lot_id,
                    ticker=effect.ticker,
                    shares=effect.shares_sold,
                    term=effect.term,
                    unit_price_usd=mark,
                    allocated_basis_usd=lot_basis_per_share_fraction(lot)
                    * Fraction(effect.shares_sold),
                    realized_pl_usd=gain,
                    positive_gain_usd=max(Fraction(0), gain),
                )
            )

    try:
        sync = session.get(SyncState, 1)
    except TypeError, ValueError:
        sync = None  # Malformed persisted sync timestamps do not invalidate the frozen estimate.
    later_sync = (
        sync.current_generation
        if sync is not None
        and sync.complete is True
        and type(sync.current_generation) is int
        and sync.current_generation > inputs.source_generation
        and sync.started_at is not None
        and sync.started_at.utcoffset() is not None
        and sync.completed_at is not None
        and sync.completed_at.utcoffset() is not None
        and published_at is not None
        and published_at < sync.started_at < sync.completed_at <= datetime.now(UTC)
        and isinstance(sync.coverage, dict)
        and all(
            sync.coverage.get(key) is True
            for key in ("positions", "lots", "transactions", "balances", "quotes")
        )
        else None
    )
    return TransitionEstimatePreviewResponse(
        run_id=run.id,
        basket_revision=payload.basket_revision,
        transition_id=row.transition_id,
        transition_revision=row.revision,
        policy_save_token=policy.save_token,
        proposed_trade_date=inputs.proposed_trade_date,
        frozen_source_generation=inputs.source_generation,
        later_full_sync_generation=later_sync,
        order_count=len(legs),
        sell_lots=sells,
        proposed=proposed,
        incremental_tax_cost_usd=incremental,
        before=before,
        projected_after=after,
        current_per_basket_gain_cap_usd=current_gain,
        current_per_basket_tax_cap_usd=current_tax,
        fits_current_limits=fits,
    )


def confirm_transition_estimate(
    session: Session, payload: TransitionEstimateConfirmationInput, correlation_id: str
) -> TransitionEstimateConfirmationResponse:
    """Revalidate and count in one caller-owned SQLite IMMEDIATE transaction."""
    row = session.get(ManagedTransition, 1)
    if row is None:
        raise _invalid_evidence()
    estimate = preview_transition_estimate(session, payload)
    if estimate.policy_save_token != str(payload.reviewed_policy_save_token):
        raise AppError(
            "stale_transition_estimate_policy",
            "Review the frozen estimate against the current policy before confirming",
            status_code=409,
        )
    if estimate.later_full_sync_generation != payload.reviewed_full_sync_generation:
        raise AppError(
            "transition_full_sync_required",
            "Review the latest successful full portfolio sync after this basket was published",
            status_code=409,
        )

    # Count the reviewed estimate even if limits tightened since the already external trades.
    # Advancing the frozen revision also fences retries, competing baskets and in-flight solves.
    after = estimate.projected_after
    record_transition_advance(session, row, after.budget.counted, correlation_id)
    return TransitionEstimateConfirmationResponse(
        transition_revision=row.revision,
        provisional=after,
        counted_basket_fits_current_limits=estimate.fits_current_limits,
    )
