from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from typing import Annotated, ClassVar, Literal, cast

from pydantic import (
    ConfigDict,
    PlainSerializer,
    StrictBool,
    StrictInt,
    TypeAdapter,
)

from app.domain.allocation import AllocationPolicy, SecurityIdentity, SleeveAssignment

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
    max_sell_tickers_per_batch: StrictInt | None = None
    max_sell_lots_per_batch: StrictInt | None = None
    max_total_orders_per_batch: StrictInt | None = None
    objective_band_weight: Decimal | None = None
    objective_allocation_weight: Decimal | None = None
    objective_tax_weight: Decimal | None = None
    objective_cleanup_weight: Decimal | None = None


@dataclass(frozen=True, slots=True)
class PolicyInput:
    revision_id: str
    allocation: AllocationPolicy
    settings: PolicySettings
    revision_number: int | None = None
    status: str = ""
    created_at: ProvenanceDateTime | None = None
    activated_at: ProvenanceDateTime | None = None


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
    available_shares: Decimal
    adjusted_unit_basis_usd: Decimal
    broker_wash_adjustment_usd: Decimal | None
    source: str
    as_of: ProvenanceDateTime
    fractional_cleanup_unsupported: bool
    quality_flags: tuple[str, ...]
    sync_generation: int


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


@dataclass(frozen=True, slots=True)
class ExposureCacheInput:
    ticker: str
    provider: str
    as_of_date: date
    dimensions: tuple[ExposureDimensionCoverageInput, ...]


@dataclass(frozen=True, slots=True)
class InputSourceMetadata:
    sync_complete: StrictBool | None = None
    sync_started_at: ProvenanceDateTime | None = None
    sync_completed_at: ProvenanceDateTime | None = None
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

    def quote_for(self, ticker: str) -> QuoteInput | None:
        return next((row for row in self.quotes if row.ticker == ticker), None)

    def security_for(self, ticker: str) -> SecurityInput | None:
        return next((row for row in self.securities if row.identity.ticker == ticker), None)

    def to_provenance(self) -> dict[str, object]:
        return cast(dict[str, object], _financial_inputs_adapter().dump_python(self, mode="json"))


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
