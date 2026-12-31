from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import delete, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.broker.etrade_read import EtradeReadAdapter, EtradeTransactionHistory
from app.broker.protocol import ReadOnlyBroker
from app.db.models import (
    Account,
    ActivityEvent,
    BrokerTransaction,
    CurrentPosition,
    CurrentQuote,
    CurrentTaxLot,
    ExposureCacheState,
    Policy,
    Security,
    SecurityExposure,
    SyncOperation,
    SyncState,
)
from app.domain.allocation import SecurityIdentity
from app.domain.financial_inputs import SecurityInput, configured_buy_candidates_from
from app.schemas import (
    BrokerSnapshot,
    LotCacheStatusResponse,
    PriceRefreshResponse,
    SyncResponseDTO,
    SyncScope,
    TransactionInput,
)
from app.schemas import QuoteInput as SnapshotQuoteInput
from app.services.errors import AppError
from app.services.financial_input_loader import load_allocation_policy


def _eligible_etrade_candidates(session: Session, policy: Policy) -> set[str]:
    allocation = load_allocation_policy(session, policy.id)
    candidate_tickers = {row.ticker.upper() for row in allocation.allowed_securities}
    securities = tuple(
        SecurityInput(
            SecurityIdentity(row.ticker, row.asset_type, row.is_completion_etf),
            row.id,
            row.tradable,
        )
        for row in session.scalars(select(Security).where(Security.ticker.in_(candidate_tickers)))
    )
    return {
        candidate.ticker for candidate in configured_buy_candidates_from(allocation, securities)
    }


def _fetch_etrade_quotes(
    broker: EtradeReadAdapter, symbols: set[str], *, required: set[str]
) -> tuple[list[SnapshotQuoteInput], list[str]]:
    tickers = sorted(symbols)
    if not tickers:
        return [], []
    try:
        quotes = broker.get_quotes((), tickers)
    except AppError:
        raise
    except Exception as exc:
        raise AppError(
            "etrade_quote_read_failed",
            "E*TRADE quotes could not be fetched; prior prices were retained",
            status_code=502,
            details={"tickers": tickers},
        ) from exc
    requested = set(tickers)
    accepted_records = tuple(
        record
        for record in quotes.records
        if record.as_of is not None
        and record.as_of.utcoffset() == UTC.utcoffset(record.as_of)
        and record.quality == "good"
        and record.last_usd is not None
        and record.last_usd.is_finite()
        and record.last_usd > 0
    )
    accepted_tickers = {record.ticker for record in accepted_records}
    failed = set(quotes.missing_symbols) | set(quotes.unusable_symbols)
    affected = sorted(failed | (requested - accepted_tickers))
    if (
        set(quotes.requested_symbols) != requested
        or len(accepted_records) != len(accepted_tickers)
        or not (accepted_tickers | failed) <= requested
        or bool(accepted_tickers & failed)
        or not required <= accepted_tickers
    ):
        raise AppError(
            "etrade_sync_quote_unavailable",
            f"E*TRADE quotes are missing or unusable for {', '.join(affected or tickers)}; prior prices were retained",
            status_code=502,
            details={"tickers": affected or list(tickers)},
        )
    snapshot_quotes = []
    for record in accepted_records:
        assert record.as_of is not None
        snapshot_quotes.append(
            SnapshotQuoteInput(
                ticker=record.ticker,
                last_usd=record.last_usd,
                source="ETRADE",
                as_of=record.as_of,
                quality=record.quality,
                quote_status=record.quote_status_source
                if isinstance(record.quote_status_source, str)
                else None,
            )
        )
    return snapshot_quotes, affected


PricingBase = tuple[int, datetime | None, tuple[str, ...]]


def _pricing_base(session: Session) -> PricingBase:
    state = session.get(SyncState, 1)
    if state is None:
        return (0, None, ())
    return (state.current_generation, state.prices_updated_at, state.unrefreshed_tickers)


def _assert_pricing_base(session: Session, expected: PricingBase) -> None:
    if _pricing_base(session) != expected:
        raise AppError(
            "etrade_pricing_inputs_changed",
            "Portfolio or prices changed during the broker read; retry the requested action",
            status_code=409,
        )


