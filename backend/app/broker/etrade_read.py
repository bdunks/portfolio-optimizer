from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from itertools import count
from typing import Literal, NoReturn, cast
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urlsplit
from zoneinfo import ZoneInfo

import requests
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.broker.debug_reads import Recorder
from app.broker.etrade_oauth import EtradeOAuthService
from app.broker.etrade_preview import preview_body, verify_preview
from app.db.models import (
    Account,
    CurrentPosition,
    CurrentTaxLot,
    Security,
    SyncState,
    canonical_decimal,
)
from app.domain.decimal_math import exact_sum, fraction_is_decimal_terminating, fraction_to_decimal
from app.domain.financial_inputs import QuoteInput
from app.domain.trade_dates import current_eastern_trade_date
from app.schemas import (
    BrokerOrder,
    BrokerOrderDetail,
    BrokerOrderLeg,
    BrokerPreviewTerms,
    BrokerSnapshot,
    CoverageInput,
    FundingCheckResponse,
    InspectedLot,
    LotInput,
    ObservedFill,
    OrderActivityResponse,
    OrderCheckResponse,
    OrderReviewResponse,
    OrderTransaction,
    PositionCheckResponse,
    PositionInput,
    TransactionDetailEvidence,
    TransactionInput,
    parse_exact_decimal,
)
from app.services.errors import AppError

logger = logging.getLogger("uvicorn.error.etrade_read")

type EtradeEnvironment = Literal["sandbox", "production"]
type BrokerProductId = str | int | Decimal | Mapping[str, object]

_DATA_BASES: dict[EtradeEnvironment, str] = {
    "sandbox": "https://apisb.etrade.com/v1",
    "production": "https://api.etrade.com/v1",
}
_ACCOUNT_KEY = re.compile(r"[A-Za-z0-9_-]{1,128}\Z", re.ASCII)
_POSITION_ID = re.compile(r"[0-9]{1,19}\Z", re.ASCII)
_EASTERN = ZoneInfo("America/New_York")
_UTC_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_PAGE_SIZE = 200
_MAX_PAGES = 100
_TRANSACTION_PAGE_SIZE = 50
_ACTIVITY_DETAIL_LIMIT = 5
_MAX_QUOTE_SYMBOLS_PER_REQUEST = 25
_MAX_QUOTE_BATCHES = 100
_MIN_REQUEST_INTERVAL_SECONDS = 0.75
_MAX_TRANSIENT_RETRIES = 2
_RETRY_BACKOFF_SECONDS: tuple[float, ...] = (1.0, 2.0)
_RETRYABLE_HTTP_STATUSES = frozenset({429, 502, 503, 504})


@dataclass(frozen=True, slots=True)
class EtradeAccountCandidate:
    """An account identified from the current read; it is not a durable binding."""

    account_id_key: str
    display_name: str
    account_type: str
    institution_type: str
    tax_treatment: str | None
    account_id: str | None = None

    @property
    def is_brokerage(self) -> bool:
        return self.institution_type.strip().upper() == "BROKERAGE"


@dataclass(frozen=True, slots=True)
class EtradePortfolioWithLots:
    """Read-only portfolio result with exact accepted lots and any omitted tickers."""

    account: EtradeAccountCandidate
    as_of: datetime
    positions: tuple[PositionInput, ...]
    lots: tuple[LotInput, ...]
    omitted_tickers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EtradeTransactionRecord:
    """Source transaction fields plus an optional wash-domain value."""

    transaction_id: str
    account_id: str
    transaction_type_source: object | None
    normalized_transaction_type: str | None
    transaction_date_source: object
    transaction_time: datetime
    trade_date: date
    post_date_source: object | None
    settlement_date_source: object | None
    amount_source: object | None
    quantity_source: object | None
    order_no_source: object | None
    transaction: TransactionInput | None
    wash_relevant: bool
    source_fields: Mapping[str, object]
    coverage_issue: str | None


@dataclass(frozen=True, slots=True)
class EtradeTransactionHistory:
    """Bounded history read with requested coverage distinct from row extrema."""

    account: EtradeAccountCandidate
    requested_start_date: date
    requested_end_date: date
    actual_start_date: date | None
    actual_end_date: date | None
    records: tuple[EtradeTransactionRecord, ...]
    coverage: CoverageInput

    @property
    def transactions(self) -> tuple[TransactionInput, ...]:
        return tuple(
            record.transaction for record in self.records if record.transaction is not None
        )


@dataclass(frozen=True, slots=True)
class EtradeBalanceResult:
    """Exact balance fields and broker source metadata; receipt time is not broker as-of time."""

    account: EtradeAccountCandidate
    account_id_source: object
    cash_usd: Decimal
    settled_cash_for_investment_usd: Decimal
    as_of_source: int | None
    as_of: datetime
    received_at: datetime
    source_fields: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class EtradeQuoteRecord:
    """One returned quote, including source status/time even when it is not actionable."""

    ticker: str
    quote_status_source: object | None
    date_time_utc_source: object | None
    as_of: datetime | None
    last_usd: Decimal | None
    quality: Literal["good", "unusable"]
    received_at: datetime

    def as_quote_input(self, sync_generation: int) -> QuoteInput | None:
        """Attach the publication generation when this adapter-local value is assembled."""
        if self.as_of is None:
            return None
        return QuoteInput(
            ticker=self.ticker,
            bid_usd=None,
            ask_usd=None,
            last_usd=self.last_usd,
            source="ETRADE",
            as_of=self.as_of,
            quality=self.quality,
            sync_generation=sync_generation,
            quote_status=(
                self.quote_status_source if isinstance(self.quote_status_source, str) else None
            ),
        )


@dataclass(frozen=True, slots=True)
class EtradeQuoteCoverage:
    """Bounded requested quote set and explicit missing/unusable coverage."""

    requested_symbols: tuple[str, ...]
    records: tuple[EtradeQuoteRecord, ...]
    missing_symbols: tuple[str, ...]
    unusable_symbols: tuple[str, ...]
    completed_at: datetime

    @property
    def complete(self) -> bool:
        return not (self.missing_symbols or self.unusable_symbols)

    def as_quote_inputs(self, sync_generation: int) -> tuple[QuoteInput, ...]:
        return tuple(
            quote
            for record in self.records
            if (quote := record.as_quote_input(sync_generation)) is not None
        )


@dataclass(frozen=True, slots=True)
class _TransactionPage:
    rows: list[dict[str, object]]
    transaction_count: int
    next_url: object | None
    marker: object | None
    page_markers: object | None
    more_transactions: bool | None


@dataclass(frozen=True, slots=True)
class _PageMarkers:
    next_page: int | None
    total_pages: int | None


def _transaction_request_parameters(start_date: date) -> list[tuple[str, str]]:
    return [
        ("startDate", start_date.strftime("%m%d%Y")),
        ("count", str(_TRANSACTION_PAGE_SIZE)),
    ]


class _PositionNotFound(AppError):
    """A cached position ID may have expired."""


