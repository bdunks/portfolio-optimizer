"""Single-account lifecycle and serialization for provisional planning budgets."""

from datetime import UTC, date, datetime
from decimal import Decimal
from fractions import Fraction
from typing import Any, Literal, cast
from uuid import uuid4

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Account, ActivityEvent, ManagedTransition, Policy, SyncState
from app.domain.decimal_math import fraction_to_decimal
from app.domain.portfolio_accounting import BasketValidationError, evaluate_portfolio
from app.domain.tax import counted_tax_cost
from app.domain.trade_dates import current_eastern_trade_date
from app.domain.transition import (
    LOCKED_POLICY_FIELDS,
    ORDINARY_DEDUCTION_USD,
    RETAINED_LOSS_DISCOUNT,
    ZERO_PROVISIONAL_TOTALS,
    OpeningTaxFacts,
    ProvisionalTotals,
    TransitionBudget,
    TransitionOpening,
    tighter_cap,
)
from app.schemas import (
    ManagedTransitionResponse,
    PolicySettingsInput,
    TransitionBudgetResponse,
    TransitionStartInput,
)
from app.services.errors import AppError
from app.services.financial_input_loader import load_financial_inputs

TransitionAction = Literal["pause", "resume", "finish"]
BlockReason = Literal["paused", "tax_year_changed", "tax_facts_changed"]
_OPENING = TypeAdapter(TransitionOpening)
_TOTALS = TypeAdapter(ProvisionalTotals)


def transition_revision(session: Session) -> int:
    return (
        session.scalar(select(ManagedTransition.revision).where(ManagedTransition.account_id == 1))
        or 0
    )


def transition_budget(row: ManagedTransition) -> TransitionBudget:
    return TransitionBudget(
        transition_id=row.transition_id,
        tax_year=row.tax_year,
        opening=_OPENING.validate_python(row.opening),
        counted=_TOTALS.validate_python(row.counted),
    )


def _opening_tax_facts(policy: Policy) -> OpeningTaxFacts:
    return OpeningTaxFacts(
        **{field: getattr(policy, field) for field in LOCKED_POLICY_FIELDS},
        ordinary_deduction_usd=ORDINARY_DEDUCTION_USD,
        retained_loss_discount=RETAINED_LOSS_DISCOUNT,
    )


def describe_budget(
    budget: TransitionBudget,
    current_gain: Decimal | None,
    current_tax: Decimal | None,
) -> TransitionBudgetResponse:
    gain = tighter_cap(budget.opening.gain_budget_usd, current_gain)
    tax = tighter_cap(budget.opening.max_incremental_tax_cost_usd, current_tax)
    counted_cost = counted_tax_cost(budget)
    return TransitionBudgetResponse(
        budget=budget,
        effective_gain_cap_usd=gain,
        remaining_gain_budget_usd=budget.remaining_gain_budget(current_gain),
        effective_cumulative_tax_cap_usd=tax,
        counted_cumulative_tax_usd=counted_cost,
        remaining_cumulative_tax_usd=Fraction(tax) - counted_cost
        if tax is not None and counted_cost is not None
        else None,
    )


def _block_reason(
    row: ManagedTransition,
    policy: Policy,
    trade_date: date,
    *,
    allow_paused: bool = False,
) -> BlockReason | None:
    if row.status == "finished":
        return None
    if row.tax_year != trade_date.year or row.tax_year != current_eastern_trade_date().year:
        return "tax_year_changed"
    if transition_budget(row).opening.tax != _opening_tax_facts(policy):
        return "tax_facts_changed"
    if row.status == "paused" and not allow_paused:
        return "paused"
    return None


def _raise_blocked(reason: BlockReason) -> None:
    raise AppError(
        "transition_planning_blocked",
        "Resume the paused transition to plan again"
        if reason == "paused"
        else "Finish the transition and review actual YTD and tax facts before starting a new transition",
        status_code=409,
        details={"reason": reason, "basket_unchanged": True},
    )