def _current_quote(security_id: int, quote: SnapshotQuoteInput, generation: int) -> CurrentQuote:
    return CurrentQuote(
        security_id=security_id,
        bid_usd=quote.bid_usd,
        ask_usd=quote.ask_usd,
        last_usd=quote.last_usd,
        source=quote.source,
        as_of=quote.as_of,
        quality=quote.quality,
        quote_status=quote.quote_status,
        sync_generation=generation,
    )


def _has_usable_etrade_quote(quote: CurrentQuote, generation: int) -> bool:
    return (
        quote.quality == "good"
        and quote.sync_generation == generation
        and quote.source.upper() == "ETRADE"
        and quote.as_of.utcoffset() == UTC.utcoffset(quote.as_of)
        and quote.last_usd is not None
        and quote.last_usd.is_finite()
        and quote.last_usd > 0
    )


def refresh_prices(
    factory: sessionmaker[Session], broker: EtradeReadAdapter
) -> PriceRefreshResponse:
    with factory() as session:
        account = session.get(Account, 1)
        state = session.get(SyncState, 1)
        if (
            account is None
            or account.source.upper() != "ETRADE"
            or state is None
            or not state.complete
            or state.current_generation < 1
        ):
            raise AppError(
                "portfolio_sync_required",
                "Run Sync All before refreshing prices",
                status_code=409,
            )
        base = _pricing_base(session)
        holdings = {
            ticker.upper(): security_id
            for ticker, security_id in session.execute(
                select(Security.ticker, Security.id)
                .join(CurrentPosition, CurrentPosition.security_id == Security.id)
                .where(CurrentPosition.account_id == account.id)
            )
        }

    quotes, unrefreshed = _fetch_etrade_quotes(broker, set(holdings), required=set())
    with factory.begin() as session:
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        _assert_pricing_base(session, base)
        state = session.get(SyncState, 1)
        assert state is not None
        if quotes:
            updated_ids = [holdings[quote.ticker] for quote in quotes]
            session.execute(delete(CurrentQuote).where(CurrentQuote.security_id.in_(updated_ids)))
            session.add_all(
                _current_quote(holdings[quote.ticker], quote, base[0]) for quote in quotes
            )
        coverage = {**state.coverage}
        if unrefreshed:
            coverage["unrefreshed_tickers"] = unrefreshed
            if quotes and coverage.get("quotes") is not True:
                remaining_ids = {holdings[ticker] for ticker in unrefreshed}
                retained_quotes = session.scalars(
                    select(CurrentQuote).where(CurrentQuote.security_id.in_(remaining_ids))
                )
                covered_remaining = {
                    row.security_id
                    for row in retained_quotes
                    if _has_usable_etrade_quote(row, base[0])
                }
                if covered_remaining == remaining_ids:
                    coverage["quotes"] = True
        else:
            coverage.pop("unrefreshed_tickers", None)
            coverage["quotes"] = True
        if quotes or not holdings:
            state.prices_updated_at = datetime.now(UTC)
        state.coverage = coverage
        return PriceRefreshResponse(
            prices_updated_at=state.prices_updated_at, unrefreshed_tickers=unrefreshed
        )