class EtradeReadAdapter:
    """Account-bound reads, previews and separately gated placement transport."""

    mode = "etrade"
    recorder: Recorder | None = None

    def __init__(
        self,
        oauth: EtradeOAuthService,
        *,
        session_factory: sessionmaker[Session] | None = None,
        history_start_date: date | None = None,
        history_end_date: date | None = None,
        environment: EtradeEnvironment,
        configured_account_id_key: str | None = None,
        clock: Callable[[], datetime] | None = None,
        monotonic_clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        if environment not in _DATA_BASES:
            raise ValueError("Unsupported E*TRADE environment")
        self._oauth = oauth
        self._base_url = _DATA_BASES[environment]
        self._configured_account_id_key = (
            _validate_account_key(configured_account_id_key)
            if configured_account_id_key is not None
            else None
        )
        self._clock = clock or (lambda: datetime.now(UTC))
        self._monotonic_clock = monotonic_clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._last_request_start: float | None = None
        self._pacing_lock = threading.Lock()
        if (history_start_date is None) != (history_end_date is None):
            raise ValueError("transaction history requires both explicit dates")
        if history_start_date is not None:
            if session_factory is None:
                raise ValueError("explicit transaction history requires a session factory")
            assert history_end_date is not None
            if (
                type(history_start_date) is not date
                or type(history_end_date) is not date
                or history_start_date > history_end_date
            ):
                raise ValueError("transaction history requires explicit ordered dates")
        self._session_factory = session_factory
        self._history_start_date = history_start_date
        self._history_end_date = history_end_date

    def _sync_account(self) -> EtradeAccountCandidate:
        bound_key = self._read_binding()
        return self._resolve_account(self.list_accounts(), bound_key)

    def fetch_sync_history(self, report: Callable[[str], None]) -> EtradeTransactionHistory:
        account = self._sync_account()
        if self._history_start_date is None:
            history_end_date = current_eastern_trade_date(self._clock())
            history_start_date = history_end_date - timedelta(days=30)
        else:
            history_start_date = self._history_start_date
            assert self._history_end_date is not None
            history_end_date = self._history_end_date
        report("Reading transactions")
        history = self._fetch_transactions(account, history_start_date, history_end_date)
        for record in history.records:
            if record.coverage_issue is not None:
                _fail(
                    "incomplete_transaction_history",
                    f"E*TRADE transaction {record.transaction_id!r}: {record.coverage_issue}; "
                    "current state was not changed",
                )
        return history

    def fetch_snapshot(
        self, report: Callable[[str], None] = lambda _: None, *, include_history: bool = True
    ) -> BrokerSnapshot:
        """Read holdings and balances, optionally preceded by validated history."""
        if self._session_factory is None:
            raise ValueError("fetch_snapshot requires a session factory")
        history = self.fetch_sync_history(report) if include_history else None
        account = history.account if history else self._sync_account()
        report("Reading balances")
        balance = self._fetch_balances(account)
        report("Reading holdings")
        portfolio = self._fetch_portfolio_with_lots(account, report)
        snapshot = BrokerSnapshot(
            account_id_key=account.account_id_key,
            display_name=account.display_name,
            account_type=account.account_type,
            tax_treatment=account.tax_treatment,
            source="ETRADE",
            as_of=balance.as_of,
            cash_usd=balance.cash_usd,
            settled_buying_power_usd=balance.settled_cash_for_investment_usd,
            coverage=CoverageInput(
                positions=True,
                lots=True,
                transactions=history.coverage.transactions if history else False,
                balances=True,
                quotes=False,
                lookthrough=False,
                transaction_history_start_date=history.requested_start_date if history else None,
                transaction_history_end_date=history.requested_end_date if history else None,
            ),
            positions=list(portfolio.positions),
            lots=list(portfolio.lots),
            quotes=[],
            transactions=list(history.transactions) if history else [],
            balance_as_of_source_ms=balance.as_of_source,
            balance_received_at=balance.received_at,
        )
        snapshot._omitted_tickers = portfolio.omitted_tickers
        return snapshot

    def _read_binding(self) -> str | None:
        assert self._session_factory is not None
        with self._session_factory() as session:
            account = session.get(Account, 1)
            return account.broker_account_id_key if account is not None else None

    def list_accounts(self) -> tuple[EtradeAccountCandidate, ...]:
        """Return validated accounts without selecting or persisting a managed account."""
        payload = self._get_json("accounts", "/accounts/list")
        if payload is None:
            return ()

        root = _as_mapping(payload, "accounts response")
        response = root.get("AccountListResponse", root)
        response_mapping = _as_mapping(response, "accounts response")
        accounts_container = response_mapping.get("Accounts")
        accounts_mapping = _as_mapping(accounts_container, "accounts")
        if "Account" not in accounts_mapping:
            _fail("etrade_read_accounts_malformed", "E*TRADE account list is incomplete.")
        rows = _as_rows(accounts_mapping["Account"], "account")

        parsed: list[EtradeAccountCandidate] = []
        seen_keys: set[str] = set()
        for row in rows:
            account_key = _validate_account_key(row.get("accountIdKey"))
            if account_key in seen_keys:
                _fail("etrade_read_duplicate_account", "E*TRADE returned duplicate account IDs.")
            seen_keys.add(account_key)
            nickname = row.get("accountName")
            display_name = nickname.strip() if isinstance(nickname, str) else ""
            account_type = _required_text(row, "accountType")
            institution_type = _required_text(row, "institutionType")
            tax_treatment = _optional_text(row.get("taxTreatment"), "account tax treatment")
            account_id = (
                _identifier(row["accountId"], "user account ID", maximum=128)
                if row.get("accountId") is not None
                else None
            )
            parsed.append(
                EtradeAccountCandidate(
                    account_id_key=account_key,
                    display_name=display_name or "E*TRADE account",
                    account_type=account_type,
                    institution_type=institution_type,
                    tax_treatment=tax_treatment,
                    account_id=account_id,
                )
            )
        return tuple(parsed)

    def fetch_portfolio_with_lots(
        self, *, previously_bound_account_id_key: str | None = None
    ) -> EtradePortfolioWithLots:
        """Resolve one brokerage account and fetch every position and exact open lot."""
        account = self._resolve_account(self.list_accounts(), previously_bound_account_id_key)
        return self._fetch_portfolio_with_lots(account)

    def _fetch_portfolio_with_lots(
        self, account: EtradeAccountCandidate, report: Callable[[str], None] = lambda _: None
    ) -> EtradePortfolioWithLots:
        """Read holdings for an account already resolved by the caller."""
        as_of = self._now()
        positions: list[PositionInput] = []
        lots: list[LotInput] = []
        omitted_tickers: list[str] = []
        for index, position in enumerate(self._position_summaries(account, as_of), 1):
            position_id = position.broker_position_id
            assert position_id is not None
            report(f"Reading tax lots for holding {index}")
            try:
                detail_payload = self._get_json(
                    "position-lots",
                    self._position_detail_path(account.account_id_key, position_id),
                    ticker=position.ticker,
                )
            except AppError as exc:
                if exc.code not in {"etrade_read_http_error", "etrade_read_transport_error"}:
                    raise
                logger.warning(
                    "Omitting E*TRADE holding ticker=%s because lot detail failed (reason=%s): %s",
                    position.ticker,
                    exc.code,
                    exc.message,
                )
                omitted_tickers.append(position.ticker)
                continue

            detail_rows = self._position_lot_rows(detail_payload)
            if not detail_rows:
                logger.warning(
                    "Omitting E*TRADE holding ticker=%s because E*TRADE returned no tax lots (missing or empty detail)",
                    position.ticker,
                )
                omitted_tickers.append(position.ticker)
                continue

            positions.append(position)
            lots.extend(self._decode_lot(lot_row, position, as_of) for lot_row in detail_rows)

        self._validate_lot_coverage(positions, lots)
        return EtradePortfolioWithLots(
            account, as_of, tuple(positions), tuple(lots), tuple(omitted_tickers)
        )

    def _position_summaries(
        self, account: EtradeAccountCandidate, as_of: datetime
    ) -> Iterator[PositionInput]:
        seen_position_ids: set[str] = set()
        seen_tickers: set[str] = set()
        current_page = 1
        visited_pages: set[int] = set()

        for _ in range(_MAX_PAGES):
            if current_page in visited_pages:
                _fail(
                    "etrade_read_pagination_repeated",
                    "E*TRADE portfolio pagination repeated a page.",
                )
            visited_pages.add(current_page)
            page_data = self._get_json(
                "portfolio",
                self._portfolio_path(account.account_id_key, current_page),
            )
            if page_data is None:
                if current_page == 1:
                    return
                _fail(
                    "etrade_read_portfolio_incomplete",
                    "E*TRADE portfolio pagination ended unexpectedly.",
                )

            page_rows, markers = self._portfolio_page(page_data, account, current_page)
            for row in page_rows:
                _check_account(row, account)
                position = self._decode_position(row, as_of)
                position_id = position.broker_position_id
                if position_id is None:
                    _fail(
                        "etrade_read_position_id_invalid",
                        "E*TRADE returned an invalid position ID.",
                    )
                if position_id in seen_position_ids:
                    _fail(
                        "etrade_read_duplicate_position", "E*TRADE returned duplicate position IDs."
                    )
                seen_position_ids.add(position_id)
                if position.ticker in seen_tickers:
                    _fail(
                        "etrade_read_duplicate_position",
                        "E*TRADE returned duplicate security positions.",
                    )
                seen_tickers.add(position.ticker)
                yield position

            next_page = markers.next_page
            if next_page is None:
                break
            if next_page != current_page + 1:
                _fail(
                    "etrade_read_pagination_invalid",
                    "E*TRADE portfolio pagination is inconsistent.",
                )
            current_page = next_page
        else:
            _fail("etrade_read_page_limit", "E*TRADE portfolio exceeded the page limit.")

    def fetch_transactions(
        self,
        start_date: date,
        end_date: date,
        *,
        previously_bound_account_id_key: str | None = None,
    ) -> EtradeTransactionHistory:
        """Read complete bounded transaction history for the resolved brokerage account."""
        if type(start_date) is not date or type(end_date) is not date or start_date > end_date:
            _fail(
                "etrade_read_transactions_query_invalid",
                "E*TRADE transaction history requires a valid bounded date interval.",
            )
        account = self._resolve_account(self.list_accounts(), previously_bound_account_id_key)
        return self._fetch_transactions(account, start_date, end_date)

    def _fetch_transactions(
        self, account: EtradeAccountCandidate, start_date: date, end_date: date
    ) -> EtradeTransactionHistory:
        """Read complete bounded transaction history for the one resolved account."""
        if type(start_date) is not date or type(end_date) is not date or start_date > end_date:
            _fail(
                "etrade_read_transactions_query_invalid",
                "E*TRADE transaction history requires a valid bounded date interval.",
            )
        if account.account_id is None:
            _fail(
                "etrade_read_transaction_account_identity_missing",
                "E*TRADE account identity is unavailable for transaction validation.",
            )
        records_by_transaction_id: dict[str, EtradeTransactionRecord] = {}
        seen_markers: set[str] = set()
        marker: str | None = None
        for page_number in count(1):
            payload = self._get_json(
                "transactions",
                self._transactions_path(account.account_id_key, start_date, marker),
            )
            if payload is None:
                _fail(
                    "etrade_read_transactions_incomplete",
                    f"E*TRADE returned HTTP 204 instead of transaction page {page_number}.",
                )
            page = _transaction_page(payload)
            if (
                page.transaction_count != len(page.rows)
                or page.transaction_count > _TRANSACTION_PAGE_SIZE
            ):
                _fail(
                    "etrade_read_transactions_count_mismatch",
                    f"E*TRADE transaction page {page_number} has inconsistent counts: "
                    f"transactionCount={page.transaction_count}, rows={len(page.rows)}, "
                    f"requested limit={_TRANSACTION_PAGE_SIZE}.",
                )

            for row in page.rows:
                record = _decode_transaction_record(row, account, start_date)
                records_by_transaction_id[record.transaction_id] = record

            next_marker = _transaction_continuation(
                page,
                base_url=self._base_url,
                account_key=account.account_id_key,
                request_parameters=_transaction_request_parameters(start_date),
            )
            if next_marker is not None:
                if next_marker in seen_markers:
                    _fail(
                        "etrade_read_transactions_pagination_repeated",
                        f"E*TRADE transaction page {page_number} repeated a continuation marker.",
                    )
                seen_markers.add(next_marker)
                marker = next_marker
                continue

            if page.more_transactions is True or page.transaction_count >= _TRANSACTION_PAGE_SIZE:
                _fail(
                    "etrade_read_transactions_incomplete",
                    f"E*TRADE transaction page {page_number} has no usable continuation: "
                    f"transactionCount={page.transaction_count}, requested limit={_TRANSACTION_PAGE_SIZE}, "
                    f"moreTransactions={page.more_transactions}. Cannot verify that history is complete.",
                )
            break

        records = tuple(
            record for record in records_by_transaction_id.values() if record.trade_date <= end_date
        )
        actual_dates = tuple(record.trade_date for record in records)
        history_complete = all(record.coverage_issue is None for record in records)

        coverage = CoverageInput(
            positions=False,
            lots=False,
            transactions=history_complete,
            balances=False,
            quotes=False,
            transaction_history_start_date=start_date,
            transaction_history_end_date=end_date,
        )
        return EtradeTransactionHistory(
            account=account,
            requested_start_date=start_date,
            requested_end_date=end_date,
            actual_start_date=min(actual_dates) if actual_dates else None,
            actual_end_date=max(actual_dates) if actual_dates else None,
            records=records,
            coverage=coverage,
        )

    def check_position(self, ticker: str) -> PositionCheckResponse:
        if self._session_factory is None:
            _fail("etrade_account_unbound", "Sync All first.", 409)
        with self._session_factory() as session:
            account_row = session.get(Account, 1)
            if not account_row or not account_row.broker_account_id_key:
                _fail("etrade_account_unbound", "Sync All first.", 409)
            bound = account_row.broker_account_id_key
            held = session.execute(
                select(CurrentPosition, Security)
                .join(Security)
                .where(CurrentPosition.account_id == 1, Security.ticker == ticker)
            ).one_or_none()
            if not held or held[1].asset_type not in {"EQUITY", "ETF"}:
                _fail("etrade_position_unknown", "Enter a synced stock or ETF ticker.", 409)
            current, security = held
            security_id = current.security_id
            position = PositionInput(
                ticker=ticker,
                asset_type=cast(Literal["ETF", "EQUITY"], security.asset_type),
                shares=current.shares,
                market_value_usd=current.market_value_usd,
                broker_position_id=current.broker_position_id,
                as_of=current.as_of,
                cusip=security.cusip,
                isin=security.isin,
            )
            expected = {
                lot.broker_lot_id: lot.acquired_date
                for lot in session.scalars(
                    select(CurrentTaxLot).where(
                        CurrentTaxLot.account_id == 1, CurrentTaxLot.security_id == security.id
                    )
                )
            }

        account = self._resolve_account(self.list_accounts(), bound)
        lots: list[LotInput] = []
        missing: _PositionNotFound | None = None
        if position.broker_position_id and _POSITION_ID.fullmatch(position.broker_position_id):
            try:
                lots = self._inspect_lots(account, position)
            except _PositionNotFound as exc:
                missing = exc
        if (
            not lots
            or exact_sum(lot.shares for lot in lots) != position.shares
            or any(lot.broker_lot_id not in expected for lot in lots)
        ):
            matches = [
                p for p in self._position_summaries(account, self._now()) if p.ticker == ticker
            ]
            if len(matches) != 1:
                _fail(
                    "etrade_position_missing",
                    "Position not confirmed. Check E*TRADE; no sale inferred.",
                )
            summary = matches[0]
            if (
                summary.asset_type != position.asset_type
                or (position.cusip and summary.cusip and position.cusip != summary.cusip)
                or (position.isin and summary.isin and position.isin != summary.isin)
            ):
                _fail(
                    "etrade_security_mismatch",
                    "E*TRADE security does not match the synced holding.",
                )
            if summary.broker_position_id != position.broker_position_id:
                lots = self._inspect_lots(account, summary)
            elif missing is not None:
                raise missing
            position = summary
        if not lots:
            _fail(
                "etrade_lots_unconfirmed",
                "Lot coverage not confirmed. Check E*TRADE; no sale inferred.",
            )
        self._validate_lot_coverage([position], lots)
        new_ids = {lot.broker_lot_id for lot in lots} - expected.keys()
        if new_ids:
            with self._session_factory() as session:
                conflict = session.scalar(
                    select(CurrentTaxLot.id)
                    .where(
                        CurrentTaxLot.account_id == 1,
                        CurrentTaxLot.security_id != security_id,
                        CurrentTaxLot.broker_lot_id.in_(new_ids),
                    )
                    .limit(1)
                )
            if conflict is not None:
                _fail("etrade_lot_mismatch", "A lot belongs to another synced security.")
        if any(
            lot.broker_lot_id in expected and expected[lot.broker_lot_id] != lot.acquired_date
            for lot in lots
        ):
            _fail(
                "etrade_lot_mismatch",
                "Lot identities do not match the synced holding. Verify at E*TRADE.",
            )
        assert position.broker_position_id
        assert position.as_of
        return PositionCheckResponse(
            ticker=ticker,
            position_id=position.broker_position_id,
            position_quantity=canonical_decimal(position.shares),
            position_as_of=position.as_of,
            lots_observed_at=lots[0].as_of,
            lots=[
                InspectedLot(
                    lot_id=lot.broker_lot_id,
                    acquired_date=lot.acquired_date,
                    remaining=canonical_decimal(lot.shares),
                )
                for lot in lots
            ],
            open_orders=self._list_orders(account, ticker),
        )

    def _inspect_lots(
        self, account: EtradeAccountCandidate, position: PositionInput
    ) -> list[LotInput]:
        position_id = position.broker_position_id
        assert position_id
        payload = self._get_json(
            "position-lots",
            self._position_detail_path(account.account_id_key, position_id),
            ticker=position.ticker,
        )
        if payload is None:
            return []
        root = _as_mapping(payload, "position lots")
        rows = self._position_lot_rows(root) or []
        wrapper = _optional_mapping(root.get("PositionLotsResponse"))
        for row in (root, wrapper, *rows):
            _check_account(row, account)
            if (
                "positionId" in row
                and _identifier(row["positionId"], "position ID", maximum=19) != position_id
            ):
                _fail("etrade_position_mismatch", "E*TRADE returned a different position.")
            for product in (
                row,
                _optional_mapping(row.get("Product")),
                _optional_mapping(row.get("product")),
            ):
                if (
                    "symbol" in product
                    and _required_text(product, "symbol").strip().upper() != position.ticker
                ) or (
                    "securityType" in product
                    and _required_text(product, "securityType").strip().upper() != "EQ"
                ):
                    _fail("etrade_security_mismatch", "E*TRADE returned a different security.")
        observed = self._now()
        lots = [self._decode_lot(row, position, observed) for row in rows]
        for row, lot in zip(rows, lots, strict=True):
            if isinstance(row["positionLotId"], str) and row["positionLotId"] != lot.broker_lot_id:
                _fail("etrade_lot_mismatch", "E*TRADE returned an ambiguous lot ID.")
        return lots

    def _order_account(self) -> EtradeAccountCandidate:
        bound = self._read_binding() if self._session_factory is not None else None
        if not bound and not self._configured_account_id_key:
            _fail("etrade_account_unbound", "Sync All to bind the managed account first.", 409)
        return self._resolve_account(self.list_accounts(), bound)

    def preview_session_id(self) -> str:
        return self._oauth.preview_session_id()

    _preview_account: tuple[str, EtradeAccountCandidate] | None = None

    def placement_account(self, login: str) -> EtradeAccountCandidate:
        # Reuse the account verified by Preview Order, never refresh or renew at Place.
        cached = self._preview_account
        if cached is None or cached[0] != login or login != self.preview_session_id():
            _fail("etrade_preview_session", "E*TRADE session changed. Review again.", 409)
        self._pace_request()
        return cached[1]

    def post_placement(
        self,
        login: str,
        account_key: str,
        path: str,
        *,
        data: bytes,
        headers: dict[str, str],
        timeout: int,
        allow_redirects: bool,
    ) -> requests.Response:
        if (
            allow_redirects
            or path != f"/accounts/{_validate_account_key(account_key)}/orders/place"
        ):
            _fail("etrade_placement_path", "Invalid placement request.", 409)
        with self._oauth.auth_for_placement(login) as session:
            return self._post_order(session, "place", path, data, headers, timeout)

    def _post_order(
        self,
        session: requests.Session,
        operation: Literal["preview", "place"],
        path: str,
        data: bytes,
        headers: dict[str, str],
        timeout: int,
    ) -> requests.Response:
        recorder = self.recorder
        ticket = recorder.begin() if recorder else None
        try:
            response = session.post(
                self._base_url + path,
                data=data,
                headers=headers,
                timeout=timeout,
                allow_redirects=False,
            )
        except BaseException as exc:
            if recorder:
                recorder.finish(ticket, operation, path, exc, request_body=data)
            raise
        if recorder:
            recorder.finish(ticket, operation, path, response, request_body=data)
        return response

    def preview_order(
        self, review: OrderReviewResponse, client_order_id: str, account_key: str, login: str
    ) -> tuple[str, BrokerPreviewTerms]:
        if login != self.preview_session_id():
            _fail("etrade_preview_session", "E*TRADE session changed. Review again.", 409)
        body = preview_body(review, client_order_id)
        account = self._order_account()
        if account.account_id_key != account_key or not account.account_id:
            _fail("etrade_preview_account", "Cannot verify the managed preview account.", 409)
        path = f"/accounts/{account.account_id_key}/orders/preview.json"
        # Preview is a single explicit POST, never part of the GET retry loop.
        self._pace_request()
        with self._oauth.auth_for_read(expected_session_id=login) as session:
            if login != self.preview_session_id():
                _fail("etrade_preview_session", "E*TRADE session changed. Review again.", 409)
            try:
                response = self._post_order(
                    session,
                    "preview",
                    path,
                    body,
                    headers={"Accept": "application/json", "Content-Type": "application/json"},
                    timeout=10,
                )
            except requests.RequestException:
                raise AppError(
                    "etrade_preview_transport",
                    "E*TRADE preview failed. Review again.",
                    status_code=502,
                ) from None
        if login != self.preview_session_id():
            _fail("etrade_preview_session", "E*TRADE session changed. Review again.", 409)
        if response.status_code != 200:
            _fail(
                "etrade_preview_http", f"E*TRADE preview failed (HTTP {response.status_code}).", 502
            )
        result = verify_preview(response, review, client_order_id, account_key, account.account_id)
        self._oauth.record_activity(expected_session_id=login)
        self._preview_account = (login, account)
        return result

    def check_orders(self) -> OrderCheckResponse:
        return self._list_orders(self._order_account())

    def check_sales(
        self, sale_ids: set[str]
    ) -> tuple[str, OrderCheckResponse, OrderCheckResponse | None]:
        account = self._order_account()
        listing = self._list_orders(account)
        executed = {
            order.order_id
            for order in listing.orders
            if order.order_id in sale_ids
            and order.order_type == "EQ"
            and len(order.details) == 1
            and order.details[0].status == "EXECUTED"
            and len(order.details[0].legs) == 1
            and order.details[0].legs[0].progress == "Filled"
            and order.details[0].legs[0].action == "SELL"
        }
        fills = (
            self._list_orders(account, status="INDIVIDUAL_FILLS", fills_for=executed)
            if executed
            else None
        )
        return account.account_id_key, listing, fills

    def check_funding(self, ticker: str) -> FundingCheckResponse:
        ticker = ticker.strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,31}", ticker):
            _fail("etrade_funding_ticker_invalid", "Enter one stock or ETF ticker.", 422)
        ticker = ticker.upper()
        account = self._order_account()
        listing = self._list_orders(account)
        balance = self._fetch_balances(account)
        computed = _as_mapping(balance.source_fields["Computed"], "computed balance")
        cash = balance.source_fields.get("Cash")
        calls = computed.get("OpenCalls")
        open_order_cash = _funding_amount(
            _as_mapping(cash, "cash balance") if cash is not None else {}, "fundsForOpenOrdersCash"
        )
        withheld_purchase = _funding_amount(computed, "fundsWithheldFromPurchasePower")
        withheld_withdrawal = _funding_amount(computed, "fundsWithheldFromWithdrawal")
        unsettled_cash = _funding_amount(computed, "unSettledCashForInvestment")
        cash_call = _funding_amount(
            _as_mapping(calls, "open calls") if calls is not None else {}, "cashCall"
        )
        quotes = self.get_quotes((), (ticker,))
        quote = quotes.records[0] if quotes.records else None
        status = quote.quote_status_source if quote else None
        if status is not None and not isinstance(status, str):
            _fail("etrade_read_quotes_malformed", "E*TRADE quote status is invalid.")
        return FundingCheckResponse(
            ticker=ticker,
            listing=listing,
            investable_cash_usd=format(balance.cash_usd, "zf"),
            settled_buying_power_usd=format(balance.settled_cash_for_investment_usd, "zf"),
            open_order_cash_usd=open_order_cash,
            withheld_purchase_power_usd=withheld_purchase,
            withheld_withdrawal_usd=withheld_withdrawal,
            unsettled_cash_usd=unsettled_cash,
            cash_call_usd=cash_call,
            balance_as_of=balance.as_of if balance.as_of_source is not None else None,
            balance_observed_at=balance.received_at,
            quote_observed_at=quote.received_at if quote else quotes.completed_at,
            quote_as_of=quote.as_of if quote else None,
            quote_status=status if status and status.strip() else None,
            last_trade_usd=format(quote.last_usd, "zf")
            if quote and quote.last_usd is not None
            else None,
            quote_quality=quote.quality if quote else "missing",
        )

    def check_activity(self, order_id: str) -> OrderActivityResponse:
        if not _valid_order_id(order_id):
            _fail("invalid_order_id", "Select a valid E*TRADE order ID.")
        account = self._order_account()
        listing = self._list_orders(account)
        selected = next((o for o in listing.orders if o.order_id == order_id), None)
        if selected is None:
            _fail("order_not_returned", "Order not returned. Execution remains unverified.", 409)
        end = current_eastern_trade_date(listing.observed_at)
        start = end
        if self._session_factory is not None:
            with self._session_factory() as session:
                state = session.get(SyncState, 1)
                if state and state.complete and isinstance(state.coverage, dict):
                    last = state.coverage.get("transaction_history_end_date")
                    if state.coverage.get("transactions") is True and isinstance(last, str):
                        try:
                            start = min(start, date.fromisoformat(last))
                        except ValueError:
                            _fail(
                                "invalid_history_date",
                                "Cannot verify the last sync date. Check E*TRADE.",
                            )
        for order in listing.orders:
            for detail in order.details:
                if order is not selected and detail.status in {
                    "CANCELLED",
                    "REJECTED",
                    "EXPIRED",
                    "EXECUTED",
                }:
                    continue
                dates = [
                    current_eastern_trade_date(t)
                    for t in (detail.placed_at, detail.executed_at)
                    if t
                ]
                start = min(start, min(dates, default=end - timedelta(days=30)))

        detail_paths: dict[tuple[str, str], str] = {}
        history = self._fetch_transactions(account, start, end)
        transactions_observed_at = self._now()
        # A broker over-return fails coverage. Show only in-window observations, never clearance.
        excluded = sum(record.trade_date < start for record in history.records)
        numbers = {d.order_number for d in selected.details if d.order_number}
        other_keys = {o.order_id for o in listing.orders if o is not selected}
        other_keys.update(
            d.order_number
            for o in listing.orders
            if o is not selected
            for d in o.details
            if d.order_number
        )
        # Padding is unverified. Surface possible collisions, never equate distinct keys.
        selected_digits = {key.lstrip("0") for key in numbers | {order_id}}
        other_digits = {key.lstrip("0") for key in other_keys}
        legs = [leg for d in selected.details for leg in d.legs]
        leg = legs[0] if len(legs) == 1 else None
        comparisons: list[OrderTransaction] = []
        unlinked: list[OrderTransaction] = []
        missing = 0
        notices: list[str] = []
        requests_left = _ACTIVITY_DETAIL_LIMIT
        reference = next(
            (
                d.executed_at or d.placed_at
                for d in selected.details
                if d.executed_at or d.placed_at
            ),
            None,
        )
        reference_date = current_eastern_trade_date(reference) if reference else end
        # Prioritize likely reads, never use proximity as proof of identity.
        for record in sorted(
            history.records,
            key=lambda r: (
                _order_number(r.order_no_source) not in numbers | {order_id},
                abs((r.trade_date - reference_date).days),
            ),
        ):
            if record.trade_date < start:
                continue
            if record.coverage_issue:
                _fail(
                    "incomplete_transaction_history",
                    f"Transaction evidence is incomplete: {record.coverage_issue}. Check E*TRADE.",
                )
            trade = record.transaction
            number = _order_number(record.order_no_source)
            is_trade = (
                trade is not None
                and trade.transaction_kind in {"BUY", "SELL"}
                and record.normalized_transaction_type in {"bought", "sold", "security sold"}
            )
            if not number:
                missing += 1
                if not is_trade:
                    continue
            elif number.lstrip("0") not in selected_digits:
                continue
            consistent = (
                leg is not None
                and leg.security_type.strip().upper() == "EQ"
                and trade is not None
                and is_trade
                and trade.ticker == leg.symbol.strip().upper()
                and trade.transaction_kind == leg.action.strip().upper()
            )
            brokerage = record.source_fields.get("brokerage")
            price = fee = None
            if isinstance(brokerage, dict):
                price = _optional_transaction_decimal(brokerage.get("price"), "price")
                fee = _optional_transaction_decimal(brokerage.get("fee"), "fee")
            post = _reported_instant(record.post_date_source)
            settlement = _reported_instant(record.settlement_date_source)
            # Instrument agreement narrows reads only. Identity must come from broker keys.
            path = self._activity_detail_path(account, record)
            detail_key = (account.account_id_key, record.transaction_id)
            if path:
                detail_paths[detail_key] = path
            else:
                detail_paths.pop(detail_key, None)
            detail = None
            if consistent and path:
                if requests_left > 0:
                    requests_left -= 1
                    try:
                        detail = self._activity_detail(account, record, path)
                    except AppError as exc:
                        if exc.code not in {
                            "etrade_detail_unavailable",
                            "etrade_read_transport_error",
                        }:
                            raise
                        notices.append(
                            "A transaction detail read failed. Attribution remains pending."
                        )
                else:
                    notices.append(
                        f"Limited to {_ACTIVITY_DETAIL_LIMIT} transaction detail reads. Additional rows remain unverified."
                    )
            detail_number = detail.order_no if detail else None
            if detail_number and detail_number.lstrip("0") not in selected_digits and not number:
                continue
            mismatch = number and detail_number and number != detail_number
            number = number or detail_number
            comparison: Literal[
                "unlinked", "ambiguous", "order number", "order ID only", "verified"
            ]
            if not number:
                comparison = "unlinked"
            elif (
                not consistent
                or mismatch
                or (detail and detail.conflicting_fields)
                or number.lstrip("0") in other_digits
                or (number != order_id and number not in numbers)
                or (numbers and number not in numbers)
            ):
                comparison = "ambiguous"
            elif detail_number == order_id:
                # An exact detail join is independent of whether the history window is complete.
                comparison = "verified"
            elif excluded:
                comparison = "ambiguous"
            else:
                comparison = "order number" if number in numbers else "order ID only"
            target = comparisons if number else unlinked
            target.append(
                OrderTransaction(
                    transaction_id=record.transaction_id,
                    order_no=number,
                    comparison=comparison,
                    detail=detail,
                    trade_date=record.trade_date,
                    post_date=post.date() if post else None,
                    settlement_date=settlement.date() if settlement else None,
                    shares=canonical_decimal(trade.shares) if trade else None,
                    ticker=trade.ticker if trade else None,
                    transaction_type=record.normalized_transaction_type,
                    amount_usd=canonical_decimal(trade.amount_usd) if trade else None,
                    reported_price=canonical_decimal(price) if price is not None else None,
                    reported_fee=canonical_decimal(fee) if fee is not None else None,
                )
            )
        if leg and leg.ordered is not None:
            total = exact_sum(
                Decimal(row.shares)
                for row in comparisons
                if row.shares and row.comparison != "ambiguous"
            )
            if total > Decimal(leg.ordered):
                for row in comparisons:
                    row.comparison = "ambiguous"
        linked = [
            Decimal(row.shares)
            for row in comparisons
            if row.comparison == "verified" and row.shares
        ]
        fill_listing = self._list_orders(account, status="INDIVIDUAL_FILLS", fills_for={order_id})
        notices.extend(fill_listing.messages)
        fills: list[ObservedFill] = []
        conflict = bool(leg and leg.progress.startswith("Conflicting"))
        for order in fill_listing.orders:
            notices.extend(order.messages)
            for fill in order.details:
                notices.extend(fill.messages)
                part = fill.legs[0] if len(fill.legs) == 1 else None
                if (
                    not leg
                    or not part
                    or part.progress.startswith("Conflicting")
                    or fill.status != "EXECUTED"
                    or not part.filled
                    or Decimal(part.filled) <= 0
                    or part.average_price == "0"
                    or order.order_type.strip().upper() != selected.order_type.strip().upper()
                    or part.symbol.strip().upper() != leg.symbol.strip().upper()
                    or part.action.strip().upper() != leg.action.strip().upper()
                    or part.security_type.strip().upper() != leg.security_type.strip().upper()
                ):
                    conflict = True
                    notices.append("Excluded a conflicting individual fill row. Verify at E*TRADE.")
                    continue
                fills.append(
                    ObservedFill(
                        executed_at=fill.executed_at, shares=part.filled, price=part.average_price
                    )
                )
        cumulative = leg.filled if leg else None
        fill_total = (
            canonical_decimal(exact_sum(Decimal(f.shares) for f in fills)) if fills else None
        )
        if conflict or (fill_total and cumulative and fill_total != cumulative):
            fill_status = "conflict"
        elif fill_total and cumulative:
            fill_status = "consistent"
        else:
            fill_status = "pending"
        if self.recorder:
            with self.recorder.lock:
                self.recorder.details = detail_paths
        return OrderActivityResponse(
            order_id=order_id,
            listing=listing,
            observed_at=transactions_observed_at,
            start_date=start,
            end_date=end,
            transaction_count=len(history.records) - excluded,
            excluded_before_start=excluded,
            unlinked_trades=unlinked,
            missing_order_numbers=missing,
            comparisons=comparisons,
            evidence_notices=list(dict.fromkeys(notices)),
            fills_observed_at=fill_listing.observed_at,
            fills=fills,
            fill_total=fill_total,
            fill_status=fill_status,
            cumulative_shares=cumulative,
            linked_shares=canonical_decimal(exact_sum(linked)) if linked else None,
        )

    def _activity_detail_path(
        self,
        account: EtradeAccountCandidate,
        record: EtradeTransactionRecord,
    ) -> str | None:
        key = account.account_id_key
        tid = record.transaction_id
        store = record.source_fields.get("storeId")
        path = f"/accounts/{key}/transactions/{tid}?storeId={store}"
        valid = (
            re.fullmatch(r"[0-9]{1,128}", tid)
            and isinstance(store, (int, str))
            and re.fullmatch(r"[0-9]{1,10}", str(store))
            and record.source_fields.get("detailsURI") == self._base_url + path
        )
        return path if valid else None

    def _activity_detail(
        self,
        account: EtradeAccountCandidate,
        record: EtradeTransactionRecord,
        path: str,
    ) -> TransactionDetailEvidence | None:
        tid = record.transaction_id
        payload = self._get_json("transaction-detail", path)
        if payload is None:
            return None
        root = _as_mapping(payload, "transaction detail")
        row = _as_mapping(root.get("TransactionDetailsResponse"), "transaction detail")
        _check_account(root, account, orders=True)
        _check_account(row, account, orders=True)
        if (
            _identifier(row.get("accountId"), "transaction account ID", maximum=128)
            != record.account_id
            or _identifier(row.get("transactionId"), "transaction ID", maximum=128) != tid
        ):
            _fail("transaction_detail_mismatch", "E*TRADE returned a different transaction.")
        trade = record.transaction
        assert trade is not None
        conflicts: list[str] = []
        broker = (
            _as_mapping(row["Brokerage"], "transaction brokerage")
            if row.get("Brokerage") is not None
            else {}
        )
        product = (
            _as_mapping(broker["Product"], "transaction product")
            if broker.get("Product") is not None
            else {}
        )
        _check_account(broker, account, orders=True)
        if (
            product.get("symbol") is not None
            and str(product["symbol"]).strip().upper() != trade.ticker
        ):
            conflicts.append("symbol")
        if (
            product.get("securityType") is not None
            and str(product["securityType"]).strip().upper() != "EQ"
        ):
            conflicts.append("security type")
        if any(
            value is not None and str(value).strip().lower() != record.normalized_transaction_type
            for value in (row.get("transactionType"), broker.get("transactionType"))
        ):
            conflicts.append("transaction type")
        if row.get("transactionDate") is not None:
            try:
                trade_date = _transaction_time(row["transactionDate"]).date()
            except AppError:
                trade_date = None
            if trade_date != record.trade_date:
                conflicts.append("trade date")
        if (
            row.get("amount") is not None
            and _optional_transaction_decimal(row["amount"], "amount") != trade.amount_usd
        ):
            conflicts.append("cash amount")
        source = _as_mapping(record.source_fields["brokerage"], "transaction brokerage")
        for field in ("price", "fee"):
            if broker.get(field) is None:
                continue
            value = _optional_transaction_decimal(broker[field], field)
            if value is None or (
                source.get(field) is not None
                and value != _optional_transaction_decimal(source[field], field)
            ):
                conflicts.append(field)
        for field in ("settlementCurrency", "paymentCurrency"):
            if broker.get(field) is not None and str(broker[field]).strip().upper() != "USD":
                conflicts.append("currency")
                break
        quantity = _optional_transaction_decimal(broker.get("quantity"), "detail quantity")
        if broker.get("quantity") is not None and (quantity is None or quantity < 0):
            conflicts.append("quantity")
        return TransactionDetailEvidence(
            observed_at=self._now(),
            order_no=_order_number(broker.get("orderNo")),
            shares=canonical_decimal(quantity) if quantity is not None else None,
            conflicting_fields=conflicts,
        )

    def compare_order_filters(self) -> str:
        account = self._order_account()
        self._list_orders(account, status="EXECUTED")
        self._list_orders(account, status="INDIVIDUAL_FILLS")
        return "Both filters checked. Compare order IDs, filled quantities and order values below."

    def inspect_order_probe(self, transaction_id: str | None) -> str:
        if transaction_id is None:
            self._list_orders(self._order_account(), status="INDIVIDUAL_FILLS")
            return "Individual fills request finished. This does not verify fills."
        recorder = self.recorder
        path = None
        if recorder:
            with recorder.lock:
                known = any(tid == transaction_id for _, tid in recorder.details)
            if known:
                account = self._order_account()
                with recorder.lock:
                    path = recorder.details.get((account.account_id_key, transaction_id))
        if not path:
            _fail(
                "detail_unavailable",
                "Use Check transactions & fills first. A valid transaction detail link is required.",
                409,
            )
        self._get_json("transaction-detail", path)
        return "Transaction detail request finished. This does not verify order linkage."

    def _list_orders(
        self,
        account: EtradeAccountCandidate,
        ticker: str | None = None,
        *,
        status: Literal["EXECUTED", "INDIVIDUAL_FILLS"] | None = None,
        fills_for: set[str] | None = None,
    ) -> OrderCheckResponse:
        path = f"/accounts/{account.account_id_key}/orders"
        params = {"count": "100"}
        if status is not None:
            params["status"] = status
        if ticker:
            params["symbol"] = ticker
        markers: set[str] = set()
        orders: dict[str, BrokerOrder] = {}
        fills: list[BrokerOrder] = []
        messages: list[str] = []
        for _ in range(_MAX_PAGES):
            payload = self._get_json("orders", f"{path}?{urlencode(params)}")
            if payload is None and not markers:
                break
            root = _as_mapping(payload, "orders")
            page = _as_mapping(root.get("OrdersResponse"), "orders response")
            messages.extend(_order_messages(root, account))
            messages.extend(_order_messages(page, account))
            rows = _as_rows(page.get("Order"), "orders")
            marker = page.get("marker")
            if len(rows) > 100 or (not rows and (markers or marker or page.get("next"))):
                _fail("etrade_orders_page", "E*TRADE returned an inconsistent order page.")
            for row in rows:
                if status is not None:
                    if (
                        fills_for is not None
                        and _identifier(row.get("orderId"), "order ID", maximum=19) in fills_for
                    ):
                        fills.append(_decode_order(row, account, per_fill=True))
                        continue
                    # The probes compare raw rows. Neither filter is assumed to group by order ID.
                    _check_account(row, account, orders=True)
                    if row.get("OrderDetail") is None:
                        continue
                    for detail in _as_rows(row["OrderDetail"], "order details"):
                        _check_account(detail, account, orders=True)
                    continue
                order = _decode_order(row, account)
                if order.order_id in orders:
                    _fail("etrade_orders_duplicate", "E*TRADE repeated an order. Check again.")
                if ticker:
                    for detail in order.details:
                        detail.legs = [
                            leg
                            for leg in detail.legs
                            if leg.symbol.strip().upper() == ticker
                            and leg.security_type.strip().upper() == "EQ"
                        ]
                    order.details = [
                        detail
                        for detail in order.details
                        if detail.legs
                        and detail.status not in {"CANCELLED", "EXECUTED", "EXPIRED", "REJECTED"}
                    ]
                orders[order.order_id] = order
            if marker is None and not page.get("next"):
                break
            if (
                not isinstance(marker, str)
                or not re.fullmatch(r"[!-~]{1,512}", marker)
                or marker in markers
            ):
                _fail("etrade_orders_marker", "E*TRADE order pagination is incomplete.")
            # Never follow next or details URLs; only reuse the opaque marker.
            markers.add(marker)
            params["marker"] = marker
        else:
            _fail("etrade_orders_limit", "E*TRADE order pagination exceeded the page limit.")
        return OrderCheckResponse(
            observed_at=self._now(),
            orders=fills if status is not None else [o for o in orders.values() if o.details],
            messages=messages,
        )

    def fetch_balances(
        self, *, previously_bound_account_id_key: str | None = None
    ) -> EtradeBalanceResult:
        """Read exact account cash fields without reconciling or substituting other balances."""
        account = self._resolve_account(self.list_accounts(), previously_bound_account_id_key)
        return self._fetch_balances(account)

    def _fetch_balances(self, account: EtradeAccountCandidate) -> EtradeBalanceResult:
        """Read balances for an account already resolved by the caller."""
        if account.account_id is None:
            _fail(
                "etrade_read_balance_account_identity_missing",
                "E*TRADE account identity is unavailable for balance validation.",
            )

        payload = self._get_json("balances", self._balance_path(account.account_id_key))
        if payload is None:
            _fail("etrade_read_balances_missing", "E*TRADE returned no balance response.")
        root = _as_mapping(payload, "balance response")
        if "BalanceResponse" not in root:
            _fail("etrade_read_balances_malformed", "E*TRADE balance response is malformed.")
        response = _as_mapping(root["BalanceResponse"], "balance response")
        account_id_source = response.get("accountId")
        if account_id_source is None:
            _fail(
                "etrade_read_balance_account_identity_missing",
                "E*TRADE balance account identity is missing.",
            )
        returned_account_id = _identifier(account_id_source, "balance account ID", maximum=128)
        if returned_account_id != account.account_id or (
            response.get("accountIdKey") is not None
            and _validate_account_key(response["accountIdKey"]) != account.account_id_key
        ):
            _fail(
                "etrade_read_balance_account_mismatch",
                "E*TRADE returned balances for a different account.",
            )
        received_at = self._now()
        as_of_source = (
            _balance_as_of_source(response["asOfDate"]) if "asOfDate" in response else None
        )
        as_of = _balance_as_of_datetime(as_of_source) if as_of_source is not None else received_at
        if "Computed" not in response:
            _fail("etrade_read_balances_malformed", "E*TRADE computed balance fields are missing.")
        computed = _as_mapping(response["Computed"], "computed balance")
        if (
            "cashAvailableForInvestment" not in computed
            or "settledCashForInvestment" not in computed
        ):
            _fail(
                "etrade_read_balance_field_missing", "E*TRADE required balance fields are missing."
            )
        investable_cash = _decimal(
            computed["cashAvailableForInvestment"], "cash available for investment"
        )
        settled_cash = _decimal(computed["settledCashForInvestment"], "settled cash for investment")

        return EtradeBalanceResult(
            account=account,
            account_id_source=account_id_source,
            cash_usd=investable_cash,
            settled_cash_for_investment_usd=settled_cash,
            as_of_source=as_of_source,
            as_of=as_of,
            received_at=received_at,
            source_fields={
                "accountId": account_id_source,
                "asOfDate": as_of_source,
                "Computed": computed,
                "Cash": response.get("Cash"),
            },
        )

    def get_quotes(
        self,
        held_securities: Sequence[PositionInput],
        allowed_securities: Sequence[str],
    ) -> EtradeQuoteCoverage:
        """Read the deduplicated held/enabled-candidate union in bounded signed batches."""
        requested: list[str] = []
        seen_symbols: set[str] = set()
        for security in held_securities:
            if not isinstance(security, PositionInput):
                _fail("etrade_read_quote_query_invalid", "Held quote securities are invalid.")
            symbol = _normalize_symbol(security.ticker, "held security")
            if symbol not in seen_symbols:
                requested.append(symbol)
                seen_symbols.add(symbol)
        for security in allowed_securities:
            if not isinstance(security, str):
                _fail("etrade_read_quote_query_invalid", "Configured quote candidates are invalid.")
            symbol = _normalize_symbol(security, "configured candidate")
            if symbol not in seen_symbols:
                requested.append(symbol)
                seen_symbols.add(symbol)

        batch_count = (len(requested) + _MAX_QUOTE_SYMBOLS_PER_REQUEST - 1) // (
            _MAX_QUOTE_SYMBOLS_PER_REQUEST
        )
        if batch_count > _MAX_QUOTE_BATCHES:
            _fail(
                "etrade_read_quote_batch_limit",
                "E*TRADE quote request exceeded the bounded batch limit.",
            )
        if not requested:
            return EtradeQuoteCoverage((), (), (), (), self._now())

        records_by_symbol: dict[str, EtradeQuoteRecord] = {}
        for start in range(0, len(requested), _MAX_QUOTE_SYMBOLS_PER_REQUEST):
            batch = requested[start : start + _MAX_QUOTE_SYMBOLS_PER_REQUEST]
            payload = self._get_json("quotes", self._quotes_path(batch))
            received_at = self._now()
            if payload is None:
                continue
            root = _as_mapping(payload, "quote response")
            if "QuoteResponse" not in root:
                _fail("etrade_read_quotes_malformed", "E*TRADE quote response is malformed.")
            response = _as_mapping(root["QuoteResponse"], "quote response")
            if "QuoteData" not in response:
                _fail("etrade_read_quotes_malformed", "E*TRADE quote data is missing.")
            rows = _as_rows(response["QuoteData"], "quote data")
            batch_symbols = set(batch)
            for row in rows:
                record = self._decode_quote_record(row, received_at)
                if record.ticker not in batch_symbols:
                    _fail(
                        "etrade_read_quote_symbol_foreign",
                        "E*TRADE returned a quote outside the requested batch.",
                    )
                if record.ticker in records_by_symbol:
                    _fail(
                        "etrade_read_duplicate_quote",
                        "E*TRADE returned a duplicate quote symbol.",
                    )
                records_by_symbol[record.ticker] = record

        missing = tuple(symbol for symbol in requested if symbol not in records_by_symbol)
        ordered_records = tuple(
            records_by_symbol[symbol] for symbol in requested if symbol in records_by_symbol
        )
        unusable = tuple(
            record.ticker for record in ordered_records if record.quality == "unusable"
        )
        return EtradeQuoteCoverage(
            requested_symbols=tuple(requested),
            records=ordered_records,
            missing_symbols=missing,
            unusable_symbols=unusable,
            completed_at=self._now(),
        )

    def _decode_quote_record(
        self, row: Mapping[str, object], received_at: datetime
    ) -> EtradeQuoteRecord:
        if "Product" not in row:
            _fail("etrade_read_quotes_malformed", "E*TRADE quote product is missing.")
        product = _as_mapping(row["Product"], "quote product")
        ticker = _normalize_symbol(product.get("symbol"), "quote symbol")
        if "Fundamental" not in row:
            _fail("etrade_read_quotes_malformed", "E*TRADE quote prices are missing.")
        fields = _as_mapping(row["Fundamental"], "quote prices")
        if "lastTrade" not in fields:
            _fail("etrade_read_quote_price_missing", "E*TRADE quote last trade is missing.")
        raw_last = fields["lastTrade"]
        last = None if raw_last is None else _decimal(raw_last, "quote last trade")
        status_source = row.get("quoteStatus")
        timestamp_source = row.get("dateTimeUTC")
        as_of = _quote_time(timestamp_source)

        return EtradeQuoteRecord(
            ticker=ticker,
            quote_status_source=status_source,
            date_time_utc_source=timestamp_source,
            as_of=as_of,
            last_usd=last,
            quality="good" if as_of is not None and last is not None and last > 0 else "unusable",
            received_at=received_at,
        )

    def _resolve_account(
        self,
        accounts: Sequence[EtradeAccountCandidate],
        previously_bound_account_id_key: str | None,
    ) -> EtradeAccountCandidate:
        previous_key = (
            _validate_account_key(previously_bound_account_id_key)
            if previously_bound_account_id_key is not None
            else None
        )
        configured_key = self._configured_account_id_key
        if (
            configured_key is not None
            and previous_key is not None
            and configured_key != previous_key
        ):
            _fail(
                "etrade_read_account_binding_mismatch",
                "Configured and bound E*TRADE accounts differ.",
                409,
            )
        requested_key = configured_key or previous_key
        eligible = [account for account in accounts if account.is_brokerage]

        if requested_key is not None:
            matches = [account for account in accounts if account.account_id_key == requested_key]
            if len(matches) != 1:
                _fail(
                    "etrade_read_account_not_found",
                    "The configured E*TRADE brokerage account was not found.",
                    409,
                )
            account = matches[0]
            if not account.is_brokerage:
                _fail(
                    "etrade_read_account_not_brokerage",
                    "The configured E*TRADE account is not a brokerage account.",
                    409,
                )
            return account
        if not eligible:
            _fail(
                "etrade_read_no_brokerage_account",
                "No eligible E*TRADE brokerage account was found.",
                409,
            )
        if len(eligible) != 1:
            _fail(
                "etrade_read_account_ambiguous",
                "Multiple E*TRADE brokerage accounts require explicit binding.",
                409,
            )
        return eligible[0]

    def _get_json(self, operation: str, path: str, *, ticker: str | None = None) -> object | None:
        url = f"{self._base_url}{path}"
        total_attempts = _MAX_TRANSIENT_RETRIES + 1
        response: requests.Response | None = None
        for attempt in range(total_attempts):
            self._pace_request()
            session = self._oauth.auth_for_read()
            request_started: float | None = None
            try:
                request_started = self._monotonic_clock()
                recorder = self.recorder
                ticket = recorder.begin() if recorder else None
                try:
                    response = session.get(
                        url,
                        headers={"Accept": "application/json"},
                        timeout=10,
                        allow_redirects=False,
                    )
                except BaseException as exc:
                    if recorder:
                        recorder.finish(ticket, operation, path, exc)
                    raise
                if recorder:
                    recorder.finish(ticket, operation, path, response)
            except requests.RequestException as exc:
                elapsed_seconds = (
                    self._monotonic_clock() - request_started
                    if request_started is not None
                    else 0.0
                )
                retryable = isinstance(exc, (requests.Timeout, requests.ConnectionError))
                if retryable and attempt < _MAX_TRANSIENT_RETRIES:
                    backoff = _RETRY_BACKOFF_SECONDS[attempt]
                    logger.warning(
                        "E*TRADE upstream: GET %s -> %s after %.2fs "
                        "(attempt %d/%d, retrying in %.1fs): %s",
                        url,
                        type(exc).__name__,
                        elapsed_seconds,
                        attempt + 1,
                        total_attempts,
                        backoff,
                        exc,
                    )
                    self._sleep(backoff)
                    continue
                logger.warning(
                    "E*TRADE upstream: GET %s -> %s after %.2fs: %s",
                    url,
                    type(exc).__name__,
                    elapsed_seconds,
                    exc,
                )
                raise AppError(
                    "etrade_read_transport_error",
                    f"E*TRADE {operation} read failed.",
                    status_code=502,
                ) from None
            finally:
                session.close()

            logger.info(
                "E*TRADE upstream: GET %s -> HTTP %d%s",
                url,
                response.status_code,
                f" ticker={ticker}" if ticker is not None else "",
            )

            if response.status_code != 200 and logger.isEnabledFor(logging.DEBUG):
                logger.debug(
                    "E*TRADE read %s HTTP %d response headers: %r",
                    operation,
                    response.status_code,
                    dict(response.headers),
                )
            logger.debug(
                "E*TRADE read %s HTTP %d response body: %r",
                operation,
                response.status_code,
                response.content,
            )
            if _is_retryable_http_response(response) and attempt < _MAX_TRANSIENT_RETRIES:
                backoff = _RETRY_BACKOFF_SECONDS[attempt]
                logger.warning(
                    "E*TRADE upstream: GET %s -> HTTP %d (attempt %d/%d, retrying in %.1fs)",
                    url,
                    response.status_code,
                    attempt + 1,
                    total_attempts,
                    backoff,
                )
                self._sleep(backoff)
                continue
            break

        assert response is not None
        if response.status_code == 204:
            self._oauth.record_activity()
            return None
        if response.status_code != 200:
            if operation == "transaction-detail" and (
                response.status_code == 404 or response.status_code >= 500
            ):
                raise AppError(
                    "etrade_detail_unavailable", "Transaction detail unavailable.", status_code=502
                )
            code = (
                "etrade_read_auth_error"
                if operation == "position-lots" and response.status_code in {401, 403}
                else "etrade_read_http_error"
            )
            error = (
                _PositionNotFound
                if operation == "position-lots" and response.status_code == 404
                else AppError
            )
            raise error(
                code,
                f"E*TRADE {operation} read failed (HTTP {response.status_code}).",
                status_code=502,
            )
        content_type = (
            response.headers.get("Content-Type", "").split(";", maxsplit=1)[0].strip().lower()
        )
        if content_type != "application/json" and not content_type.endswith("+json"):
            _fail("etrade_read_invalid_json", "E*TRADE returned a non-JSON response.", 502)
        try:
            payload: object = json.loads(
                response.content,
                parse_float=Decimal,
                parse_constant=_reject_json_constant,
            )
        except UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError:
            _fail("etrade_read_invalid_json", "E*TRADE returned malformed JSON.", 502)
        if operation == "orders" and payload is None:
            _fail("etrade_orders_invalid", "E*TRADE returned null instead of an order page.", 502)
        self._oauth.record_activity()
        return payload

    def _pace_request(self) -> None:
        with self._pacing_lock:
            if self._last_request_start is not None:
                while True:
                    elapsed = self._monotonic_clock() - self._last_request_start
                    remaining = _MIN_REQUEST_INTERVAL_SECONDS - elapsed
                    if remaining <= 0:
                        break
                    self._sleep(remaining)
            self._last_request_start = self._monotonic_clock()

    @staticmethod
    def _balance_path(account_key: str) -> str:
        query = urlencode((("instType", "BROKERAGE"), ("realTimeNAV", "true")))
        return f"/accounts/{account_key}/balance?{query}"

    @staticmethod
    def _quotes_path(symbols: Sequence[str]) -> str:
        encoded_symbols = ",".join(quote(symbol, safe="") for symbol in symbols)
        query = urlencode((("detailFlag", "FUNDAMENTAL"),))
        return f"/market/quote/{encoded_symbols}?{query}"

    def _transactions_path(
        self,
        account_key: str,
        start_date: date,
        marker: str | None,
    ) -> str:
        query = _transaction_request_parameters(start_date)
        if marker is not None:
            query.append(("marker", marker))
        return f"/accounts/{account_key}/transactions?{urlencode(query)}"

    def _portfolio_path(self, account_key: str, page_number: int) -> str:
        query = urlencode(
            (
                ("sortBy", "SYMBOL"),
                ("sortOrder", "ASC"),
                ("count", str(_PAGE_SIZE)),
                ("pageNumber", str(page_number)),
            )
        )
        return f"/accounts/{account_key}/portfolio?{query}"

    @staticmethod
    def _position_detail_path(account_key: str, position_id: str) -> str:
        if _POSITION_ID.fullmatch(position_id) is None:
            _fail("etrade_read_position_id_invalid", "E*TRADE returned an invalid position ID.")
        return f"/accounts/{account_key}/portfolio/{position_id}"

    def _portfolio_page(
        self,
        payload: object,
        account: EtradeAccountCandidate,
        page_number: int,
    ) -> tuple[list[dict[str, object]], _PageMarkers]:
        root = _as_mapping(payload, "portfolio response")
        response = _as_mapping(root.get("PortfolioResponse"), "portfolio response")
        account_portfolio = _first_alias(
            response, ("AccountPortfolio", "accountPortfolio"), "account portfolio"
        )
        wrappers = _as_rows(account_portfolio, "account portfolio")
        if len(wrappers) != 1:
            _fail(
                "etrade_read_portfolio_malformed",
                "E*TRADE returned an ambiguous portfolio wrapper.",
            )
        wrapper = wrappers[0]
        position_value = _first_alias(wrapper, ("Position", "position"), "portfolio positions")
        for container in (root, response, wrapper):
            _check_account(container, account)
        rows = _as_rows(position_value, "position")
        markers = _page_markers(wrapper, page_number)
        return rows, markers

    def _position_lot_rows(self, payload: object | None) -> list[dict[str, object]] | None:
        if payload is None:
            return None
        root = _as_mapping(payload, "position lots response")
        wrapper = root.get("PositionLotsResponse")
        if wrapper is None:
            if "data" in root:
                _fail(
                    "etrade_read_response_malformed", "E*TRADE position-lot response is malformed."
                )
            return None
        response = _as_mapping(wrapper, "position lots response")
        lot_value = response.get("PositionLot")
        if lot_value is None:
            if response.get("positionLot") is not None:
                _fail("etrade_read_lots_missing", "E*TRADE position-lot response is incomplete.")
            return None
        if lot_value == []:
            return []
        return _as_rows(lot_value, "position lot")

    def _decode_position(self, row: Mapping[str, object], as_of: datetime) -> PositionInput:
        position_id = _identifier(row.get("positionId"), "position ID", maximum=19)
        if _POSITION_ID.fullmatch(position_id) is None:
            _fail("etrade_read_position_id_invalid", "E*TRADE returned an invalid position ID.")
        product_values = [row[key] for key in ("Product", "product") if key in row]
        if len(product_values) > 1 and any(
            value != product_values[0] for value in product_values[1:]
        ):
            _fail("etrade_read_field_conflict", "E*TRADE product fields conflict.")
        product = _optional_mapping(product_values[0] if product_values else None)
        symbol_values = [
            value for value in (row.get("symbol"), product.get("symbol")) if value is not None
        ]
        if not symbol_values or any(value != symbol_values[0] for value in symbol_values[1:]):
            _fail("etrade_read_field_conflict", "E*TRADE position symbols are missing or conflict.")
        if not isinstance(symbol_values[0], str) or not symbol_values[0].strip():
            _fail("etrade_read_field_missing", "E*TRADE position symbol is missing or invalid.")
        ticker = symbol_values[0].strip().upper()
        asset_type = _position_asset_type(product)
        cusip = _first_optional_text(row, product, ("cusip",), "CUSIP")
        isin = _first_optional_text(row, product, ("isin",), "ISIN")
        product_id = _encode_product_id(_product_id(product))
        try:
            position_input = PositionInput(
                ticker=ticker,
                asset_type=asset_type,
                shares=_decimal(row.get("quantity"), "position quantity"),
                market_value_usd=_decimal(row.get("marketValue"), "position market value"),
                cusip=cusip,
                isin=isin,
                broker_position_id=position_id,
                broker_product_id=product_id,
                as_of=as_of,
            )
        except ValidationError, ValueError:
            _fail("etrade_read_position_invalid", "E*TRADE returned an invalid position.")
        if position_input.shares <= 0 or position_input.market_value_usd < 0:
            _fail(
                "etrade_read_position_invalid",
                "E*TRADE returned an invalid position quantity or value.",
            )
        return position_input

    def _decode_lot(
        self,
        row: Mapping[str, object],
        position: PositionInput,
        as_of: datetime,
    ) -> LotInput:
        lot_id = _identifier(row.get("positionLotId"), "lot ID", maximum=128)
        remaining = _decimal(row.get("remainingQty"), "remaining quantity")
        total_cost = _decimal(row.get("totalCost"), "total cost")
        acquired_value, acquired_source = _acquired_date(row)
        if remaining <= 0 or total_cost < 0:
            _fail("etrade_read_lot_invalid", "E*TRADE returned an invalid lot quantity or cost.")
        unit_basis = _exact_unit_basis(total_cost, remaining)
        basis_approximate = not fraction_is_decimal_terminating(
            Fraction(total_cost) / Fraction(remaining)
        )
        try:
            return LotInput(
                ticker=position.ticker,
                broker_lot_id=lot_id,
                acquired_date=acquired_value,
                shares=remaining,
                adjusted_unit_basis_usd=unit_basis,
                broker_wash_adjustment_usd=None,
                source="ETRADE",
                as_of=as_of,
                broker_total_cost_usd=total_cost,
                quality_flags=["lot_unit_basis_approximate"] if basis_approximate else [],
                broker_acquired_date_source=_encode_acquired_date_source(acquired_source),
            )
        except ValidationError, ValueError:
            _fail("etrade_read_lot_invalid", "E*TRADE returned an invalid exact lot.")

    @staticmethod
    def _validate_lot_coverage(
        positions: Sequence[PositionInput],
        lots: Sequence[LotInput],
    ) -> None:
        seen_lot_ids: set[str] = set()
        lots_by_ticker: dict[str, list[Decimal]] = {}
        for lot in lots:
            if lot.broker_lot_id in seen_lot_ids:
                _fail("etrade_read_duplicate_lot", "E*TRADE returned duplicate lot IDs.")
            seen_lot_ids.add(lot.broker_lot_id)
            lots_by_ticker.setdefault(lot.ticker, []).append(lot.shares)
        for position in positions:
            reported_lots = lots_by_ticker.get(position.ticker, [])
            if exact_sum(reported_lots) != position.shares:
                _fail(
                    "etrade_read_incomplete_lots",
                    "E*TRADE position lots do not exactly cover the position.",
                )

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            _fail(
                "etrade_read_clock_invalid", "The E*TRADE read clock must be timezone-aware.", 500
            )
        return value.astimezone(UTC)


