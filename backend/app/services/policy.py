from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal, TypedDict
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import (
    CurrentPosition,
    PolicyAllowedSecurity,
    PolicyRevision,
    PolicySleeve,
    Security,
)
from app.domain.allocation import (
    AllocationPolicy,
    AllocationSleeve,
    AllowedSecurity,
    SecurityIdentity,
    resolve_holding,
    resolve_transition_destination,
)
from app.domain.decimal_math import exact_sum
from app.schemas import PolicyDraftInput, PolicySettingsInput, SleeveInput
from app.services.errors import AppError

ONE_HUNDRED = Decimal(100)

PolicyValidationSection = Literal[
    "sleeves",
    "allowed_securities",
    "settings",
    "sector_drift",
]


class PolicyValidationError(TypedDict):
    code: str
    message: str
    section: PolicyValidationSection
    field: str
    sleeve_key: str | None
    ticker: str | None


@dataclass(frozen=True, slots=True)
class _SleeveState:
    sleeve_key: str
    display_name: str
    sort_order: int
    parent_sleeve_key: str | None
    target_pct: Decimal
    drift_band_pp: Decimal
    is_direct_index_container: bool
    is_direct_index_sleeve: bool
    is_transition_destination: bool
    is_cash_sleeve: bool
    enabled: bool


@dataclass(frozen=True, slots=True)
class _AllowedState:
    ticker: str
    sleeve_key: str
    sub_sleeve_key: str | None
    priority: int
    enabled: bool


_CANONICAL_POLICY_DEFAULTS = PolicySettingsInput(
    short_term_tax_rate=None,
    long_term_tax_rate=None,
    st_loss_carryforward_usd=Decimal(0),
    lt_loss_carryforward_usd=Decimal(0),
    ytd_realized_st_usd=Decimal(0),
    ytd_realized_lt_usd=Decimal(0),
    target_retained_net_loss_usd=Decimal("3000.00"),
    ordinary_income_deduction_limit_usd=Decimal("3000.00"),
    carryforward_loss_discount_factor=Decimal("0.50"),
    min_tlh_loss_pct=Decimal("3.0"),
    min_tlh_loss_usd=Decimal("100.00"),
    gain_budget_usd=Decimal(0),
    max_incremental_tax_cost_usd=None,
    st_gain_limit_usd=None,
    lt_gain_limit_usd=None,
    max_sell_tickers_per_batch=10,
    max_sell_lots_per_batch=20,
    max_total_orders_per_batch=12,
    max_batch_turnover_pct=Decimal("5.0"),
    max_sector_drift_pp=None,
    objective_band_weight=Decimal("1.0"),
    objective_allocation_weight=Decimal("1.0"),
    objective_tax_weight=Decimal("1.0"),
    objective_cleanup_weight=Decimal("1.0"),
)

_NONNEGATIVE_SETTING_FIELDS = (
    "st_loss_carryforward_usd",
    "lt_loss_carryforward_usd",
    "target_retained_net_loss_usd",
    "ordinary_income_deduction_limit_usd",
    "gain_budget_usd",
    "max_incremental_tax_cost_usd",
    "st_gain_limit_usd",
    "lt_gain_limit_usd",
)

_BATCH_LIMIT_FIELDS = (
    "max_sell_tickers_per_batch",
    "max_sell_lots_per_batch",
    "max_total_orders_per_batch",
)

_OBJECTIVE_WEIGHT_FIELDS = (
    "objective_band_weight",
    "objective_allocation_weight",
    "objective_tax_weight",
    "objective_cleanup_weight",
)

_TRANSITION_DESTINATION_MESSAGES = {
    "multiple_transition_destinations": "Only one enabled transition destination sleeve is allowed",
    "transition_destination_requires_unique_direct_index_container": (
        "An enabled transition destination requires exactly one enabled direct-indexing container"
    ),
    "transition_destination_has_invalid_container_ancestry": (
        "The direct-indexing container must have valid enabled ancestry"
    ),
    "transition_destination_outside_direct_index_container": (
        "The transition destination must be a strict descendant of the direct-indexing container"
    ),
    "transition_destination_overlaps_direct_index_branch": (
        "The transition destination cannot overlap the legacy direct-indexing branch"
    ),
}


def _policy_error(
    *,
    code: str,
    message: str,
    section: PolicyValidationSection,
    field: str,
    sleeve_key: str | None = None,
    ticker: str | None = None,
) -> PolicyValidationError:
    return {
        "code": code,
        "message": message,
        "section": section,
        "field": field,
        "sleeve_key": sleeve_key,
        "ticker": ticker,
    }