def get_lot_cache_status(session: Session) -> LotCacheStatusResponse:
    account = session.get(Account, 1)
    state = session.get(SyncState, 1)
    positions = (
        session.scalars(
            select(CurrentPosition)
            .where(CurrentPosition.account_id == 1)
            .order_by(CurrentPosition.security_id)
        ).all()
        if account is not None
        else []
    )
    lots = (
        session.scalars(
            select(CurrentTaxLot)
            .where(CurrentTaxLot.account_id == 1)
            .order_by(CurrentTaxLot.broker_lot_id)
        ).all()
        if account is not None
        else []
    )
    position_by_security = {position.security_id: position for position in positions}
    lots_by_security: dict[int, list[CurrentTaxLot]] = defaultdict(list)
    orphan_lot = False
    for lot in lots:
        if lot.security_id not in position_by_security:
            orphan_lot = True
        lots_by_security[lot.security_id].append(lot)
    generation = state.current_generation if state is not None else None
    covered = 0
    rows_current = generation is not None and generation > 0
    for position in positions:
        position_lots = lots_by_security.get(position.security_id, [])
        lineage = position.sync_generation == generation and all(
            lot.sync_generation == generation for lot in position_lots
        )
        try:
            quantities = (
                position.shares.is_finite()
                and position.shares > 0
                and bool(position_lots)
                and all(lot.shares.is_finite() and lot.shares > 0 for lot in position_lots)
            )
        except ArithmeticError, TypeError, ValueError:
            quantities = False
        if lineage and quantities:
            covered += 1
        else:
            rows_current = False
    if orphan_lot or any(lot.sync_generation != generation for lot in lots):
        rows_current = False
    coverage = (
        account is not None
        and generation is not None
        and generation > 0
        and not orphan_lot
        and covered == len(positions)
        and rows_current
    )
    provenance = (
        account is not None
        and generation is not None
        and generation > 0
        and state is not None
        and state.complete
        and state.completed_at is not None
        and account.as_of is not None
    )
    freshness = "unknown" if not provenance else ("current" if coverage else "stale")
    return LotCacheStatusResponse(
        freshness=freshness,
        current_generation=generation,
        cache_revision=None,
        source_generation=generation if provenance else None,
        source_as_of=account.as_of if provenance and account is not None else None,
        cached_at=state.completed_at if provenance and state is not None else None,
        last_attempted_at=state.last_attempted_at if state is not None else None,
        last_error_code=state.last_error_code if state is not None else None,
        last_error_summary=state.last_error_summary if state is not None else None,
        position_count=len(positions),
        covered_position_count=covered,
        lot_count=len(lots),
        quantity_coverage_complete=coverage,
    )


REQUIRED_COVERAGE = ("positions", "lots", "transactions", "balances")
HISTORY_FIELDS = {"transactions", "transaction_history_start_date", "transaction_history_end_date"}