def _is_retryable_http_response(response: requests.Response) -> bool:
    if response.status_code in _RETRYABLE_HTTP_STATUSES:
        return True
    if response.status_code == 404:
        content_type = (
            response.headers.get("Content-Type", "").split(";", maxsplit=1)[0].strip().lower()
        )
        return content_type != "application/json" and not content_type.endswith("+json")
    return False


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON numeric constant: {value}")


def _fail(code: str, message: str, status_code: int = 422) -> NoReturn:
    raise AppError(code, message, status_code=status_code)


def _funding_amount(row: Mapping[str, object], field: str) -> str | None:
    value = row.get(field)
    return format(_decimal(value, field), "zf") if value is not None else None


def _as_mapping(value: object, field: str) -> dict[str, object]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        _fail("etrade_read_response_malformed", f"E*TRADE {field} is malformed.")
    return cast(dict[str, object], value)


def _as_rows(value: object, field: str) -> list[dict[str, object]]:
    if isinstance(value, list):
        rows: list[dict[str, object]] = []
        for item in value:
            if not isinstance(item, dict) or any(not isinstance(key, str) for key in item):
                _fail("etrade_read_response_malformed", f"E*TRADE {field} list is malformed.")
            rows.append(cast(dict[str, object], item))
        return rows
    if isinstance(value, dict):
        return [_as_mapping(value, field)]
    _fail("etrade_read_response_malformed", f"E*TRADE {field} list is missing or malformed.")


