from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PrivateAttr,
    StrictBool,
    StrictInt,
    field_validator,
)

from app.domain.financial_inputs import StockExitLimits
from app.domain.transition import ProvisionalTotals, TransitionBudget

SQLITE_INT_MIN = -(2**63)
SQLITE_INT_MAX = 2**63 - 1
SQLiteInt = Annotated[int, Field(ge=SQLITE_INT_MIN, le=SQLITE_INT_MAX)]


def parse_exact_decimal(value: object) -> Decimal:
    if isinstance(value, (bool, float)):
        raise ValueError("decimal values must be sent as exact strings or integers")  # noqa: TRY004
    if not isinstance(value, (str, int, Decimal)):
        raise ValueError("decimal values must be strings or integers")  # noqa: TRY004
    try:
        result = Decimal(value)
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise ValueError("invalid decimal value") from exc
    if not result.is_finite():
        raise ValueError("decimal values must be finite")
    return result


ExactDecimal = Annotated[Decimal, BeforeValidator(parse_exact_decimal, json_schema_input_type=str)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CoverageInput(StrictModel):
    positions: bool
    lots: bool
    transactions: bool
    balances: bool
    quotes: bool
    lookthrough: bool = False
    transaction_history_start_date: date | None = None
    transaction_history_end_date: date | None = None


class PositionInput(StrictModel):
    ticker: str = Field(min_length=1, max_length=32)
    asset_type: Literal["EQUITY", "ETF", "UNCLASSIFIED"]
    shares: ExactDecimal
    market_value_usd: ExactDecimal
    cusip: str | None = None
    isin: str | None = None
    is_completion_etf: bool = False
    broker_position_id: str | None = Field(default=None, min_length=1, max_length=128)
    broker_product_id: str | None = None
    as_of: datetime | None = None

    @field_validator("ticker")
    @classmethod
    def ticker_uppercase(cls, value: str) -> str:
        return value.upper()


class LotInput(StrictModel):
    ticker: str = Field(min_length=1, max_length=32)
    broker_lot_id: str = Field(min_length=1, max_length=128)
    acquired_date: date
    shares: ExactDecimal
    adjusted_unit_basis_usd: ExactDecimal
    broker_wash_adjustment_usd: ExactDecimal | None = None
    source: str = Field(min_length=1, max_length=40)
    as_of: datetime
    quality_flags: list[str] = Field(default_factory=list)
    broker_total_cost_usd: ExactDecimal | None = None
    broker_acquired_date_source: str | None = None

    @field_validator("ticker")
    @classmethod
    def ticker_uppercase(cls, value: str) -> str:
        return value.upper()


class QuoteInput(StrictModel):
    ticker: str = Field(min_length=1, max_length=32)
    bid_usd: ExactDecimal | None = None
    ask_usd: ExactDecimal | None = None
    last_usd: ExactDecimal | None = None
    source: str = Field(min_length=1, max_length=40)
    as_of: datetime
    quality: str = "good"
    quote_status: str | None = None

    @field_validator("ticker")
    @classmethod
    def ticker_uppercase(cls, value: str) -> str:
        return value.upper()


class TransactionInput(StrictModel):
    broker_transaction_key: str = Field(min_length=1, max_length=128)
    ticker: str = Field(min_length=1, max_length=32)
    transaction_kind: Literal["BUY", "SELL", "DIVIDEND", "OTHER"]
    transaction_time: datetime
    trade_date: date
    shares: ExactDecimal
    amount_usd: ExactDecimal
    realized_pl_usd: ExactDecimal | None = None
    is_acquisition: bool
    broker_lot_id: str | None = None
    source: str = Field(min_length=1, max_length=40)

    @field_validator("ticker")
    @classmethod
    def ticker_uppercase(cls, value: str) -> str:
        return value.upper()


class ExposureInput(StrictModel):
    ticker: str = Field(min_length=1, max_length=32)
    dimension: str = Field(min_length=1, max_length=32)
    exposure_key: str = Field(min_length=1, max_length=128)
    weight: ExactDecimal
    provider: Literal["vanguard", "ishares", "manual_csv"]
    as_of_date: date

    @field_validator("ticker")
    @classmethod
    def ticker_uppercase(cls, value: str) -> str:
        return value.upper()


class BrokerSnapshot(StrictModel):
    account_id_key: str = Field(min_length=1, max_length=128)
    display_name: str = Field(min_length=1, max_length=200)
    account_type: str = "BROKERAGE"
    tax_treatment: str | None = None
    source: str = "FAKE"
    as_of: datetime
    cash_usd: ExactDecimal
    settled_buying_power_usd: ExactDecimal
    coverage: CoverageInput
    positions: list[PositionInput]
    lots: list[LotInput]
    quotes: list[QuoteInput]
    transactions: list[TransactionInput]
    exposures: list[ExposureInput] = Field(default_factory=list)
    balance_as_of_source_ms: StrictInt | None = None
    _omitted_tickers: tuple[str, ...] = PrivateAttr(default=())
    balance_received_at: datetime | None = None


def _normalize_replacement_ticker(value: str) -> str:
    value = value.strip().upper()
    if (
        len(value) > 32
        or not value
        or any(char == "," or char.isspace() or ord(char) < 32 for char in value)
    ):
        raise ValueError(
            "ticker must be 1 to 32 characters without commas, whitespace, or controls"
        )
    return value


class SleeveInput(StrictModel):
    sleeve_key: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=120)
    sort_order: SQLiteInt
    target_pct: ExactDecimal
    drift_band_pp: ExactDecimal
    is_direct_index_container: bool
    is_cash_sleeve: bool
    etfs: list[str]

    @field_validator("etfs")
    @classmethod
    def normalize_etfs(cls, values: list[str]) -> list[str]:
        return [_normalize_replacement_ticker(value) for value in values]


