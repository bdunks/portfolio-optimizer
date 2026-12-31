from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Literal, override
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


def canonical_decimal(value: Decimal) -> str:
    """Serialize a finite Decimal without exponent notation or insignificant zeros."""
    if not value.is_finite():
        raise ValueError("Decimal values must be finite")
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in {"", "-0", "+0"}:
        return "0"
    return text


class DecimalText(TypeDecorator[Decimal]):
    """Lossless canonical decimal text; deliberately avoids SQLite NUMERIC affinity."""

    impl = Text
    cache_ok = True

    @override
    def process_bind_param(self, value: Decimal | str | None, dialect: object) -> str | None:
        del dialect
        if value is None:
            return None
        if not isinstance(value, Decimal):
            value = Decimal(value)
        return canonical_decimal(value)

    @override
    def process_result_value(self, value: str | None, dialect: object) -> Decimal | None:
        del dialect
        return Decimal(value) if value is not None else None


class UTCDateTime(TypeDecorator[datetime]):
    """Store instants in UTC; naive values (including legacy rows) mean UTC."""

    impl = DateTime(timezone=True)
    cache_ok = True

    @override
    def process_bind_param(self, value: datetime | None, dialect: object) -> datetime | None:
        del dialect
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @override
    def process_result_value(self, value: datetime | None, dialect: object) -> datetime | None:
        del dialect
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class Base(DeclarativeBase):
    pass