def _check_account(
    row: Mapping[str, object], account: EtradeAccountCandidate, *, orders: bool = False
) -> None:
    for field, expected in (
        ("accountIdKey", account.account_id_key),
        ("accountId", account.account_id),
    ):
        # Portfolio identity is bound by the request path; optional echoes may be null.
        if not orders and (row.get(field) is None or expected is None):
            continue
        if field in row and _identifier(row[field], field, maximum=128) != expected:
            code = "etrade_orders_account" if orders else "etrade_read_portfolio_account_mismatch"
            _fail(code, "E*TRADE returned data for a different account.")


def _order_messages(
    row: Mapping[str, object], account: EtradeAccountCandidate, *, per_order: bool = False
) -> list[str]:
    _check_account(row, account, orders=True)
    messages: list[str] = []
    allowed = {"INFO", "WARNING", "INFO_HOLD"}
    if per_order:
        allowed.add("ERROR")
    for key in ("messages", "Messages", "MessageList"):
        if row.get(key) is None:
            continue
        group = _as_mapping(row[key], "order messages")
        if not group or ("Message" in group and group["Message"] is None):
            continue
        for message in _as_rows(group.get("Message"), "order messages"):
            kind = _required_text(message, "type")
            code = _identifier(message.get("code"), "message code", maximum=20)
            if kind not in allowed or not code.isascii() or not code.isdecimal():
                _fail(
                    "etrade_orders_message", "E*TRADE reported an error or unknown order message."
                )
            description = _required_text(message, "description")
            for secret in (account.account_id_key, account.account_id):
                if secret:
                    description = description.replace(secret, "[account]")
            messages.append(f"{kind} {code}: {description}")
    return messages