class PolicySettingsInput(StrictModel):
    stock_exit: Literal["hold", "full"] = "hold"
    short_term_tax_rate: ExactDecimal | None
    long_term_tax_rate: ExactDecimal | None
    st_loss_carryforward_usd: ExactDecimal
    lt_loss_carryforward_usd: ExactDecimal
    ytd_realized_st_usd: ExactDecimal
    ytd_realized_lt_usd: ExactDecimal
    target_retained_net_loss_usd: ExactDecimal
    min_tlh_loss_pct: ExactDecimal
    min_tlh_loss_usd: ExactDecimal
    gain_budget_usd: ExactDecimal | None
    max_incremental_tax_cost_usd: ExactDecimal | None


class PolicyUpdateInput(StrictModel):
    settings: PolicySettingsInput
    sleeves: list[SleeveInput]


OptimizerMode = Literal["orders_20", "full_portfolio"]
OptimizerStage = Literal["preparing", "comparing", "sizing", "validating", "publishing", "stopping"]
OptimizerOperationStatus = Literal[
    "active", "stopping", "completed", "cancelled", "failed", "superseded", "stale"
]
OptimizerOutcome = Literal[
    "validated", "validated_with_omissions", "no_beneficial_trades", "inconclusive", "infeasible"
]


class TransitionRevisionInput(StrictModel):
    expected_revision: int = Field(ge=0, le=SQLITE_INT_MAX, strict=True)


class TransitionStartInput(TransitionRevisionInput):
    reviewed_policy_save_token: UUID
    reviewed_tax_year: int = Field(ge=1, le=9999, strict=True)


class TransitionBudgetResponse(StrictModel):
    budget: TransitionBudget
    effective_gain_cap_usd: Decimal | None
    remaining_gain_budget_usd: Fraction | None
    effective_cumulative_tax_cap_usd: Decimal | None
    counted_cumulative_tax_usd: Fraction | None
    remaining_cumulative_tax_usd: Fraction | None


class TransitionEstimatePreviewInput(StrictModel):
    run_id: UUID
    basket_revision: int = Field(ge=1, le=SQLITE_INT_MAX, strict=True)
    transition_id: UUID
    expected_transition_revision: int = Field(ge=1, le=SQLITE_INT_MAX, strict=True)


class TransitionEstimateConfirmationInput(TransitionEstimatePreviewInput):
    reviewed_policy_save_token: UUID