class Account(Base):
    __tablename__ = "account"
    __table_args__ = (CheckConstraint("id = 1", name="ck_account_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    broker_account_id_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    account_type: Mapped[str] = mapped_column(String(40), nullable=False, default="BROKERAGE")
    tax_treatment: Mapped[str | None] = mapped_column(String(40))
    cash_usd: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    settled_buying_power_usd: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    source: Mapped[str] = mapped_column(String(24), nullable=False, default="FAKE")
    as_of: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class ManagedTransition(Base):
    __tablename__ = "managed_transition"
    __table_args__ = (
        CheckConstraint("revision > 0", name="ck_transition_revision"),
        CheckConstraint("status IN ('active', 'paused', 'finished')", name="ck_transition_status"),
    )

    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"), primary_key=True)
    transition_id: Mapped[str] = mapped_column(String(36), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[Literal["active", "paused", "finished"]] = mapped_column(
        String(12), nullable=False
    )
    tax_year: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    opening: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    counted: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class Security(Base):
    __tablename__ = "security"
    __table_args__ = (
        CheckConstraint(
            "asset_type IN ('EQUITY', 'ETF', 'UNCLASSIFIED')", name="ck_security_asset_type"
        ),
        Index("ix_security_ticker", "ticker"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    cusip: Mapped[str | None] = mapped_column(String(16), unique=True)
    isin: Mapped[str | None] = mapped_column(String(16), unique=True)
    asset_type: Mapped[str] = mapped_column(String(12), nullable=False)
    is_completion_etf: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    vanguard_fund_id: Mapped[str | None] = mapped_column(String(40))
    ishares_holdings_url: Mapped[str | None] = mapped_column(Text)
    tradable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class CurrentPosition(Base):
    __tablename__ = "current_position"
    __table_args__ = (
        UniqueConstraint("account_id", "security_id", name="uq_position_account_security"),
        Index("ix_position_account_security", "account_id", "security_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("account.id", ondelete="CASCADE"), nullable=False
    )
    security_id: Mapped[int] = mapped_column(ForeignKey("security.id"), nullable=False)
    shares: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    market_value_usd: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    sync_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    as_of: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)

    broker_position_id: Mapped[str | None] = mapped_column(String(128))
    broker_product_id: Mapped[str | None] = mapped_column(Text)


class CurrentTaxLot(Base):
    __tablename__ = "current_tax_lot"
    __table_args__ = (
        UniqueConstraint("account_id", "broker_lot_id", name="uq_lot_account_broker_id"),
        Index("ix_lot_account_security", "account_id", "security_id"),
        Index("ix_lot_account_broker_id", "account_id", "broker_lot_id"),
        CheckConstraint("shares NOT LIKE '-%' AND shares <> '0'", name="ck_lot_shares_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("account.id", ondelete="CASCADE"), nullable=False
    )
    broker_lot_id: Mapped[str] = mapped_column(String(128), nullable=False)
    security_id: Mapped[int] = mapped_column(ForeignKey("security.id"), nullable=False)
    acquired_date: Mapped[date] = mapped_column(Date, nullable=False)
    shares: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    adjusted_unit_basis_usd: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    broker_wash_adjustment_usd: Mapped[Decimal | None] = mapped_column(DecimalText())
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    as_of: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    quality_flags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    fractional_cleanup_unsupported: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    sync_generation: Mapped[int] = mapped_column(Integer, nullable=False)

    broker_total_cost_usd: Mapped[Decimal | None] = mapped_column(DecimalText())
    broker_total_cost_source_usd: Mapped[Decimal | None] = mapped_column(DecimalText())
    broker_acquired_date_source: Mapped[str | None] = mapped_column(Text)


class CurrentQuote(Base):
    __tablename__ = "current_quote"
    __table_args__ = (
        Index("ix_quote_as_of", "as_of"),
        CheckConstraint(
            "bid_usd IS NULL OR (bid_usd NOT LIKE '-%' AND bid_usd <> '0')",
            name="ck_quote_bid_positive",
        ),
        CheckConstraint(
            "ask_usd IS NULL OR (ask_usd NOT LIKE '-%' AND ask_usd <> '0')",
            name="ck_quote_ask_positive",
        ),
        CheckConstraint(
            "last_usd IS NULL OR (last_usd NOT LIKE '-%' AND last_usd <> '0')",
            name="ck_quote_last_positive",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    security_id: Mapped[int] = mapped_column(
        ForeignKey("security.id", ondelete="CASCADE"), unique=True
    )
    bid_usd: Mapped[Decimal | None] = mapped_column(DecimalText())
    ask_usd: Mapped[Decimal | None] = mapped_column(DecimalText())
    last_usd: Mapped[Decimal | None] = mapped_column(DecimalText())
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    as_of: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    quality: Mapped[str] = mapped_column(String(32), nullable=False, default="good")
    sync_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    quote_status: Mapped[str | None] = mapped_column(Text)


class BrokerTransaction(Base):
    __tablename__ = "broker_transaction"
    __table_args__ = (
        CheckConstraint(
            "transaction_kind IN ('BUY', 'SELL', 'DIVIDEND', 'OTHER')",
            name="ck_transaction_kind",
        ),
        Index("ix_transaction_security_time", "security_id", "transaction_time"),
        Index("ix_transaction_account_time", "account_id", "transaction_time"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    broker_transaction_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("account.id", ondelete="CASCADE"), nullable=False
    )
    security_id: Mapped[int] = mapped_column(ForeignKey("security.id"), nullable=False)
    transaction_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    transaction_time: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    shares: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    amount_usd: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    realized_pl_usd: Mapped[Decimal | None] = mapped_column(DecimalText())
    is_acquisition: Mapped[bool] = mapped_column(Boolean, nullable=False)
    broker_lot_id: Mapped[str | None] = mapped_column(String(128))
    source: Mapped[str] = mapped_column(String(40), nullable=False)


class SyncOperation(Base):
    __tablename__ = "sync_operation"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    correlation_id: Mapped[str] = mapped_column(String(36), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    scope: Mapped[str] = mapped_column(String(16), nullable=False, server_default="all")


class SyncState(Base):
    __tablename__ = "sync_state"
    __table_args__ = (CheckConstraint("id = 1", name="ck_sync_state_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    current_generation: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    coverage: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    last_error_summary: Mapped[str | None] = mapped_column(String(500))
    last_attempted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    prices_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    omitted_tickers: Mapped[list[str] | None] = mapped_column(JSON)

    @property
    def unrefreshed_tickers(self) -> tuple[str, ...]:
        if not isinstance(self.coverage, dict):
            return ()
        tickers = self.coverage.get("unrefreshed_tickers")
        return (
            tuple(ticker for ticker in tickers if isinstance(ticker, str))
            if isinstance(tickers, list)
            else ()
        )


class LotCacheState(Base):
    __tablename__ = "lot_cache_state"
    __table_args__ = (CheckConstraint("id = 1", name="ck_lot_cache_state_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_generation: Mapped[int | None] = mapped_column(Integer)
    source_as_of: Mapped[datetime | None] = mapped_column(UTCDateTime())
    cached_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_attempted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    last_error_summary: Mapped[str | None] = mapped_column(String(500))


class SecurityExposure(Base):
    __tablename__ = "security_exposure"
    __table_args__ = (
        UniqueConstraint(
            "security_id", "dimension", "exposure_key", "provider", name="uq_exposure_source"
        ),
        Index("ix_exposure_security_dimension", "security_id", "dimension"),
        CheckConstraint(
            "provider IN ('vanguard', 'ishares', 'manual_csv')", name="ck_exposure_provider"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    security_id: Mapped[int] = mapped_column(
        ForeignKey("security.id", ondelete="CASCADE"), nullable=False
    )
    dimension: Mapped[str] = mapped_column(String(32), nullable=False)
    exposure_key: Mapped[str] = mapped_column(String(128), nullable=False)
    weight: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    provider: Mapped[str] = mapped_column(String(24), nullable=False)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)


class ExposureCacheState(Base):
    __tablename__ = "exposure_cache_state"
    __table_args__ = (
        CheckConstraint("publication_revision >= 0", name="ck_exposure_cache_revision_nonnegative"),
        CheckConstraint(
            "last_attempt_status IN ('success', 'failure')",
            name="ck_exposure_cache_attempt_status",
        ),
        CheckConstraint(
            "provider IS NULL OR provider IN ('vanguard', 'ishares', 'manual_csv')",
            name="ck_exposure_cache_provider",
        ),
        CheckConstraint(
            "last_attempt_provider IS NULL OR last_attempt_provider IN ('vanguard', 'ishares', 'manual_csv')",
            name="ck_exposure_cache_attempt_provider",
        ),
    )

    ticker: Mapped[str] = mapped_column(String(32), primary_key=True)
    provider: Mapped[str | None] = mapped_column(String(24))
    as_of_date: Mapped[date | None] = mapped_column(Date)
    cached_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    publication_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_attempted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_attempt_provider: Mapped[str | None] = mapped_column(String(24))
    last_attempt_status: Mapped[str] = mapped_column(String(16), nullable=False)
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    last_error_summary: Mapped[str | None] = mapped_column(String(500))


class ExposureDimensionCoverage(Base):
    __tablename__ = "exposure_dimension_coverage"
    __table_args__ = (
        ForeignKeyConstraint(
            ["ticker"],
            ["exposure_cache_state.ticker"],
            ondelete="CASCADE",
            name="fk_exposure_coverage_cache_state",
        ),
        CheckConstraint(
            "observed_item_count >= 0 AND scope_item_count >= observed_item_count",
            name="ck_exposure_coverage_item_counts",
        ),
    )

    ticker: Mapped[str] = mapped_column(String(32), primary_key=True)
    dimension: Mapped[str] = mapped_column(String(32), primary_key=True)
    covered_weight: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    complete: Mapped[bool] = mapped_column(Boolean, nullable=False)
    observed_item_count: Mapped[int] = mapped_column(Integer, nullable=False)
    scope_item_count: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_universe_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class ExposureListing(Base):
    __tablename__ = "exposure_listing"

    fund_ticker: Mapped[str] = mapped_column(
        ForeignKey("exposure_cache_state.ticker", ondelete="CASCADE"), primary_key=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticker: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str | None] = mapped_column(Text)
    asset_class: Mapped[str] = mapped_column(Text)
    weight: Mapped[Decimal | None] = mapped_column(DecimalText())
    country: Mapped[str | None] = mapped_column(Text)
    exchange: Mapped[str | None] = mapped_column(Text)
    cusip: Mapped[str | None] = mapped_column(Text)
    sedol: Mapped[str | None] = mapped_column(Text)
    sector: Mapped[str | None] = mapped_column(Text)
    industry: Mapped[str | None] = mapped_column(Text)


class Policy(Base):
    __tablename__ = "policy"
    __table_args__ = (CheckConstraint("id = 1", name="ck_policy_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    save_token: Mapped[str] = mapped_column(
        String(36), nullable=False, default=lambda: str(uuid4())
    )
    saved_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=lambda: datetime.now(UTC)
    )
    short_term_tax_rate: Mapped[Decimal | None] = mapped_column(DecimalText())
    long_term_tax_rate: Mapped[Decimal | None] = mapped_column(DecimalText())
    st_loss_carryforward_usd: Mapped[Decimal] = mapped_column(
        DecimalText(), nullable=False, default=Decimal(0)
    )
    lt_loss_carryforward_usd: Mapped[Decimal] = mapped_column(
        DecimalText(), nullable=False, default=Decimal(0)
    )
    ytd_realized_st_usd: Mapped[Decimal] = mapped_column(
        DecimalText(), nullable=False, default=Decimal(0)
    )
    ytd_realized_lt_usd: Mapped[Decimal] = mapped_column(
        DecimalText(), nullable=False, default=Decimal(0)
    )
    target_retained_net_loss_usd: Mapped[Decimal] = mapped_column(
        DecimalText(), nullable=False, default=Decimal(3000)
    )
    min_tlh_loss_pct: Mapped[Decimal] = mapped_column(
        DecimalText(), nullable=False, default=Decimal("3.0")
    )
    min_tlh_loss_usd: Mapped[Decimal] = mapped_column(
        DecimalText(), nullable=False, default=Decimal("100.00")
    )
    gain_budget_usd: Mapped[Decimal | None] = mapped_column(DecimalText())
    max_incremental_tax_cost_usd: Mapped[Decimal | None] = mapped_column(DecimalText())
    stock_exit: Mapped[Literal["hold", "full"]] = mapped_column(
        String(4), nullable=False, default="hold", server_default=text("'hold'")
    )


class PolicySleeve(Base):
    __tablename__ = "policy_sleeve"
    __table_args__ = (
        UniqueConstraint("policy_id", "sleeve_key", name="uq_policy_sleeve_key"),
        UniqueConstraint("policy_id", "sort_order", name="uq_policy_sleeve_order"),
        Index(
            "uq_policy_sleeve_us_role",
            "policy_id",
            unique=True,
            sqlite_where=text("is_direct_index_container = 1"),
        ),
        Index(
            "uq_policy_sleeve_cash_role",
            "policy_id",
            unique=True,
            sqlite_where=text("is_cash_sleeve = 1"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    policy_id: Mapped[int] = mapped_column(
        ForeignKey("policy.id", ondelete="CASCADE"), nullable=False
    )
    sleeve_key: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False)
    target_pct: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    drift_band_pp: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    is_direct_index_container: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_cash_sleeve: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class PolicyAllowedSecurity(Base):
    __tablename__ = "policy_allowed_security"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    policy_id: Mapped[int] = mapped_column(Integer, nullable=False)
    sleeve_key: Mapped[str] = mapped_column(String(64), nullable=False)
    ticker: Mapped[str] = mapped_column(String(32), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        CheckConstraint("priority >= 0", name="ck_allowed_security_priority"),
        UniqueConstraint("ticker", name="uq_allowed_security_ticker"),
        UniqueConstraint(
            "policy_id", "sleeve_key", "priority", name="uq_allowed_security_sleeve_priority"
        ),
        ForeignKeyConstraint(
            ["policy_id", "sleeve_key"],
            ["policy_sleeve.policy_id", "policy_sleeve.sleeve_key"],
            name="fk_allowed_security_sleeve",
        ),
        ForeignKeyConstraint(["ticker"], ["security.ticker"], name="fk_allowed_security_ticker"),
        Index("ix_allowed_security_policy_sleeve", "policy_id", "sleeve_key"),
        Index(
            "uq_allowed_security_sleeve_ticker",
            "policy_id",
            "sleeve_key",
            "ticker",
            unique=True,
        ),
    )


class OptimizerRun(Base):
    __tablename__ = "optimizer_run"
    __table_args__ = (
        CheckConstraint(
            "status IN ('CREATED', 'COMPLETE', 'INFEASIBLE', 'TIMEOUT', 'FAILED')",
            name="ck_optimizer_run_status",
        ),
        Index("ix_optimizer_run_policy_asof", "policy_revision_id", "as_of"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    policy_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    source_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    as_of: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    proposed_trade_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    solver_version: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    batch_settings: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    warnings: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    input_fingerprint: Mapped[str | None] = mapped_column(String(128))
    frozen_input_bundle: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class OptimizerOperation(Base):
    __tablename__ = "optimizer_operation"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    stage: Mapped[str | None] = mapped_column(String(16))
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    proposed_trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    source_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(36), nullable=False)
    result_run_id: Mapped[str | None] = mapped_column(String(36))
    basket_revision: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str | None] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(String(64))
    message: Mapped[str | None] = mapped_column(Text)
    details: Mapped[Any] = mapped_column(JSON, nullable=True)


class RecommendationGroup(Base):
    __tablename__ = "recommendation_group"
    __table_args__ = (
        UniqueConstraint("run_id", "rank", name="uq_recommendation_group_rank"),
        Index("ix_recommendation_group_run_rank", "run_id", "rank"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("optimizer_run.id", ondelete="CASCADE"), nullable=False
    )
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    group_type: Mapped[str] = mapped_column(String(48), nullable=False)
    sleeve_key: Mapped[str | None] = mapped_column(String(64))
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    estimated_benefit_usd: Mapped[Decimal | None] = mapped_column(DecimalText())
    impact: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    dependencies: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    selected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class RecommendationLeg(Base):
    __tablename__ = "recommendation_leg"
    __table_args__ = (
        CheckConstraint("side IN ('BUY', 'SELL')", name="ck_recommendation_leg_side"),
        Index("ix_recommendation_leg_group", "group_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    group_id: Mapped[str] = mapped_column(
        ForeignKey("recommendation_group.id", ondelete="CASCADE"), nullable=False
    )
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"), nullable=False)
    security_id: Mapped[int] = mapped_column(ForeignKey("security.id"), nullable=False)
    side: Mapped[str] = mapped_column(String(4), nullable=False)
    shares: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    estimated_unit_price_usd: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    net_st_realized_usd: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    net_lt_realized_usd: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class RecommendationGroupLeg(Base):
    __tablename__ = "recommendation_group_leg"
    __table_args__ = (Index("ix_recommendation_group_leg_leg", "leg_id"),)

    group_id: Mapped[str] = mapped_column(
        ForeignKey("recommendation_group.id", ondelete="CASCADE"), primary_key=True
    )
    leg_id: Mapped[str] = mapped_column(
        ForeignKey("recommendation_leg.id", ondelete="CASCADE"), primary_key=True
    )


class RecommendationSelectedLot(Base):
    __tablename__ = "recommendation_selected_lot"
    __table_args__ = (
        UniqueConstraint("leg_id", "broker_lot_id", name="uq_selected_lot_leg_broker_id"),
        Index("ix_selected_lot_broker_id", "broker_lot_id"),
        CheckConstraint(
            "shares NOT LIKE '-%' AND shares <> '0'", name="ck_selected_lot_shares_positive"
        ),
        CheckConstraint("st_lt_term IN ('ST', 'LT')", name="ck_selected_lot_term"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    leg_id: Mapped[str] = mapped_column(
        ForeignKey("recommendation_leg.id", ondelete="CASCADE"), nullable=False
    )
    broker_lot_id: Mapped[str] = mapped_column(String(128), nullable=False)
    shares: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    acquired_date: Mapped[date] = mapped_column(Date, nullable=False)
    adjusted_basis_usd: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    st_lt_term: Mapped[str] = mapped_column(String(2), nullable=False)
    realized_pl_usd: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)

    selected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class ActivityEvent(Base):
    __tablename__ = "activity_event"
    __table_args__ = (
        Index("ix_activity_created_type", "created_at", "event_type"),
        Index("ix_activity_correlation", "correlation_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class OrderTicket(Base):
    """Reviewed local facts; run and transition IDs outlive their replaceable sources."""

    __tablename__ = "order_ticket"
    __table_args__ = (
        CheckConstraint("side IN ('BUY', 'SELL')", name="ck_order_ticket_side"),
        Index("ix_order_ticket_plan", "run_id", "basket_revision", "leg_id"),
    )

    client_order_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    account_key: Mapped[str] = mapped_column(
        String(128), ForeignKey("account.broker_account_id_key"), nullable=False
    )
    transition_id: Mapped[str] = mapped_column(String(36), nullable=False)
    transition_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    basket_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    leg_id: Mapped[str] = mapped_column(String(128), nullable=False)
    session_id: Mapped[str] = mapped_column(Text, nullable=False)
    side: Mapped[str] = mapped_column(String(4), nullable=False)
    ticker: Mapped[str] = mapped_column(Text, nullable=False)
    shares: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    estimated_unit_price_usd: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    estimated_notional_usd: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    estimated_gain_usd: Mapped[Decimal | None] = mapped_column(DecimalText())
    quote_as_of: Mapped[datetime | None] = mapped_column(UTCDateTime())
    quote_status: Mapped[str | None] = mapped_column(Text)
    proposed_trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    cash_usd: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    settled_buying_power_usd: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    review_digest: Mapped[str] = mapped_column(String(64), nullable=False)


class OrderTicketLot(Base):
    """Exact instructions, reserved only by a matching intent."""

    __tablename__ = "order_ticket_lot"

    client_order_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("order_ticket.client_order_id"), primary_key=True
    )
    lot_id: Mapped[str] = mapped_column(Text, primary_key=True)
    shares: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    # Set only at claim. Keep the original exposure unchanged through fill corrections.
    planned_term: Mapped[str | None] = mapped_column(String(2))
    planned_positive_usd: Mapped[str | None] = mapped_column(Text)
    acquired_date: Mapped[date | None] = mapped_column(Date)
    adjusted_basis_usd: Mapped[str | None] = mapped_column(Text)


class OrderPreview(Base):
    """Immutable app-projected evidence, never a raw broker response."""

    __tablename__ = "order_preview"

    client_order_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("order_ticket.client_order_id"), primary_key=True
    )
    preview_id: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    binding: Mapped[str] = mapped_column(String(64), nullable=False)


class OrderIntent(Base):
    """Rejected claims consume approval but no longer reserve lots or budget."""

    __tablename__ = "order_intent"
    __table_args__ = (
        CheckConstraint(
            "(broker_order_id IS NULL) = (receipt_at IS NULL)", name="ck_intent_receipt"
        ),
    )

    client_order_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("order_preview.client_order_id"), primary_key=True
    )
    request_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    claimed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    buy_debit_usd: Mapped[Decimal | None] = mapped_column(DecimalText())
    gross_gain_hold_usd: Mapped[str] = mapped_column(Text, nullable=False)
    positive_st_hold_usd: Mapped[str] = mapped_column(Text, nullable=False)
    positive_lt_hold_usd: Mapped[str] = mapped_column(Text, nullable=False)
    tax_hold_usd: Mapped[str] = mapped_column(Text, nullable=False)
    broker_order_id: Mapped[str | None] = mapped_column(Text, unique=True)
    receipt_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    rejection: Mapped[dict[str, int | str | None] | None] = mapped_column(JSON(none_as_null=True))


class OrderObservation(Base):
    """One bound List Orders observation with nested app-projected details."""

    __tablename__ = "order_observation"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_order_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("order_intent.client_order_id"), nullable=False
    )
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    order_type: Mapped[str] = mapped_column(Text, nullable=False)
    messages: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    details: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)


class OrderFillObservation(Base):
    """A repeated observation is not a new execution or an execution identity."""

    __tablename__ = "order_fill_observation"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    observation_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("order_observation.id"), nullable=False
    )
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    executed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    shares: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    price: Mapped[Decimal | None] = mapped_column(DecimalText())


class ReconciledSale(Base):
    """Accepted broker totals for all sales of one symbol on one trade date."""

    __tablename__ = "reconciled_sale"
    transition_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    ticker: Mapped[str] = mapped_column(Text, primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    accepted_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    gross: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    short: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    long: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)


class OrderLotContribution(Base):
    """Current verified totals per attributed lot, not individual fill observations."""

    __tablename__ = "order_lot_contribution"
    __table_args__ = (
        ForeignKeyConstraint(
            ["client_order_id", "lot_id"],
            ["order_ticket_lot.client_order_id", "order_ticket_lot.lot_id"],
        ),
    )

    client_order_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("order_intent.client_order_id"), primary_key=True
    )
    lot_id: Mapped[str] = mapped_column(Text, primary_key=True)
    shares: Mapped[Decimal] = mapped_column(DecimalText(), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    holding_start: Mapped[date] = mapped_column(Date, nullable=False)
    # Exact rational strings retain recurring allocated basis and fee amounts.
    gross_proceeds_usd: Mapped[str] = mapped_column(Text, nullable=False)
    adjusted_basis_usd: Mapped[str] = mapped_column(Text, nullable=False)
    fees_usd: Mapped[str] = mapped_column(Text, nullable=False)