def _format_policy_settings(source: PolicyRevision | PolicySettingsInput) -> dict[str, object]:
    result: dict[str, object] = {}
    for name in PolicySettingsInput.model_fields:
        value = getattr(source, name)
        if isinstance(value, Decimal):
            result[name] = str(value)
        elif isinstance(value, date):
            result[name] = value.isoformat()
        else:
            result[name] = value
    return result


def canonical_policy_defaults() -> dict[str, object]:
    """Return canonical backend policy defaults serialized for PolicyDefaultsResponse."""
    return {"settings": _format_policy_settings(_CANONICAL_POLICY_DEFAULTS)}


def _load_portfolio_security_context(
    session: Session,
) -> tuple[dict[str, SecurityIdentity], list[SecurityIdentity]]:
    all_securities = session.scalars(select(Security)).all()
    by_id: dict[int, SecurityIdentity] = {}
    by_ticker: dict[str, SecurityIdentity] = {}
    for security in all_securities:
        identity = SecurityIdentity(
            security.ticker, security.asset_type, security.is_completion_etf
        )
        by_id[security.id] = identity
        by_ticker[security.ticker.upper()] = identity

    positions = session.scalars(select(CurrentPosition).order_by(CurrentPosition.id)).all()
    held_securities = [
        by_id[position.security_id] for position in positions if position.security_id in by_id
    ]
    return by_ticker, held_securities


def _validate_structural_sleeves(
    sleeves: Sequence[_SleeveState],
) -> tuple[list[PolicyValidationError], dict[str, _SleeveState], list[_SleeveState]]:
    errors: list[PolicyValidationError] = []
    seen_keys: set[str] = set()
    reported_duplicates: set[str] = set()
    sleeves_by_key: dict[str, _SleeveState] = {}

    for sleeve in sleeves:
        if sleeve.sleeve_key in seen_keys:
            if sleeve.sleeve_key not in reported_duplicates:
                reported_duplicates.add(sleeve.sleeve_key)
                errors.append(
                    _policy_error(
                        code="duplicate_sleeve",
                        message="Sleeve keys must be unique",
                        section="sleeves",
                        field="sleeve_key",
                        sleeve_key=sleeve.sleeve_key,
                    )
                )
        else:
            seen_keys.add(sleeve.sleeve_key)
            sleeves_by_key[sleeve.sleeve_key] = sleeve

    unique_sleeves = sorted(sleeves_by_key.values(), key=lambda s: (s.sort_order, s.sleeve_key))
    eligible_for_cycle_check: list[_SleeveState] = []
    for sleeve in unique_sleeves:
        if sleeve.parent_sleeve_key == sleeve.sleeve_key:
            errors.append(
                _policy_error(
                    code="invalid_sleeve_tree",
                    message="A sleeve cannot be its own parent",
                    section="sleeves",
                    field="parent_sleeve_key",
                    sleeve_key=sleeve.sleeve_key,
                )
            )
        elif (
            sleeve.parent_sleeve_key is not None and sleeve.parent_sleeve_key not in sleeves_by_key
        ):
            errors.append(
                _policy_error(
                    code="invalid_sleeve_tree",
                    message="Every nested sleeve must reference a sleeve in this draft",
                    section="sleeves",
                    field="parent_sleeve_key",
                    sleeve_key=sleeve.sleeve_key,
                )
            )
        else:
            eligible_for_cycle_check.append(sleeve)

    pending = list(eligible_for_cycle_check)
    inserted_keys: set[str] = set()
    while pending:
        ready = [
            sleeve
            for sleeve in pending
            if sleeve.parent_sleeve_key is None or sleeve.parent_sleeve_key in inserted_keys
        ]
        if not ready:
            pending_by_key = {sleeve.sleeve_key: sleeve for sleeve in pending}
            for sleeve in pending:
                visited: set[str] = set()
                current: str | None = sleeve.sleeve_key
                on_cycle = False
                while current is not None and current in pending_by_key:
                    if current in visited:
                        on_cycle = current == sleeve.sleeve_key
                        break
                    visited.add(current)
                    current = pending_by_key[current].parent_sleeve_key
                if on_cycle:
                    errors.append(
                        _policy_error(
                            code="invalid_sleeve_tree",
                            message="Sleeve hierarchy cannot contain a cycle",
                            section="sleeves",
                            field="parent_sleeve_key",
                            sleeve_key=sleeve.sleeve_key,
                        )
                    )
            break
        inserted_keys.update(sleeve.sleeve_key for sleeve in ready)
        pending = [sleeve for sleeve in pending if sleeve not in ready]

    return errors, sleeves_by_key, unique_sleeves