def _valid_order_id(value: str) -> bool:
    return bool(re.fullmatch(r"[1-9][0-9]{0,18}", value)) and int(value) < 2**63


def _order_number(value: object) -> str | None:
    if (
        isinstance(value, (str, int))
        and re.fullmatch(r"[0-9]{1,19}", str(value))
        and int(value) > 0
    ):
        return str(value)
    return None


def _reported_instant(value: object) -> datetime | None:
    # Do not guess units or turn a zero placeholder into a date.
    if isinstance(value, (str, int)) and re.fullmatch(r"[1-9][0-9]{12}", str(value)):
        return _UTC_EPOCH + timedelta(milliseconds=int(value))
    return None


def _order_amount(row: Mapping[str, object], field: str) -> str | None:
    value = row.get(field)
    return canonical_decimal(_decimal(value, field)) if value is not None else None


def _decode_order(
    row: Mapping[str, object], account: EtradeAccountCandidate, *, per_fill: bool = False
) -> BrokerOrder:
    order_id = _identifier(row.get("orderId"), "order ID", maximum=19)
    if not _valid_order_id(order_id):
        _fail("etrade_orders_id", "E*TRADE returned an invalid order ID.")
    messages = _order_messages(row, account, per_order=True)
    details: list[BrokerOrderDetail] = []
    for detail in _as_rows(row.get("OrderDetail"), "order details"):
        status = _optional_text(detail.get("status"), "order status") or "UNKNOWN"
        instruments = _as_rows(detail.get("Instrument"), "instruments")
        legs = [_order_leg(item, status, per_fill=per_fill) for item in instruments]
        if any(item.get("lots") or item.get("Lots") for item in instruments):
            # Never silently override explicit lot information with our modeled allocation.
            messages.append("Broker reported lot information. Verify allocation at E*TRADE.")
        if not legs:
            _fail("etrade_orders_incomplete", "E*TRADE returned no order instruments.")
        details.append(
            BrokerOrderDetail(
                order_number=_order_number(detail.get("orderNumber")),
                order_value=_order_amount(detail, "orderValue"),
                placed_at=_reported_instant(detail.get("placedTime")),
                executed_at=_reported_instant(detail.get("executedTime")),
                status=status,
                messages=_order_messages(detail, account, per_order=True),
                legs=legs,
            )
        )
    if not details:
        _fail("etrade_orders_incomplete", "E*TRADE returned no order details.")
    return BrokerOrder(
        order_id=order_id,
        order_type=_required_text(row, "orderType"),
        details=details,
        messages=messages,
    )