def validate_snapshot(snapshot: BrokerSnapshot, *, include_history: bool = True) -> None:
    """Validate a complete single-account payload before opening a publication transaction."""
    required_coverage = REQUIRED_COVERAGE + (
        () if snapshot.source.upper() == "ETRADE" else ("quotes",)
    )
    missing = [
        key
        for key in required_coverage
        if (include_history or key != "transactions") and not getattr(snapshot.coverage, key)
    ]
    if missing:
        raise AppError(
            "incomplete_sync",
            "Broker snapshot is incomplete; current state was not changed",
            status_code=422,
            details={"incomplete_sections": missing},
        )
    if snapshot.cash_usd < 0 or snapshot.settled_buying_power_usd < 0:
        raise AppError(
            "invalid_sync_payload", "Broker balances cannot be negative", status_code=422
        )

    positions = {position.ticker: position for position in snapshot.positions}
    if len(positions) != len(snapshot.positions):
        raise AppError(
            "duplicate_position", "Broker snapshot contains duplicate positions", status_code=422
        )
    lot_tickers: set[str] = set()
    lot_ids = [lot.broker_lot_id for lot in snapshot.lots]
    if len(set(lot_ids)) != len(lot_ids):
        raise AppError(
            "duplicate_lot", "Broker snapshot contains duplicate broker lot IDs", status_code=422
        )
    for lot in snapshot.lots:
        if lot.ticker not in positions:
            raise AppError(
                "orphan_lot",
                "Every open lot must belong to a reported current position",
                status_code=422,
                details={"ticker": lot.ticker},
            )
        if not lot.broker_lot_id.strip() or lot.shares <= 0:
            raise AppError(
                "incomplete_lot",
                "Open lots require a broker ID and positive shares",
                status_code=422,
            )
        if lot.adjusted_unit_basis_usd < 0:
            raise AppError(
                "invalid_lot_basis", "Adjusted lot basis cannot be negative", status_code=422
            )

        total_cost = lot.broker_total_cost_usd
        if lot.source.upper() == "ETRADE" and total_cost is None:
            raise AppError(
                "invalid_lot_basis",
                "E*TRADE lots require an authoritative total cost",
                status_code=422,
            )
        if total_cost is not None and (not total_cost.is_finite() or total_cost < 0):
            raise AppError(
                "invalid_lot_basis",
                "Broker lot total cost must be finite and nonnegative",
                status_code=422,
            )
        lot_tickers.add(lot.ticker)

    for ticker, position in positions.items():
        if position.shares <= 0 or position.market_value_usd < 0:
            raise AppError(
                "invalid_position",
                "Positions require positive shares and nonnegative value",
                status_code=422,
            )
        if ticker not in lot_tickers:
            raise AppError(
                "incomplete_lots",
                "Each current position requires at least one open lot",
                status_code=422,
                details={"ticker": ticker},
            )

    quote_tickers = [quote.ticker for quote in snapshot.quotes]
    if len(set(quote_tickers)) != len(quote_tickers):
        raise AppError(
            "duplicate_quote", "Broker snapshot contains duplicate quotes", status_code=422
        )
    quotes = {quote.ticker: quote for quote in snapshot.quotes}
    if snapshot.coverage.quotes:
        for ticker in positions:
            quote = quotes.get(ticker)
            if quote is None or quote.last_usd is None or quote.last_usd <= 0:
                raise AppError(
                    "missing_quote",
                    "Each held position requires a current positive last quote",
                    status_code=422,
                    details={"ticker": ticker},
                )
    for quote in snapshot.quotes:
        if any(
            value is not None and value <= 0
            for value in (quote.bid_usd, quote.ask_usd, quote.last_usd)
        ):
            raise AppError(
                "invalid_quote", "Quote prices must be positive when provided", status_code=422
            )
        if quote.bid_usd and quote.ask_usd and quote.bid_usd > quote.ask_usd:
            raise AppError("invalid_quote", "Quote bid cannot exceed ask", status_code=422)

    _validate_transactions(snapshot.transactions)

    exposure_keys = [
        (item.ticker, item.dimension, item.exposure_key, item.provider)
        for item in snapshot.exposures
    ]
    if len(set(exposure_keys)) != len(exposure_keys):
        raise AppError(
            "duplicate_exposure",
            "Look-through data contains duplicate exposure rows",
            status_code=422,
        )
    if any(item.weight < 0 for item in snapshot.exposures):
        raise AppError(
            "invalid_exposure", "Look-through weights cannot be negative", status_code=422
        )


def _security_for_ticker(
    session: Session,
    ticker: str,
    asset_type: str,
    *,
    from_current_position: bool = False,
    is_completion_etf: bool = False,
    cusip: str | None = None,
    isin: str | None = None,
) -> Security:
    security = session.scalar(select(Security).where(Security.ticker == ticker))
    if security is None:
        security = Security(
            ticker=ticker,
            asset_type=asset_type,
            is_completion_etf=is_completion_etf or ticker in {"VB", "VXF"},
            cusip=cusip,
            isin=isin,
        )
        session.add(security)
        session.flush()
    else:
        if security.asset_type != asset_type:
            if "UNCLASSIFIED" in {security.asset_type, asset_type}:
                if from_current_position:
                    security.asset_type = asset_type
            elif ticker in {"VB", "VXF"}:
                raise AppError(
                    "security_type_mismatch",
                    "Broker security metadata conflicts with stored type",
                    status_code=422,
                )
        security.is_completion_etf = (
            security.is_completion_etf or is_completion_etf or ticker in {"VB", "VXF"}
        )
        security.cusip = security.cusip or cusip
        security.isin = security.isin or isin
    return security