def _validate_duplicate_allowed(
    allowed_securities: Sequence[_AllowedState],
) -> list[PolicyValidationError]:
    errors: list[PolicyValidationError] = []
    seen_allowed: set[tuple[str, str, str]] = set()
    for item in allowed_securities:
        key = (item.sleeve_key, item.sub_sleeve_key or "", item.ticker)
        if key in seen_allowed:
            errors.append(
                _policy_error(
                    code="duplicate_allowed_security",
                    message="ETF candidate entries must be unique per sleeve and ticker",
                    section="allowed_securities",
                    field="ticker",
                    sleeve_key=item.sleeve_key,
                    ticker=item.ticker,
                )
            )
        else:
            seen_allowed.add(key)
    return errors


def _validate_structural_allowed(
    *,
    allowed_securities: Sequence[_AllowedState],
    sleeves_by_key: Mapping[str, _SleeveState],
    enabled_targets: set[str],
    securities_by_ticker: Mapping[str, SecurityIdentity],
) -> list[PolicyValidationError]:
    errors: list[PolicyValidationError] = []
    for item in allowed_securities:
        if item.sleeve_key not in enabled_targets:
            errors.append(
                _policy_error(
                    code="invalid_allowed_security",
                    message="Allowed ETFs must reference enabled draft sleeves",
                    section="allowed_securities",
                    field="sleeve_key",
                    sleeve_key=item.sleeve_key,
                    ticker=item.ticker,
                )
            )
        elif item.sub_sleeve_key and item.sub_sleeve_key not in enabled_targets:
            errors.append(
                _policy_error(
                    code="invalid_allowed_security",
                    message="Allowed ETFs must reference enabled draft sleeves",
                    section="allowed_securities",
                    field="sub_sleeve_key",
                    sleeve_key=item.sleeve_key,
                    ticker=item.ticker,
                )
            )
        elif item.sub_sleeve_key:
            sub_sleeve = sleeves_by_key.get(item.sub_sleeve_key)
            if sub_sleeve is not None and sub_sleeve.parent_sleeve_key != item.sleeve_key:
                errors.append(
                    _policy_error(
                        code="invalid_allowed_security",
                        message="An ETF sub-sleeve must be a direct child of its assigned sleeve",
                        section="allowed_securities",
                        field="sub_sleeve_key",
                        sleeve_key=item.sleeve_key,
                        ticker=item.ticker,
                    )
                )
        security = securities_by_ticker.get(item.ticker.upper())
        if security is not None and security.asset_type != "ETF":
            errors.append(
                _policy_error(
                    code="invalid_allowed_security",
                    message="Allowed replacement candidates must be ETFs",
                    section="allowed_securities",
                    field="ticker",
                    sleeve_key=item.sleeve_key,
                    ticker=item.ticker,
                )
            )

    return errors


def _validate_activation_sleeves(
    unique_sleeves: Sequence[_SleeveState],
    sleeves_by_key: Mapping[str, _SleeveState],
) -> list[PolicyValidationError]:
    errors: list[PolicyValidationError] = []
    enabled = [s for s in unique_sleeves if s.enabled]
    top = [s for s in enabled if s.parent_sleeve_key is None]
    if not top:
        errors.append(
            _policy_error(
                code="missing_top_level_sleeves",
                message="At least one enabled top-level sleeve is required",
                section="sleeves",
                field="sleeves",
            )
        )
    elif (
        all(s.target_pct.is_finite() for s in top)
        and exact_sum(s.target_pct for s in top) != ONE_HUNDRED
    ):
        errors.append(
            _policy_error(
                code="top_level_target_sum",
                message="Enabled top-level targets must sum exactly to 100%",
                section="sleeves",
                field="target_pct",
            )
        )

    for parent in enabled:
        children = [s for s in enabled if s.parent_sleeve_key == parent.sleeve_key]
        if (
            children
            and all(s.target_pct.is_finite() for s in children)
            and exact_sum(s.target_pct for s in children) != ONE_HUNDRED
        ):
            errors.append(
                _policy_error(
                    code="nested_target_sum",
                    message=f"Enabled child targets of '{parent.sleeve_key}' must sum exactly to 100%",
                    section="sleeves",
                    field="target_pct",
                    sleeve_key=parent.sleeve_key,
                )
            )

    for sleeve in enabled:
        if not sleeve.target_pct.is_finite() or sleeve.target_pct < 0:
            errors.append(
                _policy_error(
                    code="negative_sleeve_value",
                    message=f"Sleeve '{sleeve.sleeve_key}' has a negative target",
                    section="sleeves",
                    field="target_pct",
                    sleeve_key=sleeve.sleeve_key,
                )
            )
        if not sleeve.drift_band_pp.is_finite() or sleeve.drift_band_pp < 0:
            errors.append(
                _policy_error(
                    code="negative_sleeve_value",
                    message=f"Sleeve '{sleeve.sleeve_key}' has a negative drift band",
                    section="sleeves",
                    field="drift_band_pp",
                    sleeve_key=sleeve.sleeve_key,
                )
            )
        parent = sleeves_by_key.get(sleeve.parent_sleeve_key or "")
        if sleeve.parent_sleeve_key and parent is not None and not parent.enabled:
            errors.append(
                _policy_error(
                    code="disabled_parent",
                    message=f"Enabled sleeve '{sleeve.sleeve_key}' has no enabled parent",
                    section="sleeves",
                    field="parent_sleeve_key",
                    sleeve_key=sleeve.sleeve_key,
                )
            )

    return errors


