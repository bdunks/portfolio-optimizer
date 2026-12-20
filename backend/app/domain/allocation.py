from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import ClassVar, Literal

from pydantic import ConfigDict


@dataclass(frozen=True, slots=True)
class AllocationSleeve:
    key: str

    direct_index_container: bool = False
    cash_sleeve: bool = False
    display_name: str = ""
    sort_order: int = 0
    target_pct: Decimal | None = None
    drift_band_pp: Decimal | None = None


@dataclass(frozen=True, slots=True)
class AllowedSecurity:
    ticker: str
    sleeve_key: str
    priority: int


@dataclass(frozen=True, slots=True)
class AllocationPolicy:
    __pydantic_config__: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    sleeves: tuple[AllocationSleeve, ...]
    allowed_securities: tuple[AllowedSecurity, ...]


@dataclass(frozen=True, slots=True)
class SecurityIdentity:
    ticker: str
    asset_type: str
    is_completion_etf: bool = False


@dataclass(frozen=True, slots=True)
class SleeveAssignment:
    sleeve_key: str
    us_bucket: Literal["etf", "direct_index"] | None = None


@dataclass(frozen=True, slots=True)
class AssignmentResolution:
    assignment: SleeveAssignment | None
    source: str | None
    reason: str | None

    @property
    def resolved(self) -> bool:
        return self.assignment is not None


def _validated_assignment(
    policy: AllocationPolicy,
    sleeve_key: str,
    source: str,
    us_bucket: Literal["etf", "direct_index"] | None = None,
) -> AssignmentResolution:
    sleeve = next((item for item in policy.sleeves if item.key == sleeve_key), None)
    if sleeve is None:
        return AssignmentResolution(None, source, "assignment_target_missing")
    return AssignmentResolution(SleeveAssignment(sleeve_key, us_bucket), source, None)


def resolve_holding(policy: AllocationPolicy, security: SecurityIdentity) -> AssignmentResolution:
    """Resolve approved ETF candidates first, then US direct-index holdings."""
    if security.asset_type == "UNCLASSIFIED":
        return AssignmentResolution(None, None, "unclassified_holding")
    allowed = [row for row in policy.allowed_securities if row.ticker == security.ticker]
    if allowed:
        best_priority = min(row.priority for row in allowed)
        preferred = [row for row in allowed if row.priority == best_priority]
        destinations = {row.sleeve_key for row in preferred}
        if len(destinations) != 1:
            return AssignmentResolution(
                None, "allowed_security", "ambiguous_allowed_security_destination"
            )
        sleeve_key = next(iter(destinations))
        target = next((s for s in policy.sleeves if s.key == sleeve_key), None)
        bucket = "etf" if target is not None and target.direct_index_container else None
        return _validated_assignment(policy, sleeve_key, "allowed_security", bucket)

    if security.asset_type == "EQUITY" or (
        security.is_completion_etf and security.ticker in {"VB", "VXF"}
    ):
        containers = [s for s in policy.sleeves if s.direct_index_container]
        if len(containers) != 1:
            reason = (
                "direct_index_container_missing"
                if not containers
                else "ambiguous_direct_index_container"
            )
            return AssignmentResolution(None, "direct_index_default", reason)
        return _validated_assignment(
            policy, containers[0].key, "direct_index_default", "direct_index"
        )

    return AssignmentResolution(None, None, "no_policy_assignment")


def resolve_cash(policy: AllocationPolicy) -> AssignmentResolution:
    """Resolve explicitly configured cash; an absent cash sleeve is unallocated."""
    cash_sleeves = [s for s in policy.sleeves if s.cash_sleeve]
    if not cash_sleeves:
        return AssignmentResolution(None, "cash", "cash_sleeve_not_configured")
    if len(cash_sleeves) > 1:
        return AssignmentResolution(None, "cash", "ambiguous_cash_sleeve")
    return _validated_assignment(policy, cash_sleeves[0].key, "cash")


def resolve_holdings(
    policy: AllocationPolicy, securities: tuple[SecurityIdentity, ...]
) -> tuple[tuple[str, AssignmentResolution], ...]:
    """Resolve securities once, preserving deterministic input order."""
    return tuple((security.ticker, resolve_holding(policy, security)) for security in securities)