def freeze_transition(
    session: Session,
    policy: Policy,
    trade_date: date,
) -> tuple[int, TransitionBudget | None]:
    row = session.get(ManagedTransition, 1)
    if row is None:
        return 0, None
    if row.status == "finished":
        return row.revision, None
    if reason := _block_reason(row, policy, trade_date):
        _raise_blocked(reason)
    return row.revision, transition_budget(row)


def assert_transition_current(
    session: Session,
    expected_revision: int | None,
    trade_date: date,
) -> None:
    if expected_revision != transition_revision(session):
        raise AppError(
            "stale_optimizer_input",
            "The managed transition changed or the saved basket predates transition planning",
            status_code=409,
            details={"basket_unchanged": True, "requires_fresh_run": True},
        )
    row = session.get(ManagedTransition, 1)
    if row is not None and row.status != "finished":
        if (policy := session.get(Policy, 1)) is None:
            _raise_blocked("tax_facts_changed")
        elif reason := _block_reason(row, policy, trade_date):
            _raise_blocked(reason)


def assert_transition_tax_lock(session: Session, settings: PolicySettingsInput) -> None:
    row = session.get(ManagedTransition, 1)
    if row is None or row.status == "finished":
        return
    locked = transition_budget(row).opening.tax
    changed = [
        name for name in LOCKED_POLICY_FIELDS if getattr(locked, name) != getattr(settings, name)
    ]
    if changed:
        raise AppError(
            "transition_tax_facts_locked",
            "Finish the managed transition before changing saved YTD or tax assumptions",
            status_code=409,
            details={"fields": [f"settings.{name}" for name in changed]},
        )


def _readback(row: ManagedTransition, policy: Policy) -> ManagedTransitionResponse:
    return ManagedTransitionResponse(
        revision=row.revision,
        status=row.status,
        started_at=row.started_at,
        updated_at=row.updated_at,
        tax_facts_locked=row.status != "finished",
        planning_block_reason=_block_reason(row, policy, current_eastern_trade_date()),
        provisional=describe_budget(
            transition_budget(row), policy.gain_budget_usd, policy.max_incremental_tax_cost_usd
        ),
    )


def read_transition(session: Session) -> ManagedTransitionResponse:
    row, policy = session.get(ManagedTransition, 1), session.get(Policy, 1)
    if row is None:
        return ManagedTransitionResponse(
            revision=0,
            status="not_started",
            started_at=None,
            updated_at=None,
            tax_facts_locked=False,
            planning_block_reason=None,
            provisional=None,
        )
    if policy is None:
        raise AppError(
            "active_policy_required", "Managed transition policy is unavailable", status_code=409
        )
    return _readback(row, policy)


def _checked_state(session: Session, expected_revision: int) -> ManagedTransition | None:
    row = session.get(ManagedTransition, 1)
    actual = row.revision if row is not None else 0
    if actual != expected_revision:
        raise AppError(
            "stale_transition_revision",
            "The managed transition revision has changed",
            status_code=409,
            details={"revision": actual},
        )
    return row


def _audit(session: Session, row: ManagedTransition, action: str, correlation_id: str) -> None:
    session.add(
        ActivityEvent(
            id=str(uuid4()),
            created_at=row.updated_at,
            event_type=f"transition_{action}",
            status="complete",
            correlation_id=correlation_id,
            details={"transition_id": row.transition_id, "revision": row.revision},
        )
    )


def only_verified_sale_advances(
    session: Session, transition_id: str, previous: int, current: int
) -> bool:
    """A missing, duplicated or non-sale revision is not proof of continuity."""
    if previous >= current:
        return False
    revision = ActivityEvent.details["revision"].as_integer()
    events = session.execute(
        select(revision, ActivityEvent.event_type, ActivityEvent.status)
        .where(
            ActivityEvent.details["transition_id"].as_string() == transition_id,
            revision > previous,
            revision <= current,
        )
        .order_by(revision)
    )
    expected = previous + 1
    for number, kind, status in events:
        if number != expected or kind != "transition_verified_sale" or status != "complete":
            return False
        expected += 1
    return expected == current + 1