def _validate_activation_settings(
    settings: PolicyRevision | PolicySettingsInput,
) -> list[PolicyValidationError]:
    errors: list[PolicyValidationError] = []
    try:
        st_rate = settings.short_term_tax_rate
        lt_rate = settings.long_term_tax_rate
        if st_rate is not None and (not st_rate.is_finite() or st_rate < 0 or st_rate > 1):
            errors.append(
                _policy_error(
                    code="invalid_tax_rate",
                    message="Short-term tax rate must be between 0 and 1",
                    section="settings",
                    field="short_term_tax_rate",
                )
            )
        if lt_rate is not None and (not lt_rate.is_finite() or lt_rate < 0 or lt_rate > 1):
            errors.append(
                _policy_error(
                    code="invalid_tax_rate",
                    message="Long-term tax rate must be between 0 and 1",
                    section="settings",
                    field="long_term_tax_rate",
                )
            )
        if (
            st_rate is not None
            and lt_rate is not None
            and st_rate.is_finite()
            and lt_rate.is_finite()
            and st_rate < lt_rate
        ):
            errors.append(
                _policy_error(
                    code="invalid_tax_rate_order",
                    message="Short-term tax rate must be at least the long-term rate",
                    section="settings",
                    field="short_term_tax_rate",
                )
            )

        for field_name in _NONNEGATIVE_SETTING_FIELDS:
            value = getattr(settings, field_name)
            if value is not None and (not value.is_finite() or value < 0):
                errors.append(
                    _policy_error(
                        code="invalid_nonnegative_setting",
                        message=f"{field_name} must be finite and nonnegative",
                        section="settings",
                        field=field_name,
                    )
                )

        for field_name in ("ytd_realized_st_usd", "ytd_realized_lt_usd"):
            value = getattr(settings, field_name)
            if not value.is_finite():
                errors.append(
                    _policy_error(
                        code="invalid_policy_settings",
                        message=f"{field_name} must be finite",
                        section="settings",
                        field=field_name,
                    )
                )

        factor = settings.carryforward_loss_discount_factor
        if not factor.is_finite() or not Decimal(0) <= factor <= Decimal(1):
            errors.append(
                _policy_error(
                    code="invalid_discount_factor",
                    message="Carryforward discount factor must be between 0 and 1",
                    section="settings",
                    field="carryforward_loss_discount_factor",
                )
            )

        min_tlh_pct = settings.min_tlh_loss_pct
        if not min_tlh_pct.is_finite() or not Decimal(0) <= min_tlh_pct <= ONE_HUNDRED:
            errors.append(
                _policy_error(
                    code="invalid_min_tlh_loss_pct",
                    message="Minimum TLH loss percent must be finite and between 0 and 100",
                    section="settings",
                    field="min_tlh_loss_pct",
                )
            )

        min_tlh_usd = settings.min_tlh_loss_usd
        if not min_tlh_usd.is_finite() or min_tlh_usd < 0:
            errors.append(
                _policy_error(
                    code="invalid_min_tlh_loss_usd",
                    message="Minimum TLH loss USD must be finite and nonnegative",
                    section="settings",
                    field="min_tlh_loss_usd",
                )
            )

        max_sector_drift = settings.max_sector_drift_pp
        if max_sector_drift is not None and (
            not max_sector_drift.is_finite() or not Decimal(0) <= max_sector_drift <= ONE_HUNDRED
        ):
            errors.append(
                _policy_error(
                    code="invalid_max_sector_drift_pp",
                    message="Maximum sector drift percentage points must be finite and between 0 and 100",
                    section="sector_drift",
                    field="max_sector_drift_pp",
                )
            )

        turnover = settings.max_batch_turnover_pct
        if not turnover.is_finite() or not Decimal(0) <= turnover <= ONE_HUNDRED:
            errors.append(
                _policy_error(
                    code="invalid_turnover",
                    message="Batch turnover percent must be between 0 and 100",
                    section="settings",
                    field="max_batch_turnover_pct",
                )
            )

        for key in _BATCH_LIMIT_FIELDS:
            if getattr(settings, key) <= 0:
                errors.append(
                    _policy_error(
                        code="invalid_batch_limit",
                        message=f"{key} must be positive",
                        section="settings",
                        field=key,
                    )
                )
    except ArithmeticError, ValueError, TypeError:
        errors.append(
            _policy_error(
                code="invalid_policy_settings",
                message="Policy settings are malformed",
                section="settings",
                field="settings",
            )
        )

    return errors