class TransitionEstimateConfirmationResponse(StrictModel):
    transition_revision: int
    provisional: TransitionBudgetResponse
    counted_basket_fits_current_limits: bool = Field(
        description="Review disclosure only; counting after external trading is not trade permission."
    )


class TransitionEstimateLotResponse(StrictModel):
    leg_id: str
    broker_lot_id: str
    ticker: str
    shares: Decimal
    term: Literal["ST", "LT"]
    unit_price_usd: Fraction
    allocated_basis_usd: Fraction
    realized_pl_usd: Fraction
    positive_gain_usd: Fraction


class TransitionEstimatePreviewResponse(StrictModel):
    run_id: str
    basket_revision: int
    transition_id: str
    transition_revision: int
    policy_save_token: str
    proposed_trade_date: date
    order_count: int
    sell_lots: list[TransitionEstimateLotResponse]
    proposed: ProvisionalTotals
    incremental_tax_cost_usd: Fraction | None
    before: TransitionBudgetResponse
    projected_after: TransitionBudgetResponse
    current_per_basket_gain_cap_usd: Decimal | None
    current_per_basket_tax_cap_usd: Decimal | None
    fits_current_limits: bool


class ManagedTransitionResponse(StrictModel):
    revision: int
    status: Literal["not_started", "active", "paused", "finished"]
    started_at: datetime | None
    updated_at: datetime | None
    tax_facts_locked: bool
    planning_block_reason: Literal["paused", "tax_year_changed", "tax_facts_changed"] | None
    provisional: TransitionBudgetResponse | None


class OperationRequest(StrictModel):
    request_id: UUID


SyncScope = Literal["all", "holdings", "transactions"]


class SyncRequest(OperationRequest):
    scope: SyncScope = "all"


class OptimizerRunInput(OperationRequest):
    mode: OptimizerMode = "orders_20"
    proposed_trade_date: date | None = None


