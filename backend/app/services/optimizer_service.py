"""Owner-side production optimizer orchestration, validation, and persistence.

The child process never writes database state. Candidate legs are published only
when the independent request-owner validator and the source-currentness checks
both pass before the operation's atomic publication.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, fields, replace
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from functools import cache
from pathlib import Path
from typing import Any, Literal, TypeGuard, cast
from uuid import UUID, uuid4, uuid5

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.db.models import (
    Account,
    ActivityEvent,
    CurrentPosition,
    OptimizerOperation,
    OptimizerRun,
    Policy,
    RecommendationGroup,
    RecommendationGroupLeg,
    RecommendationLeg,
    RecommendationSelectedLot,
    Security,
    SyncState,
    canonical_decimal,
)
from app.domain.allocation import resolve_holding
from app.domain.decimal_math import (
    exact_product,
    exact_sum,
    fraction_to_decimal,
)
from app.domain.financial_inputs import (
    FinancialInputs,
    LotInput,
    PolicySettings,
    configured_buy_candidates,
    financial_inputs_from_provenance,
    lot_basis_ratio_is_approximate,
    lot_unit_basis_report,
)
from app.domain.portfolio_accounting import (
    ConsolidatedLeg,
    LotAllocation,
    LotEffect,
    PortfolioEvaluation,
    planning_mark_fraction_from_inputs,
)
from app.domain.tax import counted_tax_cost
from app.domain.trade_dates import resolve_proposed_trade_date
from app.domain.wash import BuyWashSaleAssessment, WashHistoryReview
from app.optimizer.core import (
    OptimizerMetadata,
    OptimizerRequest,
    OptimizerResult,
    TradeGroupPriority,
)
from app.optimizer.diagnostics import DIAGNOSTICS_KEY, exact_text, objective
from app.optimizer.runtime import (
    BoundedValidationExecutor,
    ProcessSupervisor,
    StageReporter,
)
from app.optimizer.validation import (
    CandidateValidation,
    ReviewValidation,
    consolidated_order_limit,
    gain_progress_error,
    validate_basket,
)
from app.schemas import (
    OptimizerMode,
    OptimizerSelectionInput,
    OptimizerStage,
    OrderLot,
    OrderReviewInput,
    OrderReviewResponse,
    WashHistoryReviewResponse,
)
from app.services.errors import AppError
from app.services.financial_input_loader import load_financial_inputs
from app.services.managed_transition import (
    assert_transition_current,
    describe_budget,
    freeze_transition,
    only_verified_sale_advances,
)
from app.services.optimizer_review import allocation_review, exact_notional, validate_review
from app.services.order_commitments import Commitments, Exposure, check_commitments
from app.services.policy import validate_saved_policy
from app.services.portfolio_presentation import present_portfolio_evaluation
from app.services.sync import get_lot_cache_status

LOT_QUANTITY_AUTHORITY = "remainingQty"


def _assert_no_unclassified_current_holding(session: Session) -> None:
    current_position_id = session.scalar(
        select(CurrentPosition.id)
        .join(Security, Security.id == CurrentPosition.security_id)
        .where(CurrentPosition.account_id == 1, Security.asset_type == "UNCLASSIFIED")
        .limit(1)
    )
    if current_position_id is not None:
        raise AppError(
            "unclassified_holdings_present",
            "Recommendations are blocked while an unclassified noncash holding is present",
            status_code=422,
            details={"reason": "unclassified_non_cash_holdings"},
        )


def _unpriced_etrade_marks(inputs: FinancialInputs) -> list[str]:
    required = {row.ticker.upper() for row in inputs.positions}
    required.update(candidate.ticker for candidate in configured_buy_candidates(inputs))
    return sorted(
        ticker
        for ticker in required
        if (mark := planning_mark_fraction_from_inputs(inputs, ticker)) is None or mark <= 0
    )


def _etrade_marks_unavailable(inputs: FinancialInputs, tickers: Sequence[str]) -> AppError:
    affected = sorted(set(tickers))
    held = {position.ticker for position in inputs.positions}
    action = "Refresh Prices" if set(affected) <= held else "Sync Portfolio"
    return AppError(
        "etrade_planning_mark_unavailable",
        f"E*TRADE planning marks are missing or unusable for {', '.join(affected)}; run {action} before creating recommendations",
        status_code=422,
        details={"tickers": affected},
    )


def _active_policy(session: Session) -> Policy:
    policy = session.scalar(select(Policy).where(Policy.id == 1))
    if policy is None:
        raise AppError(
            "active_policy_required",
            "An active policy is required to create optimizer recommendations",
            status_code=409,
        )
    _assert_no_unclassified_current_holding(session)
    errors = validate_saved_policy(session, policy)
    if errors:
        raise AppError(
            "policy_invalid",
            "The active policy is invalid; no recommendations were created",
            status_code=422,
            details=errors,
        )
    return policy


def _frozen_input(
    session: Session,
    account: Account,
    sync_state: SyncState,
    policy: Policy,
    proposed_trade_date: date,
) -> FinancialInputs:
    if not sync_state.complete or sync_state.current_generation < 1:
        raise AppError(
            "current_state_unavailable",
            "A complete current portfolio sync is required",
            status_code=409,
        )
    required = ("positions", "lots", "transactions", "balances")
    if account.source.upper() != "ETRADE":
        required += ("quotes",)
    missing = [key for key in required if not sync_state.coverage.get(key, False)]
    if missing:
        raise AppError(
            "current_state_incomplete",
            "Current portfolio data is incomplete; no recommendations were created",
            status_code=422,
            details={"incomplete_sections": missing},
        )
    lot_status = get_lot_cache_status(session)
    if not lot_status.quantity_coverage_complete:
        raise AppError(
            "incomplete_lots",
            "Current tax-lot quantities do not cover the synced positions",
            status_code=422,
        )
    if (
        not account.cash_usd.is_finite()
        or not account.settled_buying_power_usd.is_finite()
        or account.cash_usd < 0
        or account.settled_buying_power_usd < 0
    ):
        raise AppError(
            "invalid_current_balance",
            "Current account balances must be finite and nonnegative",
            status_code=422,
        )
    inputs = load_financial_inputs(session, account, sync_state, policy, proposed_trade_date)
    revision, budget = freeze_transition(session, policy, proposed_trade_date)
    inputs = replace(inputs, transition_revision=revision, transition_budget=budget)
    provenance = inputs.to_provenance()
    provenance.pop("source_checksum", None)
    return replace(inputs, source_checksum=_fingerprint_bundle(provenance))


def _run_display_context(inputs: FinancialInputs) -> dict[str, object]:
    policy = inputs.policy
    frozen_policy = cast(dict[str, Any], inputs.to_provenance()["policy"])
    settings = frozen_policy["settings"]
    if policy.settings.stock_exit == "full":
        settings.update(frozen_policy["stock_exit_limits"])
    return {
        "available": True,
        "source": "frozen_input_bundle",
        "policy_revision_id": policy.revision_id,
        "revision_number": policy.revision_number,
        "created_at": policy.created_at,
        "activated_at": policy.activated_at,
        "sleeves": [
            {
                "sleeve_key": sleeve.key,
                "display_name": sleeve.display_name,
                "sort_order": sleeve.sort_order,
                "target_pct": str(sleeve.target_pct) if sleeve.target_pct is not None else None,
                "drift_band_pp": str(sleeve.drift_band_pp)
                if sleeve.drift_band_pp is not None
                else None,
                "is_direct_index_container": sleeve.direct_index_container,
                "is_cash_sleeve": sleeve.cash_sleeve,
            }
            for sleeve in policy.allocation.sleeves
        ],
        "settings": settings,
        "allowed_securities": frozen_policy["allocation"]["allowed_securities"],
        "transition_revision": inputs.transition_revision,
        "provisional_transition": describe_budget(
            inputs.transition_budget,
            policy.settings.gain_budget_usd,
            policy.settings.max_incremental_tax_cost_usd,
        ).model_dump(mode="json")
        if inputs.transition_budget is not None
        else None,
        "unavailable_reason": None,
    }


def basket_revision(run: OptimizerRun) -> int:
    revision = run.metrics.get("basket_revision") if isinstance(run.metrics, dict) else None
    if type(revision) is not int or revision < 0:
        raise _saved_input_error()
    return revision


def get_run(session: Session, run_id: str, *, expected_revision: int | None = None) -> OptimizerRun:
    run = session.get(OptimizerRun, run_id, populate_existing=True)
    if run is None:
        raise AppError("run_not_found", "Optimizer run was not found", status_code=404)
    if expected_revision is not None and basket_revision(run) != expected_revision:
        raise AppError(
            "stale_optimizer_basket",
            "The saved recommendation basket revision has changed",
            status_code=409,
            details={"basket_revision": basket_revision(run), "basket_unchanged": True},
        )
    return run


@dataclass(frozen=True, slots=True)
class ValidatedOptimizerCandidate:
    candidate: OptimizerResult
    validation: CandidateValidation | None
    status: str
    cash_only: CandidateValidation | None = None
    funded_no_gain: CandidateValidation | None = None


@dataclass(frozen=True, slots=True)
class PreparedOptimizerRun:
    inputs: FinancialInputs
    batch_settings: dict[str, int | str | None]
    mode: OptimizerMode
    frozen_input_bundle: dict[str, object]
    input_fingerprint: str
    policy_revision_id: str
    source_generation: int
    as_of: datetime
    proposed_trade_date: date


@dataclass(frozen=True, slots=True)
class _RunState:
    run_id: str
    input_fingerprint: str
    source_generation: int
    basket_revision: int
    prepared: PreparedOptimizerRun
    group_rows: tuple[dict[str, Any], ...]
    selection_universe: dict[str, list[str]]


def _fingerprint_bundle(value: object) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


def _run_inputs_match(run: OptimizerRun, prepared: PreparedOptimizerRun) -> bool:
    return (
        run.frozen_input_bundle.get("lot_quantity_authority") == LOT_QUANTITY_AUTHORITY
        and run.source_generation == prepared.source_generation
        and run.policy_revision_id == prepared.policy_revision_id
        and run.proposed_trade_date == prepared.proposed_trade_date
        and run.input_fingerprint == prepared.input_fingerprint
    )


def prepare_optimizer_run(
    session: Session,
    mode: OptimizerMode,
    proposed_trade_date: date | None,
) -> PreparedOptimizerRun:
    """Freeze current inputs without translating prototype policy controls into modes."""
    account = session.get(Account, 1)
    if account is None:
        raise AppError(
            "account_not_found", "The managed brokerage account was not found", status_code=409
        )
    sync_state = session.get(SyncState, 1)
    if sync_state is None:
        raise AppError(
            "current_state_unavailable",
            "A complete current portfolio sync is required",
            status_code=409,
        )
    policy = _active_policy(session)
    trade_date = resolve_proposed_trade_date(proposed_trade_date)
    source_inputs = _frozen_input(session, account, sync_state, policy, trade_date)
    if account.source.upper() == "ETRADE":
        unpriced_tickers = _unpriced_etrade_marks(source_inputs)
        if unpriced_tickers:
            raise _etrade_marks_unavailable(source_inputs, unpriced_tickers)
    _assert_no_unclassified_current_holding(session)
    effective_batch: dict[str, int | str | None] = {
        "mode": mode,
        "order_limit": consolidated_order_limit(mode),
    }
    bundle = source_inputs.to_provenance()
    bundle["lot_quantity_authority"] = LOT_QUANTITY_AUTHORITY
    bundle["batch_settings"] = effective_batch

    fingerprint = _fingerprint_bundle(bundle)
    bundle["input_fingerprint"] = fingerprint
    return PreparedOptimizerRun(
        inputs=source_inputs,
        batch_settings=effective_batch,
        mode=mode,
        frozen_input_bundle=bundle,
        input_fingerprint=fingerprint,
        policy_revision_id=policy.save_token,
        source_generation=sync_state.current_generation,
        as_of=source_inputs.account.as_of,
        proposed_trade_date=trade_date,
    )


class CandidateRejectedError(AppError):
    """A candidate rejected by the solver-free owner validation."""


async def run_validated_candidate(
    inputs: FinancialInputs,
    supervisor: ProcessSupervisor,
    *,
    mode: OptimizerMode,
    worker: Callable[[OptimizerRequest, StageReporter], OptimizerResult],
    on_stage: Callable[[OptimizerStage], None],
    sell_lot_ids: tuple[str, ...] | None = None,
    validation_executor: BoundedValidationExecutor,
    validator: Callable[..., object] = validate_review,
) -> ValidatedOptimizerCandidate:
    """Run one bounded pass and independently validate ready/no-trade candidates."""
    request = OptimizerRequest(inputs=inputs, sell_lot_ids=sell_lot_ids, mode=mode)
    candidate = await supervisor.run(request, worker, on_stage=on_stage)
    if (
        not isinstance(candidate, OptimizerResult)
        or not isinstance(candidate.metadata, OptimizerMetadata)
        or not isinstance(candidate.legs, tuple)
        or any(not isinstance(leg, ConsolidatedLeg) for leg in candidate.legs)
    ):
        raise AppError(
            "optimizer_core_contract_error",
            "The optimizer worker returned a malformed candidate; no recommendation run was created",
            status_code=502,
            details={"basket_unchanged": True},
        )
    metadata = candidate.metadata
    status = candidate.status
    if status not in (
        "ready",
        "no_trade",
        "infeasible",
        "configuration_required",
        "search_incomplete",
    ):
        raise AppError(
            "optimizer_core_contract_error",
            "The optimizer worker returned a malformed candidate; no recommendation run was created",
            status_code=502,
            details={"basket_unchanged": True},
        )
    comparisons = metadata.comparisons
    well_formed = isinstance(comparisons, tuple) and all(
        isinstance(item, tuple)
        and len(item) == 2
        and isinstance(item[0], str)
        and item[1] in ("validated", "rejected", "omitted")
        for item in comparisons
    )
    evidence = dict(comparisons) if well_formed else {}
    omitted = "omitted" in evidence.values()
    cap, budget = inputs.cumulative_tax_cap_usd, inputs.transition_budget
    counted_cost = counted_tax_cost(budget) if budget is not None else None
    holding_over_cap = cap is not None and counted_cost is not None and counted_cost > Fraction(cap)
    if (
        not well_formed
        or len(evidence) != len(comparisons)
        or metadata.status != status
        or (status != "infeasible" and metadata.fixed_scope_proof is not None)
        or type(metadata.tax_region_search_complete) is not bool
        or type(metadata.tax_regions_solved) is not int
        or type(metadata.tax_regions_considered) is not int
        or not 0 <= metadata.tax_regions_solved <= metadata.tax_regions_considered
        or (
            metadata.tax_region_search_complete
            and metadata.tax_regions_solved != metadata.tax_regions_considered
        )
        or (
            status in {"ready", "no_trade"}
            and (
                (
                    evidence.get("no_trade") == "rejected"
                    and (status == "no_trade" or not holding_over_cap)
                )
                or omitted
                or not metadata.tax_region_search_complete
            )
        )
        or (status == "search_incomplete" and not omitted)
    ):
        raise AppError(
            "optimizer_core_contract_error",
            "The optimizer returned contradictory status and comparison evidence",
            status_code=502,
            details={"basket_unchanged": True},
        )
    if (status == "ready" and not candidate.legs) or (
        status not in {"ready", "search_incomplete"} and candidate.legs
    ):
        raise AppError(
            "optimizer_core_contract_error",
            "The optimizer worker returned legs inconsistent with its terminal status",
            status_code=502,
            details={"basket_unchanged": True},
        )
    if (
        metadata.input_generation != inputs.source_generation
        or metadata.source_checksum != inputs.source_checksum
    ):
        raise AppError(
            "optimizer_core_provenance_mismatch",
            "The optimizer result does not match the frozen source inputs",
            status_code=502,
            details={"basket_unchanged": True},
        )
    has_incumbent = sell_lot_ids is None and status == "search_incomplete" and bool(candidate.legs)
    if mode == "orders_20" and len(candidate.legs) > 20:
        raise CandidateRejectedError(
            "optimizer_candidate_rejected",
            "The optimizer candidate exceeded the 20-order limit",
            status_code=422,
            details={"basket_unchanged": True},
        )
    if status == "infeasible":
        selected = set(sell_lot_ids or ())
        lots = [lot for lot in inputs.lots if lot.broker_lot_id in selected]
        limit = consolidated_order_limit(mode)
        exact_proof = (
            metadata.fixed_scope_proof == "selected_subset_exceeds_order_limit"
            and limit is not None
            and len(lots) == len(selected)
            and len({lot.ticker.upper() for lot in lots}) > limit
        )
        if not exact_proof:
            if metadata.fixed_scope_proof is not None:
                raise AppError(
                    "optimizer_core_contract_error",
                    "The fixed-scope proof did not match frozen inputs",
                    status_code=502,
                )
            status = "search_incomplete"

    alternatives = {
        "cash_only": metadata.cash_only_legs,
        "loss_first": metadata.loss_first_legs,
        "funded_no_gain": metadata.funded_no_gain_legs,
    }
    if (sell_lot_ids is not None and metadata.funded_no_gain_legs is not None) or any(
        legs is not None
        and (
            not isinstance(legs, tuple) or any(not isinstance(leg, ConsolidatedLeg) for leg in legs)
        )
        for legs in alternatives.values()
    ):
        raise AppError(
            "optimizer_core_contract_error",
            "The optimizer returned malformed or out-of-scope comparison baskets",
            status_code=502,
        )

    validation: CandidateValidation | None = None
    cash_only: CandidateValidation | None = None
    funded_no_gain: CandidateValidation | None = None
    if status in {"ready", "no_trade"} or has_incumbent:
        on_stage("validating")
        checked = await validation_executor.run(
            validator,
            inputs,
            candidate.legs,
            alternatives["cash_only"]
            if sell_lot_ids is None and evidence.get("cash_only") == "validated"
            else None,
            alternatives["loss_first"] if evidence.get("loss_first") == "validated" else None,
            alternatives["funded_no_gain"]
            if evidence.get("funded_no_gain") == "validated"
            else None,
            mode,
            sell_lot_ids,
        )
        if (
            not isinstance(checked, ReviewValidation)
            or not isinstance(checked.chosen, CandidateValidation)
            or (
                checked.cash_only is not None
                and not isinstance(checked.cash_only, CandidateValidation)
            )
            or not isinstance(checked.chosen.accepted, bool)
            or not isinstance(checked.chosen.reasons, tuple)
            or any(not isinstance(reason, str) for reason in checked.chosen.reasons)
        ):
            raise AppError(
                "optimizer_core_contract_error",
                "Owner validation returned a malformed result; no recommendation run was created",
                status_code=502,
                details={"basket_unchanged": True},
            )
        validation = checked.chosen
        if not validation.accepted:
            raise CandidateRejectedError(
                "optimizer_candidate_rejected",
                "The optimizer candidate failed independent owner validation; no recommendation run was created",
                status_code=422,
                details={"reasons": list(validation.reasons), "basket_unchanged": True},
            )
        cash_only = checked.cash_only
        funded_no_gain = checked.funded_no_gain
        owner_evidence = dict(checked.comparisons)
        if sell_lot_ids is None:
            expected = ("no_trade", "cash_only", "loss_first", "funded_no_gain")
        elif sell_lot_ids:
            # Cash deployment is folded into fixed-scope loss-first, not a separate eligible result.
            expected = ("no_trade", "loss_first")
        else:
            expected = ("no_trade", "cash_only")
            owner_evidence["cash_only"] = True  # The exact empty-intent basket was checked above.
        for name in expected:
            reported = evidence.get(name)
            if reported != "rejected" and (reported != "validated" or not owner_evidence.get(name)):
                evidence[name] = "omitted"
        incomplete = status == "search_incomplete" or "omitted" in evidence.values()
        changed = checked.legs != candidate.legs
        diagnostics = metadata.decision_diagnostics
        warnings = metadata.warnings
        if changed:
            warnings = tuple(
                warning for warning in warnings if warning not in checked.primary_warnings
            )
            if diagnostics is not None:
                diagnostics = {
                    **diagnostics,
                    "winning_region": {
                        "decision": "incumbent",
                        "source": checked.loss_first_source,
                    },
                }
                diagnostics.pop("winning_shortlist_final_counts", None)
        if incomplete:
            warnings = tuple(dict.fromkeys((*warnings, "scheduled_comparisons_incomplete")))
        if checked.gain_rejection:
            warnings = (*warnings, f"gain_candidate_not_selected:{checked.gain_rejection}")
        warnings = tuple(dict.fromkeys((*warnings, *validation.warnings)))
        status = "search_incomplete" if incomplete else "ready" if checked.legs else "no_trade"
        candidate = replace(
            candidate,
            status=status,
            legs=checked.legs,
            wash_history_reviews=validation.wash_history_reviews,
            metadata=replace(
                metadata,
                status=status,
                cash_only_legs=metadata.cash_only_legs if cash_only is not None else None,
                loss_first_legs=checked.loss_first_legs,
                loss_first_source=checked.loss_first_source,
                comparisons=tuple(evidence.items()),
                selected_lot_ids=tuple(
                    sorted(
                        lot.broker_lot_id
                        for leg in checked.legs
                        if leg.side == "SELL"
                        for lot in leg.selected_lots
                    )
                ),
                objective_value=validation.objective_value,
                estimated_tax_benefit_usd=validation.estimated_tax_benefit_usd,
                estimated_trading_cost_usd=validation.estimated_trading_cost_usd,
                trade_group_priorities=() if changed else metadata.trade_group_priorities,
                warnings=warnings,
                decision_diagnostics=diagnostics,
            ),
        )
    # Partial *fresh* incumbents are publishable; selections never use that exception.
    return ValidatedOptimizerCandidate(
        candidate,
        validation,
        "ready"
        if sell_lot_ids is None and status == "search_incomplete" and candidate.legs
        else status,
        cash_only,
        funded_no_gain,
    )


def _decimal_string(value: Decimal | None) -> str | None:
    return str(value) if value is not None else None


def _portfolio_effects_payload(
    evaluation: PortfolioEvaluation | None, inputs: FinancialInputs
) -> dict[str, object] | None:
    if evaluation is None:
        return None
    return present_portfolio_evaluation(evaluation, policy=inputs.policy.allocation)


def _tax_assessment_payload(
    validation: CandidateValidation | None,
) -> dict[str, object] | None:
    tax = validation.tax if validation is not None else None
    if tax is None:
        return None
    return {
        "realized_st_usd": str(tax.realized_st_usd),
        "realized_lt_usd": str(tax.realized_lt_usd),
        "baseline_st_net_usd": str(tax.baseline_st_net_usd),
        "baseline_lt_net_usd": str(tax.baseline_lt_net_usd),
        "post_trade_st_net_usd": str(tax.post_trade_st_net_usd),
        "post_trade_lt_net_usd": str(tax.post_trade_lt_net_usd),
        "baseline_tax_usd": _decimal_string(tax.baseline_tax_usd),
        "post_trade_tax_usd": _decimal_string(tax.post_trade_tax_usd),
        "estimated_tax_benefit_usd": _decimal_string(tax.estimated_tax_benefit_usd),
    }


def _wash_assessment_payload(
    validation: CandidateValidation | None,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    if validation is None:
        return [], []
    sale_rows: list[dict[str, object]] = []
    for assessment in validation.wash_assessments:
        sale_rows.append(
            {
                "ticker": assessment.ticker,
                "broker_lot_id": assessment.broker_lot_id,
                "trade_group_id": assessment.trade_group_id,
                "planning_eligible": assessment.planning_eligible,
                "blocking_reasons": list(assessment.blocking_reasons),
                "manual_review_required": (
                    assessment.planning_eligible and assessment.history_review is not None
                ),
                "review_reasons": (
                    [assessment.history_review.reason]
                    if assessment.history_review is not None
                    else []
                ),
                "conflicting_transaction_keys": list(assessment.conflicting_transaction_keys),
                "no_buy_through": assessment.no_buy_through.isoformat()
                if assessment.no_buy_through
                else None,
                "next_eligible_purchase_date": (
                    assessment.next_eligible_purchase_date.isoformat()
                    if assessment.next_eligible_purchase_date
                    else None
                ),
            }
        )
    buy_rows: list[dict[str, object]] = []
    for assessment in validation.buy_wash_assessments:
        if not isinstance(assessment, BuyWashSaleAssessment):
            raise AppError(
                "optimizer_core_contract_error",
                "Owner validation returned a malformed BUY wash assessment",
                status_code=502,
                details={"basket_unchanged": True},
            )
        buy_rows.append(
            {
                "ticker": assessment.ticker,
                "trade_group_id": assessment.trade_group_id,
                "planning_eligible": assessment.planning_eligible,
                "blocking_reasons": list(assessment.blocking_reasons),
                "manual_review_required": (
                    assessment.planning_eligible and assessment.history_review is not None
                ),
                "review_reasons": (
                    [assessment.history_review.reason]
                    if assessment.history_review is not None
                    else []
                ),
                "conflicting_transaction_keys": list(assessment.conflicting_transaction_keys),
                "no_buy_through": assessment.no_buy_through.isoformat()
                if assessment.no_buy_through
                else None,
                "next_eligible_purchase_date": (
                    assessment.next_eligible_purchase_date.isoformat()
                    if assessment.next_eligible_purchase_date
                    else None
                ),
            }
        )
    return sale_rows, buy_rows


def _search_evidence(metadata: OptimizerMetadata) -> dict[str, object]:
    """Expose incomplete-search diagnostics without presenting infeasibility as proven."""
    return {
        "search_state": "incomplete" if metadata.status == "search_incomplete" else "completed",
        "feasibility_proven": False,
        "comparisons": dict(metadata.comparisons),
        "fixed_scope_proof": metadata.fixed_scope_proof,
        "tax_regions_considered": metadata.tax_regions_considered,
        "tax_regions_solved": metadata.tax_regions_solved,
        "tax_region_search_complete": metadata.tax_region_search_complete,
        "quantity_grid_search_complete": metadata.quantity_grid_search_complete,
        "solver_statuses": list(metadata.solver_statuses),
    }


def _approximate_unit_basis_lot_ids(
    inputs: FinancialInputs, selected_lot_ids: Sequence[str]
) -> list[str]:
    selected = set(selected_lot_ids)
    return [
        lot.broker_lot_id
        for lot in inputs.lots
        if lot.broker_lot_id in selected and lot_basis_ratio_is_approximate(lot)
    ]


@cache
def _application_git_revision() -> str:
    try:
        prefix, revision = subprocess.check_output(
            ["git", "rev-parse", "--show-prefix", "HEAD"],
            cwd=Path(__file__).resolve().parents[3],
            stderr=subprocess.DEVNULL,
            timeout=0.2,
            text=True,
        ).splitlines()
        if not prefix and len(revision) in {40, 64}:
            return revision
    except IndexError, OSError, ValueError, subprocess.SubprocessError:
        pass
    return "unknown"


def _optimizer_metrics(
    prepared: PreparedOptimizerRun, result: ValidatedOptimizerCandidate
) -> dict[str, object]:
    candidate = result.candidate
    metadata = candidate.metadata
    validation = result.validation
    evaluation = validation.evaluation if validation is not None else None
    sale_wash, buy_wash = _wash_assessment_payload(validation)
    portfolio = _portfolio_effects_payload(evaluation, prepared.inputs)
    tax = _tax_assessment_payload(validation)
    warnings = list(metadata.warnings)
    validated_lot_ids = (
        tuple(effect.broker_lot_id for effect in evaluation.lot_effects)
        if evaluation is not None
        else ()
    )
    approximate_lot_ids = _approximate_unit_basis_lot_ids(prepared.inputs, validated_lot_ids)
    if result.status == "search_incomplete":
        warnings.append("search_incomplete_no_feasibility_claim")
    priorities: list[dict[str, object]] = []
    for priority in metadata.trade_group_priorities:
        priorities.append(
            {
                "core_group_id": priority.group_id,
                "rank": priority.rank,
                "priority_score": _decimal_string(priority.priority_score),
                "rationale": list(priority.rationale),
            }
        )
    metrics: dict[str, object] = {
        "engine": "production_optimizer",
        "optimizer_status": candidate.status,
        "solver": metadata.solver,
        "implementation_version": metadata.implementation_version,
        "solver_versions": dict(metadata.solver_versions),
        "solver_statuses": list(metadata.solver_statuses),
        "comparisons": dict(metadata.comparisons),
        "exposure_publications": [
            {
                "ticker": publication.ticker,
                "provider": publication.provider,
                "as_of_date": publication.as_of_date.isoformat(),
                "publication_revision": publication.publication_revision,
            }
            for publication in prepared.inputs.exposure_cache
        ],
        "tax_regions_considered": metadata.tax_regions_considered,
        "tax_regions_solved": metadata.tax_regions_solved,
        "tax_region_search_complete": metadata.tax_region_search_complete,
        "quantity_grid_search_complete": metadata.quantity_grid_search_complete,
        "screened_lot_count": metadata.screened_lot_count,
        "selected_lot_ids": list(metadata.selected_lot_ids),
        "candidate_types": list(metadata.candidate_types),
        "approximate_unit_basis_lot_ids": approximate_lot_ids,
        "objective_value": _decimal_string(validation.objective_value if validation else None),
        "baseline_objective_value": None,
        "estimated_tax_benefit_usd": _decimal_string(
            validation.estimated_tax_benefit_usd if validation else None
        ),
        "estimated_trading_cost_usd": _decimal_string(
            validation.estimated_trading_cost_usd if validation else None
        ),
        "objective_components": (
            {key: str(value) for key, value in validation.objective_components}
            if validation is not None
            else {}
        ),
        "rounding_attempts": metadata.rounding_attempts,
        "warnings": warnings,
        "trade_group_priorities": priorities,
        "tax_assessment": tax,
        "sale_wash_assessments": sale_wash,
        "buy_wash_assessments": buy_wash,
        "portfolio_effects": portfolio,
        "cash_before_usd": str(prepared.inputs.account.cash_usd),
        "cash_after_usd": str(evaluation.proposed.cash_usd) if evaluation is not None else None,
        "estimated_realized_st_usd": str(evaluation.realized_st_usd)
        if evaluation is not None
        else "0",
        "estimated_realized_lt_usd": str(evaluation.realized_lt_usd)
        if evaluation is not None
        else "0",
        "lots_sold_count": evaluation.selected_lots_count if evaluation is not None else 0,
        "positions_exited_count": (
            sum(1 for effect in evaluation.position_effects if effect.position_exited)
            if evaluation is not None
            else 0
        ),
        "orders_count": len(candidate.legs),
        "constraints_satisfied": validation.accepted if validation is not None else None,
        "tax_profile_configured": bool(tax and tax.get("baseline_tax_usd") is not None),
        "no_trade_reason": (
            {
                "code": "no_trade",
                "message": metadata.no_trade_message
                or "The optimizer returned no trades for the frozen inputs.",
            }
            if result.status == "no_trade"
            else None
        ),
        "selection_universe": {},
        "basket_revision": 0,
    }
    if candidate.status == "search_incomplete":
        metrics["search_evidence"] = {
            **_search_evidence(metadata),
            "feasibility_proven": validation is not None and validation.accepted,
        }
    return metrics


def _unique_strings(values: object) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return []
    return list(dict.fromkeys(value for value in values if isinstance(value, str) and value))


def _core_group_ids(legs: Sequence[ConsolidatedLeg]) -> list[str]:
    # A review opportunity must be backed by a published leg. Priority-only IDs
    # are diagnostics, not independently selectable groups.
    groups = {group_id for leg in legs for group_id in leg.group_ids if group_id}
    for leg in legs:
        if not leg.group_ids:
            groups.add(f"{leg.side.lower()}:{leg.ticker.upper()}")
    return sorted(groups)


def _priority_map(metadata: OptimizerMetadata) -> dict[str, TradeGroupPriority]:
    return {row.group_id: row for row in metadata.trade_group_priorities}


def _stable_id(run_id: str, prefix: str, value: str) -> str:
    return str(uuid5(UUID(run_id), f"{prefix}:{value}"))


def _add_activity(
    session: Session, event_type: str, correlation_id: str, details: dict[str, object]
) -> None:
    session.add(
        ActivityEvent(
            id=str(uuid4()),
            created_at=datetime.now().astimezone(),
            event_type=event_type,
            status="complete",
            correlation_id=correlation_id,
            details=details,
        )
    )


def _existing_group_state(
    session: Session, run: OptimizerRun
) -> tuple[dict[str, list[str]], dict[str, bool], dict[str, list[str]]]:
    groups = session.scalars(
        select(RecommendationGroup)
        .where(RecommendationGroup.run_id == run.id)
        .order_by(RecommendationGroup.rank)
        .execution_options(populate_existing=True)
    ).all()
    universe: dict[str, list[str]] = {}
    selected_by_core: dict[str, bool] = {}
    selected_lots_by_core: dict[str, list[str]] = {}
    existing_universe = (
        run.metrics.get("selection_universe", {}) if isinstance(run.metrics, dict) else {}
    )
    if isinstance(existing_universe, dict):
        universe = {str(key): _unique_strings(value) for key, value in existing_universe.items()}
    for group in groups:
        impact = group.impact if isinstance(group.impact, dict) else {}
        core_id = str(impact.get("core_group_id") or group.id)
        lots = _unique_strings(impact.get("candidate_sell_lot_ids"))
        group_leg_ids = session.scalars(
            select(RecommendationGroupLeg.leg_id).where(RecommendationGroupLeg.group_id == group.id)
        ).all()
        current_selected_lots: list[str] = []
        if group_leg_ids:
            current_selected_lots = list(
                session.scalars(
                    select(RecommendationSelectedLot.broker_lot_id)
                    .join(
                        RecommendationLeg, RecommendationLeg.id == RecommendationSelectedLot.leg_id
                    )
                    .where(
                        RecommendationLeg.id.in_(group_leg_ids),
                        RecommendationLeg.side == "SELL",
                        RecommendationSelectedLot.selected.is_(True),
                    )
                    .order_by(RecommendationLeg.sequence, RecommendationSelectedLot.id)
                ).all()
            )
            lots.extend(current_selected_lots)
        if lots:
            universe[core_id] = list(dict.fromkeys((*universe.get(core_id, ()), *lots)))
        if current_selected_lots:
            selected_lots_by_core.setdefault(core_id, []).extend(current_selected_lots)
        selected_by_core[core_id] = group.selected
    selected_lots_by_core = {
        core_id: list(dict.fromkeys(lot_ids)) for core_id, lot_ids in selected_lots_by_core.items()
    }
    return universe, selected_by_core, selected_lots_by_core


def _clear_run_recommendations(session: Session, run: OptimizerRun) -> None:
    group_ids = session.scalars(
        select(RecommendationGroup.id).where(RecommendationGroup.run_id == run.id)
    ).all()
    if not group_ids:
        return
    leg_ids = session.scalars(
        select(RecommendationLeg.id).where(RecommendationLeg.group_id.in_(group_ids))
    ).all()
    if leg_ids:
        session.execute(
            delete(RecommendationSelectedLot).where(RecommendationSelectedLot.leg_id.in_(leg_ids))
        )
        session.execute(
            delete(RecommendationGroupLeg).where(RecommendationGroupLeg.leg_id.in_(leg_ids))
        )
        session.execute(delete(RecommendationLeg).where(RecommendationLeg.id.in_(leg_ids)))
    session.execute(
        delete(RecommendationGroupLeg).where(RecommendationGroupLeg.group_id.in_(group_ids))
    )
    session.execute(delete(RecommendationGroup).where(RecommendationGroup.id.in_(group_ids)))


def _validated_lot_effects(
    outcome: ValidatedOptimizerCandidate, legs: Sequence[ConsolidatedLeg]
) -> dict[str, LotEffect]:
    """Use owner-validated per-lot results when publishing consolidated SELLs."""
    expected: dict[str, tuple[str, Decimal]] = {}
    for leg in legs:
        if leg.side != "SELL":
            continue
        for allocation in leg.selected_lots:
            if allocation.broker_lot_id in expected:
                raise AppError(
                    "optimizer_core_contract_error",
                    "Optimizer output assigns a SELL lot more than once",
                    status_code=502,
                )
            expected[allocation.broker_lot_id] = (leg.ticker.upper(), allocation.shares)
    if not expected:
        return {}

    validation = outcome.validation
    evaluation = validation.evaluation if validation is not None else None
    if (
        validation is None
        or validation.accepted is not True
        or not isinstance(evaluation, PortfolioEvaluation)
        or not isinstance(evaluation.lot_effects, tuple)
    ):
        raise AppError(
            "optimizer_core_contract_error",
            "Optimizer SELL output is missing accepted owner-validated lot effects",
            status_code=502,
        )

    effects: dict[str, LotEffect] = {}
    for effect in evaluation.lot_effects:
        if (
            not isinstance(effect, LotEffect)
            or not effect.broker_lot_id
            or effect.broker_lot_id in effects
        ):
            raise AppError(
                "optimizer_core_contract_error",
                "Optimizer owner validation returned invalid or duplicate lot effects",
                status_code=502,
            )
        effects[effect.broker_lot_id] = effect
    if set(effects) != set(expected):
        raise AppError(
            "optimizer_core_contract_error",
            "Optimizer owner-validated lot effects do not match emitted SELL intent",
            status_code=502,
        )
    for lot_id, (ticker, shares) in expected.items():
        effect = effects[lot_id]
        if (
            effect.ticker.strip().upper() != ticker
            or effect.shares_sold != shares
            or effect.term not in {"ST", "LT"}
            or not effect.realized_pl_usd.is_finite()
        ):
            raise AppError(
                "optimizer_core_contract_error",
                "Optimizer owner-validated lot effects do not match emitted SELL intent",
                status_code=502,
            )
    return effects


@dataclass(frozen=True, slots=True)
class _CandidatePublicationPlan:
    legs: tuple[ConsolidatedLeg, ...]
    stock_tickers: frozenset[str]
    group_ids: list[str]
    rank_for_group: Mapping[str, int]
    active_group_ids: list[str]
    universe: Mapping[str, list[str]]
    selected_by_core: Mapping[str, bool]
    lots_by_id: Mapping[str, LotInput]
    validated_lot_effects: Mapping[str, LotEffect]
    metrics: dict[str, object]
    persisted_group_ids: Mapping[str, str]


def _update_persisted_run(
    run: OptimizerRun,
    prepared: PreparedOptimizerRun,
    outcome: ValidatedOptimizerCandidate,
    metadata: OptimizerMetadata,
    metrics: dict[str, object],
) -> None:
    run.policy_revision_id = prepared.policy_revision_id
    run.source_generation = prepared.source_generation
    run.as_of = prepared.as_of
    run.proposed_trade_date = prepared.proposed_trade_date
    run.solver_version = metadata.implementation_version[:64]
    run.input_fingerprint = prepared.input_fingerprint
    run.frozen_input_bundle = prepared.frozen_input_bundle
    run.batch_settings = prepared.batch_settings
    diagnostics = metadata.decision_diagnostics
    if diagnostics is not None:
        validation = outcome.validation
        final = objective(validation)
        baseline = diagnostics.get("no_trade_objective")
        delta = None
        if final is not None and isinstance(baseline, dict):
            before = baseline["components_exact"]
            after = final["components_exact"]
            if (
                isinstance(after, dict)
                and isinstance(before, dict)
                and before.keys() == after.keys()
            ):
                delta = {
                    key: exact_text(Fraction(value) - Fraction(before[key]))
                    if isinstance(value, str) and isinstance(before[key], str)
                    else None
                    for key, value in after.items()
                }
        capacity = None
        if validation is not None and validation.accepted and validation.evaluation is not None:
            legs = outcome.candidate.legs
            used = {
                "sell_tickers": sum(leg.side == "SELL" for leg in legs),
                "sell_lots": validation.evaluation.selected_lots_count,
                "total_orders": len(legs),
            }
            caps = {
                "sell_tickers": None,
                "sell_lots": None,
                "total_orders": consolidated_order_limit(prepared.mode),
            }
            capacity = {
                "used": used,
                "slack": {
                    key: cap - used[key] if cap is not None else None for key, cap in caps.items()
                },
            }
        metrics[DIAGNOSTICS_KEY] = {
            **diagnostics,
            "application_git_revision": _application_git_revision(),
            "final_objective": final,
            "final_minus_no_trade_exact": delta,
            "final_capacity": capacity,
        }
    run.metrics = metrics
    run_warnings = list(metadata.warnings)
    if outcome.validation is not None:
        run_warnings.extend(outcome.validation.warnings)
    if outcome.status == "search_incomplete":
        run_warnings.append("search_incomplete_no_feasibility_claim")
    run.warnings = list(dict.fromkeys(run_warnings))
    status_map = {
        "ready": "COMPLETE",
        "no_trade": "COMPLETE",
        "infeasible": "INFEASIBLE",
        "configuration_required": "FAILED",
        "search_incomplete": "FAILED",
    }
    run.status = status_map[outcome.status]


def _emitted_sell_lots_by_core(
    legs: Sequence[ConsolidatedLeg], active_group_ids: Sequence[str]
) -> dict[str, list[str]]:
    sell_lots_by_core = {core_id: [] for core_id in active_group_ids}
    for leg in legs:
        core_ids = list(leg.group_ids) or [f"{leg.side.lower()}:{leg.ticker.upper()}"]
        if leg.side == "SELL":
            for core_id in core_ids:
                sell_lots_by_core.setdefault(core_id, []).extend(
                    allocation.broker_lot_id for allocation in leg.selected_lots
                )
    return sell_lots_by_core


def _reconcile_lot_universe(
    group_ids: Sequence[str],
    ordered_group_ids: Sequence[str],
    sources_by_group: Mapping[str, Iterable[str]],
    sell_lots_by_core: Mapping[str, Sequence[str]],
    universe: Mapping[str, Sequence[str]],
) -> dict[str, list[str]]:
    current_lot_owner: dict[str, str] = {}
    for core_id, lot_ids in sell_lots_by_core.items():
        for lot_id in lot_ids:
            previous_owner = current_lot_owner.setdefault(lot_id, core_id)
            if previous_owner != core_id:
                raise AppError(
                    "optimizer_core_contract_error",
                    "Optimizer output assigns a SELL lot to multiple trade groups",
                    status_code=502,
                )

    candidate_universe: dict[str, list[str]] = {}
    for core_id in group_ids:
        source_keys = sorted(sources_by_group[core_id], key=lambda key: (key != core_id, key))
        candidate_universe[core_id] = list(
            dict.fromkeys(lot_id for source in source_keys for lot_id in universe.get(source, ()))
        )
        candidate_universe[core_id] = list(
            dict.fromkeys((*candidate_universe[core_id], *sell_lots_by_core.get(core_id, ())))
        )

    # Review universes are ownership boundaries too: current SELL lots belong to
    # their emitted component, and omitted historical lots may be restored only
    # through one selectable opportunity.
    reconciled_universe = {core_id: [] for core_id in group_ids}
    claimed_lots: set[str] = set()
    for core_id in ordered_group_ids:
        for lot_id in sell_lots_by_core.get(core_id, ()):
            if lot_id not in claimed_lots:
                reconciled_universe[core_id].append(lot_id)
                claimed_lots.add(lot_id)
    for core_id in ordered_group_ids:
        for lot_id in candidate_universe[core_id]:
            if current_lot_owner.get(lot_id, core_id) != core_id or lot_id in claimed_lots:
                continue
            reconciled_universe[core_id].append(lot_id)
            claimed_lots.add(lot_id)
    return reconciled_universe


def _allocate_public_group_ids(
    run: OptimizerRun,
    old_groups: Sequence[RecommendationGroup],
    old_groups_by_core: Mapping[str, Sequence[RecommendationGroup]],
    group_ids: Sequence[str],
    sources_by_group: Mapping[str, Iterable[str]],
) -> dict[str, str]:
    persisted_group_ids: dict[str, str] = {}
    inherited_group_ids: dict[str, str] = {}
    claimed_group_ids: set[str] = set()
    reserved_group_ids = {old_group.id for old_group in old_groups}
    for core_group_id in sorted(group_ids):
        previous_groups = [
            old_group
            for source in sources_by_group[core_group_id]
            for old_group in old_groups_by_core.get(source, ())
        ]
        previous_groups.sort(
            key=lambda old_group: (
                str((old_group.impact or {}).get("core_group_id") or old_group.id) != core_group_id,
                old_group.rank,
                old_group.id,
            )
        )
        prior_group = next(
            (old_group for old_group in previous_groups if old_group.id not in claimed_group_ids),
            None,
        )
        if prior_group is not None:
            inherited_group_ids[core_group_id] = prior_group.id
            claimed_group_ids.add(prior_group.id)

    for core_group_id in group_ids:
        group_id = inherited_group_ids.get(core_group_id)
        if group_id is None:
            group_id = _stable_id(run.id, "group", core_group_id)
            collision_index = 0
            while group_id in reserved_group_ids or group_id in claimed_group_ids:
                collision_index += 1
                group_id = _stable_id(
                    run.id,
                    "group",
                    f"{core_group_id}:replacement:{collision_index}",
                )
            claimed_group_ids.add(group_id)
        persisted_group_ids[core_group_id] = group_id
    return persisted_group_ids


def _prepare_candidate_publication(
    session: Session,
    run: OptimizerRun,
    prepared: PreparedOptimizerRun,
    outcome: ValidatedOptimizerCandidate,
    *,
    selected_groups: Mapping[str, bool] | None = None,
    source_run: OptimizerRun | None = None,
) -> _CandidatePublicationPlan:
    candidate = outcome.candidate
    metadata = candidate.metadata
    legs: tuple[ConsolidatedLeg, ...] = candidate.legs
    previous = source_run if source_run is not None else run
    old_universe, old_selected, _old_selected_lots = _existing_group_state(session, previous)

    old_groups = session.scalars(
        select(RecommendationGroup)
        .where(RecommendationGroup.run_id == previous.id)
        .order_by(RecommendationGroup.rank, RecommendationGroup.id)
    ).all()
    old_groups_by_core: dict[str, list[RecommendationGroup]] = {}
    for old_group in old_groups:
        impact = old_group.impact if isinstance(old_group.impact, dict) else {}
        old_core_id = str(impact.get("core_group_id") or old_group.id)
        old_groups_by_core.setdefault(old_core_id, []).append(old_group)

    active_group_ids = _core_group_ids(legs)
    lots_by_id = {lot.broker_lot_id: lot for lot in prepared.inputs.lots}
    validated_lot_effects = _validated_lot_effects(outcome, legs)
    sell_lots_by_core = _emitted_sell_lots_by_core(legs, active_group_ids)

    raw_active_group_ids = set(active_group_ids)
    ownership_remap: dict[str, str] = {}
    saved_owner_keys = set(old_universe) | set(old_selected) | set(old_groups_by_core)
    for core_id in sorted(raw_active_group_ids):
        current_lots = sorted(set(sell_lots_by_core.get(core_id, ())))
        saved_lots = set(old_universe.get(core_id, ()))
        if (
            not current_lots
            or core_id not in saved_owner_keys
            or saved_lots.intersection(current_lots)
        ):
            continue
        lineage = f"{core_id}:{','.join(current_lots)}"
        owner_key = _stable_id(run.id, "review-owner", lineage)
        collision_index = 0
        while owner_key in saved_owner_keys and not set(
            old_universe.get(owner_key, ())
        ).intersection(current_lots):
            collision_index += 1
            owner_key = _stable_id(
                run.id, "review-owner", f"{lineage}:replacement:{collision_index}"
            )
        ownership_remap[core_id] = owner_key

    if ownership_remap:
        remapped_legs: list[ConsolidatedLeg] = []
        for leg in legs:
            original_ids = tuple(leg.group_ids)
            source_ids = original_ids or (f"{leg.side.lower()}:{leg.ticker.upper()}",)
            mapped_ids = tuple(ownership_remap.get(core_id, core_id) for core_id in source_ids)
            remapped_legs.append(
                replace(leg, group_ids=mapped_ids) if mapped_ids != source_ids else leg
            )
        legs = tuple(remapped_legs)
        active_group_ids = _core_group_ids(legs)
        sell_lots_by_core = _emitted_sell_lots_by_core(legs, active_group_ids)
    if selected_groups is not None and ownership_remap:
        remapped_selection = dict(selected_groups)
        for old_core_id, owner_key in ownership_remap.items():
            if old_core_id in remapped_selection:
                remapped_selection[owner_key] = (
                    remapped_selection.get(owner_key, False) or remapped_selection[old_core_id]
                )
                remapped_selection[old_core_id] = False
        selected_groups = remapped_selection
    group_priorities = _priority_map(metadata)
    for old_core_id, owner_key in ownership_remap.items():
        priority = group_priorities.pop(old_core_id, None)
        if priority is not None:
            group_priorities[owner_key] = priority
    universe = {key: list(value) for key, value in old_universe.items()}
    # Only SELL-backed groups carry review intent. BUY-only groups are derived each time.
    alias_keys = {key for key, lots in universe.items() if lots}
    sources_by_core: dict[str, set[str]] = {core_id: {core_id} for core_id in active_group_ids}
    assigned_aliases: set[str] = set()
    if outcome.status != "search_incomplete":
        for alias in sorted(alias_keys):
            alias_lots = set(old_universe.get(alias, ()))
            matches = [
                (core_id, len(alias_lots.intersection(lot_ids)))
                for core_id, lot_ids in sell_lots_by_core.items()
                if alias_lots.intersection(lot_ids)
            ]
            if not matches:
                continue
            # Economic priority may change; it must not change lineage ownership.
            owner_core = min(
                matches,
                key=lambda item: (
                    -item[1],
                    item[0] != alias,
                    item[0],
                ),
            )[0]
            sources_by_core.setdefault(owner_core, {owner_core}).add(alias)
            assigned_aliases.add(alias)

    group_ids = (
        []
        if outcome.status == "search_incomplete"
        else sorted(
            set(active_group_ids) | (alias_keys - assigned_aliases),
            key=lambda key: (group_priorities[key].rank if key in group_priorities else 10**6, key),
        )
    )
    sources_by_group = {core_id: sources_by_core.get(core_id, {core_id}) for core_id in group_ids}
    ordered_group_ids = group_ids

    universe = _reconcile_lot_universe(
        group_ids, ordered_group_ids, sources_by_group, sell_lots_by_core, universe
    )

    next_rank = 1
    rank_for_group: dict[str, int] = {}
    for core_group_id in group_ids:
        priority = group_priorities.get(core_group_id)
        proposed_rank = priority.rank if priority is not None else None
        if (
            isinstance(proposed_rank, int)
            and proposed_rank > 0
            and proposed_rank not in rank_for_group.values()
        ):
            rank_for_group[core_group_id] = proposed_rank
        else:
            while next_rank in rank_for_group.values():
                next_rank += 1
            rank_for_group[core_group_id] = next_rank
            next_rank += 1

    if (outcome.status == "ready" and not legs) or (outcome.status != "ready" and legs):
        raise AppError(
            "optimizer_core_contract_error",
            "Optimizer legs are inconsistent with result status",
            status_code=502,
        )
    if outcome.status in {"ready", "no_trade"} and outcome.validation is None:
        raise AppError(
            "optimizer_core_contract_error",
            "Validated optimizer output is missing owner validation",
            status_code=502,
        )

    metrics = _optimizer_metrics(prepared, outcome)
    if outcome.validation is not None and outcome.validation.evaluation is not None:
        metrics["allocation_review"] = allocation_review(
            prepared.inputs,
            candidate,
            outcome.validation,
            outcome.cash_only,
            funded_no_gain=outcome.funded_no_gain,
            selection=selected_groups is not None,
        )

    priority_metrics = metrics.get("trade_group_priorities")
    if isinstance(priority_metrics, list):
        for priority in priority_metrics:
            if not isinstance(priority, dict):
                continue
            core_group_id = priority.get("core_group_id")
            if isinstance(core_group_id, str):
                priority["core_group_id"] = ownership_remap.get(core_group_id, core_group_id)
    metrics["basket_revision"] = (
        basket_revision(run) + 1 if selected_groups is not None and source_run is None else 1
    )
    metrics["selection_universe"] = universe
    selected_by_core: dict[str, bool] = {}
    selected_source_lots: set[str] = set()
    if selected_groups is not None:
        for source, selected_value in selected_groups.items():
            if selected_value:
                selected_source_lots.update(old_universe.get(source, ()))
    for core_group_id in group_ids:
        source_keys = sorted(
            sources_by_group[core_group_id],
            key=lambda key: (
                key != core_group_id,
                old_groups_by_core[key][0].rank if key in old_groups_by_core else 10**6,
                key,
            ),
        )
        prior_selected = [old_selected[key] for key in source_keys if key in old_selected]
        if selected_groups is not None:
            selected_values = [
                selected_groups[key]
                for key in source_keys
                if key in alias_keys and key in selected_groups
            ]
            active_lots = set(sell_lots_by_core.get(core_group_id, ()))
            selected_by_core[core_group_id] = (
                any(selected_values)
                or bool(active_lots.intersection(selected_source_lots))
                or (not selected_values and core_group_id in active_group_ids)
            )
        else:
            selected_by_core[core_group_id] = (
                prior_selected[-1] if prior_selected else core_group_id in active_group_ids
            )
    invalid_active_owners = sorted(
        core_group_id
        for core_group_id in active_group_ids
        if not selected_by_core.get(core_group_id, False)
    )
    if invalid_active_owners:
        raise AppError(
            "optimizer_review_ownership_conflict",
            "Active optimizer legs cannot be reconciled to selected review opportunities",
            status_code=409,
            details={
                "core_group_ids": invalid_active_owners,
                "basket_unchanged": True,
            },
        )
    persisted_group_ids = _allocate_public_group_ids(
        run,
        old_groups if source_run is None else (),
        old_groups_by_core if source_run is None else {},
        group_ids,
        sources_by_group,
    )
    return _CandidatePublicationPlan(
        legs=legs,
        stock_tickers=frozenset(
            row.ticker.upper() for row in prepared.inputs.positions if row.asset_type == "EQUITY"
        ),
        group_ids=group_ids,
        rank_for_group=rank_for_group,
        active_group_ids=active_group_ids,
        universe=universe,
        selected_by_core=selected_by_core,
        lots_by_id=lots_by_id,
        validated_lot_effects=validated_lot_effects,
        metrics=metrics,
        persisted_group_ids=persisted_group_ids,
    )


def _persist_candidate(
    session: Session,
    run: OptimizerRun,
    prepared: PreparedOptimizerRun,
    outcome: ValidatedOptimizerCandidate,
    *,
    selected_groups: Mapping[str, bool] | None = None,
    publication_plan: _CandidatePublicationPlan | None = None,
) -> None:
    plan = publication_plan or _prepare_candidate_publication(
        session,
        run,
        prepared,
        outcome,
        selected_groups=selected_groups,
    )
    _update_persisted_run(run, prepared, outcome, outcome.candidate.metadata, plan.metrics)
    _clear_run_recommendations(session, run)
    groups_by_core = _persist_groups(session, run, prepared, outcome, plan)
    _persist_legs(session, run, prepared, plan, groups_by_core)


def _persist_legs(
    session: Session,
    run: OptimizerRun,
    prepared: PreparedOptimizerRun,
    plan: _CandidatePublicationPlan,
    groups_by_core: Mapping[str, RecommendationGroup],
) -> None:
    legs = plan.legs
    rank_for_group = plan.rank_for_group
    lots_by_id = plan.lots_by_id
    validated_lot_effects = plan.validated_lot_effects
    leg_ids = {leg.leg_id: _stable_id(run.id, "leg", leg.leg_id) for leg in legs}
    allocation = prepared.inputs.policy.allocation
    sleeves = {s.key: s for s in allocation.sleeves}
    sales = {
        leg.ticker: position.assignment.sleeve_key
        for leg in legs
        if leg.side == "SELL"
        and (position := prepared.inputs.position_for(leg.ticker)) is not None
        and position.assignment is not None
    }
    replacement_sleeves = {key for ticker, key in sales.items() if ticker not in plan.stock_tickers}
    buy_sleeves = {row.ticker.upper(): row.sleeve_key for row in allocation.allowed_securities}
    seen_leg_keys: set[tuple[str, str]] = set()
    for leg in legs:
        key = (leg.side, leg.ticker.upper())
        if key in seen_leg_keys:
            raise AppError(
                "optimizer_core_contract_error",
                "Optimizer output contains duplicate ticker legs",
                status_code=502,
            )
        seen_leg_keys.add(key)
        core_groups = list(leg.group_ids) or [f"buy:{leg.ticker.upper()}"]
        if any(core_group not in groups_by_core for core_group in core_groups):
            raise AppError(
                "optimizer_core_contract_error",
                "Optimizer leg references an unknown trade group",
                status_code=502,
            )
        security_input = prepared.inputs.security_for(leg.ticker)
        security_id = security_input.security_id if security_input is not None else None
        if security_id is None:
            security_id = session.scalar(
                select(Security.id).where(Security.ticker == leg.ticker.upper())
            )
        if security_id is None:
            raise AppError(
                "optimizer_core_contract_error",
                "Optimizer leg references an unknown security",
                status_code=502,
            )
        persistent_id = leg_ids[leg.leg_id]
        persistent_dependencies = [
            leg_ids[item] for item in leg.depends_on_leg_ids if item in leg_ids
        ]
        if len(persistent_dependencies) != len(leg.depends_on_leg_ids):
            raise AppError(
                "optimizer_core_contract_error",
                "Optimizer leg references an unknown dependency",
                status_code=502,
            )
        st_realized_values: list[Decimal] = []
        lt_realized_values: list[Decimal] = []
        st_realized_exact_values: list[Fraction] = []
        lt_realized_exact_values: list[Fraction] = []
        lot_rows: list[tuple[LotAllocation, LotInput, Decimal, Literal["ST", "LT"]]] = []
        for allocation in leg.selected_lots:
            lot = lots_by_id.get(allocation.broker_lot_id)
            effect = validated_lot_effects.get(allocation.broker_lot_id)
            if lot is None or effect is None or allocation.shares <= 0:
                raise AppError(
                    "optimizer_core_contract_error",
                    "Optimizer lot attribution is missing owner-validated effects",
                    status_code=502,
                )
            term = effect.term
            realized = effect.realized_pl_usd
            exact_realized = (
                effect.realized_pl_exact_usd
                if effect.realized_pl_exact_usd is not None
                else Fraction(realized)
            )
            (st_realized_values if term == "ST" else lt_realized_values).append(realized)
            (st_realized_exact_values if term == "ST" else lt_realized_exact_values).append(
                exact_realized
            )
            lot_rows.append((allocation, lot, realized, term))
        st_realized_exact = sum(st_realized_exact_values, Fraction(0))
        lt_realized_exact = sum(lt_realized_exact_values, Fraction(0))
        st_realized = exact_sum(st_realized_values)
        lt_realized = exact_sum(lt_realized_values)
        if Fraction(st_realized) != st_realized_exact:
            st_realized = fraction_to_decimal(st_realized_exact)
        if Fraction(lt_realized) != lt_realized_exact:
            lt_realized = fraction_to_decimal(lt_realized_exact)
        primary_group = min(core_groups, key=lambda group_id: rank_for_group[group_id])
        if leg.side == "BUY":
            leg_sleeve = buy_sleeves[leg.ticker.upper()]
            purpose = (
                "Required replacement, including any additional allocation"
                if leg_sleeve in replacement_sleeves
                else "Reinvest pooled proceeds in US equities"
                if leg_sleeve in sales.values()
                else "Fund an underweight sleeve"
            )
        else:
            leg_sleeve = sales[leg.ticker]
            purpose = (
                "Reduce individual stock exposure; proceeds join available cash"
                if leg.ticker in plan.stock_tickers
                else "Harvest a zero-target loss; no replacement required"
                if sleeves[leg_sleeve].target_pct == 0
                else "Harvest a loss and restore sleeve exposure"
            )
        persisted_leg = RecommendationLeg(
            id=persistent_id,
            group_id=groups_by_core[primary_group].id,
            account_id=prepared.inputs.account.local_account_id,
            security_id=security_id,
            side=leg.side,
            shares=leg.shares,
            estimated_unit_price_usd=leg.estimated_unit_price_usd,
            net_st_realized_usd=st_realized,
            net_lt_realized_usd=lt_realized,
            sequence=leg.sequence,
            details={
                "core_leg_id": leg.leg_id,
                "purpose": purpose,
                "sleeve_label": sleeves[leg_sleeve].display_name,
                "group_ids": [groups_by_core[group_id].id for group_id in core_groups],
                "depends_on_leg_ids": persistent_dependencies,
                "core_group_ids": core_groups,
            },
        )
        session.add(persisted_leg)
        # RecommendationGroupLeg has no ORM relationship; flush its parent before the FK row.
        session.flush()
        for core_group in core_groups:
            session.add(
                RecommendationGroupLeg(group_id=groups_by_core[core_group].id, leg_id=persistent_id)
            )
        for allocation, lot, realized, term in lot_rows:
            session.add(
                RecommendationSelectedLot(
                    leg_id=persistent_id,
                    broker_lot_id=allocation.broker_lot_id,
                    shares=allocation.shares,
                    acquired_date=lot.acquired_date,
                    adjusted_basis_usd=lot_unit_basis_report(
                        lot.broker_total_cost_usd, lot.shares, lot.adjusted_unit_basis_usd
                    )[0],
                    st_lt_term=term,
                    realized_pl_usd=realized,
                    selected=True,
                )
            )
    for group in groups_by_core.values():
        group.dependencies = sorted(
            {
                dependency
                for leg in legs
                if group.id
                in [
                    groups_by_core[core_group].id
                    for core_group in (leg.group_ids or [f"buy:{leg.ticker.upper()}"])
                ]
                for dependency in (
                    leg_ids[item] for item in leg.depends_on_leg_ids if item in leg_ids
                )
            }
        )


def _group_wash_history_reviews(
    run: OptimizerRun, legs: Sequence[ConsolidatedLeg], validation: CandidateValidation | None
) -> dict[str, list[WashHistoryReviewResponse]]:
    if validation is None or not validation.wash_history_reviews:
        return {}

    legs_by_id = {leg.leg_id: leg for leg in legs}
    group_ids_by_leg = {
        leg.leg_id: leg.group_ids or (f"{leg.side.lower()}:{leg.ticker.upper()}",) for leg in legs
    }
    sell_lot_owners = {
        (leg.leg_id, lot.broker_lot_id): group_id
        for leg in legs
        if leg.side == "SELL"
        for lot in leg.selected_lots
        for group_id in group_ids_by_leg[leg.leg_id]
    }
    lots_by_notice: dict[tuple[str, str, WashHistoryReview], set[str]] = {}
    for evidence in validation.wash_history_reviews:
        leg = legs_by_id[evidence.leg_id]
        lot_id = evidence.broker_lot_id
        if lot_id is not None:
            group_id = sell_lot_owners[leg.leg_id, lot_id]
            lots_by_notice.setdefault((group_id, leg.leg_id, evidence.history), set()).add(lot_id)
        else:
            # A shared BUY belongs to its actual funding groups, not every linked group label.
            owners = (
                {
                    group_id
                    for dependency_id in leg.depends_on_leg_ids
                    for group_id in group_ids_by_leg[dependency_id]
                }
                if leg.depends_on_leg_ids
                else group_ids_by_leg[leg.leg_id]
            )
            for group_id in sorted(owners):
                lots_by_notice.setdefault((group_id, leg.leg_id, evidence.history), set())

    reviews: dict[str, list[WashHistoryReviewResponse]] = {}
    for (group_id, leg_id, history), lot_ids in lots_by_notice.items():
        leg = legs_by_id[leg_id]
        reviews.setdefault(group_id, []).append(
            WashHistoryReviewResponse(
                leg_id=_stable_id(run.id, "leg", leg_id),
                ticker=leg.ticker.upper(),
                side=leg.side,
                broker_lot_ids=sorted(lot_ids),
                reason=cast(
                    Literal["incomplete_acquisition_history", "incomplete_executed_loss_history"],
                    history.reason,
                ),
                proposed_trade_date=history.proposed_trade_date,
                verified_interval=history.verified_interval,
                missing_intervals=list(history.missing_intervals),
                verification_instruction=(
                    "Verify acquisitions of substantially identical securities on the uncovered dates."
                    if leg.side == "SELL"
                    else "Verify executed loss sales of substantially identical securities on the uncovered dates."
                ),
            )
        )
    return reviews


def _persist_groups(
    session: Session,
    run: OptimizerRun,
    prepared: PreparedOptimizerRun,
    outcome: ValidatedOptimizerCandidate,
    plan: _CandidatePublicationPlan,
) -> dict[str, RecommendationGroup]:
    legs = plan.legs
    group_ids = plan.group_ids
    rank_for_group = plan.rank_for_group
    active_group_ids = plan.active_group_ids
    universe = plan.universe
    selected_by_core = plan.selected_by_core
    lots_by_id = plan.lots_by_id
    validated_lot_effects = plan.validated_lot_effects
    metrics = plan.metrics
    persisted_group_ids = plan.persisted_group_ids
    wash_reviews_by_group = _group_wash_history_reviews(run, legs, outcome.validation)

    groups_by_core: dict[str, RecommendationGroup] = {}
    for core_group_id in group_ids:
        group_legs = [leg for leg in legs if core_group_id in leg.group_ids]
        group_sells = [leg for leg in group_legs if leg.side == "SELL"]
        group_buys = [leg for leg in group_legs if leg.side == "BUY"]
        selected_lots = [
            (
                allocation,
                lots_by_id.get(allocation.broker_lot_id),
                validated_lot_effects.get(allocation.broker_lot_id),
            )
            for leg in group_sells
            for allocation in leg.selected_lots
        ]
        proceeds = fraction_to_decimal(
            sum((exact_notional(prepared.inputs, leg) for leg in group_sells), Fraction(0))
        )
        realized_st_values: list[Fraction] = []
        realized_lt_values: list[Fraction] = []
        for _allocation, lot, effect in selected_lots:
            if lot is None or effect is None:
                raise AppError(
                    "optimizer_core_contract_error",
                    "Optimizer owner-validated lot effects do not match frozen SELL lots",
                    status_code=502,
                )
            (realized_st_values if effect.term == "ST" else realized_lt_values).append(
                effect.realized_pl_exact_usd
                if effect.realized_pl_exact_usd is not None
                else Fraction(effect.realized_pl_usd)
            )
        realized_st = fraction_to_decimal(sum(realized_st_values, Fraction(0)))
        realized_lt = fraction_to_decimal(sum(realized_lt_values, Fraction(0)))
        exclusive_buys = [leg for leg in group_buys if len(leg.group_ids) == 1]
        buy_is_fully_attributed = len(exclusive_buys) == len(group_buys)
        wash_reviews = wash_reviews_by_group.get(core_group_id, [])
        wash_status = (
            "manual_review"
            if wash_reviews
            else "validated"
            if group_sells and outcome.validation is not None
            else "not_applicable"
        )
        impact: dict[str, object] = {
            "wash_status": wash_status,
            "selected_sell_lots_count": len(selected_lots),
            "sell_proceeds_usd": str(proceeds),
            "realized_st_usd": str(realized_st),
            "realized_lt_usd": str(realized_lt),
            "replacement_buy_shares": str(exact_sum(leg.shares for leg in exclusive_buys))
            if buy_is_fully_attributed
            else None,
            "replacement_buy_cost_usd": (
                str(
                    fraction_to_decimal(
                        sum(
                            (exact_notional(prepared.inputs, leg) for leg in exclusive_buys),
                            Fraction(0),
                        )
                    )
                )
                if buy_is_fully_attributed
                else None
            ),
            "cash_after_usd": str(metrics["cash_after_usd"])
            if len(active_group_ids) == 1
            else None,
            "portfolio_effects": metrics["portfolio_effects"]
            if len(active_group_ids) == 1
            else None,
            "core_group_id": core_group_id,
            "candidate_sell_lot_ids": universe.get(core_group_id, []),
            "warnings": ["Shared replacement-buy effects are not attributed to one trade group."]
            if any(len(leg.group_ids) > 1 for leg in group_buys)
            else [],
            "impact_attribution": "Shared replacement buys are not attributed to any one trade group."
            if any(len(leg.group_ids) > 1 for leg in group_buys)
            else "",
        }
        if wash_reviews:
            impact["wash_history_reviews"] = [
                review.model_dump(mode="json") for review in wash_reviews
            ]
        sleeve_key: str | None = None
        for leg in group_sells or group_buys:
            security = prepared.inputs.security_for(leg.ticker)
            if security is not None:
                resolution = resolve_holding(prepared.inputs.policy.allocation, security.identity)
                if resolution.assignment is not None:
                    sleeve_key = resolution.assignment.sleeve_key
                    break
        group_id = persisted_group_ids[core_group_id]
        stock_sales = sum(leg.ticker in plan.stock_tickers for leg in group_sells)
        if stock_sales and stock_sales < len(group_sells):
            rationale_text = "Reduce individual stock exposure and harvest material fund losses."
        elif stock_sales:
            rationale_text = "Reduce individual stock exposure; proceeds join available cash."
        elif group_sells:
            rationale_text = "Harvest material fund losses with positive marginal tax value."
        elif group_buys:
            rationale_text = "Allocate available cash to an underweight sleeve."
        else:
            rationale_text = "Excluded from this selection."
        group = RecommendationGroup(
            id=group_id,
            run_id=run.id,
            rank=rank_for_group[core_group_id],
            group_type="optimizer_trade",
            sleeve_key=sleeve_key,
            rationale=rationale_text,
            estimated_benefit_usd=None,
            impact=impact,
            dependencies=list[str](),
            selected=selected_by_core.get(core_group_id, core_group_id in active_group_ids),
        )
        session.add(group)
        groups_by_core[core_group_id] = group
    # Membership rows are inserted without ORM relationships, so persist their groups first.
    session.flush()
    return groups_by_core


def _new_run(prepared: PreparedOptimizerRun) -> OptimizerRun:
    return OptimizerRun(
        id=str(uuid4()),
        policy_revision_id=prepared.policy_revision_id,
        source_generation=prepared.source_generation,
        as_of=prepared.as_of,
        proposed_trade_date=prepared.proposed_trade_date,
        solver_version=None,
        status="CREATED",
        batch_settings=prepared.batch_settings,
        metrics={},
        warnings=[],
        input_fingerprint=prepared.input_fingerprint,
        frozen_input_bundle=prepared.frozen_input_bundle,
    )


def _saved_mode(run: OptimizerRun) -> OptimizerMode:
    mode = run.batch_settings.get("mode") if isinstance(run.batch_settings, dict) else None
    if mode not in ("orders_20", "full_portfolio"):
        raise ValueError("unsupported saved planning mode")
    mode = cast(OptimizerMode, mode)
    if run.batch_settings != {"mode": mode, "order_limit": consolidated_order_limit(mode)}:
        raise ValueError("invalid saved planning limits")
    return mode


def _saved_input_error() -> AppError:
    return AppError(
        "stale_run_source",
        "The saved optimizer inputs are unavailable or invalid",
        status_code=409,
        details={"basket_unchanged": True, "requires_fresh_run": True},
    )


def _financial_inputs_for_saved_run(
    run: OptimizerRun, *, for_review: bool = False
) -> FinancialInputs:
    try:
        _saved_mode(run)
        basket_revision(run)
        if run.proposed_trade_date is None:
            raise ValueError("missing saved trade date")
        bundle = dict(run.frozen_input_bundle)
        fingerprint = bundle.pop("input_fingerprint", None)
        if fingerprint != run.input_fingerprint or fingerprint != _fingerprint_bundle(bundle):
            raise ValueError("invalid frozen basket fingerprint")
        if bundle.pop("lot_quantity_authority", None) != LOT_QUANTITY_AUTHORITY:
            raise ValueError("unsupported lot authority")
        if bundle.pop("batch_settings", None) != run.batch_settings:
            raise ValueError("inconsistent frozen planning mode")
        source = dict(bundle)
        checksum = source.pop("source_checksum", None)
        if checksum != _fingerprint_bundle(source):
            raise ValueError("invalid frozen source checksum")
        if for_review:
            bundle = _review_input_projection(bundle)
        inputs = financial_inputs_from_provenance(
            bundle, proposed_trade_date=run.proposed_trade_date
        )
        if (
            inputs.policy.revision_id != run.policy_revision_id
            or inputs.source_generation != run.source_generation
        ):
            raise ValueError("inconsistent frozen source identity")
        return inputs
    except (KeyError, TypeError, ValueError) as exc:
        raise _saved_input_error() from exc


FROZEN_BASKET_PROOF = "_frozen_basket_v1"


@dataclass(frozen=True, slots=True)
class _PublishedBasket:
    groups: Sequence[RecommendationGroup]
    legs: Sequence[RecommendationLeg]
    links: tuple[tuple[str, str], ...]
    lots: Sequence[RecommendationSelectedLot]

    def evidence(self) -> object:
        return {
            "groups": [
                (
                    row.id,
                    row.selected,
                    row.rank,
                    row.group_type,
                    row.sleeve_key,
                    row.rationale,
                    row.estimated_benefit_usd,
                    row.impact,
                    row.dependencies,
                )
                for row in self.groups
            ],
            "legs": [
                (
                    row.id,
                    row.group_id,
                    row.account_id,
                    row.security_id,
                    row.side,
                    row.sequence,
                    row.shares,
                    row.estimated_unit_price_usd,
                    row.net_st_realized_usd,
                    row.net_lt_realized_usd,
                    row.details,
                )
                for row in self.legs
            ],
            "links": self.links,
            "lots": [
                (
                    row.leg_id,
                    row.broker_lot_id,
                    row.shares,
                    row.acquired_date,
                    row.adjusted_basis_usd,
                    row.st_lt_term,
                    row.realized_pl_usd,
                    row.selected,
                )
                for row in self.lots
            ],
        }


def _published_basket(session: Session, run: OptimizerRun) -> _PublishedBasket:
    groups = session.scalars(
        select(RecommendationGroup)
        .where(RecommendationGroup.run_id == run.id)
        .order_by(RecommendationGroup.id)
        .execution_options(populate_existing=True)
    ).all()
    group_ids = [group.id for group in groups]
    legs = session.scalars(
        select(RecommendationLeg)
        .where(RecommendationLeg.group_id.in_(group_ids))
        .order_by(RecommendationLeg.sequence, RecommendationLeg.id)
        .execution_options(populate_existing=True)
    ).all()
    leg_ids = [leg.id for leg in legs]
    links = tuple(
        (group_id, leg_id)
        for group_id, leg_id in session.execute(
            select(RecommendationGroupLeg.group_id, RecommendationGroupLeg.leg_id)
            .where(
                or_(
                    RecommendationGroupLeg.group_id.in_(group_ids),
                    RecommendationGroupLeg.leg_id.in_(leg_ids),
                )
            )
            .order_by(RecommendationGroupLeg.group_id, RecommendationGroupLeg.leg_id)
        )
    )
    lots = session.scalars(
        select(RecommendationSelectedLot)
        .where(RecommendationSelectedLot.leg_id.in_(leg_ids))
        .order_by(RecommendationSelectedLot.leg_id, RecommendationSelectedLot.broker_lot_id)
        .execution_options(populate_existing=True)
    ).all()
    return _PublishedBasket(groups, legs, links, lots)


def _basket_proof_digest(
    run: OptimizerRun,
    operation: OptimizerOperation,
    basket: _PublishedBasket,
    evidence: dict[str, object],
    details: dict[str, object],
) -> str:
    return _fingerprint_bundle(
        {
            "publication": (
                operation.id,
                operation.correlation_id,
                operation.outcome,
                operation.request,
            ),
            "run": (run.id, run.input_fingerprint, basket_revision(run), run.metrics),
            "rows": basket.evidence(),
            "evidence": evidence,
            "operation_details": details,
        }
    )


def seal_frozen_basket(
    session: Session,
    run: OptimizerRun,
    operation: OptimizerOperation,
    inputs: FinancialInputs,
    result: ValidatedOptimizerCandidate,
) -> None:
    """Bind the exact persisted output and owner verdict in the same publication transaction."""
    validation = result.validation
    if (
        inputs.transition_budget is None
        or not result.candidate.legs
        or validation is None
        or not validation.accepted
        or validation.evaluation is None
    ):
        return
    metadata = result.candidate.metadata
    chosen = validation.evaluation
    baseline = validation.loss_first
    strongest = None
    if chosen.gross_gain_usd:
        if (
            dict(metadata.comparisons).get("loss_first") != "validated"
            or metadata.loss_first_source is None
            or baseline is None
            or baseline.evaluation is None
            or gain_progress_error(inputs, chosen, baseline) is not None
        ):
            return
        strongest = (metadata.loss_first_source, str(baseline.evaluation.retired_usd))
    session.flush()
    basket = _published_basket(session, run)
    details = cast(dict[str, object], operation.details)
    evidence: dict[str, object] = {
        "strongest_loss_first": list(strongest) if strongest is not None else None,
    }
    operation.details = {
        **details,
        FROZEN_BASKET_PROOF: {
            **evidence,
            "digest": _basket_proof_digest(run, operation, basket, evidence, details),
        },
    }


def read_frozen_basket(
    session: Session, run: OptimizerRun, account: Account
) -> tuple[FinancialInputs, tuple[ConsolidatedLeg, ...], CandidateValidation]:
    """Read the latest confirmed publication without requiring current planning inputs."""
    inputs = _financial_inputs_for_saved_run(run)
    if (
        inputs.account.local_account_id != account.id
        or inputs.account.account_key_fingerprint
        != _fingerprint_bundle(account.broker_account_id_key)
        or inputs.account.source != account.source
        or inputs.account.as_of != run.as_of
    ):
        raise _saved_input_error()
    metrics = run.metrics
    revision = basket_revision(run)
    publications = session.scalars(
        select(OptimizerOperation)
        .where(
            OptimizerOperation.result_run_id == run.id,
            OptimizerOperation.status == "completed",
        )
        .order_by(OptimizerOperation.basket_revision.desc())
        .limit(2)
    ).all()
    if not publications:
        raise _saved_input_error()
    publication = publications[0]
    if (
        run.status != "COMPLETE"
        or metrics.get("constraints_satisfied") is not True
        or publication.basket_revision != revision
        or publication.source_fingerprint != run.input_fingerprint
        or (len(publications) > 1 and publications[1].basket_revision == revision)
        or publication.outcome not in ("validated", "validated_with_omissions")
        or not isinstance(publication.details, dict)
    ):
        raise _saved_input_error()
    operation_details = dict(publication.details)
    proof = operation_details.pop(FROZEN_BASKET_PROOF, None)
    if not isinstance(proof, dict):
        raise _saved_input_error()
    evidence = dict(proof)
    digest = evidence.pop("digest", None)
    basket = _published_basket(session, run)
    if digest != _basket_proof_digest(run, publication, basket, evidence, operation_details):
        raise _saved_input_error()

    rows = basket.legs
    if not rows or len(rows) != metrics.get("orders_count"):
        raise _saved_input_error()
    groups = {group.id: group.selected for group in basket.groups}
    memberships: dict[str, set[str]] = {}
    for group_id, leg_id in basket.links:
        if group_id not in groups:
            raise _saved_input_error()
        memberships.setdefault(leg_id, set()).add(group_id)
    if memberships.keys() != {row.id for row in rows}:
        raise _saved_input_error()
    lot_rows: dict[str, list[RecommendationSelectedLot]] = {}
    for lot in basket.lots:
        lot_rows.setdefault(lot.leg_id, []).append(lot)
    securities = {security.security_id: security.identity.ticker for security in inputs.securities}
    legs: list[ConsolidatedLeg] = []
    for row in rows:
        ticker = securities.get(row.security_id)
        side = row.side
        details = row.details
        if not isinstance(details, dict):
            raise _saved_input_error()
        linked = details.get("group_ids")
        dependencies = details.get("depends_on_leg_ids")
        lots = lot_rows.get(row.id, [])
        if (
            row.account_id != account.id
            or not ticker
            or side not in ("BUY", "SELL")
            or not isinstance(linked, list)
            or not all(isinstance(value, str) for value in linked)
            or set(linked) != memberships[row.id]
            or len(linked) != len(memberships[row.id])
            or row.group_id not in linked
            or not all(groups[group_id] for group_id in linked)
            or not isinstance(dependencies, list)
            or not all(isinstance(value, str) for value in dependencies)
            or any(lot.selected is not True for lot in lots)
        ):
            raise _saved_input_error()
        legs.append(
            ConsolidatedLeg(
                leg_id=row.id,
                ticker=ticker,
                side=side,
                shares=row.shares,
                estimated_unit_price_usd=row.estimated_unit_price_usd,
                sequence=row.sequence,
                group_ids=tuple(linked),
                depends_on_leg_ids=tuple(dependencies),
                selected_lots=tuple(LotAllocation(lot.broker_lot_id, lot.shares) for lot in lots),
            )
        )
    # The publication already passed the gain comparison. Recheck all frozen basket constraints
    # without repeating search or substituting the current portfolio or policy.
    sale_ids: set[str] = set()
    for leg in legs:
        if leg.side == "SELL":
            sale_ids.add(leg.leg_id)
        elif set(leg.depends_on_leg_ids) != sale_ids:
            raise _saved_input_error()
    validation = validate_basket(
        inputs,
        legs,
        mode=_saved_mode(run),
        frozen_solver_version=run.solver_version
        if run.solver_version == metrics.get("implementation_version")
        else None,
    )
    evaluation = validation.evaluation
    if not validation.accepted or evaluation is None or validation.tax is None:
        raise _saved_input_error()
    if metrics.get("cash_after_usd") != str(evaluation.proposed.cash_usd):
        raise _saved_input_error()
    effects = {effect.broker_lot_id: effect for effect in evaluation.lot_effects}
    frozen_lots = {lot.broker_lot_id: lot for lot in inputs.lots}
    if (
        sorted(effects) != metrics.get("selected_lot_ids")
        or len(effects) != metrics.get("lots_sold_count")
        or any(
            row.st_lt_term != effects[row.broker_lot_id].term
            or row.realized_pl_usd != effects[row.broker_lot_id].realized_pl_usd
            or row.acquired_date != frozen_lots[row.broker_lot_id].acquired_date
            for lots in lot_rows.values()
            for row in lots
        )
    ):
        raise _saved_input_error()
    comparisons = operation_details.get("comparisons")
    strongest = evidence.get("strongest_loss_first")
    if evaluation.gross_gain_usd and (
        not isinstance(comparisons, dict)
        or comparisons.get("loss_first") != "validated"
        or not isinstance(strongest, list)
        or len(strongest) != 2
    ):
        raise _saved_input_error()
    return inputs, tuple(legs), validation


def _review_input_projection(bundle: dict[str, object]) -> dict[str, object]:
    # Phase C mode-bearing records retain their original bytes and checksums.
    # Retired settings are not review facts and are never projected into a solve.
    policy = bundle["policy"]
    if not isinstance(policy, dict):
        raise TypeError("invalid frozen policy")
    settings, allocation = policy["settings"], policy["allocation"]
    if not isinstance(settings, dict) or not isinstance(allocation, dict):
        raise TypeError("invalid frozen policy")
    setting_keys = {field.name for field in fields(PolicySettings)}
    if not setting_keys.issubset(settings):
        raise ValueError("missing frozen financial facts")
    retired = {
        "max_sell_tickers_per_batch",
        "max_sell_lots_per_batch",
        "max_total_orders_per_batch",
        "objective_band_weight",
        "objective_allocation_weight",
        "objective_tax_weight",
        "objective_cleanup_weight",
    }
    return {
        **bundle,
        "policy": {
            **policy,
            "settings": {key: value for key, value in settings.items() if key not in retired},
            "allocation": {
                key: value for key, value in allocation.items() if key != "us_etf_target_pct"
            },
        },
    }


def _review_portfolio_effects(raw: object) -> object:
    if not isinstance(raw, dict):
        return raw
    transition = raw.get("us_transition")
    if not isinstance(transition, dict):
        return raw
    target = transition.get("target")
    if not isinstance(target, dict):
        return raw
    return {
        **raw,
        "us_transition": {
            **transition,
            "target": {
                key: value
                for key, value in target.items()
                if key not in {"etf_pct", "direct_index_pct"}
            },
        },
    }


def _inputs_before_verified_sales(
    session: Session, frozen: FinancialInputs, current: FinancialInputs
) -> FinancialInputs | None:
    before, after = frozen.transition_budget, current.transition_budget
    if (
        before is None
        or after is None
        or before.transition_id != after.transition_id
        or frozen.transition_revision is None
        or current.transition_revision is None
        or not only_verified_sale_advances(
            session, before.transition_id, frozen.transition_revision, current.transition_revision
        )
    ):
        return None
    # Only counted amounts and revision can evolve. Both source checksums are derived.
    return replace(
        current,
        transition_revision=frozen.transition_revision,
        transition_budget=replace(after, counted=before.counted),
        source_checksum=frozen.source_checksum,
    )


def _current_preparation(
    session: Session, run: OptimizerRun, frozen_inputs: FinancialInputs, *, for_order: bool = False
) -> PreparedOptimizerRun:
    if not for_order:
        assert_transition_current(
            session, frozen_inputs.transition_revision, frozen_inputs.proposed_trade_date
        )
    current_account = session.get(Account, 1)
    if current_account is not None and current_account.source.upper() == "ETRADE":
        sync_state = session.get(SyncState, 1)
        if sync_state is None or sync_state.current_generation != run.source_generation:
            raise AppError(
                "stale_run_source",
                "The saved optimizer run no longer matches the current portfolio source",
                status_code=409,
                details={"basket_unchanged": True},
            )
        policy = _active_policy(session)
        if policy.save_token != run.policy_revision_id:
            raise AppError(
                "stale_optimizer_input",
                "The saved optimizer run no longer matches current account or policy inputs",
                status_code=409,
                details={"basket_unchanged": True},
            )
    try:
        prepared = prepare_optimizer_run(session, _saved_mode(run), run.proposed_trade_date)
    except AppError as error:
        if error.code in {
            "current_state_unavailable",
            "current_state_incomplete",
            "incomplete_lots",
        }:
            raise AppError(
                "stale_run_source",
                "The saved optimizer run no longer matches a complete current portfolio source",
                status_code=409,
                details={"basket_unchanged": True},
            ) from error
        raise
    if not _run_inputs_match(run, prepared):
        before_sales = (
            _inputs_before_verified_sales(session, frozen_inputs, prepared.inputs)
            if for_order
            else None
        )
        if before_sales == frozen_inputs:
            return prepared
        raise AppError(
            "stale_optimizer_input",
            "The managed transition has changed since this plan was saved, such as by counting an estimate"
            if for_order
            and before_sales is None
            and prepared.inputs.transition_revision != frozen_inputs.transition_revision
            else "The saved optimizer run no longer matches current account, quote, wash history or policy inputs",
            status_code=409,
            details={"basket_unchanged": True},
        )
    return prepared


@dataclass(frozen=True, slots=True)
class OrderProposal:
    account_key: str
    transition_id: str
    inputs: FinancialInputs
    leg: ConsolidatedLeg
    review: OrderReviewResponse
    commitments: Commitments
    exposure: Exposure
    wash_history_gap: WashHistoryReview | None


def check_independent_order(
    inputs: FinancialInputs, leg: ConsolidatedLeg
) -> tuple[PortfolioEvaluation, WashHistoryReview | None]:
    # Drift and paired reinvestment apply to the sealed basket; never borrow another leg's losses.
    standalone = validate_basket(inputs, (leg,))
    if standalone.evaluation is None or any(
        not reason.startswith(("sleeve_drift_worsened:", "etf_tlh_replacement_missing:"))
        for reason in standalone.reasons
    ):
        raise AppError(
            "order_ineligible",
            "This order does not independently meet the plan's tax, wash or policy limits",
            status_code=409,
        )
    assessments = (*standalone.wash_assessments, *standalone.buy_wash_assessments)
    return standalone.evaluation, next(
        (row.history_review for row in assessments if row.history_review is not None), None
    )


def check_order_plan(
    session: Session, run_id: str, revision: int
) -> tuple[Account, FinancialInputs, tuple[ConsolidatedLeg, ...], str]:
    """Validate persisted plan authority without a solve, broker call or preview."""
    run = get_run(session, run_id, expected_revision=revision)
    account = session.get(Account, 1)
    if account is None or account.source != "ETRADE" or not account.broker_account_id_key.strip():
        raise AppError(
            "account_unavailable", "A synced E*TRADE account is required", status_code=409
        )
    inputs, legs, _ = read_frozen_basket(session, run, account)
    inputs = _current_preparation(session, run, inputs, for_order=True).inputs
    budget = inputs.transition_budget
    if budget is None or budget.tax_year != inputs.proposed_trade_date.year:
        raise _saved_input_error()
    return account, inputs, legs, budget.transition_id


def read_order_ticket(
    session: Session, leg_id: str, payload: OrderReviewInput
) -> OrderReviewResponse:
    """Display the saved ticket without checking its eligibility for broker preview."""
    run_id = str(payload.run_id)
    run = get_run(session, run_id, expected_revision=payload.basket_revision)
    inputs = _financial_inputs_for_saved_run(run, for_review=True)
    if inputs.transition_budget is None:
        raise AppError(
            "order_budget_missing",
            "Order review requires a frozen transition budget",
            status_code=409,
        )
    if run.status != "COMPLETE" or run.metrics.get("constraints_satisfied") is not True:
        raise _saved_input_error()
    row = session.scalar(
        select(RecommendationLeg)
        .join(RecommendationGroup, RecommendationGroup.id == RecommendationLeg.group_id)
        .where(
            RecommendationLeg.id == leg_id,
            RecommendationGroup.run_id == run_id,
            RecommendationGroup.selected.is_(True),
        )
    )
    if row is None:
        raise AppError("order_not_found", "Order not found in this plan", status_code=404)
    side = row.side
    details = row.details
    ticker = next(
        (
            security.identity.ticker
            for security in inputs.securities
            if security.security_id == row.security_id
        ),
        None,
    )
    if (
        not ticker
        or side not in ("BUY", "SELL")
        or row.account_id != inputs.account.local_account_id
        or row.shares <= 0
        or not isinstance(details, dict)
    ):
        raise _saved_input_error()
    lots = session.scalars(
        select(RecommendationSelectedLot)
        .where(
            RecommendationSelectedLot.leg_id == leg_id, RecommendationSelectedLot.selected.is_(True)
        )
        .order_by(RecommendationSelectedLot.broker_lot_id)
    ).all()
    mark = (
        planning_mark_fraction_from_inputs(inputs, ticker)
        if inputs.uses_etrade_planning_marks
        else None
    )
    cost = (mark if mark is not None else Fraction(row.estimated_unit_price_usd)) * Fraction(
        row.shares
    )
    opening = inputs.account
    if side == "BUY":
        dependencies = details.get("depends_on_leg_ids")
        if not isinstance(dependencies, list) or not all(
            isinstance(value, str) for value in dependencies
        ):
            raise _saved_input_error()
        if dependencies:
            raise AppError(
                "unsupported_order", "This BUY depends on sales in the plan", status_code=409
            )
        if cost <= 0 or cost > min(
            Fraction(opening.cash_usd), Fraction(opening.settled_buying_power_usd)
        ):
            raise AppError(
                "insufficient_order_funding",
                "This BUY exceeds opening investable or settled cash",
                status_code=409,
            )
    if (
        side == "SELL"
        and (
            not lots
            or any(lot.shares <= 0 for lot in lots)
            or exact_sum(lot.shares for lot in lots) != row.shares
        )
    ) or (side == "BUY" and lots):
        raise _saved_input_error()
    quote = inputs.quote_for(ticker)
    return OrderReviewResponse(
        side=side,
        lots=[OrderLot(lot_id=lot.broker_lot_id, shares=str(lot.shares)) for lot in lots],
        estimated_gain_usd=canonical_decimal(
            exact_sum((row.net_st_realized_usd, row.net_lt_realized_usd))
        )
        if side == "SELL"
        else None,
        run_id=run_id,
        basket_revision=payload.basket_revision,
        leg_id=leg_id,
        ticker=ticker,
        shares=str(row.shares),
        estimated_unit_price_usd=str(row.estimated_unit_price_usd),
        estimated_notional_usd=str(fraction_to_decimal(cost)),
        quote_as_of=quote.as_of if quote is not None else None,
        quote_status=quote.quote_status if quote is not None else None,
        proposed_trade_date=inputs.proposed_trade_date,
        cash_usd=str(opening.cash_usd),
        settled_buying_power_usd=str(opening.settled_buying_power_usd),
    )


def resolve_order(session: Session, leg_id: str, payload: OrderReviewInput) -> OrderProposal:
    """Inspect a sealed proposal against local inputs, not executable broker terms."""
    run_id = str(payload.run_id)
    account, inputs, legs, transition_id = check_order_plan(
        session, run_id, payload.basket_revision
    )
    leg = next((row for row in legs if row.leg_id == leg_id), None)
    if leg is None:
        raise AppError("order_not_found", "Order not found in this plan", status_code=404)
    if leg.depends_on_leg_ids:
        raise AppError(
            "unsupported_order",
            "Waiting for settled cash from the plan's sale dependencies",
            status_code=409,
        )
    quote = inputs.quote_for(leg.ticker)
    if not inputs.uses_etrade_market_quotes or quote is None:
        raise _saved_input_error()
    cost = exact_notional(inputs, leg)
    opening = inputs.account
    evaluation, gap = check_independent_order(inputs, leg)
    gain = None
    if leg.side == "SELL":
        if evaluation.realized_st_exact_usd is None or evaluation.realized_lt_exact_usd is None:
            raise _saved_input_error()
        gain = canonical_decimal(
            exact_sum((evaluation.realized_st_usd, evaluation.realized_lt_usd))
        )
    review = OrderReviewResponse(
        side=leg.side,
        lots=[
            OrderLot(lot_id=row.broker_lot_id, shares=str(row.shares)) for row in leg.selected_lots
        ],
        estimated_gain_usd=gain,
        run_id=run_id,
        basket_revision=payload.basket_revision,
        leg_id=leg.leg_id,
        ticker=leg.ticker,
        shares=str(leg.shares),
        estimated_unit_price_usd=str(leg.estimated_unit_price_usd),
        estimated_notional_usd=str(fraction_to_decimal(cost)),
        quote_as_of=quote.as_of,
        quote_status=quote.quote_status,
        proposed_trade_date=inputs.proposed_trade_date,
        cash_usd=str(opening.cash_usd),
        settled_buying_power_usd=str(opening.settled_buying_power_usd),
    )
    # A loss lot might never fill. Reserve each gain lot independently, in its own term.
    positive = {"ST": Fraction(), "LT": Fraction()}
    for effect in evaluation.lot_effects:
        realized = effect.realized_pl_exact_usd
        if realized is None:
            raise _saved_input_error()
        if realized > 0:
            positive[effect.term] += realized
    exposure = Exposure(
        fraction_to_decimal(cost) if leg.side == "BUY" else None, positive["ST"], positive["LT"]
    )
    commitments = check_commitments(session, review, exposure, snapshot_at=opening.as_of)
    return OrderProposal(
        account.broker_account_id_key,
        transition_id,
        inputs,
        leg,
        review,
        commitments,
        exposure,
        gap,
    )


def _run_state(session: Session, run_id: str, revision: int, *, save_as_new: bool) -> _RunState:
    run = get_run(session, run_id, expected_revision=revision)

    if run.status not in {"COMPLETE", "INFEASIBLE"}:
        raise AppError(
            "optimizer_run_not_editable",
            "Only completed optimizer runs can be reviewed",
            status_code=409,
        )
    frozen_inputs = _financial_inputs_for_saved_run(run)
    if save_as_new:
        prepared = PreparedOptimizerRun(
            inputs=frozen_inputs,
            batch_settings=run.batch_settings,
            mode=_saved_mode(run),
            frozen_input_bundle=run.frozen_input_bundle,
            input_fingerprint=run.input_fingerprint or "",
            policy_revision_id=run.policy_revision_id,
            source_generation=run.source_generation,
            as_of=run.as_of,
            proposed_trade_date=frozen_inputs.proposed_trade_date,
        )
    else:
        # Current inputs authorize an in-place edit, but do not feed the re-solve.
        prepared = replace(_current_preparation(session, run, frozen_inputs), inputs=frozen_inputs)
    universe, _selected_by_core, current_selected_lots = _existing_group_state(session, run)
    return _RunState(
        run_id=run.id,
        input_fingerprint=run.input_fingerprint or "",
        source_generation=run.source_generation,
        basket_revision=revision,
        prepared=prepared,
        group_rows=tuple(
            {
                "id": row.id,
                "core_group_id": str((row.impact or {}).get("core_group_id") or row.id),
                "rank": row.rank,
                "selected": row.selected,
                "candidate_sell_lot_ids": list(
                    universe.get(str((row.impact or {}).get("core_group_id") or row.id), [])
                ),
                "selected_sell_lot_ids": list(
                    current_selected_lots.get(
                        str((row.impact or {}).get("core_group_id") or row.id), []
                    )
                ),
                "impact": row.impact,
            }
            for row in session.scalars(
                select(RecommendationGroup)
                .where(RecommendationGroup.run_id == run.id)
                .order_by(RecommendationGroup.rank)
                .execution_options(populate_existing=True)
            ).all()
        ),
        selection_universe=universe,
    )


def _assert_same_run_state(run: OptimizerRun, state: _RunState) -> None:
    if (
        run.input_fingerprint != state.input_fingerprint
        or run.source_generation != state.source_generation
    ):
        raise AppError(
            "stale_optimizer_basket",
            "The saved recommendation basket changed while the requested subset was being recomputed",
            status_code=409,
            details={"basket_unchanged": True},
        )


def _selection_payload_lots(
    state: _RunState, request: OptimizerSelectionInput
) -> tuple[tuple[str, ...], dict[str, bool]]:
    by_public_id = {str(row["id"]): row for row in state.group_rows}
    unknown_groups = set(request.selected_group_ids) - set(by_public_id)
    if unknown_groups:
        raise AppError(
            "unknown_recommendation_group",
            "The selection contains an unknown trade group",
            status_code=422,
            details={"unknown_group_ids": sorted(unknown_groups), "basket_unchanged": True},
        )
    selected_core_ids: set[str] = set()
    selected_lots: list[str] = []
    seen_lots: set[str] = set()
    for public_id in request.selected_group_ids:
        row = by_public_id[public_id]
        core_id = str(row["core_group_id"])
        allowed = set(state.selection_universe.get(core_id, ()))
        lot_ids = (
            _unique_strings(row.get("selected_sell_lot_ids")) if row["selected"] else list(allowed)
        )
        if not allowed or not lot_ids:
            raise AppError(
                "group_has_no_sell_lots",
                "A real optimizer trade group must identify exact SELL lots before re-solving",
                status_code=422,
                details={"group_id": public_id, "basket_unchanged": True},
            )
        invalid_lots = set(lot_ids) - allowed
        if invalid_lots:
            raise AppError(
                "invalid_group_lot_selection",
                "Selected broker lots do not belong to this saved trade group",
                status_code=422,
                details={
                    "group_id": public_id,
                    "unknown_lot_ids": sorted(invalid_lots),
                    "basket_unchanged": True,
                },
            )
        duplicates = set(lot_ids) & seen_lots
        if duplicates:
            raise AppError(
                "duplicate_selected_lot",
                "A broker lot may be selected only once",
                status_code=422,
                details={"broker_lot_ids": sorted(duplicates), "basket_unchanged": True},
            )
        seen_lots.update(lot_ids)
        selected_core_ids.add(core_id)
        selected_lots.extend(lot_ids)
    selected = {
        str(row["core_group_id"]): str(row["core_group_id"]) in selected_core_ids
        for row in state.group_rows
    }
    return tuple(selected_lots), selected


def _positive_finite_shares(value: object) -> TypeGuard[Decimal]:
    return isinstance(value, Decimal) and value.is_finite() and value > 0


def _sell_lot_selection_errors(
    prepared: PreparedOptimizerRun,
    outcome: ValidatedOptimizerCandidate,
    selected_lot_ids: tuple[str, ...],
) -> dict[str, object] | None:
    expected_ids = list(selected_lot_ids)
    expected = set(expected_ids)
    frozen_lots: dict[str, LotInput] = {}
    for lot in prepared.inputs.lots:
        lot_id = lot.broker_lot_id
        if isinstance(lot_id, str):
            frozen_lots[lot_id] = lot
    frozen_lot_ids = set(frozen_lots)
    actual_ids: list[str] = []
    errors: set[str] = set()
    if len(expected_ids) != len(expected):
        errors.add("duplicate_selected_lot_ids")
    if expected and outcome.status != "ready":
        errors.add("nonempty_selection_requires_ready_result")
    legs = outcome.candidate.legs
    if not isinstance(legs, tuple):
        errors.add("malformed_candidate_legs")
        legs = ()
    for leg in legs:
        if not isinstance(leg, ConsolidatedLeg):
            errors.add("malformed_candidate_legs")
            continue
        side = leg.side
        allocations = leg.selected_lots
        if side == "BUY":
            if allocations:
                errors.add("buy_leg_has_sell_lot_attribution")
            continue
        if side != "SELL":
            errors.add("invalid_trade_leg_side")
            continue
        leg_shares = leg.shares
        if not _positive_finite_shares(leg_shares):
            errors.add("sell_quantity_not_positive_finite_shares")
        if not isinstance(allocations, tuple) or not allocations:
            errors.add("sell_leg_missing_lot_attribution")
            continue
        allocated_shares: list[Decimal] = []
        for allocation in allocations:
            if not isinstance(allocation, LotAllocation):
                errors.add("malformed_sell_lot_attribution")
                continue
            broker_lot_id = allocation.broker_lot_id
            quantity = allocation.shares
            if not isinstance(broker_lot_id, str) or not broker_lot_id:
                errors.add("sell_lot_id_missing")
            else:
                actual_ids.append(broker_lot_id)
                if broker_lot_id not in frozen_lot_ids:
                    errors.add("sell_lot_id_outside_frozen_inputs")
                else:
                    frozen_ticker = frozen_lots[broker_lot_id].ticker
                    leg_ticker = leg.ticker
                    if (
                        not isinstance(frozen_ticker, str)
                        or not isinstance(leg_ticker, str)
                        or frozen_ticker.upper() != leg_ticker.upper()
                    ):
                        errors.add("sell_lot_ticker_mismatch")
            if not _positive_finite_shares(quantity):
                errors.add("sell_lot_quantity_not_positive_finite_shares")
            else:
                allocated_shares.append(quantity)
                if isinstance(broker_lot_id, str) and broker_lot_id in frozen_lots:
                    remaining_shares = frozen_lots[broker_lot_id].shares
                    if (
                        not isinstance(remaining_shares, Decimal)
                        or not remaining_shares.is_finite()
                        or quantity > remaining_shares
                    ):
                        errors.add("sell_lot_quantity_exceeds_frozen_remaining_shares")
        if _positive_finite_shares(leg_shares) and exact_sum(allocated_shares) != leg_shares:
            errors.add("sell_quantity_does_not_match_lot_attributions")
    if set(actual_ids) != expected or len(actual_ids) != len(expected):
        errors.add("sell_lot_ids_do_not_match_selection")
    if not errors:
        return None
    return {
        "selection_errors": sorted(errors),
        "expected_sell_lot_ids": expected_ids,
        "actual_sell_lot_ids": actual_ids,
    }


@dataclass(frozen=True, slots=True)
class PreparedSelection:
    state: _RunState
    lot_ids: tuple[str, ...]
    groups: dict[str, bool]
    group_ids: tuple[str, ...]
    save_as_new: bool


def prepare_selection(
    session: Session, run_id: str, request: OptimizerSelectionInput
) -> PreparedSelection:
    state = _run_state(session, run_id, request.basket_revision, save_as_new=request.save_as_new)
    lots, groups = _selection_payload_lots(state, request)
    return PreparedSelection(
        state, lots, groups, tuple(request.selected_group_ids), request.save_as_new
    )


def assert_selection_result(
    selection: PreparedSelection, outcome: ValidatedOptimizerCandidate
) -> None:
    selection_errors = _sell_lot_selection_errors(
        selection.state.prepared, outcome, selection.lot_ids
    )
    if outcome.status not in {"ready", "no_trade"} or selection_errors:
        metadata = outcome.candidate.metadata
        raise AppError(
            "optimizer_subset_rejected",
            "The requested subset did not produce a complete independently validated basket; the saved basket is unchanged",
            status_code=422,
            details={
                "optimizer_status": outcome.candidate.status,
                "warnings": list(metadata.warnings),
                "search_evidence": _search_evidence(metadata),
                **(selection_errors or {}),
                "basket_unchanged": True,
            },
        )


@dataclass(frozen=True, slots=True)
class ResultPublication:
    run_id: str
    plan: _CandidatePublicationPlan


def prepare_result_publication(
    session: Session,
    prepared: PreparedOptimizerRun,
    outcome: ValidatedOptimizerCandidate,
    *,
    selection: PreparedSelection | None,
) -> ResultPublication:
    source = (
        get_run(session, selection.state.run_id, expected_revision=selection.state.basket_revision)
        if selection is not None
        else None
    )
    fork = selection is not None and selection.save_as_new
    run = _new_run(prepared) if source is None or fork else source
    plan = _prepare_candidate_publication(
        session,
        run,
        prepared,
        outcome,
        selected_groups=selection.groups if selection else None,
        source_run=source if fork else None,
    )
    return ResultPublication(run.id, plan)


def publish_optimizer_result(
    session: Session,
    prepared: PreparedOptimizerRun,
    outcome: ValidatedOptimizerCandidate,
    *,
    selection: PreparedSelection | None,
    correlation_id: str,
    publication: ResultPublication | None = None,
) -> OptimizerRun:
    """Write a confirmed basket in the operation owner's publication transaction."""
    fork = selection is not None and selection.save_as_new
    if not fork:
        assert_transition_current(
            session, prepared.inputs.transition_revision, prepared.proposed_trade_date
        )
    source = None
    event_details: dict[str, object] = {}
    if selection is not None:
        state = selection.state
        source = get_run(session, state.run_id, expected_revision=state.basket_revision)
        _assert_same_run_state(source, state)
        event_details.update(
            selected_group_ids=list(selection.group_ids),
            selected_sell_lot_ids=list(selection.lot_ids),
        )
        if fork:
            event_details.update(
                source_run_id=state.run_id, source_basket_revision=state.basket_revision
            )
    if source is None or fork:
        run = _new_run(prepared)
        if publication is not None:
            run.id = publication.run_id
        session.add(run)
        session.flush()
        event_type = "production_optimizer_run"
        event_details.update(status=outcome.status, input_fingerprint=prepared.input_fingerprint)
    else:
        run = source
        event_type = "production_recommendation_selection"
    _persist_candidate(
        session,
        run,
        prepared,
        outcome,
        selected_groups=selection.groups if selection is not None else None,
        publication_plan=(
            publication.plan
            if publication is not None
            else _prepare_candidate_publication(
                session, run, prepared, outcome, selected_groups=selection.groups, source_run=source
            )
            if fork and selection is not None
            else None
        ),
    )
    _add_activity(session, event_type, correlation_id, {"run_id": run.id, **event_details})
    return run