def _validate_objective_weights(
    settings: PolicyRevision | PolicySettingsInput,
) -> tuple[list[PolicyValidationError], list[PolicyValidationError]]:
    weight_errors: list[PolicyValidationError] = []
    sum_errors: list[PolicyValidationError] = []
    try:
        valid_weights: list[Decimal] = []
        for weight_field in _OBJECTIVE_WEIGHT_FIELDS:
            weight = getattr(settings, weight_field)
            if not weight.is_finite() or weight < 0:
                weight_errors.append(
                    _policy_error(
                        code="invalid_objective_weight",
                        message="Core objective weights must be finite and nonnegative",
                        section="settings",
                        field=weight_field,
                    )
                )
            else:
                valid_weights.append(weight)
        if not weight_errors and exact_sum(valid_weights) <= 0:
            sum_errors.append(
                _policy_error(
                    code="invalid_objective_weight_sum",
                    message="At least one core objective weight must be positive",
                    section="settings",
                    field="objective_weights",
                )
            )
    except ArithmeticError, ValueError, TypeError:
        sum_errors.append(
            _policy_error(
                code="invalid_policy_settings",
                message="Policy settings are malformed",
                section="settings",
                field="settings",
            )
        )
    return weight_errors, sum_errors


def _validate_activation_resolution(
    *,
    unique_sleeves: Sequence[_SleeveState],
    allowed_securities: Sequence[_AllowedState],
    held_securities: Sequence[SecurityIdentity],
) -> list[PolicyValidationError]:
    errors: list[PolicyValidationError] = []
    enabled = [s for s in unique_sleeves if s.enabled]
    if sum(1 for s in enabled if s.is_direct_index_container) > 1:
        errors.append(
            _policy_error(
                code="multiple_direct_index_containers",
                message="Only one enabled direct-indexing container is allowed",
                section="sleeves",
                field="role",
            )
        )
    if sum(1 for s in enabled if s.is_cash_sleeve) > 1:
        errors.append(
            _policy_error(
                code="multiple_cash_sleeves",
                message="Only one enabled cash sleeve is allowed",
                section="sleeves",
                field="role",
            )
        )

    allocation = AllocationPolicy(
        sleeves=tuple(
            AllocationSleeve(
                key=s.sleeve_key,
                parent_key=s.parent_sleeve_key,
                enabled=s.enabled,
                direct_index_container=s.is_direct_index_container,
                direct_index_sleeve=s.is_direct_index_sleeve,
                transition_destination=s.is_transition_destination,
                cash_sleeve=s.is_cash_sleeve,
                display_name=s.display_name,
                sort_order=s.sort_order,
                target_pct=s.target_pct,
                drift_band_pp=s.drift_band_pp,
            )
            for s in unique_sleeves
        ),
        allowed_securities=tuple(
            AllowedSecurity(
                ticker=a.ticker,
                sleeve_key=a.sleeve_key,
                sub_sleeve_key=a.sub_sleeve_key or None,
                priority=a.priority,
                enabled=a.enabled,
            )
            for a in allowed_securities
        ),
    )

    destination_resolution = resolve_transition_destination(allocation)
    if destination_resolution.reason is not None:
        errors.append(
            _policy_error(
                code=destination_resolution.reason,
                message=_TRANSITION_DESTINATION_MESSAGES[destination_resolution.reason],
                section="sleeves",
                field="role",
                sleeve_key=(
                    destination_resolution.destination.key
                    if destination_resolution.destination is not None
                    else None
                ),
            )
        )

    for identity in held_securities:
        resolution = resolve_holding(allocation, identity)
        if resolution.assignment is None:
            errors.append(
                _policy_error(
                    code="unassigned_holding",
                    message=(
                        f"Held security '{identity.ticker}' has no enabled policy sleeve "
                        f"({resolution.reason})"
                    ),
                    section="allowed_securities",
                    field="allowed_securities",
                    ticker=identity.ticker,
                )
            )

    return errors