def _order_leg(item: Mapping[str, object], status: str, *, per_fill: bool) -> BrokerOrderLeg:
    product = _as_mapping(item.get("Product"), "order product")
    ordered, filled, price = (
        _decimal(item[key], key) if item.get(key) is not None else None
        for key in ("orderedQuantity", "filledQuantity", "averageExecutionPrice")
    )
    # A fill fragment is not an order; orderedQuantity may describe the whole ticket.
    if per_fill and ordered is not None and ordered >= 0:
        ordered = None
    if (
        (ordered is not None and ordered <= 0)
        or (filled is not None and filled < 0)
        or (price is not None and price < 0)
        or (ordered is not None and filled is not None and filled > ordered)
    ):
        _fail("etrade_orders_quantity", "E*TRADE returned invalid order quantities or price.")
    executed = status == "EXECUTED"
    # A zero price is a placeholder only when there is no execution evidence.
    if price == 0 and not executed and (filled is None or filled == 0):
        price = None
    if (
        price == 0
        or (filled == 0 and (price is not None or executed))
        or (ordered is not None and filled is not None and (filled == ordered) != executed)
    ):
        progress = "Conflicting evidence — verify at E*TRADE"
    elif ordered is None or filled is None:
        progress = "Fill unknown"
    elif executed:
        progress = "Filled"
    elif filled > 0:
        progress = "Partially filled"
    else:
        progress = "No fills reported"
    return BrokerOrderLeg(
        symbol=_required_text(product, "symbol"),
        security_type=_required_text(product, "securityType"),
        action=_required_text(item, "orderAction"),
        ordered=canonical_decimal(ordered) if ordered is not None else None,
        filled=canonical_decimal(filled) if filled is not None else None,
        average_price=canonical_decimal(price) if price is not None else None,
        estimated_commission=_order_amount(item, "estimatedCommission"),
        estimated_fees=_order_amount(item, "estimatedFees"),
        progress=progress,
    )