def record_transition_advance(
    session: Session,
    row: ManagedTransition,
    counted: ProvisionalTotals,
    correlation_id: str,
    *,
    source: Literal["estimate", "verified_sale"] = "estimate",
) -> None:
    row.counted = cast(dict[str, Any], _TOTALS.dump_python(counted, mode="json"))
    row.revision += 1
    row.updated_at = datetime.now(UTC)
    _audit(
        session, row, "verified_sale" if source == "verified_sale" else "advanced", correlation_id
    )


def _opening_direct_stock_value(
    session: Session,
    account: Account,
    sync: SyncState,
    policy: Policy,
    trade_date: date,
) -> Decimal | None:
    if not sync.coverage.get("positions"):
        return None
    inputs = load_financial_inputs(
        session,
        account,
        sync,
        policy,
        trade_date,
        include_tax_lots=False,
        include_transactions=False,
        require_resolved_assignments=False,
    )
    if any(position.sync_generation != sync.current_generation for position in inputs.positions):
        return None
    try:
        evaluation = evaluate_portfolio(inputs, allow_unassigned_current_positions=True)
    except BasketValidationError:
        return None
    stock_exit = evaluation.transition.stock_exit if evaluation.transition is not None else None
    return fraction_to_decimal(stock_exit.opening_usd) if stock_exit is not None else None


def start_transition(
    session: Session, request: TransitionStartInput, correlation_id: str
) -> ManagedTransitionResponse:
    row = _checked_state(session, request.expected_revision)
    if row is not None and row.status != "finished":
        raise AppError(
            "transition_already_open",
            "Finish the existing transition before starting another",
            status_code=409,
        )
    policy = session.get(Policy, 1)
    now = datetime.now(UTC)
    trade_date = current_eastern_trade_date(now)
    year = trade_date.year
    if (
        policy is None
        or policy.save_token != str(request.reviewed_policy_save_token)
        or request.reviewed_tax_year != year
    ):
        raise AppError(
            "transition_review_required",
            "Review the current saved tax facts and tax year before starting",
            status_code=409,
        )
    account = session.get(Account, 1)
    sync = session.get(SyncState, 1)
    if account is None or sync is None or not sync.complete or sync.current_generation < 1:
        raise AppError(
            "current_state_unavailable",
            "A complete current portfolio sync is required",
            status_code=409,
        )
    opening = TransitionOpening(
        tax=_opening_tax_facts(policy),
        gain_budget_usd=policy.gain_budget_usd,
        max_incremental_tax_cost_usd=policy.max_incremental_tax_cost_usd,
        source_generation=sync.current_generation,
        direct_stock_value_usd=_opening_direct_stock_value(
            session, account, sync, policy, trade_date
        ),
    )
    if row is None:
        row = ManagedTransition(account_id=1)
        session.add(row)
    row.transition_id = str(uuid4())
    row.revision = request.expected_revision + 1
    row.status, row.tax_year = "active", year
    row.started_at = row.updated_at = now
    row.opening = cast(dict[str, Any], _OPENING.dump_python(opening, mode="json"))
    row.counted = cast(dict[str, Any], _TOTALS.dump_python(ZERO_PROVISIONAL_TOTALS, mode="json"))
    _audit(session, row, "started", correlation_id)
    return _readback(row, policy)


def change_transition(
    session: Session,
    action: TransitionAction,
    expected_revision: int,
    correlation_id: str,
) -> ManagedTransitionResponse:
    row = _checked_state(session, expected_revision)
    policy = session.get(Policy, 1)
    if (
        row is None
        or policy is None
        or row.status == "finished"
        or (action == "pause" and row.status != "active")
        or (action == "resume" and row.status != "paused")
    ):
        raise AppError(
            "invalid_transition_action",
            "The transition cannot perform this lifecycle action",
            status_code=409,
        )
    if action == "resume" and (
        reason := _block_reason(row, policy, current_eastern_trade_date(), allow_paused=True)
    ):
        _raise_blocked(reason)
    row.status = "paused" if action == "pause" else "active" if action == "resume" else "finished"
    row.revision += 1
    row.updated_at = datetime.now(UTC)
    _audit(
        session,
        row,
        {"pause": "paused", "resume": "resumed", "finish": "finished"}[action],
        correlation_id,
    )
    return _readback(row, policy)