def _validate_policy_state(
    *,
    settings: PolicyRevision | PolicySettingsInput,
    sleeves: Sequence[_SleeveState],
    allowed_securities: Sequence[_AllowedState],
    securities_by_ticker: Mapping[str, SecurityIdentity],
    held_securities: Sequence[SecurityIdentity],
    source_missing: bool = False,
) -> tuple[list[PolicyValidationError], list[PolicyValidationError]]:
    """Pure in-memory policy validator shared by validate, draft save, and activation."""
    structural_errors: list[PolicyValidationError] = []
    if source_missing:
        structural_errors.append(
            _policy_error(
                code="policy_revision_not_found",
                message="Source policy revision was not found",
                section="sleeves",
                field="source_revision_id",
            )
        )

    sleeve_errors, sleeves_by_key, unique_sleeves = _validate_structural_sleeves(sleeves)
    structural_errors.extend(sleeve_errors)
    structural_errors.extend(_validate_duplicate_allowed(allowed_securities))

    enabled_targets = {s.sleeve_key for s in unique_sleeves if s.enabled}
    objective_weight_errors, objective_sum_errors = _validate_objective_weights(settings)
    structural_errors.extend(
        _validate_structural_allowed(
            allowed_securities=allowed_securities,
            sleeves_by_key=sleeves_by_key,
            enabled_targets=enabled_targets,
            securities_by_ticker=securities_by_ticker,
        )
    )
    structural_errors.extend(objective_weight_errors)

    activation_errors: list[PolicyValidationError] = []
    activation_errors.extend(_validate_activation_sleeves(unique_sleeves, sleeves_by_key))
    activation_errors.extend(_validate_activation_settings(settings))
    activation_errors.extend(objective_sum_errors)
    activation_errors.extend(
        _validate_activation_resolution(
            unique_sleeves=unique_sleeves,
            allowed_securities=allowed_securities,
            held_securities=held_securities,
        )
    )
    return structural_errors, activation_errors


def _draft_states(
    payload: PolicyDraftInput,
) -> tuple[list[_SleeveState], list[_AllowedState]]:
    sleeves = [
        _SleeveState(
            sleeve_key=item.sleeve_key,
            display_name=item.display_name,
            sort_order=item.sort_order,
            parent_sleeve_key=item.parent_sleeve_key,
            target_pct=item.target_pct,
            drift_band_pp=item.drift_band_pp,
            is_direct_index_container=item.is_direct_index_container,
            is_direct_index_sleeve=item.is_direct_index_sleeve,
            is_transition_destination=item.is_transition_destination,
            is_cash_sleeve=item.is_cash_sleeve,
            enabled=item.enabled,
        )
        for item in payload.sleeves
    ]
    allowed = [
        _AllowedState(
            ticker=item.ticker,
            sleeve_key=item.sleeve_key,
            sub_sleeve_key=item.sub_sleeve_key,
            priority=item.priority,
            enabled=item.enabled,
        )
        for item in payload.allowed_securities
    ]
    return sleeves, allowed


def _resolve_source_revision(
    session: Session, source_revision_id: str | None
) -> PolicyRevision | None:
    if source_revision_id:
        return session.get(PolicyRevision, source_revision_id)
    return session.scalar(
        select(PolicyRevision)
        .where(PolicyRevision.status == "ACTIVE")
        .order_by(PolicyRevision.revision_number.desc())
    )


def validate_policy_draft(
    session: Session, payload: PolicyDraftInput
) -> list[PolicyValidationError]:
    """Validate an unsaved PolicyDraftInput purely in memory with zero database writes."""
    source = _resolve_source_revision(session, payload.source_revision_id)
    source_missing = bool(payload.source_revision_id and source is None)
    securities_by_ticker, held_securities = _load_portfolio_security_context(session)
    sleeves, allowed = _draft_states(payload)
    structural_errors, activation_errors = _validate_policy_state(
        settings=payload.settings,
        sleeves=sleeves,
        allowed_securities=allowed,
        securities_by_ticker=securities_by_ticker,
        held_securities=held_securities,
        source_missing=source_missing,
    )
    return structural_errors + activation_errors