class OptimizerSelectionInput(OperationRequest):
    basket_revision: Annotated[StrictInt, Field(ge=0)]
    selected_group_ids: list[str]
    save_as_new: bool = False

    @field_validator("selected_group_ids")
    @classmethod
    def unique_groups(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("selected_group_ids must not contain duplicates")
        return value


# Response DTOs are the authoritative HTTP contracts. Monetary and share values
# are serialized as exact decimal strings; only provenance/details are open JSON.
type JSONValue = str | int | float | bool | list[JSONValue] | dict[str, JSONValue] | None


class OperationAccepted(StrictModel):
    operation_id: UUID
    status_url: str


class OptimizerOperationResponse(OperationAccepted):
    kind: Literal["fresh", "selection"]
    status: OptimizerOperationStatus
    stage: OptimizerStage | None
    mode: OptimizerMode
    proposed_trade_date: date
    source_run_id: str | None
    result_run_id: str | None
    basket_revision: int | None
    outcome: OptimizerOutcome | None
    reason: str | None
    message: str | None
    details: JSONValue


class OptimizerActiveOperationResponse(StrictModel):
    starts_available: bool
    operation: OptimizerOperationResponse | None


class ErrorEnvelope(StrictModel):
    code: str
    message: str
    details: JSONValue
    correlation_id: str


class CoverageResponse(StrictModel):
    positions: bool
    lots: bool
    transactions: bool
    balances: bool
    quotes: bool
    lookthrough: bool = False
    transaction_history_start_date: date | None = None
    transaction_history_end_date: date | None = None


class SyncStatusResponse(StrictModel):
    omitted_tickers: list[str] | None = None
    generation: int
    complete: bool
    started_at: datetime | None
    completed_at: datetime | None
    last_error_code: str | None
    last_error_summary: str | None


class HealthResponse(StrictModel):
    status: Literal["ok", "not_ready"]
    schema_ready: bool
    broker_mode: str
    live_broker_enabled: Literal[False]
    order_submission_enabled: Literal[False]


class SyncResponseDTO(StrictModel):
    generation: int
    status: Literal["complete"]
    as_of: datetime
    coverage: CoverageResponse
    account: str
    omitted_tickers: list[str] = Field(default_factory=list)


class SyncOperationResponse(OperationAccepted):
    scope: SyncScope
    status: Literal["active", "completed", "failed"]
    stage: str | None = None
    result: SyncResponseDTO | None = None
    error: ErrorEnvelope | None = None


class ActiveSyncResponse(StrictModel):
    operation: SyncOperationResponse | None


class BrokerOrderLeg(StrictModel):
    symbol: str
    security_type: str
    action: str
    ordered: str | None
    filled: str | None
    average_price: str | None
    progress: str
    estimated_commission: str | None = None
    estimated_fees: str | None = None


class BrokerOrderDetail(StrictModel):
    status: str
    messages: list[str]
    legs: list[BrokerOrderLeg]
    order_number: str | None = None
    order_value: str | None = None
    placed_at: datetime | None = None
    executed_at: datetime | None = None


class BrokerOrder(StrictModel):
    order_id: str
    order_type: str
    messages: list[str]
    details: list[BrokerOrderDetail]


class OrderReviewInput(StrictModel):
    run_id: UUID
    basket_revision: int = Field(ge=1, le=SQLITE_INT_MAX, strict=True)


class OrderLot(StrictModel):
    lot_id: str
    shares: str


class OrderReviewResponse(StrictModel):
    side: Literal["BUY", "SELL"]
    lots: list[OrderLot]
    estimated_gain_usd: str | None
    run_id: str
    basket_revision: int
    leg_id: str
    ticker: str
    shares: str
    estimated_unit_price_usd: str
    estimated_notional_usd: str
    quote_as_of: datetime | None
    quote_status: str | None
    proposed_trade_date: date
    cash_usd: str
    settled_buying_power_usd: str


class BrokerPreviewTerms(StrictModel):
    preview_time: datetime | None
    market_session: Literal["REGULAR"]
    execution_date: date | None
    estimated_order_value_usd: str | None
    estimated_commission_usd: str | None
    estimated_fees_usd: str | None
    estimated_total_usd: str | None = None
    estimated_net_usd: str | None
    echoed_lots: list[OrderLot] | None
    messages: list[str]
    disclosures: list[str]
    blockers: list[str]


class OrderApproval(StrictModel):
    approval_token: str = Field(pattern=r"^[0-9a-f]{64}$")
    request_id: UUID
    confirm: StrictBool


class OrderReceipt(StrictModel):
    broker_order_id: str | None


class OrderPreviewResponse(StrictModel):
    approval_token: str | None = None
    review: OrderReviewResponse
    broker: BrokerPreviewTerms
    observed_at: datetime
    expires_at: datetime | None
    orders_observed_at: datetime | None = None
    lots_observed_at: datetime | None = None
    quote_observed_at: datetime | None = None
    balance_as_of: datetime | None = None
    balance_observed_at: datetime | None = None
    open_order_cash_usd: str | None = None
    withheld_purchase_power_usd: str | None = None
    unsettled_cash_usd: str | None = None
    cash_call_usd: str | None = None
    quote_as_of: datetime | None
    quote_status: str | None
    last_trade_usd: str | None
    investable_cash_usd: str | None
    settled_buying_power_usd: str | None
    blockers: list[str]
    warnings: list[str] = Field(default_factory=list)


class OrderSubmission(StrictModel):
    run_id: str
    basket_revision: int
    leg_id: str
    side: Literal["BUY", "SELL"]
    ticker: str
    shares: str
    claimed_at: datetime
    broker_order_id: str | None
    receipt_at: datetime | None
    status: str
    filled: str | None
    observed_at: datetime | None
    notices: list[str]


class OrderCheckResponse(StrictModel):
    observed_at: datetime
    orders: list[BrokerOrder]
    messages: list[str]


class FundingCheckResponse(StrictModel):
    ticker: str
    listing: OrderCheckResponse
    investable_cash_usd: str
    settled_buying_power_usd: str
    open_order_cash_usd: str | None
    withheld_purchase_power_usd: str | None
    withheld_withdrawal_usd: str | None
    unsettled_cash_usd: str | None
    cash_call_usd: str | None
    balance_as_of: datetime | None
    balance_observed_at: datetime
    quote_observed_at: datetime
    quote_as_of: datetime | None
    quote_status: str | None
    last_trade_usd: str | None
    quote_quality: Literal["good", "missing", "unusable"]


class TransactionDetailEvidence(StrictModel):
    observed_at: datetime
    order_no: str | None
    shares: str | None
    conflicting_fields: list[str]


class ObservedFill(StrictModel):
    executed_at: datetime | None
    shares: str
    price: str | None


class OrderTransaction(StrictModel):
    transaction_id: str
    order_no: str | None
    comparison: Literal["order number", "order ID only", "ambiguous", "unlinked", "verified"]
    detail: TransactionDetailEvidence | None
    trade_date: date
    post_date: date | None
    settlement_date: date | None
    shares: str | None
    transaction_type: str | None
    ticker: str | None
    amount_usd: str | None
    reported_price: str | None
    reported_fee: str | None


class OrderActivityResponse(StrictModel):
    order_id: str
    listing: OrderCheckResponse
    observed_at: datetime
    start_date: date
    end_date: date
    transaction_count: int
    missing_order_numbers: int
    excluded_before_start: int
    unlinked_trades: list[OrderTransaction]
    comparisons: list[OrderTransaction]
    evidence_notices: list[str]
    fills_observed_at: datetime
    fills: list[ObservedFill]
    fill_total: str | None
    fill_status: Literal["pending", "consistent", "conflict"]
    linked_shares: str | None
    cumulative_shares: str | None


class PriceRefreshResponse(StrictModel):
    prices_updated_at: datetime | None
    unrefreshed_tickers: list[str] = Field(default_factory=list)


class InspectedLot(StrictModel):
    lot_id: str
    acquired_date: date
    remaining: str


class PositionCheckResponse(StrictModel):
    ticker: str
    position_id: str
    position_quantity: str
    position_as_of: datetime
    lots_observed_at: datetime
    lots: list[InspectedLot]
    open_orders: OrderCheckResponse


class PositionResponse(StrictModel):
    ticker: str
    asset_type: Literal["EQUITY", "ETF", "UNCLASSIFIED"]
    shares: str
    market_value_usd: str | None
    last_price_usd: str | None
    quote_source: str | None
    quote_as_of: datetime | None
    quote_status: str | None = None
    sleeve_key: str | None


class AllocationWeightsResponse(StrictModel):
    total_portfolio_usd: str
    sleeve_weights_pct: dict[str, str]


class AllocationTargetResponse(StrictModel):
    sleeve_weights_pct: dict[str, str]


class AllocationResponse(StrictModel):
    current: AllocationWeightsResponse | None
    proposed: AllocationWeightsResponse | None
    target: AllocationTargetResponse | None


class CurrentSleeveResponse(StrictModel):
    sleeve_key: str
    display_name: str
    market_value_usd: str
    weight_pct: str | None
    target_pct: str
    target_gap_pp: str | None = Field(description="Signed current weight minus target, in pp.")
    lower_pct: str
    upper_pct: str
    outside_band_usd: str | None = Field(
        description="Signed USD past the nearest boundary: negative below, zero within, positive above."
    )


class TransitionStateResponse(StrictModel):
    us_sleeve_value_usd: str
    us_sleeve_whole_portfolio_pct: str
    etf_value_usd: str
    etf_pct: str | None
    direct_index_value_usd: str
    direct_index_pct: str | None
    completion_etf_value_usd: str | None = None


class TransitionTargetResponse(StrictModel):
    us_sleeve_whole_portfolio_pct: str


class StockExitResponse(StrictModel):
    opening_usd: str
    remaining_usd: str
    retired_usd: str
    retired_pct: str | None
    already_exited: bool
    exited_tickers: list[str]


class USTransitionResponse(StrictModel):
    sleeve_key: str
    label: str
    current: TransitionStateResponse
    proposed_basket: TransitionStateResponse | None
    target: TransitionTargetResponse
    direct_equity_count: int
    completion_etf_tickers: list[str]
    stock_exit: StockExitResponse | None = None
    net_out_of_us_usd: str | None = None


class PortfolioAccountResponse(StrictModel):
    display_name: str
    account_type: str
    tax_treatment: str | None


class PortfolioNotSyncedResponse(StrictModel):
    status: Literal["not_synced"]

    account: None
    as_of: None
    cash_usd: str
    portfolio_total_usd: str
    positions: list[PositionResponse]
    coverage: dict[str, bool | str | None]
    sync: SyncStatusResponse
    allocation: AllocationResponse
    us_transition: None


class PortfolioReadyResponse(StrictModel):
    status: Literal["ready"]

    source: str
    account: PortfolioAccountResponse
    as_of: datetime
    cash_usd: str
    settled_buying_power_usd: str
    positions_market_value_usd: str | None
    portfolio_total_usd: str | None
    prices_updated_at: datetime | None = None
    unrefreshed_tickers: list[str] = Field(default_factory=list)
    unpriced_tickers: list[str] = Field(default_factory=list)
    position_count: int
    positions: list[PositionResponse]
    unassigned_tickers: list[str]
    coverage: dict[str, bool | str | None]
    sync: SyncStatusResponse
    allocation: AllocationResponse
    current_sleeves: list[CurrentSleeveResponse] | None = Field(
        default=None,
        description="Current allocation in saved policy order, or null if unavailable.",
    )
    us_transition: USTransitionResponse | None


PortfolioResponse = PortfolioNotSyncedResponse | PortfolioReadyResponse


class LotResponse(StrictModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    ticker: str
    asset_type: Literal["EQUITY", "ETF", "UNCLASSIFIED"]
    broker_lot_id: str
    acquired_date: date
    remaining_shares: str
    adjusted_unit_basis_usd: str
    adjusted_total_basis_usd: str
    current_price_usd: str | None
    unrealized_pl_usd: str | None
    unrealized_pl_pct: str | None
    source: str
    as_of: datetime
    term: Literal["ST", "LT"]
    sleeve_key: str | None
    sub_sleeve_key: str | None
    quality_flags: list[str]
    small_lot_cleanup_candidate: bool
    position_cleanup_candidate: bool
    has_fractional_shares: bool


class ExposureDimensionCoverageResponse(StrictModel):
    dimension: str
    covered_weight: str
    complete: bool
    observed_item_count: int
    scope_item_count: int
    provider_universe_verified: bool


class UnmatchedExposureHoldingResponse(StrictModel):
    ticker: str | None
    name: str | None


class ExposureCacheTickerResponse(StrictModel):
    ticker: str
    freshness: Literal["configured_missing", "current", "stale"]
    configured_provider: Literal["vanguard", "ishares", "manual_csv"]
    provider: Literal["vanguard", "ishares", "manual_csv"] | None
    as_of_date: date | None
    cached_at: datetime | None
    last_attempted_at: datetime | None
    last_attempt_provider: Literal["vanguard", "ishares", "manual_csv"] | None
    last_attempt_status: Literal["never", "success", "failure"]
    last_error_code: str | None
    last_error_summary: str | None
    publication_revision: int
    dimensions: list[ExposureDimensionCoverageResponse]
    unmatched_holdings: list[UnmatchedExposureHoldingResponse] = Field(default_factory=list)


ExposureCacheResponse = list[ExposureCacheTickerResponse]


class LotCacheStatusResponse(StrictModel):
    freshness: Literal["unknown", "current", "stale"]
    current_generation: int | None
    cache_revision: int | None
    source_generation: int | None
    source_as_of: datetime | None
    cached_at: datetime | None
    last_attempted_at: datetime | None
    last_error_code: str | None
    last_error_summary: str | None
    position_count: int
    covered_position_count: int
    lot_count: int
    quantity_coverage_complete: bool


class LotPageResponse(StrictModel):
    items: list[LotResponse]
    total: int
    offset: int
    limit: int
    source_generation: int | None = Field(
        description="Complete current sync generation for the lots in this query, or null when unavailable."
    )
    cache: LotCacheStatusResponse | None = None


class PolicySettingsResponse(StrictModel):
    stock_exit: Literal["hold", "full"] = "hold"
    short_term_tax_rate: str | None
    long_term_tax_rate: str | None
    st_loss_carryforward_usd: str
    lt_loss_carryforward_usd: str
    ytd_realized_st_usd: str
    ytd_realized_lt_usd: str
    target_retained_net_loss_usd: str
    min_tlh_loss_pct: str
    min_tlh_loss_usd: str
    gain_budget_usd: str | None
    max_incremental_tax_cost_usd: str | None


class PolicySleeveResponse(StrictModel):
    sleeve_key: str
    display_name: str
    sort_order: int
    target_pct: str
    drift_band_pp: str
    is_direct_index_container: bool
    is_cash_sleeve: bool
    etfs: list[str]


PolicyValidationSection = Literal[
    "sleeves",
    "allowed_securities",
    "settings",
]


class PolicyValidationErrorResponse(StrictModel):
    code: str
    message: str
    section: PolicyValidationSection
    field: str
    sleeve_key: str | None = None
    ticker: str | None = None


class PolicyDocument(StrictModel):
    settings: PolicySettingsResponse
    sleeves: list[PolicySleeveResponse]


class PolicyResponse(StrictModel):
    policy: PolicyDocument | None
    policy_revision_id: UUID | None
    defaults: PolicyDocument
    stock_exit_limits: StockExitLimits = StockExitLimits()


class PolicySaveResponse(StrictModel):
    policy: PolicyDocument
    policy_revision_id: UUID


class ActivityEventResponse(StrictModel):
    id: str
    created_at: datetime
    event_type: str
    status: str
    correlation_id: str
    details: JSONValue


class ActivityPageResponse(StrictModel):
    items: list[ActivityEventResponse]
    total: int
    offset: int
    limit: int


class PortfolioEffectsResponse(StrictModel):
    allocation: AllocationResponse
    us_transition: USTransitionResponse | None


class GroupImpactResponse(StrictModel):
    wash_status: str
    selected_sell_lots_count: int
    sell_proceeds_usd: str
    realized_st_usd: str
    realized_lt_usd: str
    replacement_buy_shares: str | None
    replacement_buy_cost_usd: str | None
    cash_after_usd: str | None
    portfolio_effects: PortfolioEffectsResponse | None


class SelectedLotResponse(StrictModel):
    broker_lot_id: str
    shares: str
    acquired_date: date
    adjusted_basis_usd: str
    st_lt: Literal["ST", "LT"]
    realized_pl_usd: str
    selected: bool


class RecommendationLegResponse(StrictModel):
    leg_id: str
    side: Literal["BUY", "SELL"]
    ticker: str | None
    shares: str
    estimated_unit_price_usd: str
    estimated_notional_usd: str
    net_st_realized_usd: str
    selected: bool
    group_ids: list[str]
    net_lt_realized_usd: str
    sequence: int
    dependencies: list[str]
    selected_lots: list[SelectedLotResponse]
    details: dict[str, JSONValue]


class WashHistoryReviewResponse(StrictModel):
    leg_id: str
    ticker: str
    side: Literal["BUY", "SELL"]
    broker_lot_ids: list[str]
    reason: Literal["incomplete_acquisition_history", "incomplete_executed_loss_history"]
    proposed_trade_date: date
    verified_interval: tuple[date, date]
    missing_intervals: list[tuple[date, date]]
    verification_instruction: str


class RecommendationGroupResponse(StrictModel):
    group_id: str
    rank: int
    group_type: str
    sleeve_key: str | None
    rationale: str
    estimated_benefit_usd: str | None
    impact: GroupImpactResponse | None
    dependencies: list[str]
    selected: bool
    leg_ids: list[str]
    warnings: list[str]
    wash_history_reviews: list[WashHistoryReviewResponse] = Field(
        default_factory=list,
        description="Saved manual checks only; empty does not imply clearance.",
    )


class RunPolicySleeveResponse(StrictModel):
    sleeve_key: str
    display_name: str
    sort_order: int
    target_pct: str | None
    drift_band_pp: str | None
    is_direct_index_container: bool
    is_cash_sleeve: bool


class RunPolicyAllowedSecurityResponse(StrictModel):
    ticker: str
    sleeve_key: str
    priority: int


class FrozenRunDisplayContextResponse(StrictModel):
    available: bool
    source: Literal["frozen_input_bundle"] | None
    policy_revision_id: str
    revision_number: int | None
    created_at: datetime | None
    activated_at: datetime | None
    sleeves: list[RunPolicySleeveResponse] | None
    settings: dict[str, JSONValue] | None
    allowed_securities: list[RunPolicyAllowedSecurityResponse] | None
    transition_revision: int | None = None
    provisional_transition: TransitionBudgetResponse | None = None

    unavailable_reason: str | None


class OptimizerRunResponse(StrictModel):
    run_id: str
    basket_revision: int
    mode: OptimizerMode
    status: str

    policy_revision_id: str
    source_generation: int
    as_of: datetime
    solver_version: str
    proposed_trade_date: date | None = None

    actionable: Literal[False]
    input_fingerprint: str | None
    prices_updated_at: datetime | None = None
    source_checksum: str | None
    batch_settings: dict[str, JSONValue]
    estimated_realized_st_usd: str
    estimated_realized_lt_usd: str
    estimated_tax_benefit_usd: str | None
    estimated_tax_benefit_status: str
    lots_sold_count: int
    positions_exited_count: int
    orders_count: int
    cash_before_usd: str | None
    cash_after_usd: str | None
    portfolio_effects: PortfolioEffectsResponse | None
    constraints_satisfied: bool | None
    no_trade_reason: JSONValue | None
    warnings: list[str]
    tax_profile_configured: bool
    frozen_display_context: FrozenRunDisplayContextResponse
    optimizer_metrics: dict[str, JSONValue] = Field(default_factory=dict)


class OptimizerRecommendationsResponse(OptimizerRunResponse):
    groups: list[RecommendationGroupResponse]
    consolidated_legs: list[RecommendationLegResponse]


class WashTransactionResponse(StrictModel):
    broker_transaction_key: str
    ticker: str | None
    transaction_kind: Literal["BUY", "SELL", "DIVIDEND", "OTHER"]
    trade_date: date
    transaction_time: datetime
    shares: str
    source: str
    is_acquisition: bool


class WashAcquisitionResponse(WashTransactionResponse):
    lookback_window_end_date: date


class WashRestrictionResponse(StrictModel):
    run_id: str | None = None
    ticker: str
    trigger: str
    loss_sale_date: date
    source: str
    next_eligible_purchase_date: date
    validation: str


class WashSalesResponse(StrictModel):
    source: str
    history: list[WashTransactionResponse]
    acquisitions: list[WashAcquisitionResponse]
    current_restrictions: list[WashRestrictionResponse]
    proposed_restrictions: list[WashRestrictionResponse]
    warnings: list[str]


class EtradeAuthStartResponse(StrictModel):
    authorize_url: str


class EtradeAuthVerifyInput(StrictModel):
    verifier: str = Field(min_length=5, max_length=6)


class EtradeAuthStatusResponse(StrictModel):
    status: Literal[
        "disabled", "unavailable", "unauthenticated", "pending", "authenticated", "expired"
    ]
    available: bool
    authenticated: bool
    account_id_key: None
    phase: Literal[3]
    message: str
    expires_at: datetime | None = None
    idle_expires_at: datetime | None = None
    pending_expires_at: datetime | None = None
    last_activity_at: datetime | None = None
    renewal_due: bool = False


class OptimizerExportMetadataResponse(StrictModel):
    run_id: str
    basket_revision: int
    mode: OptimizerMode | None = None
    policy_revision_id: str
    source_generation: int
    as_of: datetime
    proposed_trade_date: date | None
    solver_version: str

    actionable: Literal[False]
    input_fingerprint: str | None
    source_checksum: str | None
    warnings: list[str]
    frozen_display_context: FrozenRunDisplayContextResponse
    optimizer_metrics: dict[str, JSONValue] = Field(default_factory=dict)


class OptimizerExportJSONResponse(StrictModel):
    metadata: OptimizerExportMetadataResponse
    run: OptimizerRecommendationsResponse
