from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from functools import lru_cache
from typing import Annotated, ClassVar, Literal, cast

from pydantic import (
    ConfigDict,
    Field,
    PlainSerializer,
    StrictBool,
    StrictInt,
    TypeAdapter,
)

from app.domain.allocation import (
    AllocationPolicy,
    AllowedSecurity,
    SecurityIdentity,
    SleeveAssignment,
    resolve_holding,
)
from app.domain.decimal_math import fraction_is_decimal_terminating, fraction_to_decimal
from app.domain.transition import TransitionBudget, tighter_cap

ETRADE_SYNC_CANDIDATE_QUOTES_MODE = "etrade_sync_candidate_quotes_v1"
ETRADE_MARKET_QUOTES_MODE = "etrade_market_quotes_v1"

ProvenanceDateTime = Annotated[
    datetime,
    PlainSerializer(datetime.isoformat, return_type=str, when_used="json"),
]


@dataclass(frozen=True, slots=True, kw_only=True)
class PolicySettings:
    """Immutable typed settings used by the optimizer domain."""

    __pydantic_config__: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    short_term_tax_rate: Decimal | None = None
    long_term_tax_rate: Decimal | None = None
    st_loss_carryforward_usd: Decimal = Decimal(0)
    lt_loss_carryforward_usd: Decimal = Decimal(0)
    ytd_realized_st_usd: Decimal = Decimal(0)
    ytd_realized_lt_usd: Decimal = Decimal(0)
    target_retained_net_loss_usd: Decimal = Decimal(3000)
    min_tlh_loss_pct: Decimal = Decimal(0)
    min_tlh_loss_usd: Decimal = Decimal(0)
    gain_budget_usd: Decimal | None = None
    max_incremental_tax_cost_usd: Decimal | None = None
    stock_exit: Literal["hold", "full"] = "hold"


@dataclass(frozen=True, slots=True)
class StockExitLimits:
    """One owner-approved policy; freeze its exact terms rather than exposing more knobs."""

    benchmark: Literal["IVV"] = "IVV"
    ticker_warning_pp: Decimal = Decimal(1)
    sector_warning_pp: Decimal = Decimal(2)
    extra_retirement_usd: Decimal = Decimal(1000)


@dataclass(frozen=True, slots=True)
class PolicyInput:
    revision_id: str
    allocation: AllocationPolicy
    settings: PolicySettings
    revision_number: int | None = None
    status: str = ""
    created_at: ProvenanceDateTime | None = None
    activated_at: ProvenanceDateTime | None = None
    stock_exit_limits: StockExitLimits = StockExitLimits()


@dataclass(frozen=True, slots=True)
class SecurityInput:
    identity: SecurityIdentity
    security_id: int | None = None
    tradable: bool = True


@dataclass(frozen=True, slots=True)
class AccountInput:
    local_account_id: int
    account_key_fingerprint: str
    display_name: str
    account_type: str
    tax_treatment: str | None
    source: str
    as_of: ProvenanceDateTime
    cash_usd: Decimal
    settled_buying_power_usd: Decimal


@dataclass(frozen=True, slots=True)
class PositionInput:
    ticker: str
    asset_type: str
    is_completion_etf: bool
    shares: Decimal
    sync_generation: int
    as_of: ProvenanceDateTime
    market_value_usd: Decimal
    assignment: SleeveAssignment | None


@dataclass(frozen=True, slots=True)
class LotInput:
    ticker: str
    broker_lot_id: str
    acquired_date: date
    shares: Decimal
    adjusted_unit_basis_usd: Decimal
    broker_wash_adjustment_usd: Decimal | None
    source: str
    as_of: ProvenanceDateTime
    fractional_cleanup_unsupported: bool
    quality_flags: tuple[str, ...]
    sync_generation: int
    broker_total_cost_usd: Annotated[Decimal, Field(ge=0, allow_inf_nan=False)] | None = None


def valid_authoritative_lot_total(value: Decimal | None) -> bool:
    return value is None or (value.is_finite() and value >= 0)


def lot_basis_ratio(
    broker_total_cost_usd: Decimal | None,
    shares: Decimal,
    adjusted_unit_basis_usd: Decimal,
) -> Fraction:
    if broker_total_cost_usd is not None:
        return Fraction(broker_total_cost_usd) / Fraction(shares)
    return Fraction(adjusted_unit_basis_usd)


def lot_unit_basis_report(
    broker_total_cost_usd: Decimal | None,
    shares: Decimal,
    adjusted_unit_basis_usd: Decimal,
) -> tuple[Decimal, bool]:
    ratio = lot_basis_ratio(broker_total_cost_usd, shares, adjusted_unit_basis_usd)
    approximate = broker_total_cost_usd is not None and not fraction_is_decimal_terminating(ratio)
    return fraction_to_decimal(ratio), approximate


def lot_basis_per_share_fraction(lot: LotInput) -> Fraction:
    return lot_basis_ratio(lot.broker_total_cost_usd, lot.shares, lot.adjusted_unit_basis_usd)