def _order_sleeves_for_persistence(sleeves: Sequence[SleeveInput]) -> list[SleeveInput]:
    ordered: list[SleeveInput] = []
    pending = list(sleeves)
    inserted_keys: set[str] = set()
    while pending:
        ready = [
            sleeve
            for sleeve in pending
            if sleeve.parent_sleeve_key is None or sleeve.parent_sleeve_key in inserted_keys
        ]
        if not ready:
            raise AppError(
                "invalid_sleeve_tree", "Sleeve hierarchy cannot contain a cycle", status_code=422
            )
        ordered.extend(ready)
        inserted_keys.update(sleeve.sleeve_key for sleeve in ready)
        pending = [sleeve for sleeve in pending if sleeve not in ready]
    return ordered


def create_policy_draft(session: Session, payload: PolicyDraftInput) -> PolicyRevision:
    source = _resolve_source_revision(session, payload.source_revision_id)
    if payload.source_revision_id and source is None:
        raise AppError(
            "policy_revision_not_found", "Source policy revision was not found", status_code=404
        )
    securities_by_ticker, held_securities = _load_portfolio_security_context(session)
    sleeves, allowed = _draft_states(payload)
    structural_errors, _ = _validate_policy_state(
        settings=payload.settings,
        sleeves=sleeves,
        allowed_securities=allowed,
        securities_by_ticker=securities_by_ticker,
        held_securities=held_securities,
    )
    if structural_errors:
        first = structural_errors[0]
        details: dict[str, object] = {
            "errors": structural_errors,
            "section": first["section"],
            "field": first["field"],
        }
        if first["sleeve_key"] is not None:
            details["sleeve_key"] = first["sleeve_key"]
        if first["ticker"] is not None:
            details["ticker"] = first["ticker"]
        raise AppError(first["code"], first["message"], status_code=422, details=details)

    ordered_sleeves = _order_sleeves_for_persistence(payload.sleeves)
    revision_number = (session.scalar(select(func.max(PolicyRevision.revision_number))) or 0) + 1
    revision_id = str(uuid4())
    revision = PolicyRevision(
        id=revision_id,
        revision_number=revision_number,
        status="DRAFT",
        created_at=datetime.now(UTC),
        **payload.settings.model_dump(),
    )
    session.add(revision)
    session.flush()

    for item in ordered_sleeves:
        session.add(
            PolicySleeve(
                policy_revision_id=revision_id,
                sleeve_key=item.sleeve_key,
                display_name=item.display_name,
                sort_order=item.sort_order,
                parent_sleeve_key=item.parent_sleeve_key,
                target_pct=item.target_pct,
                drift_band_pp=item.drift_band_pp,
                is_direct_index_container=item.is_direct_index_container,
                is_direct_index_sleeve=item.is_direct_index_sleeve,
                is_transition_destination=item.is_transition_destination,
                is_cash_sleeve=item.is_cash_sleeve,
                enabled=item.enabled,
            )
        )
        session.flush()
    session.flush()

    known_securities = {
        security.ticker.upper(): security for security in session.scalars(select(Security)).all()
    }
    for allowed_item in payload.allowed_securities:
        security = known_securities.get(allowed_item.ticker.upper())
        if security is None:
            security = Security(
                ticker=allowed_item.ticker,
                asset_type="ETF",
                is_completion_etf=allowed_item.ticker in {"VB", "VXF"},
            )
            session.add(security)
            session.flush()
            known_securities[security.ticker.upper()] = security
        session.add(
            PolicyAllowedSecurity(
                policy_revision_id=revision_id,
                sleeve_key=allowed_item.sleeve_key,
                sub_sleeve_key=allowed_item.sub_sleeve_key,
                ticker=allowed_item.ticker,
                priority=allowed_item.priority,
                enabled=allowed_item.enabled,
            )
        )

    session.flush()
    return revision


