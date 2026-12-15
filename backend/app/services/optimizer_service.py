"""Owner-side production optimizer orchestration, validation, and persistence.

The child process never writes database state. Candidate legs are published only
when the independent request-owner validator and the source-currentness checks
both pass within the ProcessSupervisor's shared deadline.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import subprocess
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from functools import cache
from pathlib import Path
from typing import Any, Literal, TypeGuard, cast
from uuid import UUID, uuid4, uuid5

from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.db.models import (
    Account,
    ActivityEvent,
    CurrentPosition,
    OptimizerRun,
    Policy,
    RecommendationGroup,
    RecommendationGroupLeg,
    RecommendationLeg,
    RecommendationSelectedLot,
    Security,
    SyncState,
)
from app.domain.allocation import resolve_holding
from app.domain.decimal_math import (
    exact_product,
    exact_sum,
    fraction_to_decimal,
)
from app.domain.financial_inputs import (
    ETRADE_CANDIDATE_QUOTES_MODE,
    ETRADE_SYNC_CANDIDATE_QUOTES_MODE,
    FinancialInputs,
    LotInput,
    QuoteInput,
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
from app.domain.trade_dates import resolve_proposed_trade_date
from app.domain.wash import BuyWashSaleAssessment, WashHistoryReview
from app.optimizer.core import (
    OPTIMIZER_IMPLEMENTATION_VERSION,
    OptimizerMetadata,
    OptimizerRequest,
    OptimizerResult,
    TradeGroupPriority,
    optimize_worker,
)
from app.optimizer.diagnostics import DIAGNOSTICS_KEY, exact_text, objective
from app.optimizer.runtime import (
    BoundedValidationExecutor,
    ProcessSupervisor,
    WorkerCapacityError,
    WorkerResult,
    WorkerTimeoutError,
)
from app.optimizer.validation import CandidateValidation, validate_candidate
from app.schemas import (
    OptimizerRunInput,
    OptimizerSelectionInput,
    WashHistoryReviewResponse,
)
from app.services.errors import AppError
from app.services.financial_input_loader import load_financial_inputs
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


def _unpriced_etrade_marks(
    inputs: FinancialInputs, *, include_candidates: bool = True
) -> list[str]:
    required = {row.ticker.upper() for row in inputs.positions}
    if include_candidates:
        required.update(candidate.ticker for candidate in configured_buy_candidates(inputs))
    return sorted(
        ticker
        for ticker in required
        if (mark := planning_mark_fraction_from_inputs(inputs, ticker)) is None or mark <= 0
    )


def _etrade_marks_unavailable(tickers: Sequence[str]) -> AppError:
    affected = sorted(set(tickers))
    return AppError(
        "etrade_planning_mark_unavailable",
        f"E*TRADE planning marks are missing or unusable for {', '.join(affected)}; run Sync Portfolio before creating recommendations",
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
    if account.source.upper() == "ETRADE":
        inputs = replace(inputs, pricing_mode=ETRADE_SYNC_CANDIDATE_QUOTES_MODE)
    provenance = inputs.to_provenance()
    provenance.pop("source_checksum", None)
    return replace(inputs, source_checksum=_fingerprint_bundle(provenance))


def _with_frozen_pricing(
    inputs: FinancialInputs,
    quotes: tuple[QuoteInput, ...],
    pricing_mode: Literal["etrade_candidate_quotes_v1", "etrade_sync_candidate_quotes_v1"] | None,
    quote_read_at: datetime | None,
    *,
    source_checksum_override: str | None = None,
) -> FinancialInputs:
    frozen = replace(
        inputs,
        quotes=quotes,
        pricing_mode=pricing_mode,
        quote_read_at=quote_read_at,
    )
    if source_checksum_override is not None:
        return replace(frozen, source_checksum=source_checksum_override)
    provenance = frozen.to_provenance()
    provenance.pop("source_checksum", None)
    return replace(frozen, source_checksum=_fingerprint_bundle(provenance))


def _run_display_context(run: OptimizerRun) -> dict[str, object]:
    policy = run.frozen_input_bundle.get("policy")
    if isinstance(policy, dict) and policy.get("revision_id") == run.policy_revision_id:
        allocation = policy.get("allocation")
        settings = policy.get("settings")
        if isinstance(allocation, dict) and isinstance(settings, dict):
            sleeves = allocation.get("sleeves")
            allowed = allocation.get("allowed_securities")
            if (
                isinstance(sleeves, list)
                and all(isinstance(sleeve, Mapping) for sleeve in sleeves)
                and isinstance(allowed, list)
            ):
                display_sleeves = [
                    {
                        "sleeve_key": sleeve.get("key"),
                        "display_name": sleeve.get("display_name"),
                        "sort_order": sleeve.get("sort_order"),
                        "target_pct": sleeve.get("target_pct"),
                        "drift_band_pp": sleeve.get("drift_band_pp"),
                        "is_direct_index_container": sleeve.get("direct_index_container"),
                        "is_cash_sleeve": sleeve.get("cash_sleeve"),
                    }
                    for sleeve in sleeves
                ]
                display_settings = dict(settings)
                display_settings["us_etf_target_pct"] = allocation.get("us_etf_target_pct")
                return {
                    "available": True,
                    "source": "frozen_input_bundle",
                    "policy_revision_id": run.policy_revision_id,
                    "revision_number": policy.get("revision_number"),
                    "created_at": policy.get("created_at"),
                    "activated_at": policy.get("activated_at"),
                    "sleeves": display_sleeves,
                    "settings": display_settings,
                    "allowed_securities": allowed,
                    "unavailable_reason": None,
                }
    return {
        "available": False,
        "source": None,
        "policy_revision_id": run.policy_revision_id,
        "revision_number": None,
        "created_at": None,
        "activated_at": None,
        "sleeves": None,
        "settings": None,
        "allowed_securities": None,
        "unavailable_reason": "Frozen policy display provenance is unavailable",
    }


def get_run(session: Session, run_id: str) -> OptimizerRun:
    run = session.get(OptimizerRun, run_id)
    if run is None:
        raise AppError("run_not_found", "Optimizer run was not found", status_code=404)
    return run


_BATCH_LIMIT_KEYS = (
    "max_sell_tickers_per_batch",
    "max_sell_lots_per_batch",
    "max_total_orders_per_batch",
)


@dataclass(frozen=True, slots=True)
class ValidatedOptimizerCandidate:
    candidate: OptimizerResult
    validation: CandidateValidation | None
    overall_deadline: float
    status: str


@dataclass(frozen=True, slots=True)
class PreparedOptimizerRun:
    inputs: FinancialInputs
    batch_settings: dict[str, int | str]
    frozen_input_bundle: dict[str, object]
    input_fingerprint: str
    policy_revision_id: str
    source_generation: int
    as_of: datetime
    proposed_trade_date: date
    legacy_source_checksum: str | None = None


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


def _legacy_lot_basis_matches(lot: LotInput) -> bool:
    if (
        not lot.shares.is_finite()
        or lot.shares <= 0
        or not lot.adjusted_unit_basis_usd.is_finite()
        or lot.adjusted_unit_basis_usd < 0
    ):
        return False
    total = lot.broker_total_cost_usd
    return total is None or (
        total.is_finite()
        and total >= 0
        and exact_product(lot.adjusted_unit_basis_usd, lot.shares) == total
    )


def _legacy_source_checksum(inputs: FinancialInputs) -> str | None:
    bundle = inputs.to_provenance()
    raw_lots = bundle.get("lots")
    if not isinstance(raw_lots, list) or len(raw_lots) != len(inputs.lots):
        return None
    for raw_lot, lot in zip(raw_lots, inputs.lots, strict=True):
        if not isinstance(raw_lot, dict) or not _legacy_lot_basis_matches(lot):
            return None
        cast(dict[str, object], raw_lot).pop("broker_total_cost_usd", None)
    bundle.pop("source_checksum", None)
    return _fingerprint_bundle(bundle)


def _legacy_frozen_input_bundle(prepared: PreparedOptimizerRun) -> dict[str, object] | None:
    if prepared.legacy_source_checksum is None:
        return None
    bundle = prepared.inputs.to_provenance()
    raw_lots = bundle.get("lots")
    if not isinstance(raw_lots, list) or len(raw_lots) != len(prepared.inputs.lots):
        return None
    for raw_lot, lot in zip(raw_lots, prepared.inputs.lots, strict=True):
        if not isinstance(raw_lot, dict) or not _legacy_lot_basis_matches(lot):
            return None
        cast(dict[str, object], raw_lot).pop("broker_total_cost_usd", None)
    bundle["source_checksum"] = prepared.legacy_source_checksum
    bundle["batch_settings"] = prepared.batch_settings
    return bundle


def _run_inputs_match(run: OptimizerRun, prepared: PreparedOptimizerRun) -> bool:
    if (
        run.frozen_input_bundle.get("lot_quantity_authority") != LOT_QUANTITY_AUTHORITY
        or run.source_generation != prepared.source_generation
        or run.policy_revision_id != prepared.policy_revision_id
        or run.proposed_trade_date != prepared.proposed_trade_date
    ):
        return False
    if run.input_fingerprint == prepared.input_fingerprint:
        return True
    legacy_bundle = _legacy_frozen_input_bundle(prepared)
    if legacy_bundle is None or run.input_fingerprint != _fingerprint_bundle(legacy_bundle):
        return False
    if not isinstance(run.frozen_input_bundle, dict):
        return False
    saved_bundle = dict(run.frozen_input_bundle)
    saved_fingerprint = saved_bundle.pop("input_fingerprint", None)
    if saved_fingerprint != run.input_fingerprint:
        return False
    saved_lots = saved_bundle.get("lots")
    if not isinstance(saved_lots, list) or any(
        not isinstance(lot, dict) or "broker_total_cost_usd" in lot for lot in saved_lots
    ):
        return False
    return _fingerprint_bundle(saved_bundle) == run.input_fingerprint


def apply_run_batch_limits(
    inputs: FinancialInputs, request: object
) -> tuple[FinancialInputs, dict[str, int | str]]:
    """Apply request limits as an immutable policy tightening for this saved run."""
    settings = inputs.policy.settings
    configured: dict[str, int] = {}
    for key, value in zip(
        _BATCH_LIMIT_KEYS,
        (
            settings.max_sell_tickers_per_batch,
            settings.max_sell_lots_per_batch,
            settings.max_total_orders_per_batch,
        ),
        strict=True,
    ):
        if value is None or value <= 0:
            raise AppError(
                "optimizer_configuration_required",
                f"A positive {key} policy limit is required before optimization",
                status_code=409,
                details={"setting": key},
            )
        configured[key] = value

    effective = dict(configured)
    for key in _BATCH_LIMIT_KEYS:
        requested = (
            request.get(key) if isinstance(request, Mapping) else getattr(request, key, None)
        )
        if requested is None:
            continue
        if not isinstance(requested, int) or isinstance(requested, bool) or requested <= 0:
            raise AppError(
                "invalid_batch_override",
                "Per-run batch overrides must be positive integers",
                status_code=422,
                details={"setting": key},
            )
        if requested > configured[key]:
            raise AppError(
                "batch_override_exceeds_policy",
                "Per-run batch overrides may tighten but cannot widen the active policy",
                status_code=422,
                details={"setting": key, "policy_limit": configured[key]},
            )
        effective[key] = requested

    limited_settings = replace(
        settings,
        max_sell_tickers_per_batch=effective["max_sell_tickers_per_batch"],
        max_sell_lots_per_batch=effective["max_sell_lots_per_batch"],
        max_total_orders_per_batch=effective["max_total_orders_per_batch"],
    )
    limited_policy = replace(inputs.policy, settings=limited_settings)
    limited_inputs = replace(inputs, policy=limited_policy)
    batch_settings: dict[str, int | str] = {
        **effective,
    }
    return limited_inputs, batch_settings


def prepare_optimizer_run(
    session: Session,
    request: OptimizerRunInput,
    *,
    proposed_trade_date: date | None = None,
    batch_limits: Mapping[str, object] | None = None,
    frozen_quotes: tuple[QuoteInput, ...] | None = None,
    pricing_mode: Literal["etrade_candidate_quotes_v1", "etrade_sync_candidate_quotes_v1"]
    | None = None,
    quote_read_at: datetime | None = None,
    source_checksum_override: str | None = None,
    allow_unquoted_candidates: bool = False,
) -> PreparedOptimizerRun:
    """Freeze current account/policy inputs and non-widening limits for one real run."""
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
    trade_date = proposed_trade_date or resolve_proposed_trade_date(request.proposed_trade_date)
    source_inputs = _frozen_input(session, account, sync_state, policy, trade_date)
    legacy_source_checksum = _legacy_source_checksum(source_inputs)
    if frozen_quotes is not None or pricing_mode is not None or quote_read_at is not None:
        source_inputs = _with_frozen_pricing(
            source_inputs,
            frozen_quotes or (),
            pricing_mode,
            quote_read_at,
            source_checksum_override=source_checksum_override,
        )
    elif source_checksum_override is not None:
        source_inputs = replace(source_inputs, source_checksum=source_checksum_override)
    if account.source.upper() == "ETRADE":
        unpriced_tickers = _unpriced_etrade_marks(
            source_inputs, include_candidates=not allow_unquoted_candidates
        )
        if unpriced_tickers:
            raise _etrade_marks_unavailable(unpriced_tickers)
    optimizer_inputs, effective_batch = apply_run_batch_limits(
        source_inputs, batch_limits if batch_limits is not None else request
    )
    bundle = optimizer_inputs.to_provenance()
    bundle["lot_quantity_authority"] = LOT_QUANTITY_AUTHORITY
    bundle["batch_settings"] = effective_batch

    fingerprint = _fingerprint_bundle(bundle)
    bundle["input_fingerprint"] = fingerprint
    return PreparedOptimizerRun(
        inputs=optimizer_inputs,
        batch_settings=effective_batch,
        frozen_input_bundle=bundle,
        input_fingerprint=fingerprint,
        policy_revision_id=policy.save_token,
        source_generation=sync_state.current_generation,
        as_of=optimizer_inputs.account.as_of,
        proposed_trade_date=trade_date,
        legacy_source_checksum=legacy_source_checksum,
    )


def _assert_etrade_optimizer_input_current(
    session: Session, prepared: PreparedOptimizerRun
) -> None:
    if prepared.inputs.account.source.upper() != "ETRADE":
        return
    source_generation = session.scalar(
        select(SyncState.current_generation).where(SyncState.id == 1)
    )
    policy_revision_id = session.scalar(select(Policy.save_token).where(Policy.id == 1))
    if (
        source_generation != prepared.source_generation
        or policy_revision_id != prepared.policy_revision_id
    ):
        raise AppError(
            "stale_optimizer_input",
            "Portfolio inputs or active policy changed while recommendations were being computed",
            status_code=409,
            details={"basket_unchanged": True},
        )


def assert_optimizer_run_current(
    session: Session,
    prepared: PreparedOptimizerRun,
    *,
    deadline: float | None = None,
) -> None:
    """Re-read policy and portfolio state immediately before atomic publication."""
    # apply_run_batch_limits validated these fixed keys as positive integers before freezing.
    limits = cast(dict[str, int], {key: prepared.batch_settings[key] for key in _BATCH_LIMIT_KEYS})
    request = OptimizerRunInput(
        proposed_trade_date=prepared.proposed_trade_date,
        **limits,
    )
    _assert_etrade_optimizer_input_current(session, prepared)
    if prepared.inputs.account.source.upper() == "ETRADE":
        try:
            current = prepare_optimizer_run(
                session,
                request,
                proposed_trade_date=prepared.proposed_trade_date,
                batch_limits=prepared.batch_settings,
                frozen_quotes=(
                    prepared.inputs.quotes
                    if not prepared.inputs.uses_etrade_sync_candidate_quotes
                    else None
                ),
                pricing_mode=(
                    None
                    if prepared.inputs.uses_etrade_sync_candidate_quotes
                    else prepared.inputs.pricing_mode
                ),
                quote_read_at=prepared.inputs.quote_read_at,
                source_checksum_override=prepared.inputs.source_checksum,
                allow_unquoted_candidates=(
                    not prepared.inputs.uses_etrade_candidate_quotes
                    and not prepared.inputs.uses_etrade_sync_candidate_quotes
                ),
            )
        except AppError as error:
            if error.code != "etrade_planning_mark_unavailable":
                raise
            raise AppError(
                "stale_optimizer_input",
                "Portfolio inputs or active policy changed while recommendations were being computed",
                status_code=409,
                details={"basket_unchanged": True},
            ) from error
    else:
        current = prepare_optimizer_run(
            session,
            request,
            proposed_trade_date=prepared.proposed_trade_date,
            batch_limits=prepared.batch_settings,
        )
    if (
        current.input_fingerprint != prepared.input_fingerprint
        or current.policy_revision_id != prepared.policy_revision_id
        or current.source_generation != prepared.source_generation
    ):
        raise AppError(
            "stale_optimizer_input",
            "Portfolio inputs or active policy changed while recommendations were being computed",
            status_code=409,
            details={"basket_unchanged": True},
        )
    if deadline is not None and time.monotonic() >= deadline:
        raise WorkerTimeoutError("optimizer publication missed the shared deadline")


class CandidateRejectedError(AppError):
    """A candidate rejected by the solver-free owner validation."""


async def run_validated_candidate(
    inputs: FinancialInputs,
    supervisor: ProcessSupervisor,
    *,
    sell_lot_ids: tuple[str, ...] | None = None,
    validation_executor: BoundedValidationExecutor,
) -> ValidatedOptimizerCandidate:
    """Run one bounded pass and independently validate ready/no-trade candidates."""
    request = OptimizerRequest(inputs=inputs, sell_lot_ids=sell_lot_ids)
    worker_result: WorkerResult[OptimizerResult] = await supervisor.run(request, optimize_worker)
    candidate = worker_result.value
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
    if status not in {
        "ready",
        "no_trade",
        "infeasible",
        "configuration_required",
        "deadline_exceeded",
        "search_incomplete",
    }:
        raise AppError(
            "optimizer_core_contract_error",
            "The optimizer worker returned a malformed candidate; no recommendation run was created",
            status_code=502,
            details={"basket_unchanged": True},
        )
    has_incumbent = sell_lot_ids is None and status == "search_incomplete" and bool(candidate.legs)
    if (status == "ready" and not candidate.legs) or (
        status != "ready" and candidate.legs and not has_incumbent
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

    validation: CandidateValidation | None = None
    if status in {"ready", "no_trade"} or has_incumbent:
        raw_validation = await validation_executor.run(
            validate_candidate, inputs, candidate.legs, deadline=worker_result.overall_deadline
        )
        if (
            not isinstance(raw_validation, CandidateValidation)
            or not isinstance(raw_validation.accepted, bool)
            or not isinstance(raw_validation.reasons, tuple)
            or any(not isinstance(reason, str) for reason in raw_validation.reasons)
        ):
            raise AppError(
                "optimizer_core_contract_error",
                "Owner validation returned a malformed result; no recommendation run was created",
                status_code=502,
                details={"basket_unchanged": True},
            )
        if raw_validation.accepted is not True:
            raise CandidateRejectedError(
                "optimizer_candidate_rejected",
                "The optimizer candidate failed independent owner validation; no recommendation run was created",
                status_code=422,
                details={
                    "reasons": list(raw_validation.reasons),
                    "basket_unchanged": True,
                },
            )
        validation = raw_validation
    if time.monotonic() >= worker_result.overall_deadline:
        raise WorkerTimeoutError("optimizer validation missed the shared deadline")
    return ValidatedOptimizerCandidate(
        candidate, validation, worker_result.overall_deadline, "ready" if has_incumbent else status
    )


def _app_error_for_worker_error(
    exc: Exception, *, basket_unchanged: bool, run_id: str | None = None
) -> AppError:
    details: dict[str, object] = {"basket_unchanged": basket_unchanged}
    if run_id is not None:
        details["run_id"] = run_id
    if isinstance(exc, WorkerCapacityError):
        return AppError(
            "optimizer_capacity_exceeded",
            "All production optimizer worker or validation slots are occupied; retry shortly",
            status_code=503,
            details={"basket_unchanged": basket_unchanged},
        )
    if isinstance(exc, WorkerTimeoutError):
        return AppError(
            "optimizer_timeout",
            "The production optimizer did not finish and validate within its shared deadline",
            status_code=504,
            details=details,
        )
    raise exc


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
        "search_state": "incomplete",
        "feasibility_proven": False,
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
        "elapsed_seconds": metadata.elapsed_seconds,
        "screening_seconds": metadata.screening_seconds,
        "solve_seconds": metadata.solve_seconds,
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


def _saved_run_warnings(values: object) -> list[str]:
    # Historical runs mixed candidate-screening details into both warning lists.
    candidate_prefixes = (
        "stale_position_or_lot:",
        "gain_candidate_blocked_incomplete_tax_rates:",
        "sell_wash_sale_ineligible:",
        "buy_wash_sale_ineligible:",
        "fractional_remainder_not_executable:",
        "fractional_cleanup_unsupported:",
        "buy_exposure_incomplete:",
        "buy_sector_exposure_incomplete:",
        "buy_sector_exposure_not_configured:",
    )
    return [
        warning for warning in _unique_strings(values) if not warning.startswith(candidate_prefixes)
    ]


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


def _fresh_run(session: Session, run_id: str) -> OptimizerRun:
    run = session.scalar(
        select(OptimizerRun)
        .where(OptimizerRun.id == run_id)
        .execution_options(populate_existing=True)
    )
    if run is None:
        raise AppError("run_not_found", "Optimizer run was not found", status_code=404)
    return run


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
    group_ids: list[str]
    group_priorities: Mapping[str, TradeGroupPriority]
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
            settings = prepared.inputs.policy.settings
            legs = outcome.candidate.legs
            used = {
                "sell_tickers": sum(leg.side == "SELL" for leg in legs),
                "sell_lots": validation.evaluation.selected_lots_count,
                "total_orders": len(legs),
            }
            caps = {
                "sell_tickers": settings.max_sell_tickers_per_batch,
                "sell_lots": settings.max_sell_lots_per_batch,
                "total_orders": settings.max_total_orders_per_batch,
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
        "deadline_exceeded": "TIMEOUT",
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
) -> _CandidatePublicationPlan:
    candidate = outcome.candidate
    metadata = candidate.metadata
    legs: tuple[ConsolidatedLeg, ...] = candidate.legs
    old_universe, old_selected, _old_selected_lots = _existing_group_state(session, run)

    old_groups = session.scalars(
        select(RecommendationGroup)
        .where(RecommendationGroup.run_id == run.id)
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
    alias_keys = set(universe) | set(old_selected)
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

    prior_metrics = run.metrics if isinstance(run.metrics, dict) else {}
    basket_revision = int(prior_metrics.get("basket_revision", 0))
    metrics = _optimizer_metrics(prepared, outcome)

    priority_metrics = metrics.get("trade_group_priorities")
    if isinstance(priority_metrics, list):
        for priority in priority_metrics:
            if not isinstance(priority, dict):
                continue
            core_group_id = priority.get("core_group_id")
            if isinstance(core_group_id, str):
                priority["core_group_id"] = ownership_remap.get(core_group_id, core_group_id)
    metrics["basket_revision"] = basket_revision + 1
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
                selected_groups[key] for key in source_keys if key in selected_groups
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
        run, old_groups, old_groups_by_core, group_ids, sources_by_group
    )
    return _CandidatePublicationPlan(
        legs=legs,
        group_ids=group_ids,
        group_priorities=group_priorities,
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
) -> None:
    plan = _prepare_candidate_publication(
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
    group_priorities = plan.group_priorities
    rank_for_group = plan.rank_for_group
    active_group_ids = plan.active_group_ids
    universe = plan.universe
    selected_by_core = plan.selected_by_core
    lots_by_id = plan.lots_by_id
    validated_lot_effects = plan.validated_lot_effects
    metrics = plan.metrics
    persisted_group_ids = plan.persisted_group_ids
    wash_reviews_by_group = _group_wash_history_reviews(run, legs, outcome.validation)

    def exact_notional(leg: ConsolidatedLeg) -> Fraction:
        mark = planning_mark_fraction_from_inputs(prepared.inputs, leg.ticker)
        if mark is None:
            raise AppError(
                "optimizer_core_contract_error",
                "Optimizer owner-validated planning mark is missing for a recommendation leg",
                status_code=502,
            )
        return Fraction(leg.shares) * mark

    groups_by_core: dict[str, RecommendationGroup] = {}
    for core_group_id in group_ids:
        priority = group_priorities.get(core_group_id)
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
            sum((exact_notional(leg) for leg in group_sells), Fraction(0))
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
        rationale = priority.rationale if priority is not None else ()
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
                        sum((exact_notional(leg) for leg in exclusive_buys), Fraction(0))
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
        for leg in group_sells:
            security = prepared.inputs.security_for(leg.ticker)
            if security is not None:
                resolution = resolve_holding(prepared.inputs.policy.allocation, security.identity)
                if resolution.assignment is not None:
                    sleeve_key = resolution.assignment.sleeve_key
                    break
        group_id = persisted_group_ids[core_group_id]
        rationale_text = (
            " ".join(rationale).strip()
            or "Production optimizer recommendation; see the saved solver diagnostics."
        )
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


def _persist_initial_timeout(
    session: Session, prepared: PreparedOptimizerRun, *, correlation_id: str
) -> str:
    """Save a truthful timeout run without publishing partial recommendations."""
    with session.begin():
        run = _new_run(prepared)
        run.status = "TIMEOUT"
        run.metrics = {
            "engine": "production_optimizer",
            "optimizer_status": "deadline_exceeded",
            "timeout_message": "The production optimizer did not finish and validate within its shared deadline",
            DIAGNOSTICS_KEY: {
                "version": 1,
                "worker_status": "unavailable",
                "reason": "shared_deadline_timeout",
                "application_git_revision": _application_git_revision(),
                "solver_versions": None,
                "screening": None,
                "variants": None,
                "no_trade_objective": None,
                "final_objective": None,
                "final_minus_no_trade_exact": None,
                "final_capacity": None,
            },
            "basket_revision": 0,
            "selection_universe": {},
            "estimated_realized_st_usd": "0",
            "estimated_realized_lt_usd": "0",
            "lots_sold_count": 0,
            "positions_exited_count": 0,
            "orders_count": 0,
            "warnings": ["optimizer_timeout"],
        }
        run.warnings = ["optimizer_timeout"]
        session.add(run)
        _add_activity(
            session,
            "production_optimizer_run",
            correlation_id,
            {
                "run_id": run.id,
                "status": "deadline_exceeded",
                "input_fingerprint": prepared.input_fingerprint,
            },
        )
    return run.id


async def create_production_run(
    session: Session,
    request: OptimizerRunInput,
    supervisor: ProcessSupervisor,
    validation_executor: BoundedValidationExecutor,
    *,
    correlation_id: str,
) -> OptimizerRun:
    with session.begin():
        prepared = prepare_optimizer_run(session, request)
    with session.begin():
        _assert_etrade_optimizer_input_current(session, prepared)
        _assert_no_unclassified_current_holding(session)
    try:
        outcome = await run_validated_candidate(
            prepared.inputs,
            supervisor,
            validation_executor=validation_executor,
        )
        with session.begin():
            assert_optimizer_run_current(session, prepared, deadline=outcome.overall_deadline)
            run = _new_run(prepared)
            session.add(run)
            session.flush()
            _persist_candidate(session, run, prepared, outcome)
            _add_activity(
                session,
                "production_optimizer_run",
                correlation_id,
                {
                    "run_id": run.id,
                    "status": outcome.status,
                    "input_fingerprint": prepared.input_fingerprint,
                },
            )
    except WorkerCapacityError as exc:
        raise _app_error_for_worker_error(exc, basket_unchanged=True) from exc
    except WorkerTimeoutError as exc:
        timeout_run_id = _persist_initial_timeout(session, prepared, correlation_id=correlation_id)
        raise _app_error_for_worker_error(
            exc, basket_unchanged=True, run_id=timeout_run_id
        ) from exc
    return run


def _financial_inputs_for_saved_run(run: OptimizerRun) -> FinancialInputs:
    bundle = dict(run.frozen_input_bundle)
    bundle.pop("lot_quantity_authority", None)
    bundle.pop("batch_settings", None)
    bundle.pop("input_fingerprint", None)
    return financial_inputs_from_provenance(bundle, proposed_trade_date=run.proposed_trade_date)


def _run_state(session: Session, run_id: str) -> tuple[OptimizerRun, _RunState]:
    run = _fresh_run(session, run_id)

    if run.status not in {"COMPLETE", "INFEASIBLE"}:
        raise AppError(
            "optimizer_run_not_editable",
            "Only completed optimizer runs can be reviewed",
            status_code=409,
        )
    if run.frozen_input_bundle.get("lot_quantity_authority") != LOT_QUANTITY_AUTHORITY:
        raise AppError(
            "legacy_optimizer_run_requires_fresh_run",
            "This saved run uses legacy lot-availability semantics and cannot be re-solved. "
            "Create a fresh optimizer run to review the basket using remaining lot quantities.",
            status_code=409,
            details={"basket_unchanged": True, "requires_fresh_run": True},
        )
    if run.solver_version != OPTIMIZER_IMPLEMENTATION_VERSION:
        raise AppError(
            "legacy_optimizer_run_requires_fresh_run",
            "This saved run uses older recommendation quantity rules and cannot be re-solved. "
            "Create a fresh optimizer run to review the basket under current rules.",
            status_code=409,
            details={"basket_unchanged": True, "requires_fresh_run": True},
        )
    raw_settings = run.batch_settings if isinstance(run.batch_settings, dict) else {}
    limits = {key: raw_settings.get(key) for key in _BATCH_LIMIT_KEYS}
    request = OptimizerRunInput(
        proposed_trade_date=run.proposed_trade_date,
        **limits,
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
    saved_inputs: FinancialInputs | None = None
    if (
        current_account is not None
        and current_account.source.upper() == "ETRADE"
        and isinstance(run.frozen_input_bundle.get("account"), Mapping)
        and str(run.frozen_input_bundle["account"].get("source", "")).upper() == "ETRADE"
    ):
        try:
            saved_inputs = _financial_inputs_for_saved_run(run)
        except (TypeError, ValueError) as exc:
            if run.frozen_input_bundle.get("pricing_mode") in {
                ETRADE_CANDIDATE_QUOTES_MODE,
                ETRADE_SYNC_CANDIDATE_QUOTES_MODE,
            }:
                raise AppError(
                    "stale_run_source",
                    "The saved E*TRADE quote provenance is unavailable",
                    status_code=409,
                    details={"basket_unchanged": True},
                ) from exc
    try:
        if current_account is not None and current_account.source.upper() == "ETRADE":
            prepared = prepare_optimizer_run(
                session,
                request,
                proposed_trade_date=run.proposed_trade_date,
                batch_limits=raw_settings,
                frozen_quotes=(
                    saved_inputs.quotes
                    if saved_inputs is not None
                    and not saved_inputs.uses_etrade_sync_candidate_quotes
                    else None
                ),
                pricing_mode=(
                    saved_inputs.pricing_mode
                    if saved_inputs is not None
                    and not saved_inputs.uses_etrade_sync_candidate_quotes
                    else None
                ),
                quote_read_at=saved_inputs.quote_read_at if saved_inputs is not None else None,
                source_checksum_override=(
                    saved_inputs.source_checksum if saved_inputs is not None else None
                ),
                allow_unquoted_candidates=(
                    saved_inputs is None or not saved_inputs.uses_etrade_candidate_marks
                ),
            )
        else:
            prepared = prepare_optimizer_run(
                session,
                request,
                proposed_trade_date=run.proposed_trade_date,
                batch_limits=raw_settings,
            )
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
        raise AppError(
            "stale_optimizer_input",
            "The saved optimizer run no longer matches current account or policy inputs",
            status_code=409,
            details={"basket_unchanged": True},
        )
    # Current inputs authorize the edit; the saved inputs supply the re-solve evidence.
    try:
        saved_inputs = saved_inputs or _financial_inputs_for_saved_run(run)
    except (TypeError, ValueError) as exc:
        raise AppError(
            "stale_run_source",
            "The saved optimizer inputs are unavailable; create a fresh optimizer run",
            status_code=409,
            details={"basket_unchanged": True, "requires_fresh_run": True},
        ) from exc
    prepared = replace(prepared, inputs=saved_inputs)
    universe, _selected_by_core, current_selected_lots = _existing_group_state(session, run)
    metrics = run.metrics if isinstance(run.metrics, dict) else {}
    state = _RunState(
        run_id=run.id,
        input_fingerprint=run.input_fingerprint or "",
        source_generation=run.source_generation,
        basket_revision=int(metrics.get("basket_revision", 0)),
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
    return run, state


def _assert_same_run_state(session: Session, state: _RunState) -> None:
    revision = func.coalesce(func.json_extract(OptimizerRun.metrics, "$.basket_revision"), 0)
    result = cast(
        CursorResult[Any],
        session.execute(
            update(OptimizerRun)
            .where(
                OptimizerRun.id == state.run_id,
                OptimizerRun.input_fingerprint == state.input_fingerprint,
                OptimizerRun.source_generation == state.source_generation,
                revision == state.basket_revision,
            )
            .values(input_fingerprint=OptimizerRun.input_fingerprint)
            .execution_options(synchronize_session=False)
        ),
    )
    if result.rowcount != 1:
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


async def _recompute_real_basket(
    session: Session,
    run_id: str,
    state: _RunState,
    selected_lot_ids: tuple[str, ...],
    selected_groups: Mapping[str, bool],
    supervisor: ProcessSupervisor,
    validation_executor: BoundedValidationExecutor,
    *,
    correlation_id: str,
    event_type: str,
    event_details: dict[str, object],
) -> OptimizerRun:
    with session.begin():
        assert_optimizer_run_current(session, state.prepared)
    try:
        outcome = await run_validated_candidate(
            state.prepared.inputs,
            supervisor,
            sell_lot_ids=selected_lot_ids,
            validation_executor=validation_executor,
        )
    except (WorkerCapacityError, WorkerTimeoutError) as exc:
        raise _app_error_for_worker_error(exc, basket_unchanged=True) from exc
    if outcome.status not in {"ready", "no_trade"}:
        candidate_metadata = outcome.candidate.metadata
        warnings = list(candidate_metadata.warnings)
        if outcome.status == "search_incomplete":
            warnings.append("search_incomplete_no_feasibility_claim")
        details: dict[str, object] = {
            "optimizer_status": outcome.status,
            "warnings": warnings,
            "basket_unchanged": True,
        }
        if outcome.status == "search_incomplete":
            details["search_evidence"] = _search_evidence(candidate_metadata)
        raise AppError(
            "optimizer_subset_rejected",
            "The requested subset could not produce an independently validated recommendation; the saved basket is unchanged",
            status_code=422 if outcome.status != "deadline_exceeded" else 504,
            details=details,
        )
    selection_errors = _sell_lot_selection_errors(state.prepared, outcome, selected_lot_ids)
    if selection_errors is not None:
        raise AppError(
            "optimizer_subset_rejected",
            "The optimizer result did not exactly satisfy the selected SELL-lot set; the saved basket is unchanged",
            status_code=422,
            details={
                "optimizer_status": outcome.status,
                **selection_errors,
                "basket_unchanged": True,
            },
        )
    with session.begin():
        run = _fresh_run(session, run_id)
        _assert_same_run_state(session, state)
        try:
            assert_optimizer_run_current(session, state.prepared, deadline=outcome.overall_deadline)
        except WorkerTimeoutError as exc:
            raise _app_error_for_worker_error(exc, basket_unchanged=True) from exc
        _persist_candidate(
            session,
            run,
            state.prepared,
            outcome,
            selected_groups=selected_groups,
        )
        details = {
            "run_id": run.id,
            "selected_sell_lot_ids": list(selected_lot_ids),
            **event_details,
        }
        _add_activity(session, event_type, correlation_id, details)
    return run


async def apply_real_selection(
    session: Session,
    run_id: str,
    request: OptimizerSelectionInput,
    supervisor: ProcessSupervisor,
    validation_executor: BoundedValidationExecutor,
    *,
    correlation_id: str,
) -> OptimizerRun:
    with session.begin():
        _run, state = _run_state(session, run_id)
        selected_lots, selected_groups = _selection_payload_lots(state, request)
    return await _recompute_real_basket(
        session,
        run_id,
        state,
        selected_lots,
        selected_groups,
        supervisor,
        validation_executor,
        correlation_id=correlation_id,
        event_type="production_recommendation_selection",
        event_details={"selected_group_ids": list(request.selected_group_ids)},
    )


def _group_warnings(group: RecommendationGroup) -> list[str]:
    return _unique_strings(group.impact.get("warnings") if isinstance(group.impact, dict) else None)


def real_run_summary(run: OptimizerRun, session: Session) -> dict[str, object]:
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
        "deadline_exceeded": "timeout",
        "configuration_required": "failed",
    }.get(optimizer_status, run.status.lower())
    return {
        "run_id": run.id,
        "status": status,
        "policy_revision_id": run.policy_revision_id,
        "source_generation": run.source_generation,
        "as_of": run.as_of,
        "solver_version": run.solver_version or "unknown",
        "proposed_trade_date": run.proposed_trade_date,
        "actionable": False,
        "input_fingerprint": run.input_fingerprint,
        "source_checksum": run.frozen_input_bundle.get("source_checksum"),
        "batch_settings": run.batch_settings or {},
        "estimated_realized_st_usd": str(metrics.get("estimated_realized_st_usd", "0")),
        "estimated_realized_lt_usd": str(metrics.get("estimated_realized_lt_usd", "0")),
        "estimated_tax_benefit_usd": str(estimated_tax) if estimated_tax is not None else None,
        "estimated_tax_benefit_status": tax_status,
        "lots_sold_count": int(metrics.get("lots_sold_count", 0)),
        "positions_exited_count": int(metrics.get("positions_exited_count", 0)),
        "orders_count": int(metrics.get("orders_count", 0)),
        "cash_before_usd": metrics.get("cash_before_usd"),
        "cash_after_usd": metrics.get("cash_after_usd"),
        "portfolio_effects": metrics.get("portfolio_effects"),
        "constraints_satisfied": metrics.get("constraints_satisfied"),
        "no_trade_reason": metrics.get("no_trade_reason"),
        "warnings": _saved_run_warnings(run.warnings),
        "tax_profile_configured": bool(metrics.get("tax_profile_configured", False)),
        "optimizer_metrics": {
            key: _saved_run_warnings(value) if key == "warnings" else value
            for key, value in metrics.items()
            if key != DIAGNOSTICS_KEY
        },
        "frozen_display_context": _run_display_context(run),
    }


def real_run_recommendations(session: Session, run: OptimizerRun) -> dict[str, object]:
    response = real_run_summary(run, session)
    frozen_inputs: FinancialInputs | None = None
    account_provenance = run.frozen_input_bundle.get("account")
    if (
        isinstance(account_provenance, Mapping)
        and str(account_provenance.get("source", "")).upper() == "ETRADE"
        and (
            not run.frozen_input_bundle.get("quotes")
            or run.frozen_input_bundle.get("pricing_mode")
            in {ETRADE_CANDIDATE_QUOTES_MODE, ETRADE_SYNC_CANDIDATE_QUOTES_MODE}
        )
    ):
        with contextlib.suppress(TypeError, ValueError):
            frozen_inputs = _financial_inputs_for_saved_run(run)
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
                    key: group.impact.get(key)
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
        if frozen_inputs is not None:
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