def _group_warnings(group: RecommendationGroup) -> list[str]:
    return _unique_strings(group.impact.get("warnings") if isinstance(group.impact, dict) else None)


def _run_summary(run: OptimizerRun, inputs: FinancialInputs) -> dict[str, object]:
    source_metadata = run.frozen_input_bundle.get("source_metadata")
    metrics = run.metrics if isinstance(run.metrics, dict) else {}
    estimated_tax = metrics.get("estimated_tax_benefit_usd")
    tax_status = "optimizer_unavailable"
    if metrics.get("tax_profile_configured"):
        tax_status = "available"
    elif metrics.get("tax_assessment") is not None:
        tax_status = "tax_profile_incomplete"
    optimizer_status = str(metrics.get("optimizer_status", "failed"))
    status = {
        "ready": "complete",
        "no_trade": "complete",
        "infeasible": "infeasible",
        "configuration_required": "failed",
    }.get(optimizer_status, run.status.lower())
    effects = _review_portfolio_effects(metrics.get("portfolio_effects"))
    return {
        "run_id": run.id,
        "basket_revision": basket_revision(run),
        "mode": _saved_mode(run),
        "status": status,
        "policy_revision_id": run.policy_revision_id,
        "source_generation": run.source_generation,
        "prices_updated_at": source_metadata.get("prices_updated_at")
        if isinstance(source_metadata, dict)
        else None,
        "as_of": run.as_of,
        "solver_version": run.solver_version or "unknown",
        "proposed_trade_date": run.proposed_trade_date,
        "actionable": False,
        "input_fingerprint": run.input_fingerprint,
        "source_checksum": run.frozen_input_bundle.get("source_checksum"),
        "batch_settings": run.batch_settings,
        "estimated_realized_st_usd": str(metrics.get("estimated_realized_st_usd", "0")),
        "estimated_realized_lt_usd": str(metrics.get("estimated_realized_lt_usd", "0")),
        "estimated_tax_benefit_usd": str(estimated_tax) if estimated_tax is not None else None,
        "estimated_tax_benefit_status": tax_status,
        "lots_sold_count": int(metrics.get("lots_sold_count", 0)),
        "positions_exited_count": int(metrics.get("positions_exited_count", 0)),
        "orders_count": int(metrics.get("orders_count", 0)),
        "cash_before_usd": metrics.get("cash_before_usd"),
        "cash_after_usd": metrics.get("cash_after_usd"),
        "portfolio_effects": effects,
        "constraints_satisfied": metrics.get("constraints_satisfied"),
        "no_trade_reason": metrics.get("no_trade_reason"),
        "warnings": run.warnings,
        "tax_profile_configured": bool(metrics.get("tax_profile_configured", False)),
        "optimizer_metrics": {
            key: effects if key == "portfolio_effects" else value
            for key, value in metrics.items()
            if key != DIAGNOSTICS_KEY
        },
        "frozen_display_context": _run_display_context(inputs),
    }