def validate_policy_revision(
    session: Session, revision: PolicyRevision
) -> list[PolicyValidationError]:
    """Validate a persisted PolicyRevision using the shared pure policy validation core."""
    sleeve_rows = session.scalars(
        select(PolicySleeve)
        .where(PolicySleeve.policy_revision_id == revision.id)
        .order_by(PolicySleeve.sort_order, PolicySleeve.sleeve_key)
    ).all()
    allowed_rows = session.scalars(
        select(PolicyAllowedSecurity)
        .where(PolicyAllowedSecurity.policy_revision_id == revision.id)
        .order_by(
            PolicyAllowedSecurity.sleeve_key,
            PolicyAllowedSecurity.priority,
            PolicyAllowedSecurity.ticker,
            PolicyAllowedSecurity.id,
        )
    ).all()
    sleeves = [
        _SleeveState(
            sleeve_key=row.sleeve_key,
            display_name=row.display_name,
            sort_order=row.sort_order,
            parent_sleeve_key=row.parent_sleeve_key,
            target_pct=row.target_pct,
            drift_band_pp=row.drift_band_pp,
            is_direct_index_container=row.is_direct_index_container,
            is_direct_index_sleeve=row.is_direct_index_sleeve,
            is_transition_destination=row.is_transition_destination,
            is_cash_sleeve=row.is_cash_sleeve,
            enabled=row.enabled,
        )
        for row in sleeve_rows
    ]
    allowed = [
        _AllowedState(
            ticker=row.ticker,
            sleeve_key=row.sleeve_key,
            sub_sleeve_key=row.sub_sleeve_key,
            priority=row.priority,
            enabled=row.enabled,
        )
        for row in allowed_rows
    ]
    securities_by_ticker, held_securities = _load_portfolio_security_context(session)
    structural_errors, activation_errors = _validate_policy_state(
        settings=revision,
        sleeves=sleeves,
        allowed_securities=allowed,
        securities_by_ticker=securities_by_ticker,
        held_securities=held_securities,
    )
    return structural_errors + activation_errors


def activate_policy(
    session: Session, revision_id: str
) -> tuple[PolicyRevision, list[PolicyValidationError]]:
    revision = session.get(PolicyRevision, revision_id)
    if revision is None:
        raise AppError(
            "policy_revision_not_found", "Policy revision was not found", status_code=404
        )
    if revision.activated_at is not None or revision.status != "DRAFT":
        raise AppError(
            "policy_immutable",
            "Activated policy revisions cannot be changed or reactivated",
            status_code=409,
        )
    errors = validate_policy_revision(session, revision)
    if errors:
        return revision, errors
    now = datetime.now(UTC)
    for previous in session.scalars(
        select(PolicyRevision).where(PolicyRevision.status == "ACTIVE")
    ).all():
        previous.status = "SUPERSEDED"
    revision.status = "ACTIVE"
    revision.activated_at = now
    session.flush()
    return revision, []


def _policy_settings(revision: PolicyRevision) -> dict[str, object]:
    return _format_policy_settings(revision)


def policy_to_dict(session: Session, revision: PolicyRevision) -> dict[str, object]:
    sleeves = session.scalars(
        select(PolicySleeve)
        .where(PolicySleeve.policy_revision_id == revision.id)
        .order_by(PolicySleeve.sort_order, PolicySleeve.sleeve_key)
    ).all()
    allowed = session.scalars(
        select(PolicyAllowedSecurity)
        .where(PolicyAllowedSecurity.policy_revision_id == revision.id)
        .order_by(PolicyAllowedSecurity.sleeve_key, PolicyAllowedSecurity.priority)
    ).all()
    return {
        "id": revision.id,
        "revision_number": revision.revision_number,
        "status": revision.status,
        "created_at": revision.created_at,
        "activated_at": revision.activated_at,
        "settings": _policy_settings(revision),
        "sleeves": [
            {
                "sleeve_key": s.sleeve_key,
                "display_name": s.display_name,
                "sort_order": s.sort_order,
                "parent_sleeve_key": s.parent_sleeve_key,
                "target_pct": str(s.target_pct),
                "drift_band_pp": str(s.drift_band_pp),
                "is_direct_index_container": s.is_direct_index_container,
                "is_direct_index_sleeve": s.is_direct_index_sleeve,
                "is_transition_destination": s.is_transition_destination,
                "is_cash_sleeve": s.is_cash_sleeve,
                "enabled": s.enabled,
            }
            for s in sleeves
        ],
        "allowed_securities": [
            {
                "ticker": a.ticker,
                "sleeve_key": a.sleeve_key,
                "sub_sleeve_key": a.sub_sleeve_key,
                "priority": a.priority,
                "enabled": a.enabled,
            }
            for a in allowed
        ],
    }