def _record_failure(
    factory: sessionmaker[Session],
    *,
    error: AppError,
    scope: SyncScope,
    correlation_id: str,
    started_at: datetime,
    operation_id: str | None,
) -> None:
    code, summary = error.code, error.message
    with factory.begin() as session:
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        state = session.get(SyncState, 1)
        if state is None:
            state = SyncState(id=1, current_generation=0, coverage={}, complete=False)
            session.add(state)
        if operation_id is not None:
            operation = session.get_one(SyncOperation, operation_id)
            operation.status = "failed"
            operation.error = {
                "code": code,
                "message": summary,
                "details": error.details,
                "correlation_id": correlation_id,
            }
        latest_attempt = state.last_attempted_at
        status_ignored = latest_attempt is not None and started_at < latest_attempt
        if not status_ignored:
            state.last_attempted_at = started_at
            state.last_error_code = code
            state.last_error_summary = summary[:500]
        session.add(
            ActivityEvent(
                id=str(uuid4()),
                created_at=datetime.now(UTC),
                event_type="sync",
                status="failed",
                correlation_id=correlation_id,
                details={
                    "scope": scope,
                    "code": code,
                    "message": summary[:500],
                    "attempt_started_at": started_at.isoformat(),
                    "status_ignored": status_ignored,
                },
            )
        )


def _validate_transactions(transactions: Sequence[TransactionInput]) -> None:
    transaction_keys: set[str] = set()
    for transaction in transactions:
        key = transaction.broker_transaction_key
        if key in transaction_keys:
            raise AppError(
                "duplicate_transaction",
                f"Broker snapshot contains duplicate transaction ID {key!r} "
                f"({transaction.transaction_kind} {transaction.ticker!r} on {transaction.trade_date})",
                status_code=422,
            )
        transaction_keys.add(key)
    if any(not key.strip() for key in transaction_keys):
        raise AppError(
            "incomplete_transaction",
            "Broker transactions require stable broker IDs",
            status_code=422,
        )


def _publish_transactions(session: Session, transactions: Sequence[TransactionInput]) -> None:
    if not transactions:
        return
    tickers = {transaction.ticker for transaction in transactions}
    securities = {
        row.ticker: row
        for row in session.scalars(select(Security).where(Security.ticker.in_(tickers)))
    }
    for transaction in transactions:
        security = securities.get(transaction.ticker)
        if security is None:
            security = _security_for_ticker(session, transaction.ticker, "EQUITY")
            securities[transaction.ticker] = security
        existing = session.scalar(
            select(BrokerTransaction).where(
                BrokerTransaction.broker_transaction_key == transaction.broker_transaction_key
            )
        )
        if existing is None:
            existing = BrokerTransaction(
                broker_transaction_key=transaction.broker_transaction_key,
                account_id=1,
                security_id=security.id,
                transaction_kind=transaction.transaction_kind,
                transaction_time=transaction.transaction_time,
                trade_date=transaction.trade_date,
                shares=transaction.shares,
                amount_usd=transaction.amount_usd,
                realized_pl_usd=transaction.realized_pl_usd,
                is_acquisition=transaction.is_acquisition,
                broker_lot_id=transaction.broker_lot_id,
                source=transaction.source,
            )
            session.add(existing)
        else:
            existing.security_id = security.id
            existing.transaction_kind = transaction.transaction_kind
            existing.transaction_time = transaction.transaction_time
            existing.trade_date = transaction.trade_date
            existing.shares = transaction.shares
            existing.amount_usd = transaction.amount_usd
            existing.realized_pl_usd = transaction.realized_pl_usd
            existing.is_acquisition = transaction.is_acquisition
            existing.broker_lot_id = transaction.broker_lot_id
            existing.source = transaction.source