def lot_basis_ratio_is_approximate(lot: LotInput) -> bool:
    return lot_unit_basis_report(
        lot.broker_total_cost_usd, lot.shares, lot.adjusted_unit_basis_usd
    )[1]


def lot_realized_pl_fraction(
    lot: LotInput,
    shares_sold: Decimal,
    sale_price_usd: Decimal | Fraction,
    fee_usd: Decimal = Decimal(0),
) -> Fraction:
    sold = Fraction(shares_sold)
    if lot.broker_total_cost_usd is None:
        allocated_basis = Fraction(lot.adjusted_unit_basis_usd) * sold
    elif shares_sold == lot.shares:
        allocated_basis = Fraction(lot.broker_total_cost_usd)
    else:
        allocated_basis = Fraction(lot.broker_total_cost_usd) * sold / Fraction(lot.shares)
    return Fraction(sale_price_usd) * sold - allocated_basis - Fraction(fee_usd)


@dataclass(frozen=True, slots=True)
class QuoteInput:
    ticker: str
    bid_usd: Decimal | None
    ask_usd: Decimal | None
    last_usd: Decimal | None
    source: str
    as_of: ProvenanceDateTime
    quality: str
    sync_generation: int
    quote_status: str | None = None


@dataclass(frozen=True, slots=True)
class TransactionInput:
    broker_transaction_key: str
    ticker: str
    transaction_kind: str
    transaction_time: ProvenanceDateTime
    trade_date: date
    shares: Decimal
    amount_usd: Decimal
    is_acquisition: bool
    broker_lot_id: str | None
    source: str
    realized_pl_usd: Decimal | None = None


@dataclass(frozen=True, slots=True)
class LookThroughExposureInput:
    ticker: str
    dimension: str
    exposure_key: str
    weight: Decimal
    provider: str
    as_of_date: date


@dataclass(frozen=True, slots=True)
class ExposureDimensionCoverageInput:
    dimension: str
    complete: StrictBool
    covered_weight: Decimal | None = None
    observed_item_count: StrictInt | None = None
    scope_item_count: StrictInt | None = None
    provider_universe_verified: StrictBool = False


@dataclass(frozen=True, slots=True)
class ExposureCacheInput:
    ticker: str
    provider: str
    as_of_date: date
    dimensions: tuple[ExposureDimensionCoverageInput, ...]
    publication_revision: StrictInt = 0
    sector_by_ticker: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class InputSourceMetadata:
    sync_complete: StrictBool | None = None
    sync_started_at: ProvenanceDateTime | None = None
    sync_completed_at: ProvenanceDateTime | None = None
    prices_updated_at: ProvenanceDateTime | None = None
    transaction_history_complete: StrictBool | None = None
    transaction_history_start_date: date | None = None
    transaction_history_end_date: date | None = None
    lookthrough_complete: StrictBool | None = None