def real_run_recommendations(session: Session, run: OptimizerRun) -> dict[str, object]:
    frozen_inputs = _financial_inputs_for_saved_run(run, for_review=True)
    response = _run_summary(run, frozen_inputs)
    groups = session.scalars(
        select(RecommendationGroup)
        .where(RecommendationGroup.run_id == run.id)
        .order_by(RecommendationGroup.rank)
    ).all()
    group_ids = [group.id for group in groups]
    group_leg_rows = (
        session.execute(
            select(RecommendationGroupLeg.group_id, RecommendationGroupLeg.leg_id).where(
                RecommendationGroupLeg.group_id.in_(group_ids)
            )
        ).all()
        if group_ids
        else []
    )
    leg_ids_by_group: dict[str, list[str]] = {group_id: [] for group_id in group_ids}
    for group_id, leg_id in group_leg_rows:
        leg_ids_by_group.setdefault(group_id, []).append(leg_id)
    group_responses = []
    for group in groups:
        group_responses.append(
            {
                "group_id": group.id,
                "rank": group.rank,
                "group_type": group.group_type,
                "sleeve_key": group.sleeve_key,
                "rationale": group.rationale,
                "estimated_benefit_usd": None,
                "impact": {
                    key: _review_portfolio_effects(group.impact.get(key))
                    if key == "portfolio_effects"
                    else group.impact.get(key)
                    for key in (
                        "wash_status",
                        "selected_sell_lots_count",
                        "sell_proceeds_usd",
                        "realized_st_usd",
                        "realized_lt_usd",
                        "replacement_buy_shares",
                        "replacement_buy_cost_usd",
                        "cash_after_usd",
                        "portfolio_effects",
                    )
                },
                "dependencies": list(group.dependencies or []),
                "selected": group.selected,
                "leg_ids": leg_ids_by_group.get(group.id, []),
                "warnings": _group_warnings(group),
                "wash_history_reviews": group.impact.get("wash_history_reviews", []),
            }
        )
    legs = session.scalars(
        select(RecommendationLeg)
        .join(RecommendationGroup, RecommendationGroup.id == RecommendationLeg.group_id)
        .where(RecommendationGroup.run_id == run.id)
        .order_by(RecommendationLeg.sequence, RecommendationLeg.side, RecommendationLeg.id)
    ).all()
    leg_responses = []
    for leg in legs:
        details = leg.details if isinstance(leg.details, dict) else {}
        selected_lots = session.scalars(
            select(RecommendationSelectedLot)
            .where(RecommendationSelectedLot.leg_id == leg.id)
            .order_by(RecommendationSelectedLot.broker_lot_id)
        ).all()
        security = session.scalars(select(Security).where(Security.id == leg.security_id)).one()
        estimated_notional = exact_product(leg.shares, leg.estimated_unit_price_usd)
        if frozen_inputs.uses_etrade_planning_marks:
            exact_mark = planning_mark_fraction_from_inputs(frozen_inputs, security.ticker)
            if exact_mark is not None:
                estimated_notional = fraction_to_decimal(exact_mark * Fraction(leg.shares))
        leg_responses.append(
            {
                "leg_id": leg.id,
                "side": leg.side,
                "ticker": security.ticker,
                "shares": str(leg.shares),
                "estimated_unit_price_usd": str(leg.estimated_unit_price_usd),
                "estimated_notional_usd": str(estimated_notional),
                "net_st_realized_usd": str(leg.net_st_realized_usd),
                "net_lt_realized_usd": str(leg.net_lt_realized_usd),
                "selected": True,
                "group_ids": list(details.get("group_ids", [])),
                "sequence": leg.sequence,
                "dependencies": list(details.get("depends_on_leg_ids", [])),
                "selected_lots": [
                    {
                        "broker_lot_id": row.broker_lot_id,
                        "shares": str(row.shares),
                        "acquired_date": row.acquired_date,
                        "adjusted_basis_usd": str(row.adjusted_basis_usd),
                        "st_lt": row.st_lt_term,
                        "realized_pl_usd": str(row.realized_pl_usd),
                        "selected": row.selected,
                    }
                    for row in selected_lots
                ],
                "details": details,
            }
        )
    response["groups"] = group_responses
    response["consolidated_legs"] = leg_responses
    return response