def _publish_holdings(
    session: Session,
    snapshot: BrokerSnapshot,
    account: Account | None,
    state: SyncState,
    generation: int,
    keep_prices: bool,
    publication_hook: Callable[[], None] | None,
) -> Account:
    coverage = snapshot.coverage.model_dump(mode="json")
    if not snapshot.exposures:
        cached_lookthrough = state.coverage.get("lookthrough")
        if type(cached_lookthrough) is bool:
            coverage["lookthrough"] = cached_lookthrough
    # All destructive changes are after payload validation and remain transaction-scoped.
    cache_managed_tickers: set[str] = set()
    if snapshot.exposures:
        cache_managed_tickers = set(
            session.scalars(
                select(ExposureCacheState.ticker).where(
                    ExposureCacheState.publication_revision > 0,
                    ExposureCacheState.provider.is_not(None),
                    ExposureCacheState.as_of_date.is_not(None),
                )
            ).all()
        )
    session.execute(delete(CurrentTaxLot))
    session.execute(delete(CurrentPosition))
    if not keep_prices:
        session.execute(delete(CurrentQuote))
    if publication_hook is not None:
        publication_hook()

    if account is None:
        account = Account(
            id=1,
            broker_account_id_key=snapshot.account_id_key,
            display_name=snapshot.display_name,
            account_type=snapshot.account_type,
            tax_treatment=snapshot.tax_treatment,
            cash_usd=snapshot.cash_usd,
            settled_buying_power_usd=snapshot.settled_buying_power_usd,
            source=snapshot.source,
            as_of=snapshot.as_of,
        )
        session.add(account)
    else:
        account.display_name = snapshot.display_name
        account.account_type = snapshot.account_type
        account.tax_treatment = snapshot.tax_treatment
        account.cash_usd = snapshot.cash_usd
        account.settled_buying_power_usd = snapshot.settled_buying_power_usd
        account.source = snapshot.source
        account.as_of = snapshot.as_of
    session.flush()

    securities: dict[str, Security] = {}
    for position in snapshot.positions:
        security = _security_for_ticker(
            session,
            position.ticker,
            position.asset_type,
            from_current_position=True,
            is_completion_etf=position.is_completion_etf,
            cusip=position.cusip,
            isin=position.isin,
        )
        securities[position.ticker] = security
        session.add(
            CurrentPosition(
                account_id=1,
                security_id=security.id,
                shares=position.shares,
                market_value_usd=position.market_value_usd,
                sync_generation=generation,
                as_of=position.as_of if position.as_of is not None else snapshot.as_of,
                broker_position_id=position.broker_position_id,
                broker_product_id=position.broker_product_id,
            )
        )
    for lot in snapshot.lots:
        security = securities[lot.ticker]
        fractional = lot.shares != lot.shares.to_integral_value()
        session.add(
            CurrentTaxLot(
                account_id=1,
                broker_lot_id=lot.broker_lot_id,
                security_id=security.id,
                acquired_date=lot.acquired_date,
                shares=lot.shares,
                adjusted_unit_basis_usd=lot.adjusted_unit_basis_usd,
                broker_wash_adjustment_usd=lot.broker_wash_adjustment_usd,
                source=lot.source,
                as_of=lot.as_of,
                quality_flags=lot.quality_flags,
                fractional_cleanup_unsupported=fractional,
                sync_generation=generation,
                broker_total_cost_usd=lot.broker_total_cost_usd,
                broker_total_cost_source_usd=lot.broker_total_cost_usd,
                broker_acquired_date_source=lot.broker_acquired_date_source,
            )
        )
    for quote in snapshot.quotes:
        security = securities.get(quote.ticker)
        if security is None:
            security = _security_for_ticker(session, quote.ticker, "ETF")
            securities[quote.ticker] = security
        session.add(_current_quote(security.id, quote, generation))

    if snapshot.exposures:
        session.execute(
            delete(SecurityExposure).where(
                SecurityExposure.security_id.not_in(
                    select(Security.id).where(Security.ticker.in_(cache_managed_tickers))
                )
            )
        )
        for exposure in snapshot.exposures:
            if exposure.ticker in cache_managed_tickers:
                continue
            security = securities.get(exposure.ticker) or _security_for_ticker(
                session, exposure.ticker, "ETF"
            )
            securities[exposure.ticker] = security
            session.add(
                SecurityExposure(
                    security_id=security.id,
                    dimension=exposure.dimension,
                    exposure_key=exposure.exposure_key,
                    weight=exposure.weight,
                    provider=exposure.provider,
                    as_of_date=exposure.as_of_date,
                )
            )

    if keep_prices:
        for key in HISTORY_FIELDS & state.coverage.keys():
            coverage[key] = state.coverage[key]
        held = {position.ticker for position in snapshot.positions}
        policy = session.get(Policy, 1)
        candidates = _eligible_etrade_candidates(session, policy) if policy else set()
        applicable = select(Security.id).where(Security.ticker.in_(held | candidates))
        session.execute(delete(CurrentQuote).where(CurrentQuote.security_id.not_in(applicable)))
        quoted = {
            ticker
            for ticker, quote in session.execute(
                select(Security.ticker, CurrentQuote).join(
                    CurrentQuote, CurrentQuote.security_id == Security.id
                )
            )
            if _has_usable_etrade_quote(quote, state.current_generation)
        }
        coverage["quotes"] = held <= quoted
        unresolved = sorted(held.intersection(state.unrefreshed_tickers))
        if unresolved:
            coverage["unrefreshed_tickers"] = unresolved
    state.coverage = coverage
    return account