def _transaction_page(payload: object) -> _TransactionPage:
    root = _as_mapping(payload, "transaction response")
    if "TransactionListResponse" not in root:
        _fail("etrade_read_transactions_malformed", "E*TRADE transaction response is malformed.")
    response = _as_mapping(root["TransactionListResponse"], "transaction response")
    has_direct_rows = "Transaction" in response
    has_wrapped_rows = "Transactions" in response
    if has_direct_rows == has_wrapped_rows:
        _fail("etrade_read_transactions_malformed", "E*TRADE transaction rows are ambiguous.")
    if has_direct_rows:
        rows = _as_rows(response["Transaction"], "transactions")
    else:
        wrapped = _as_mapping(response["Transactions"], "transactions")
        if "Transaction" not in wrapped:
            _fail("etrade_read_transactions_malformed", "E*TRADE transaction rows are missing.")
        rows = _as_rows(wrapped["Transaction"], "transactions")

    if "transactionCount" not in response:
        _fail("etrade_read_transactions_malformed", "E*TRADE transaction page count is missing.")
    transaction_count = _page_integer(response["transactionCount"], "transaction count")
    more_transactions_value = response.get("moreTransactions")
    if more_transactions_value is not None and not isinstance(more_transactions_value, bool):
        _fail("etrade_read_transactions_malformed", "E*TRADE transaction continuation is invalid.")

    return _TransactionPage(
        rows=rows,
        transaction_count=transaction_count,
        next_url=response.get("next"),
        marker=response.get("marker"),
        page_markers=response.get("pageMarkers"),
        more_transactions=more_transactions_value,
    )


