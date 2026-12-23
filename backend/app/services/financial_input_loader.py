from __future__ import annotations

import hashlib
import json
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Account,
    BrokerTransaction,
    CurrentPosition,
    CurrentQuote,
    CurrentTaxLot,
    ExposureCacheState,
    ExposureDimensionCoverage,
    ExposureListing,
    Policy,
    PolicyAllowedSecurity,
    PolicySleeve,
    Security,
    SecurityExposure,
    SyncState,
)
from app.domain.allocation import (
    AllocationPolicy,
    AllocationSleeve,
    AllowedSecurity,
    SecurityIdentity,
    SleeveAssignment,
    resolve_holding,
)
from app.domain.financial_inputs import (
    ETRADE_MARKET_QUOTES_MODE,
    AccountInput,
    ExposureCacheInput,
    ExposureDimensionCoverageInput,
    FinancialInputs,
    InputSourceMetadata,
    LookThroughExposureInput,
    LotInput,
    PolicyInput,
    PolicySettings,
    PositionInput,
    QuoteInput,
    SecurityInput,
    TransactionInput,
)
from app.services.errors import AppError
from app.services.ishares_market_data import share_class_ticker_key, us_listed_equity_ticker


def _fingerprint(value: object) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _coverage_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        try:
            return datetime.fromisoformat(value).date()
        except ValueError:
            return None


def _source_metadata(
    sync_state: SyncState | None, *, include_transactions: bool = True
) -> InputSourceMetadata:
    if sync_state is None:
        return InputSourceMetadata(
            transaction_history_complete=False if not include_transactions else None
        )
    coverage = sync_state.coverage if isinstance(sync_state.coverage, dict) else {}

    def coverage_flag(name: str) -> bool | None:
        value = coverage.get(name)
        return value if isinstance(value, bool) else None

    transactions_complete = coverage_flag("transactions")
    lookthrough_complete = coverage_flag("lookthrough")
    if not sync_state.complete:
        transactions_complete = False if transactions_complete is not None else None
        lookthrough_complete = False if lookthrough_complete is not None else None
    if not include_transactions:
        transactions_complete = False
    return InputSourceMetadata(
        sync_complete=sync_state.complete,
        sync_started_at=sync_state.started_at,
        sync_completed_at=sync_state.completed_at,
        prices_updated_at=sync_state.prices_updated_at,
        transaction_history_complete=transactions_complete,
        transaction_history_start_date=_coverage_date(
            coverage.get("transaction_history_start_date")
        ),
        transaction_history_end_date=_coverage_date(coverage.get("transaction_history_end_date")),
        lookthrough_complete=lookthrough_complete,
    )


def load_allocation_policy(session: Session, revision_id: int) -> AllocationPolicy:
    """Load policy lookup tables in three bounded queries; do not resolve through the ORM."""
    sleeves = session.scalars(
        select(PolicySleeve)
        .where(PolicySleeve.policy_id == revision_id)
        .order_by(PolicySleeve.sort_order, PolicySleeve.sleeve_key)
    ).all()
    allowed = session.scalars(
        select(PolicyAllowedSecurity)
        .where(PolicyAllowedSecurity.policy_id == revision_id)
        .order_by(
            PolicyAllowedSecurity.ticker, PolicyAllowedSecurity.priority, PolicyAllowedSecurity.id
        )
    ).all()
    return AllocationPolicy(
        sleeves=tuple(
            AllocationSleeve(
                key=row.sleeve_key,
                direct_index_container=row.is_direct_index_container,
                cash_sleeve=row.is_cash_sleeve,
                display_name=row.display_name,
                sort_order=row.sort_order,
                target_pct=row.target_pct,
                drift_band_pp=row.drift_band_pp,
            )
            for row in sleeves
        ),
        allowed_securities=tuple(
            AllowedSecurity(
                ticker=row.ticker,
                sleeve_key=row.sleeve_key,
                priority=row.priority,
            )
            for row in allowed
        ),
    )