def sync_portfolio(
    factory: sessionmaker[Session],
    broker: ReadOnlyBroker,
    *,
    correlation_id: str,
    scope: SyncScope = "all",
    publication_hook: Callable[[], None] | None = None,
    operation_id: str | None = None,
    report: Callable[[str], None] = lambda _: None,
) -> dict[str, object]:
    """Capture and validate a broker snapshot before atomically publishing its full generation."""
    candidate_policy_save_token: str | None = None
    pricing_base: PricingBase = (0, None, ())
    with factory.begin() as session:
        # Order capture start against optimizer publication's write transaction, not just its clock.
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
        started_at = datetime.now(UTC)
        if isinstance(broker, EtradeReadAdapter):
            pricing_base = _pricing_base(session)

    def record_failure(error: AppError) -> None:
        _record_failure(
            factory,
            error=error,
            scope=scope,
            correlation_id=correlation_id,
            started_at=started_at,
            operation_id=operation_id,
        )

    omitted_tickers: tuple[str, ...] = ()
    unpriced_candidates: list[str] = []
    try:
        if scope != "all" and not isinstance(broker, EtradeReadAdapter):
            raise AppError("broker_unavailable", "Scoped sync requires E*TRADE", status_code=503)
        snapshot: BrokerSnapshot | EtradeTransactionHistory
        if scope == "transactions" and isinstance(broker, EtradeReadAdapter):
            snapshot = broker.fetch_sync_history(report)
            _validate_transactions(snapshot.transactions)
        else:
            raw_snapshot = (
                broker.fetch_snapshot(report, include_history=scope == "all")
                if isinstance(broker, EtradeReadAdapter)
                else broker.fetch_snapshot()
            )
            report("Validating portfolio")
            if isinstance(raw_snapshot, BrokerSnapshot):
                omitted_tickers = raw_snapshot._omitted_tickers
            snapshot = BrokerSnapshot.model_validate(raw_snapshot)
            validate_snapshot(snapshot, include_history=scope == "all")
            if isinstance(broker, EtradeReadAdapter) and scope == "all":
                with factory() as session:
                    policy = session.get(Policy, 1)
                    candidate_policy_save_token = policy.save_token if policy else None
                    candidates = _eligible_etrade_candidates(session, policy) if policy else set()
                held = {position.ticker for position in snapshot.positions}
                report("Reading quotes")
                quotes, unpriced_candidates = _fetch_etrade_quotes(
                    broker, held | candidates, required=held
                )
                snapshot = snapshot.model_copy(
                    update={
                        "quotes": quotes,
                        "coverage": snapshot.coverage.model_copy(update={"quotes": True}),
                    }
                )
    except AppError as exc:
        record_failure(exc)
        raise
    except ValidationError as exc:
        error = AppError(
            "malformed_sync_payload",
            "Broker snapshot is malformed; current state was not changed",
            status_code=422,
        )
        record_failure(error)
        raise error from exc
    except Exception as exc:
        error = AppError(
            "broker_sync_failed",
            "Read-only broker snapshot could not be obtained",
            status_code=502,
        )
        record_failure(error)
        raise error from exc

    report("Saving portfolio")
    try:
        with factory.begin() as session:
            session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
            if isinstance(broker, EtradeReadAdapter):
                _assert_pricing_base(session, pricing_base)
            if isinstance(broker, EtradeReadAdapter) and scope == "all":
                current_policy_save_token = session.scalar(
                    select(Policy.save_token).where(Policy.id == 1)
                )
                if current_policy_save_token != candidate_policy_save_token:
                    raise AppError(
                        "etrade_sync_policy_changed",
                        "E*TRADE policy changed while candidate quotes were being fetched; retry Sync All",
                        status_code=409,
                        details={"retry_sync": True},
                    )
            account = session.get(Account, 1)
            key = (
                snapshot.account.account_id_key
                if isinstance(snapshot, EtradeTransactionHistory)
                else snapshot.account_id_key
            )
            if account is not None and account.broker_account_id_key != key:
                raise AppError(
                    "managed_account_mismatch",
                    "Sync payload does not match the single managed account",
                    status_code=409,
                )
            state = session.get(SyncState, 1)
            if state is None:
                state = SyncState(id=1, current_generation=0, coverage={})
                session.add(state)
            generation = state.current_generation + 1
            counts: dict[str, int] = {}
            if isinstance(snapshot, EtradeTransactionHistory):
                account = session.get_one(Account, 1)
                state.coverage = {
                    **state.coverage,
                    **snapshot.coverage.model_dump(mode="json", include=HISTORY_FIELDS),
                }
                if publication_hook is not None:
                    publication_hook()
                for model in (CurrentPosition, CurrentTaxLot):
                    session.execute(
                        update(model)
                        .where(model.sync_generation == state.current_generation)
                        .values(sync_generation=generation)
                    )
            else:
                account = _publish_holdings(
                    session,
                    snapshot,
                    account,
                    state,
                    generation,
                    scope == "holdings",
                    publication_hook,
                )
                state.started_at = started_at
                state.completed_at = datetime.now(UTC)
                state.omitted_tickers = list(omitted_tickers)
                if scope == "all":
                    state.prices_updated_at = (
                        state.completed_at if isinstance(broker, EtradeReadAdapter) else None
                    )
                counts.update(positions=len(snapshot.positions), lots=len(snapshot.lots))
            if scope != "holdings":
                _publish_transactions(session, snapshot.transactions)
                counts["transactions"] = len(snapshot.transactions)
            if scope != "all":
                # Carry saved marks into the new input generation without changing broker times.
                session.execute(
                    update(CurrentQuote)
                    .where(CurrentQuote.sync_generation == state.current_generation)
                    .values(sync_generation=generation)
                )
            state.current_generation = generation
            state.last_attempted_at = max(state.last_attempted_at or started_at, started_at)
            state.complete = True
            state.last_error_code = None
            state.last_error_summary = None
            coverage = {k: v for k, v in state.coverage.items() if k != "unrefreshed_tickers"}
            session.add(
                ActivityEvent(
                    id=str(uuid4()),
                    created_at=datetime.now(UTC),
                    event_type="sync",
                    status="complete",
                    correlation_id=correlation_id,
                    details={
                        "scope": scope,
                        "generation": generation,
                        "source": account.source,
                        "coverage": coverage,
                        **counts,
                        **(
                            {"unpriced_candidates": unpriced_candidates}
                            if unpriced_candidates
                            else {}
                        ),
                    },
                )
            )
            result: dict[str, object] = {
                "generation": generation,
                "status": "complete",
                "as_of": account.as_of,
                "coverage": coverage,
                "account": account.display_name,
                "omitted_tickers": state.omitted_tickers or [],
            }
            if operation_id is not None:
                operation = session.get_one(SyncOperation, operation_id)
                operation.result = SyncResponseDTO.model_validate(result).model_dump(mode="json")
                operation.status = "completed"
        return result
    except AppError as exc:
        record_failure(exc)
        raise
    except (SQLAlchemyError, RuntimeError, ValueError) as exc:
        error = AppError(
            "sync_publish_failed",
            "Validated broker data could not be published; prior state was retained",
            status_code=500,
        )
        record_failure(error)
        raise error from exc