def _transaction_continuation(
    page: _TransactionPage,
    *,
    base_url: str,
    account_key: str,
    request_parameters: list[tuple[str, str]],
) -> str | None:
    if page.page_markers is not None and not isinstance(page.page_markers, str):
        _fail(
            "etrade_read_transactions_pagination_invalid",
            "E*TRADE transaction markers are invalid.",
        )
    has_next = page.next_url is not None
    has_marker = page.marker is not None
    if not has_next and not has_marker:
        if page.page_markers not in (None, ""):
            _fail(
                "etrade_read_transactions_incomplete",
                "E*TRADE returned an opaque continuation without a validated next marker.",
            )
        return None
    if not has_next or not has_marker:
        _fail(
            "etrade_read_transactions_pagination_invalid",
            "E*TRADE transaction continuation fields are inconsistent.",
        )
    if not isinstance(page.next_url, str) or not isinstance(page.marker, str) or not page.marker:
        _fail(
            "etrade_read_transactions_pagination_invalid",
            "E*TRADE transaction marker is invalid.",
        )
    if len(page.marker) > 8192:
        _fail(
            "etrade_read_transactions_pagination_invalid",
            "E*TRADE transaction marker is too large.",
        )

    try:
        next_parts = urlsplit(page.next_url)
        base_parts = urlsplit(base_url)
        query = parse_qsl(next_parts.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        _fail(
            "etrade_read_transactions_pagination_invalid",
            "E*TRADE transaction next URL is invalid.",
        )
    expected_path = f"{base_parts.path}/accounts/{account_key}/transactions"
    if (
        next_parts.scheme != "https"
        or next_parts.netloc.lower() != base_parts.netloc.lower()
        or next_parts.path != expected_path
        or next_parts.username is not None
        or next_parts.password is not None
        or next_parts.fragment
    ):
        _fail(
            "etrade_read_transactions_pagination_foreign",
            "E*TRADE returned a continuation outside the bound transaction endpoint.",
        )
    expected_echoes = [*request_parameters, ("marker", page.marker)]
    accepted = query == [("marker", page.marker)] or (
        len(query) == len(expected_echoes) and sorted(query) == sorted(expected_echoes)
    )
    if not accepted:
        _fail(
            "etrade_read_transactions_pagination_invalid",
            "E*TRADE transaction continuation query is invalid.",
        )
    return page.marker


def _transaction_time(value: object) -> datetime:
    milliseconds = _decimal(value, "transaction date")
    if milliseconds != milliseconds.to_integral_value():
        _fail("etrade_read_transaction_date_invalid", "E*TRADE transaction date is invalid.")
    try:
        return _UTC_EPOCH + timedelta(milliseconds=int(milliseconds))
    except OverflowError, ValueError:
        _fail("etrade_read_transaction_date_invalid", "E*TRADE transaction date is out of range.")


def _optional_transaction_decimal(value: object | None, field: str) -> Decimal | None:
    if value is None:
        return None
    try:
        return _decimal(value, field)
    except AppError:
        return None


def _transaction_currency_is_usd(brokerage: Mapping[str, object]) -> bool:
    currencies: list[str] = []
    for field in ("settlementCurrency", "paymentCurrency"):
        value = brokerage.get(field)
        if not isinstance(value, str) or not value.strip():
            return False
        currencies.append(value.strip().upper())
    return all(currency == "USD" for currency in currencies)


def _make_transaction_input(
    *,
    transaction_id: str,
    ticker: str,
    transaction_kind: Literal["BUY", "SELL", "DIVIDEND", "OTHER"],
    transaction_time: datetime,
    trade_date: date,
    shares: Decimal,
    amount_usd: Decimal,
    is_acquisition: bool,
) -> TransactionInput | None:
    try:
        return TransactionInput(
            broker_transaction_key=transaction_id,
            ticker=ticker,
            transaction_kind=transaction_kind,
            transaction_time=transaction_time,
            trade_date=trade_date,
            shares=shares,
            amount_usd=amount_usd,
            realized_pl_usd=None,
            is_acquisition=is_acquisition,
            broker_lot_id=None,
            source="ETRADE",
        )
    except ValidationError, ValueError:
        return None


def _decode_transaction_record(
    row: dict[str, object],
    account: EtradeAccountCandidate,
    requested_start_date: date,
) -> EtradeTransactionRecord:
    transaction_id = _identifier(row.get("transactionId"), "transaction ID", maximum=128)
    source_account_id = row.get("accountId")
    if source_account_id is None:
        _fail(
            "etrade_read_transaction_account_identity_missing",
            "E*TRADE transaction account identity is missing.",
        )
    account_id = _identifier(source_account_id, "transaction account ID", maximum=128)
    if account.account_id is None or account_id != account.account_id:
        _fail(
            "etrade_read_transaction_account_mismatch",
            "E*TRADE returned a transaction for a different account.",
        )

    transaction_date_source = row.get("transactionDate")
    if transaction_date_source is None:
        _fail("etrade_read_transaction_date_missing", "E*TRADE transaction date is missing.")
    transaction_time = _transaction_time(transaction_date_source)
    trade_date = transaction_time.date()
    transaction_type_source = row.get("transactionType")
    normalized_type = (
        transaction_type_source.strip().lower()
        if isinstance(transaction_type_source, str)
        else None
    )
    brokerage_value = row.get("brokerage")
    brokerage: Mapping[str, object] = (
        cast(Mapping[str, object], brokerage_value)
        if isinstance(brokerage_value, dict)
        and all(isinstance(key, str) for key in brokerage_value)
        else {}
    )
    product_value = brokerage.get("product")
    product: Mapping[str, object] = (
        cast(Mapping[str, object], product_value)
        if isinstance(product_value, dict) and all(isinstance(key, str) for key in product_value)
        else {}
    )
    symbol_value = product.get("symbol")
    ticker = (
        symbol_value.strip().upper()
        if isinstance(symbol_value, str) and symbol_value.strip()
        else None
    )
    amount_source = row.get("amount")
    quantity_source = brokerage.get("quantity")
    quantity = _optional_transaction_decimal(quantity_source, "transaction quantity")
    amount = _optional_transaction_decimal(amount_source, "transaction amount")
    coverage_issue = None
    if trade_date < requested_start_date:
        coverage_issue = (
            f"trade date {trade_date} (transactionDate: {transaction_date_source} Unix ms) "
            f"precedes the requested start date {requested_start_date}"
        )

    transaction_kind: Literal["BUY", "SELL", "DIVIDEND", "OTHER"] | None = None
    is_acquisition = False
    wash_relevant = False
    sale_type = normalized_type in {"sold", "security sold"}
    supported_trade_type = sale_type or normalized_type in {
        "bought",
        "reinvestment",
        "dividend reinvestment",
    }
    dividend_type = normalized_type in {
        "dividend",
        "qualified dividend",
        "non-qualified dividend",
        "short term cap gain",
        "long term cap gain",
    }
    safe_other_type = normalized_type in {
        "funds received",
        "transfer",
        "ach deposit",
        "deposit",
        "interest income",
        "service fee",
        "misc",
        "stock split",
        "stock spin-off",
        "reorganization",
        "exchange received in",
        "exchange delivered out",
    }
    if normalized_type == "security sold" and quantity == 0 and amount is not None and amount > 0:
        transaction_kind = "OTHER"
    elif supported_trade_type:
        wash_relevant = True
        transaction_kind = "SELL" if sale_type else "BUY"
        is_acquisition = transaction_kind == "BUY"
    elif dividend_type:
        transaction_kind = "DIVIDEND"
    elif safe_other_type:
        transaction_kind = "OTHER"
    else:
        coverage_issue = coverage_issue or (
            f"unsupported transactionType {transaction_type_source[:80]!r}"
            if isinstance(transaction_type_source, str)
            else "transactionType is missing or not text"
        )
        wash_relevant = True

    transaction: TransactionInput | None = None
    if transaction_kind in {"BUY", "SELL"}:
        asset_supported = False
        if product:
            try:
                _asset_type(product)
                asset_supported = True
            except AppError:
                pass
        if amount is None or (amount >= 0 if transaction_kind == "BUY" else amount <= 0):
            expected_sign = "negative" if transaction_kind == "BUY" else "positive"
            coverage_issue = (
                coverage_issue or f"amount must be {expected_sign} for a {transaction_kind}"
            )
        elif ticker is None:
            coverage_issue = coverage_issue or "brokerage.product.symbol is missing or invalid"
        elif not asset_supported:
            coverage_issue = (
                coverage_issue or "brokerage.product security type is missing or unsupported"
            )
        elif not _transaction_currency_is_usd(brokerage):
            coverage_issue = (
                coverage_issue
                or "brokerage settlementCurrency and paymentCurrency must both be USD"
            )
        elif quantity is not None:
            transaction = _make_transaction_input(
                transaction_id=transaction_id,
                ticker=ticker,
                transaction_kind=transaction_kind,
                transaction_time=transaction_time,
                trade_date=trade_date,
                shares=quantity,
                amount_usd=amount,
                is_acquisition=is_acquisition,
            )
        if transaction is None:
            coverage_issue = coverage_issue or "trade fields failed wash-sale validation"
    elif transaction_kind == "DIVIDEND":
        if amount is not None and amount < 0:
            coverage_issue = coverage_issue or "dividend amount must be nonnegative"
        if (
            coverage_issue is None
            and ticker is not None
            and quantity is not None
            and amount is not None
            and _transaction_currency_is_usd(brokerage)
        ):
            transaction = _make_transaction_input(
                transaction_id=transaction_id,
                ticker=ticker,
                transaction_kind="DIVIDEND",
                transaction_time=transaction_time,
                trade_date=trade_date,
                shares=quantity,
                amount_usd=amount,
                is_acquisition=False,
            )
    elif (
        transaction_kind == "OTHER"
        and ticker is not None
        and quantity is not None
        and amount is not None
        and _transaction_currency_is_usd(brokerage)
    ):
        transaction = _make_transaction_input(
            transaction_id=transaction_id,
            ticker=ticker,
            transaction_kind="OTHER",
            transaction_time=transaction_time,
            trade_date=trade_date,
            shares=quantity,
            amount_usd=amount,
            is_acquisition=False,
        )

    return EtradeTransactionRecord(
        transaction_id=transaction_id,
        account_id=account_id,
        transaction_type_source=transaction_type_source,
        normalized_transaction_type=normalized_type,
        transaction_date_source=transaction_date_source,
        transaction_time=transaction_time,
        trade_date=trade_date,
        post_date_source=row.get("postDate"),
        settlement_date_source=brokerage.get("settlementDate"),
        amount_source=amount_source,
        quantity_source=quantity_source,
        order_no_source=brokerage.get("orderNo"),
        transaction=transaction,
        wash_relevant=wash_relevant,
        source_fields=dict(row),
        coverage_issue=coverage_issue,
    )


def _first_alias(row: Mapping[str, object], keys: tuple[str, ...], field: str) -> object:
    present = [row[key] for key in keys if key in row]
    if not present:
        _fail("etrade_read_field_missing", f"E*TRADE {field} is missing.")
    if len(present) > 1 and any(value != present[0] for value in present[1:]):
        _fail("etrade_read_field_conflict", f"E*TRADE {field} fields conflict.")
    return present[0]


def _optional_mapping(value: object) -> Mapping[str, object]:
    if value is None:
        return {}
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        _fail("etrade_read_product_malformed", "E*TRADE product data is malformed.")
    return cast(Mapping[str, object], value)


def _required_text(row: Mapping[str, object], key: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        _fail("etrade_read_field_missing", f"E*TRADE {key} field is missing or invalid.")
    return value.strip()


def _optional_text(value: object, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        _fail("etrade_read_field_invalid", f"E*TRADE {field} is invalid.")
    return value.strip()


def _first_optional_text(
    row: Mapping[str, object],
    secondary: Mapping[str, object],
    keys: tuple[str, ...],
    field: str,
) -> str | None:
    first_values = [row[key] for key in keys if key in row]
    second_values = [secondary[key] for key in keys if key in secondary]
    values = first_values + second_values
    if not values:
        return None
    if any(value != values[0] for value in values[1:]):
        _fail("etrade_read_field_conflict", f"E*TRADE {field} fields conflict.")
    return _optional_text(values[0], field)


def _validate_account_key(value: object) -> str:
    if not isinstance(value, str) or _ACCOUNT_KEY.fullmatch(value) is None:
        _fail("etrade_read_account_id_invalid", "E*TRADE returned an invalid account ID.")
    return value


def _identifier(value: object, field: str, *, maximum: int) -> str:
    if isinstance(value, bool):
        _fail("etrade_read_identifier_invalid", f"E*TRADE {field} is invalid.")
    if isinstance(value, int):
        identifier = str(value)
    elif isinstance(value, Decimal):
        if not value.is_finite() or value != value.to_integral_value():
            _fail("etrade_read_identifier_invalid", f"E*TRADE {field} is invalid.")
        identifier = str(int(value))
    elif isinstance(value, str):
        identifier = value
    else:
        _fail("etrade_read_identifier_invalid", f"E*TRADE {field} is invalid.")
    if not identifier or len(identifier) > maximum or not identifier.strip():
        _fail("etrade_read_identifier_invalid", f"E*TRADE {field} is invalid.")
    return identifier


def _decimal(value: object, field: str) -> Decimal:
    if isinstance(value, (bool, float)):
        _fail("etrade_read_quantity_invalid", f"E*TRADE {field} is invalid.")
    if not isinstance(value, (Decimal, int, str)):
        _fail("etrade_read_field_missing", f"E*TRADE {field} is missing or invalid.")
    try:
        return parse_exact_decimal(value)
    except ValueError:
        _fail("etrade_read_quantity_invalid", f"E*TRADE {field} is invalid.")


def _normalize_symbol(value: object, field: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value.strip()) > 32
        or "," in value
        or any(character.isspace() or ord(character) < 32 for character in value)
    ):
        _fail("etrade_read_quote_symbol_invalid", f"E*TRADE {field} symbol is invalid.")
    return value.strip().upper()


def _balance_as_of_source(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        _fail("etrade_read_balance_as_of_invalid", "E*TRADE balance as-of value is invalid.")
    return value


def _balance_as_of_datetime(source_milliseconds: int) -> datetime:
    if type(source_milliseconds) is not int or source_milliseconds < 0:
        _fail("etrade_read_balance_as_of_invalid", "E*TRADE balance as-of timestamp is invalid.")
    try:
        return _UTC_EPOCH + timedelta(milliseconds=source_milliseconds)
    except OverflowError, ValueError:
        _fail(
            "etrade_read_balance_as_of_invalid", "E*TRADE balance as-of timestamp is out of range."
        )


def _quote_time(value: object) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    try:
        return _UTC_EPOCH + timedelta(seconds=value)
    except OverflowError, ValueError:
        return None


def _asset_type(product: Mapping[str, object]) -> Literal["EQUITY", "ETF"]:
    security_type = product.get("securityType")
    if not isinstance(security_type, str) or security_type.strip().upper() != "EQ":
        raise AppError(
            "etrade_read_security_type_unsupported",
            "E*TRADE position securityType is missing or unsupported.",
            status_code=422,
            details={"field": "securityType"},
        )
    security_subtype = product.get("securitySubType")
    if isinstance(security_subtype, str) and security_subtype.strip().upper() == "ETF":
        return "ETF"
    return "EQUITY"


def _position_asset_type(product: Mapping[str, object]) -> Literal["EQUITY", "ETF", "UNCLASSIFIED"]:
    try:
        return _asset_type(product)
    except AppError:
        return "UNCLASSIFIED"


def _product_id(product: Mapping[str, object]) -> BrokerProductId | None:
    value = product.get("productId")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal, dict)):
        _fail("etrade_read_product_id_invalid", "E*TRADE product identity is invalid.")
    if isinstance(value, str) and not value.strip():
        _fail("etrade_read_product_id_invalid", "E*TRADE product identity is invalid.")
    return value


def _encode_product_id(value: object | None) -> str | None:
    if value is None:
        return None

    def normalize(item: object) -> object:
        if item is None or isinstance(item, (str, bool, int)):
            return item
        if isinstance(item, Decimal):
            return {"$decimal": str(item)}
        if isinstance(item, Mapping):
            return {key: normalize(item[key]) for key in sorted(item)}
        if isinstance(item, list):
            return [normalize(value) for value in item]
        raise ValueError("unsupported product value")

    return json.dumps(normalize(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _encode_acquired_date_source(value: Decimal | int | str) -> str:
    if isinstance(value, Decimal):
        tagged = {"type": "decimal", "value": str(value)}
    elif isinstance(value, int):
        tagged = {"type": "integer", "value": str(value)}
    else:
        tagged = {"type": "string", "value": value}
    return json.dumps(tagged, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _acquired_date(row: Mapping[str, object]) -> tuple[date, Decimal | int | str]:
    raw = row.get("acquiredDate")
    if raw is None:
        _fail("etrade_read_field_missing", "E*TRADE lot acquisition date is missing.")
    if not isinstance(raw, (Decimal, int, str)) or isinstance(raw, bool):
        _fail("etrade_read_acquired_date_invalid", "E*TRADE acquisition timestamp is invalid.")
    milliseconds = _decimal(raw, "acquired date")
    if milliseconds != milliseconds.to_integral_value():
        _fail("etrade_read_acquired_date_invalid", "E*TRADE acquisition timestamp is invalid.")
    try:
        acquired = (
            (_UTC_EPOCH + timedelta(milliseconds=int(milliseconds))).astimezone(_EASTERN).date()
        )
    except OverflowError, ValueError:
        _fail("etrade_read_acquired_date_invalid", "E*TRADE acquisition timestamp is invalid.")
    return acquired, raw


def _exact_unit_basis(total_cost: Decimal, remaining: Decimal) -> Decimal:
    return fraction_to_decimal(Fraction(total_cost) / Fraction(remaining))


def _page_markers(row: Mapping[str, object], current_page: int) -> _PageMarkers:
    totals = [
        _page_integer(row[key], "total page count")
        for key in ("totalNoOfPages", "totalPages")
        if key in row and row[key] is not None
    ]
    if len(totals) > 1 and any(total != totals[0] for total in totals[1:]):
        _fail("etrade_read_pagination_conflict", "E*TRADE portfolio page totals conflict.")
    total_pages = totals[0] if totals else None
    if total_pages is not None and (total_pages < 1 or current_page > total_pages):
        _fail("etrade_read_pagination_invalid", "E*TRADE portfolio page total is invalid.")
    if total_pages is not None and total_pages > _MAX_PAGES:
        _fail("etrade_read_page_limit", "E*TRADE portfolio exceeded the page limit.")

    explicit: list[int] = []
    if "next" in row and row["next"] is not None:
        explicit.append(_next_url_page(row["next"]))
    if "nextPageNo" in row and row["nextPageNo"] is not None:
        explicit.append(_page_integer(row["nextPageNo"], "next page number"))
    if len(explicit) > 1 and any(page != explicit[0] for page in explicit[1:]):
        _fail("etrade_read_pagination_conflict", "E*TRADE portfolio continuation markers conflict.")
    next_page = explicit[0] if explicit else None
    if next_page is not None and next_page <= current_page:
        _fail(
            "etrade_read_pagination_repeated",
            "E*TRADE portfolio continuation marker repeated a page.",
        )
    if next_page is not None and next_page != current_page + 1:
        _fail("etrade_read_pagination_invalid", "E*TRADE portfolio pagination is inconsistent.")
    if total_pages is not None:
        expected_next = current_page + 1 if current_page < total_pages else None
        if next_page is not None and next_page != expected_next:
            _fail("etrade_read_pagination_conflict", "E*TRADE portfolio page markers conflict.")
        next_page = expected_next
    return _PageMarkers(next_page, total_pages)


def _next_url_page(value: object) -> int:
    if not isinstance(value, str) or not value:
        _fail("etrade_read_pagination_invalid", "E*TRADE portfolio continuation marker is invalid.")
    query = parse_qs(urlsplit(value).query, keep_blank_values=True)
    pages = query.get("pageNumber", [])
    if len(pages) != 1:
        _fail("etrade_read_pagination_invalid", "E*TRADE portfolio continuation marker is invalid.")
    return _page_integer(pages[0], "next page number")


def _page_integer(value: object, field: str) -> int:
    if isinstance(value, bool):
        _fail("etrade_read_pagination_invalid", f"E*TRADE {field} is invalid.")
    if isinstance(value, int):
        result = value
    elif (
        isinstance(value, Decimal) and value.is_finite() and value == value.to_integral_value()
    ) or (isinstance(value, str) and value.isascii() and value.isdecimal()):
        result = int(value)
    else:
        _fail("etrade_read_pagination_invalid", f"E*TRADE {field} is invalid.")
    return result