def load_policy_input(session: Session, revision: Policy) -> PolicyInput:
    allocation = load_allocation_policy(session, revision.id)
    settings = PolicySettings(
        short_term_tax_rate=revision.short_term_tax_rate,
        long_term_tax_rate=revision.long_term_tax_rate,
        st_loss_carryforward_usd=revision.st_loss_carryforward_usd,
        lt_loss_carryforward_usd=revision.lt_loss_carryforward_usd,
        ytd_realized_st_usd=revision.ytd_realized_st_usd,
        ytd_realized_lt_usd=revision.ytd_realized_lt_usd,
        target_retained_net_loss_usd=revision.target_retained_net_loss_usd,
        min_tlh_loss_pct=revision.min_tlh_loss_pct,
        min_tlh_loss_usd=revision.min_tlh_loss_usd,
        gain_budget_usd=revision.gain_budget_usd,
        max_incremental_tax_cost_usd=revision.max_incremental_tax_cost_usd,
        stock_exit=revision.stock_exit,
    )
    return PolicyInput(
        revision_id=revision.save_token,
        allocation=allocation,
        settings=settings,
        revision_number=None,
        status="",
        created_at=revision.saved_at,
        activated_at=revision.saved_at,
    )


def load_financial_inputs(
    session: Session,
    account: Account,
    sync_state: SyncState | None,
    revision: Policy | None,
    proposed_trade_date: date,
    *,
    include_tax_lots: bool = True,
    include_transactions: bool = True,
    require_resolved_assignments: bool = True,
) -> FinancialInputs:
    """Bulk-load current relational inputs once and map them to immutable domain values."""
    securities = session.scalars(select(Security).order_by(Security.ticker)).all()
    quotes = session.scalars(select(CurrentQuote).order_by(CurrentQuote.security_id)).all()
    positions = session.scalars(
        select(CurrentPosition)
        .where(CurrentPosition.account_id == account.id)
        .order_by(CurrentPosition.security_id)
    ).all()
    lots = (
        session.scalars(
            select(CurrentTaxLot)
            .where(CurrentTaxLot.account_id == account.id)
            .order_by(CurrentTaxLot.broker_lot_id)
        ).all()
        if include_tax_lots
        else []
    )
    transactions = (
        session.scalars(
            select(BrokerTransaction)
            .where(BrokerTransaction.account_id == account.id)
            .order_by(BrokerTransaction.trade_date, BrokerTransaction.transaction_time)
        ).all()
        if include_transactions
        else []
    )
    security_by_id = {row.id: row for row in securities}
    held_tickers_by_key: dict[str, set[str]] = {}
    for position in positions:
        security = security_by_id.get(position.security_id)
        if security is not None and security.asset_type == "EQUITY":
            held_tickers_by_key.setdefault(share_class_ticker_key(security.ticker), set()).add(
                security.ticker
            )
    held_aliases = {
        key: ticker
        for key, tickers in held_tickers_by_key.items()
        if len(tickers) == 1
        for ticker in tickers
    }
    exposures = session.execute(
        select(SecurityExposure, Security.ticker)
        .join(Security, Security.id == SecurityExposure.security_id)
        .order_by(
            Security.ticker,
            SecurityExposure.dimension,
            SecurityExposure.exposure_key,
            SecurityExposure.provider,
            SecurityExposure.as_of_date,
        )
    ).all()
    exposure_inputs = tuple(
        LookThroughExposureInput(
            ticker=ticker,
            dimension=row.dimension,
            exposure_key=(
                held_aliases.get(row.exposure_key, row.exposure_key)
                if row.provider == "ishares" and row.dimension == "security"
                else row.exposure_key
            ),
            weight=row.weight,
            provider=row.provider,
            as_of_date=row.as_of_date,
        )
        for row, ticker in exposures
    )
    cache_state_rows = session.execute(
        select(ExposureCacheState, ExposureDimensionCoverage)
        .outerjoin(
            ExposureDimensionCoverage,
            ExposureDimensionCoverage.ticker == ExposureCacheState.ticker,
        )
        .order_by(ExposureCacheState.ticker, ExposureDimensionCoverage.dimension)
    ).all()
    successful_cache_states: dict[str, tuple[str, date, int]] = {}
    cache_dimensions: dict[str, list[ExposureDimensionCoverageInput]] = {}
    for cache_state, dimension_coverage in cache_state_rows:
        if (
            cache_state.publication_revision <= 0
            or cache_state.provider is None
            or cache_state.as_of_date is None
        ):
            continue
        successful_cache_states[cache_state.ticker] = (
            cache_state.provider,
            cache_state.as_of_date,
            cache_state.publication_revision,
        )
        if dimension_coverage is not None:
            cache_dimensions.setdefault(cache_state.ticker, []).append(
                ExposureDimensionCoverageInput(
                    dimension=dimension_coverage.dimension,
                    complete=dimension_coverage.complete,
                    covered_weight=dimension_coverage.covered_weight,
                    observed_item_count=dimension_coverage.observed_item_count,
                    scope_item_count=dimension_coverage.scope_item_count,
                    provider_universe_verified=dimension_coverage.provider_universe_verified,
                )
            )
    unclassified_security_ids = {
        security.id for security in securities if security.asset_type == "UNCLASSIFIED"
    }
    if require_resolved_assignments and any(
        position.security_id in unclassified_security_ids for position in positions
    ):
        raise AppError(
            "unclassified_holdings_present",
            "Recommendations are blocked while an unclassified noncash holding is present",
            status_code=422,
            details={"reason": "unclassified_non_cash_holdings"},
        )
    policy = (
        load_policy_input(session, revision)
        if revision is not None
        else PolicyInput("", AllocationPolicy((), ()), PolicySettings())
    )
    benchmark = policy.stock_exit_limits.benchmark
    benchmark_tickers = {
        row.exposure_key
        for row in exposure_inputs
        if row.ticker == benchmark and row.dimension == "security"
    }
    sectors: dict[str, set[str | None]] = {}
    for symbol, exchange, name, sector in session.execute(
        select(
            ExposureListing.ticker,
            ExposureListing.exchange,
            ExposureListing.name,
            ExposureListing.sector,
        ).where(ExposureListing.fund_ticker == benchmark)
    ):
        key = us_listed_equity_ticker(symbol, exchange, name)
        if key and successful_cache_states.get(benchmark, (None,))[0] == "ishares":
            key = held_aliases.get(key, key)
        if key and key in benchmark_tickers:
            sectors.setdefault(key, set()).add(sector if sector not in {"", "-", "—"} else None)
    benchmark_sectors = tuple(
        (key, sector)
        for key, labels in sorted(sectors.items())
        if len(labels) == 1
        for sector in labels
        if sector is not None
    )
    exposure_cache_inputs = tuple(
        ExposureCacheInput(
            ticker=ticker,
            provider=provider,
            as_of_date=as_of_date,
            dimensions=tuple(cache_dimensions.get(ticker, ())),
            publication_revision=publication_revision,
            sector_by_ticker=benchmark_sectors if ticker == benchmark else (),
        )
        for ticker, (provider, as_of_date, publication_revision) in sorted(
            successful_cache_states.items()
        )
    )

    assignment_by_id: dict[int, SleeveAssignment | None] = {}
    for position in positions:
        security = security_by_id.get(position.security_id)
        if security is None:
            raise AppError(
                "current_state_inconsistent",
                "A current position references an unknown security",
                status_code=409,
            )
        resolution = (
            resolve_holding(
                policy.allocation,
                SecurityIdentity(security.ticker, security.asset_type, security.is_completion_etf),
            )
            if revision is not None
            else None
        )
        assignment = resolution.assignment if resolution is not None else None
        if assignment is None and require_resolved_assignments:
            raise AppError(
                "unassigned_holding",
                "Every current holding must resolve to an active policy sleeve",
                status_code=422,
                details={
                    "ticker": security.ticker,
                    "reason": resolution.reason if resolution is not None else "no_active_policy",
                },
            )
        assignment_by_id[security.id] = assignment
    quote_inputs = tuple(
        QuoteInput(
            ticker=security_by_id[row.security_id].ticker,
            bid_usd=row.bid_usd,
            ask_usd=row.ask_usd,
            last_usd=row.last_usd,
            source=row.source,
            as_of=row.as_of,
            quality=row.quality,
            sync_generation=row.sync_generation,
            quote_status=row.quote_status,
        )
        for row in quotes
        if row.security_id in security_by_id
    )
    position_inputs = tuple(
        PositionInput(
            ticker=security_by_id[row.security_id].ticker,
            asset_type=security_by_id[row.security_id].asset_type,
            is_completion_etf=security_by_id[row.security_id].is_completion_etf,
            shares=row.shares,
            sync_generation=row.sync_generation,
            as_of=row.as_of,
            market_value_usd=row.market_value_usd,
            assignment=assignment_by_id[row.security_id],
        )
        for row in positions
        if row.security_id in security_by_id
    )
    lot_inputs = tuple(
        LotInput(
            ticker=security_by_id[row.security_id].ticker,
            broker_lot_id=row.broker_lot_id,
            acquired_date=row.acquired_date,
            shares=row.shares,
            adjusted_unit_basis_usd=row.adjusted_unit_basis_usd,
            broker_total_cost_usd=row.broker_total_cost_usd,
            broker_wash_adjustment_usd=row.broker_wash_adjustment_usd,
            source=row.source,
            as_of=row.as_of,
            fractional_cleanup_unsupported=row.fractional_cleanup_unsupported,
            quality_flags=tuple(row.quality_flags),
            sync_generation=row.sync_generation,
        )
        for row in lots
        if row.security_id in security_by_id
    )
    transaction_inputs = tuple(
        TransactionInput(
            broker_transaction_key=row.broker_transaction_key,
            ticker=security_by_id[row.security_id].ticker,
            transaction_kind=row.transaction_kind,
            transaction_time=row.transaction_time,
            trade_date=row.trade_date,
            shares=row.shares,
            amount_usd=row.amount_usd,
            realized_pl_usd=row.realized_pl_usd,
            is_acquisition=row.is_acquisition,
            broker_lot_id=row.broker_lot_id,
            source=row.source,
        )
        for row in transactions
        if row.security_id in security_by_id
    )
    return FinancialInputs(
        account=AccountInput(
            local_account_id=account.id,
            account_key_fingerprint=_fingerprint(account.broker_account_id_key),
            display_name=account.display_name,
            account_type=account.account_type,
            tax_treatment=account.tax_treatment,
            source=account.source,
            as_of=account.as_of,
            cash_usd=account.cash_usd,
            settled_buying_power_usd=account.settled_buying_power_usd,
        ),
        source_generation=sync_state.current_generation if sync_state is not None else 0,
        proposed_trade_date=proposed_trade_date,
        policy=policy,
        securities=tuple(
            SecurityInput(
                SecurityIdentity(row.ticker, row.asset_type, row.is_completion_etf),
                row.id,
                row.tradable,
            )
            for row in securities
        ),
        positions=position_inputs,
        lots=lot_inputs,
        quotes=quote_inputs,
        transactions=transaction_inputs,
        exposures=exposure_inputs,
        source_metadata=_source_metadata(sync_state, include_transactions=include_transactions),
        exposure_cache=exposure_cache_inputs,
        pricing_mode=ETRADE_MARKET_QUOTES_MODE if account.source.upper() == "ETRADE" else None,
    )