@dataclass(frozen=True, slots=True)
class FinancialInputs:
    account: AccountInput
    source_generation: int
    proposed_trade_date: date
    policy: PolicyInput
    securities: tuple[SecurityInput, ...]
    positions: tuple[PositionInput, ...]
    lots: tuple[LotInput, ...]
    quotes: tuple[QuoteInput, ...]
    transactions: tuple[TransactionInput, ...]
    source_checksum: str | None = None
    exposures: tuple[LookThroughExposureInput, ...] = ()
    source_metadata: InputSourceMetadata = InputSourceMetadata()
    exposure_cache: tuple[ExposureCacheInput, ...] = ()
    schema: Literal["optimizer-run-input-v1"] = "optimizer-run-input-v1"
    pricing_mode: Literal["etrade_sync_candidate_quotes_v1", "etrade_market_quotes_v1"] | None = (
        None
    )
    transition_revision: Annotated[StrictInt, Field(ge=0)] | None = None
    transition_budget: TransitionBudget | None = None

    @property
    def remaining_gain_budget_usd(self) -> Fraction | None:
        current = self.policy.settings.gain_budget_usd
        if self.transition_budget is None:
            return Fraction(current) if current is not None else None
        return self.transition_budget.remaining_gain_budget(current)

    @property
    def cumulative_tax_cap_usd(self) -> Decimal | None:
        if self.transition_budget is None:
            return None
        return tighter_cap(
            self.transition_budget.opening.max_incremental_tax_cost_usd,
            self.policy.settings.max_incremental_tax_cost_usd,
        )

    @property
    def uses_etrade_market_quotes(self) -> bool:
        return (
            self.account.source.upper() == "ETRADE"
            and self.pricing_mode == ETRADE_MARKET_QUOTES_MODE
        )

    @property
    def uses_etrade_planning_marks(self) -> bool:
        return self.uses_etrade_market_quotes or self.uses_etrade_candidate_marks

    def quote_for(self, ticker: str) -> QuoteInput | None:
        return next((row for row in self.quotes if row.ticker.upper() == ticker.upper()), None)

    @property
    def uses_implied_position_marks(self) -> bool:
        return (
            self.account.source.upper() == "ETRADE"
            and not self.quotes
            and self.pricing_mode is None
        )

    @property
    def uses_etrade_candidate_marks(self) -> bool:
        return (
            self.account.source.upper() == "ETRADE"
            and self.pricing_mode == ETRADE_SYNC_CANDIDATE_QUOTES_MODE
        )

    def holding_row_is_current(self, row: PositionInput | LotInput) -> bool:
        cutoff = self.account.as_of
        if self.uses_etrade_planning_marks and self.source_metadata.sync_completed_at is not None:
            # E*TRADE reads positions and lots after the balance, within the same sync.
            cutoff = self.source_metadata.sync_completed_at
        return row.sync_generation == self.source_generation and row.as_of <= cutoff

    def position_for(self, ticker: str) -> PositionInput | None:
        return next((row for row in self.positions if row.ticker.upper() == ticker.upper()), None)

    def implied_position_mark_for(self, ticker: str) -> Fraction | None:
        if self.account.source.upper() != "ETRADE":
            return None
        if self.quotes and not self.uses_etrade_candidate_marks:
            return None
        position = self.position_for(ticker)
        if (
            position is None
            or position.sync_generation != self.source_generation
            or not position.shares.is_finite()
            or position.shares <= 0
            or not position.market_value_usd.is_finite()
            or position.market_value_usd <= 0
        ):
            return None
        return Fraction(position.market_value_usd) / Fraction(position.shares)

    def security_for(self, ticker: str) -> SecurityInput | None:
        return next(
            (row for row in self.securities if row.identity.ticker.upper() == ticker.upper()), None
        )

    def to_provenance(self) -> dict[str, object]:
        provenance = cast(
            dict[str, object], _financial_inputs_adapter().dump_python(self, mode="json")
        )
        if self.pricing_mode is None:
            provenance.pop("pricing_mode", None)
        metadata = provenance.get("source_metadata")
        if isinstance(metadata, dict) and metadata.get("prices_updated_at") is None:
            metadata.pop("prices_updated_at", None)
        quote_rows = provenance.get("quotes")
        if isinstance(quote_rows, list):
            for quote in quote_rows:
                if isinstance(quote, dict) and quote.get("quote_status") is None:
                    quote.pop("quote_status", None)
        if self.transition_revision is None:
            provenance.pop("transition_revision", None)
        if self.transition_budget is None:
            provenance.pop("transition_budget", None)
        return provenance


@dataclass(frozen=True, slots=True)
class ConfiguredBuyCandidate:
    ticker: str
    priority: int
    assignment: SleeveAssignment


def configured_buy_candidates(inputs: FinancialInputs) -> tuple[ConfiguredBuyCandidate, ...]:
    """Return configured, tradable fund candidates that resolve to a policy sleeve."""
    return configured_buy_candidates_from(inputs.policy.allocation, inputs.securities)


def configured_buy_rank_candidates(inputs: FinancialInputs) -> list[AllowedSecurity]:
    """Rank the saved policy rows before checking security availability."""
    return sorted(
        inputs.policy.allocation.allowed_securities,
        key=lambda row: (row.priority, row.ticker.upper()),
    )


def configured_buy_candidates_from(
    allocation: AllocationPolicy,
    securities: tuple[SecurityInput, ...],
) -> tuple[ConfiguredBuyCandidate, ...]:
    priorities: dict[str, int] = {}
    for row in allocation.allowed_securities:
        ticker = row.ticker.upper()
        priorities[ticker] = min(priorities.get(ticker, row.priority), row.priority)
    securities_by_ticker = {row.identity.ticker.upper(): row for row in securities}
    result: list[ConfiguredBuyCandidate] = []
    for ticker, priority in sorted(priorities.items(), key=lambda item: (item[1], item[0])):
        security = securities_by_ticker.get(ticker)
        if security is None or not security.tradable:
            continue
        asset_type = security.identity.asset_type.upper()
        if asset_type == "UNCLASSIFIED" or not (
            asset_type in {"ETF", "MUTUAL_FUND"} or security.identity.is_completion_etf
        ):
            continue
        assignment = resolve_holding(allocation, security.identity).assignment
        if assignment is not None:
            result.append(ConfiguredBuyCandidate(ticker, priority, assignment))
    return tuple(result)


@lru_cache(maxsize=1)
def _financial_inputs_adapter() -> TypeAdapter[FinancialInputs]:
    return TypeAdapter(FinancialInputs)


def financial_inputs_from_provenance(
    bundle: dict[str, object], *, proposed_trade_date: date | None = None
) -> FinancialInputs:
    """Validate the current typed frozen-input format without compatibility transforms."""
    if bundle.get("schema") != "optimizer-run-input-v1":
        raise ValueError("frozen financial provenance has an unsupported schema")
    inputs = _financial_inputs_adapter().validate_json(json.dumps(bundle), strict=True)
    if proposed_trade_date is not None and proposed_trade_date != inputs.proposed_trade_date:
        raise ValueError("persisted and frozen proposed trade dates do not match")
    return inputs
