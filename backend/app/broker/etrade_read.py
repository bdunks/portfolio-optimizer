from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from typing import Literal, NoReturn, cast
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urlsplit
from zoneinfo import ZoneInfo

import requests
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.broker.etrade_oauth import EtradeOAuthService
from app.db.models import Account, Policy, PolicyAllowedSecurity
from app.domain.decimal_math import exact_sum, fraction_is_decimal_terminating, fraction_to_decimal
from app.domain.financial_inputs import QuoteInput
from app.domain.trade_dates import current_eastern_trade_date
from app.schemas import (
    BrokerSnapshot,
    CoverageInput,
    LotInput,
    PositionInput,
    TransactionInput,
    parse_exact_decimal,
)
from app.schemas import (
    QuoteInput as SnapshotQuoteInput,
)
from app.services.errors import AppError

logger = logging.getLogger(__name__)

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
_DEFAULT_MAX_QUOTE_AGE = timedelta(minutes=15)
_MAX_QUOTE_SYMBOLS_PER_REQUEST = 25
_MAX_QUOTE_BATCHES = 100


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
    """Complete read-only account holdings result; no balances or quote coverage implied."""

    account: EtradeAccountCandidate
    as_of: datetime
    positions: tuple[PositionInput, ...]
    lots: tuple[LotInput, ...]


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
    diagnostics: tuple[str, ...]
    page_count: int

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
    as_of_source: int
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
    bid_usd: Decimal | None
    ask_usd: Decimal | None
    last_usd: Decimal | None
    quality: Literal["good", "stale", "unusable"]
    received_at: datetime

    def as_quote_input(self, sync_generation: int) -> QuoteInput | None:
        """Attach the publication generation when this adapter-local value is assembled."""
        if self.as_of is None:
            return None
        return QuoteInput(
            ticker=self.ticker,
            bid_usd=self.bid_usd,
            ask_usd=self.ask_usd,
            last_usd=self.last_usd,
            source="ETRADE",
            as_of=self.as_of,
            quality=self.quality,
            sync_generation=sync_generation,
        )


@dataclass(frozen=True, slots=True)
class EtradeQuoteCoverage:
    """Bounded requested quote set and explicit missing/stale/unusable coverage."""

    requested_symbols: tuple[str, ...]
    records: tuple[EtradeQuoteRecord, ...]
    missing_symbols: tuple[str, ...]
    stale_symbols: tuple[str, ...]
    unusable_symbols: tuple[str, ...]
    completed_at: datetime

    @property
    def complete(self) -> bool:
        return not (self.missing_symbols or self.stale_symbols or self.unusable_symbols)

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
    total_count: int | None
    next_url: object | None
    marker: object | None
    page_markers: object | None
    more_transactions: bool | None


@dataclass(frozen=True, slots=True)
class _PageMarkers:
    next_page: int | None
    total_pages: int | None


def _transaction_request_parameters(start_date: date, end_date: date) -> list[tuple[str, str]]:
    return [
        ("startDate", start_date.strftime("%m%d%Y")),
        ("endDate", end_date.strftime("%m%d%Y")),
        ("count", str(_TRANSACTION_PAGE_SIZE)),
    ]


class EtradeReadAdapter:
    """Read-only E*TRADE broker; can also compose bounded broker snapshots."""

    mode = "etrade"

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
        quote_max_age: timedelta = _DEFAULT_MAX_QUOTE_AGE,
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
        if not isinstance(quote_max_age, timedelta) or quote_max_age < timedelta(0):
            raise ValueError("quote_max_age must be a nonnegative timedelta")
        self._quote_max_age = quote_max_age
        self._last_position_detail_start: float | None = None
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

    def fetch_snapshot(self) -> BrokerSnapshot:
        """Read durable selection inputs briefly, then fetch one complete snapshot."""
        if self._session_factory is None:
            raise ValueError("fetch_snapshot requires a session factory")
        if self._history_start_date is None:
            history_end_date = current_eastern_trade_date(self._clock())
            history_start_date = history_end_date - timedelta(days=30)
        else:
            history_start_date = self._history_start_date
            assert self._history_end_date is not None
            history_end_date = self._history_end_date
        bound_key, candidates = self._read_binding_and_candidates()
        logger.info("E*TRADE accounts stage started")
        accounts = self.list_accounts()
        logger.info("E*TRADE accounts received: %d", len(accounts))
        account = self._resolve_account(accounts, bound_key)
        logger.info("E*TRADE accounts stage complete")
        history = self._fetch_transactions(account, history_start_date, history_end_date)
        if not history.coverage.transactions:
            raise AppError(
                "incomplete_transaction_history",
                "E*TRADE transaction history is incomplete; current state was not changed",
                status_code=422,
                details={"page_count": history.page_count, "row_count": len(history.records)},
            )
        portfolio = self._fetch_portfolio_with_lots(account)
        logger.info("E*TRADE balances stage started")
        balance = self._fetch_balances(account)
        logger.info("E*TRADE balances stage complete")
        logger.info("E*TRADE quotes stage started")
        quotes = self.get_quotes(portfolio.positions, candidates)
        if not quotes.complete:
            raise AppError(
                "incomplete_quote_coverage",
                "E*TRADE quote coverage is incomplete; current state was not changed",
                status_code=422,
                details={
                    "missing_symbols": list(quotes.missing_symbols),
                    "stale_symbols": list(quotes.stale_symbols),
                    "unusable_symbols": list(quotes.unusable_symbols),
                },
            )
        logger.info("E*TRADE quotes stage complete")
        logger.info("E*TRADE snapshot fetch complete; publication has not occurred")
        return BrokerSnapshot(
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
                transactions=history.coverage.transactions,
                balances=True,
                quotes=quotes.complete,
                lookthrough=False,
                transaction_history_start_date=history_start_date,
                transaction_history_end_date=history_end_date,
            ),
            positions=list(portfolio.positions),
            lots=list(portfolio.lots),
            quotes=[
                SnapshotQuoteInput(
                    ticker=item.ticker,
                    bid_usd=item.bid_usd,
                    ask_usd=item.ask_usd,
                    last_usd=item.last_usd,
                    source="ETRADE",
                    as_of=item.as_of,
                    quality=item.quality,
                )
                for item in quotes.records
                if item.as_of is not None
            ],
            transactions=list(history.transactions),
            balance_as_of_source_ms=balance.as_of_source,
            balance_received_at=balance.received_at,
        )

    def _read_binding_and_candidates(self) -> tuple[str | None, tuple[str, ...]]:
        assert self._session_factory is not None
        with self._session_factory() as session:
            account = session.get(Account, 1)
            bound_key = account.broker_account_id_key if account is not None else None
            policy = session.get(Policy, 1)
            if policy is None:
                return bound_key, ()
            rows = session.scalars(
                select(PolicyAllowedSecurity)
                .where(PolicyAllowedSecurity.policy_id == 1)
                .order_by(
                    PolicyAllowedSecurity.ticker,
                    PolicyAllowedSecurity.priority,
                    PolicyAllowedSecurity.id,
                )
            ).all()
            return bound_key, tuple(row.ticker for row in rows)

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
        self, account: EtradeAccountCandidate
    ) -> EtradePortfolioWithLots:
        """Read holdings for an account already resolved by the caller."""
        logger.info("E*TRADE positions/lots stage started: 0 positions, 0 lots")
        as_of = self._now()

        positions: list[PositionInput] = []
        lots: list[LotInput] = []
        seen_position_ids: set[str] = set()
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
                    logger.info("E*TRADE positions/lots stage complete: 0 positions, 0 lots")
                    return EtradePortfolioWithLots(account, as_of, (), ())
                _fail(
                    "etrade_read_portfolio_incomplete",
                    "E*TRADE portfolio pagination ended unexpectedly.",
                )

            page_rows, markers = self._portfolio_page(page_data, account, current_page)
            for row in page_rows:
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
                if any(item.ticker == position.ticker for item in positions):
                    _fail(
                        "etrade_read_duplicate_position",
                        "E*TRADE returned duplicate security positions.",
                    )
                positions.append(position)

                detail_payload = self._get_json(
                    "position-lots",
                    self._position_detail_path(account.account_id_key, position_id),
                )
                detail_rows = self._position_lot_rows(detail_payload)
                lots.extend(self._decode_lot(lot_row, position, as_of) for lot_row in detail_rows)
                logger.info(
                    "E*TRADE positions/lots progress: %d positions, %d cumulative lots",
                    len(positions),
                    len(lots),
                )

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

        self._validate_lot_coverage(positions, lots)
        logger.info(
            "E*TRADE positions/lots stage complete: %d positions, %d lots",
            len(positions),
            len(lots),
        )
        return EtradePortfolioWithLots(account, as_of, tuple(positions), tuple(lots))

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

        records: list[EtradeTransactionRecord] = []
        seen_transaction_ids: set[str] = set()
        seen_markers: set[str] = set()
        actual_dates: list[date] = []
        diagnostic_codes: set[str] = set()
        history_complete = True
        marker: str | None = None
        pages_read = 0
        logger.info("E*TRADE transaction history stage started")

        for _ in range(_MAX_PAGES):
            page_ordinal = pages_read + 1
            logger.info("E*TRADE transaction page %d request started", page_ordinal)
            payload = self._get_json(
                "transactions",
                self._transactions_path(account.account_id_key, start_date, end_date, marker),
            )
            if payload is None:
                _fail(
                    "etrade_read_transactions_incomplete",
                    "E*TRADE transaction history ended without an authoritative page.",
                )
            page = _transaction_page(payload)
            logger.info(
                "E*TRADE transaction page %d received: %d rows",
                page_ordinal,
                len(page.rows),
            )
            pages_read += 1
            if (
                page.transaction_count != len(page.rows)
                or page.transaction_count > _TRANSACTION_PAGE_SIZE
                or (page.total_count is not None and page.total_count < page.transaction_count)
            ):
                _fail(
                    "etrade_read_transactions_count_mismatch",
                    "E*TRADE transaction page counts are inconsistent.",
                )

            for row in page.rows:
                record, row_complete, row_diagnostics = _decode_transaction_record(
                    row,
                    account,
                    start_date,
                    end_date,
                )
                if record.transaction_id in seen_transaction_ids:
                    _fail(
                        "etrade_read_transactions_duplicate",
                        "E*TRADE returned duplicate transaction IDs.",
                    )
                seen_transaction_ids.add(record.transaction_id)
                records.append(record)
                actual_dates.append(record.trade_date)
                history_complete = history_complete and row_complete
                diagnostic_codes.update(row_diagnostics)

            next_marker = _transaction_continuation(
                page,
                base_url=self._base_url,
                account_key=account.account_id_key,
                page_ordinal=page_ordinal,
                request_parameters=_transaction_request_parameters(start_date, end_date),
            )
            if next_marker is not None:
                if next_marker in seen_markers:
                    _fail(
                        "etrade_read_transactions_pagination_repeated",
                        "E*TRADE transaction pagination repeated a continuation marker.",
                    )
                seen_markers.add(next_marker)
                marker = next_marker
                continue

            if (
                page.total_count is not None
                and page.more_transactions is not True
                and page.transaction_count < _TRANSACTION_PAGE_SIZE
                and page.total_count != len(records)
            ):
                _fail(
                    "etrade_read_transactions_count_mismatch",
                    "E*TRADE transaction page counts are inconsistent.",
                )
            if page.more_transactions is True or page.transaction_count >= _TRANSACTION_PAGE_SIZE:
                _fail(
                    "etrade_read_transactions_incomplete",
                    "E*TRADE transaction history has no consistent exhaustion evidence.",
                )
            break
        else:
            _fail(
                "etrade_read_transactions_page_limit",
                "E*TRADE transaction history exceeded the page limit.",
            )

        if diagnostic_codes:
            logger.warning(
                "E*TRADE transaction history contains unsupported or unrepresentable rows; "
                "coverage is incomplete"
            )
        coverage = CoverageInput(
            positions=False,
            lots=False,
            transactions=history_complete,
            balances=False,
            quotes=False,
            transaction_history_start_date=start_date,
            transaction_history_end_date=end_date,
        )
        logger.info(
            "E*TRADE transaction history stage complete: %d pages, %d rows",
            pages_read,
            len(records),
        )
        return EtradeTransactionHistory(
            account=account,
            requested_start_date=start_date,
            requested_end_date=end_date,
            actual_start_date=min(actual_dates) if actual_dates else None,
            actual_end_date=max(actual_dates) if actual_dates else None,
            records=tuple(records),
            coverage=coverage,
            diagnostics=tuple(sorted(diagnostic_codes)),
            page_count=pages_read,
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
        if returned_account_id != account.account_id:
            _fail(
                "etrade_read_balance_account_mismatch",
                "E*TRADE returned balances for a different account.",
            )
        if "asOfDate" not in response:
            _fail("etrade_read_balance_as_of_missing", "E*TRADE balance as-of value is missing.")
        as_of_source = _balance_as_of_source(response["asOfDate"])
        as_of = _balance_as_of_datetime(as_of_source)
        if "Computed" not in response:
            _fail("etrade_read_balances_malformed", "E*TRADE computed balance fields are missing.")
        computed = _as_mapping(response["Computed"], "computed balance")
        if "cashBalance" not in computed or "settledCashForInvestment" not in computed:
            _fail(
                "etrade_read_balance_field_missing", "E*TRADE required balance fields are missing."
            )
        cash_balance = _decimal(computed["cashBalance"], "cash balance")
        settled_cash = _decimal(computed["settledCashForInvestment"], "settled cash for investment")

        received_at = self._now()
        return EtradeBalanceResult(
            account=account,
            account_id_source=account_id_source,
            cash_usd=cash_balance,
            settled_cash_for_investment_usd=settled_cash,
            as_of_source=as_of_source,
            as_of=as_of,
            received_at=received_at,
            source_fields={
                "accountId": account_id_source,
                "asOfDate": as_of_source,
                "Computed": computed,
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
        held_symbols: set[str] = set()
        for security in held_securities:
            if not isinstance(security, PositionInput):
                _fail("etrade_read_quote_query_invalid", "Held quote securities are invalid.")
            symbol = _normalize_symbol(security.ticker, "held security")
            held_symbols.add(symbol)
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
            return EtradeQuoteCoverage((), (), (), (), (), self._now())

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
                record = self._decode_quote_record(row, received_at, held_symbols)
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

        completed_at = self._now()
        records_by_symbol = {
            ticker: replace(
                record,
                quality=self._quote_quality(
                    record.as_of,
                    record.quote_status_source,
                    record.bid_usd,
                    record.ask_usd,
                    record.last_usd,
                    completed_at,
                    ticker in held_symbols,
                ),
            )
            for ticker, record in records_by_symbol.items()
        }
        missing = tuple(symbol for symbol in requested if symbol not in records_by_symbol)
        ordered_records = tuple(
            records_by_symbol[symbol] for symbol in requested if symbol in records_by_symbol
        )
        stale = tuple(record.ticker for record in ordered_records if record.quality == "stale")
        unusable = tuple(
            record.ticker for record in ordered_records if record.quality == "unusable"
        )
        return EtradeQuoteCoverage(
            requested_symbols=tuple(requested),
            records=ordered_records,
            missing_symbols=missing,
            stale_symbols=stale,
            unusable_symbols=unusable,
            completed_at=completed_at,
        )

    def _decode_quote_record(
        self, row: Mapping[str, object], received_at: datetime, held_symbols: set[str]
    ) -> EtradeQuoteRecord:
        if "Product" not in row:
            _fail("etrade_read_quotes_malformed", "E*TRADE quote product is missing.")
        product = _as_mapping(row["Product"], "quote product")
        ticker = _normalize_symbol(product.get("symbol"), "quote symbol")
        if "All" not in row:
            _fail("etrade_read_quotes_malformed", "E*TRADE quote prices are missing.")
        all_fields = _as_mapping(row["All"], "quote prices")
        price_fields = ("bid", "ask", "lastTrade")
        if any(field not in all_fields for field in price_fields):
            _fail("etrade_read_quote_price_missing", "E*TRADE quote price fields are incomplete.")
        bid = _optional_quote_price(all_fields["bid"], "bid")
        ask = _optional_quote_price(all_fields["ask"], "ask")
        last = _optional_quote_price(all_fields["lastTrade"], "last trade")
        status_source = row.get("quoteStatus")
        timestamp_source = row.get("dateTimeUTC")
        as_of = _quote_time(timestamp_source)
        quality = self._quote_quality(
            as_of, status_source, bid, ask, last, received_at, ticker in held_symbols
        )

        return EtradeQuoteRecord(
            ticker=ticker,
            quote_status_source=status_source,
            date_time_utc_source=timestamp_source,
            as_of=as_of,
            bid_usd=bid,
            ask_usd=ask,
            last_usd=last,
            quality=quality,
            received_at=received_at,
        )

    def _quote_quality(
        self,
        as_of: datetime | None,
        status_source: object | None,
        bid: Decimal | None,
        ask: Decimal | None,
        last: Decimal | None,
        reference_time: datetime,
        require_last: bool,
    ) -> Literal["good", "stale", "unusable"]:
        if as_of is None:
            return "unusable"
        age = reference_time - as_of
        if age < timedelta(0) or age > self._quote_max_age:
            return "stale"
        prices_positive = all(price is None or price > 0 for price in (bid, ask, last))
        spread_usable = bid is not None and ask is not None and bid <= ask
        bid_usable = bid is not None and bid > 0
        ask_usable = ask is not None and ask > 0
        bid_or_ask_usable = bid_usable or ask_usable
        last_usable = last is not None and last > 0
        candidate_price_usable = last_usable or spread_usable or bid_or_ask_usable
        usable_prices = (
            prices_positive
            and not (bid is not None and ask is not None and bid > ask)
            and (last_usable if require_last else candidate_price_usable)
        )
        return "good" if status_source == "REALTIME" and usable_prices else "unusable"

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

    def _get_json(self, operation: str, path: str) -> object | None:
        session = self._oauth.auth_for_read()
        try:
            if operation == "position-lots":
                self._pace_position_detail_request()
            response = session.get(
                f"{self._base_url}{path}",
                headers={"Accept": "application/json"},
                timeout=10,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            if isinstance(exc, requests.Timeout):
                category = "timeout"
            elif isinstance(exc, requests.ConnectionError):
                category = "connection"
            else:
                category = "other"
            logger.warning(
                "E*TRADE read %s request failed (transport error: %s)", operation, category
            )
            raise AppError(
                "etrade_read_transport_error",
                f"E*TRADE {operation} read failed (transport error: {category}).",
                status_code=502,
                details={"operation": operation, "transport_category": category},
            ) from None
        finally:
            session.close()

        if response.status_code == 204:
            self._oauth.record_activity()
            return None
        if response.status_code != 200:
            logger.warning("E*TRADE read %s failed (HTTP %d)", operation, response.status_code)
            _fail(
                "etrade_read_http_error",
                f"E*TRADE {operation} read failed (HTTP {response.status_code}).",
                502,
            )
        content_type = (
            response.headers.get("Content-Type", "").split(";", maxsplit=1)[0].strip().lower()
        )
        if content_type != "application/json" and not content_type.endswith("+json"):
            logger.warning("E*TRADE read %s returned a non-JSON response", operation)
            _fail("etrade_read_invalid_json", "E*TRADE returned a non-JSON response.", 502)
        try:
            payload: object = json.loads(
                response.content,
                parse_float=Decimal,
                parse_constant=_reject_json_constant,
            )
        except UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError:
            logger.warning("E*TRADE read %s returned malformed JSON", operation)
            _fail("etrade_read_invalid_json", "E*TRADE returned malformed JSON.", 502)
        self._oauth.record_activity()
        return payload

    def _pace_position_detail_request(self) -> None:
        if self._last_position_detail_start is not None:
            while True:
                elapsed = self._monotonic_clock() - self._last_position_detail_start
                remaining = 0.5 - elapsed
                if remaining <= 0:
                    break
                self._sleep(remaining)
        self._last_position_detail_start = self._monotonic_clock()

    @staticmethod
    def _balance_path(account_key: str) -> str:
        query = urlencode((("instType", "BROKERAGE"), ("realTimeNAV", "true")))
        return f"/accounts/{account_key}/balance?{query}"

    @staticmethod
    def _quotes_path(symbols: Sequence[str]) -> str:
        encoded_symbols = ",".join(quote(symbol, safe="") for symbol in symbols)
        query = urlencode((("detailFlag", "ALL"),))
        return f"/market/quote/{encoded_symbols}?{query}"

    def _transactions_path(
        self,
        account_key: str,
        start_date: date,
        end_date: date,
        marker: str | None,
    ) -> str:
        query = _transaction_request_parameters(start_date, end_date)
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
        returned_key = wrapper.get("accountIdKey")
        if returned_key is not None and returned_key != account.account_id_key:
            _fail(
                "etrade_read_portfolio_account_mismatch",
                "E*TRADE returned a different account portfolio.",
            )
        position_value = _first_alias(wrapper, ("Position", "position"), "portfolio positions")
        rows = _as_rows(position_value, "position")
        markers = _page_markers(wrapper, page_number)
        return rows, markers

    def _position_lot_rows(self, payload: object | None) -> list[dict[str, object]]:
        if payload is None:
            _fail("etrade_read_lots_missing", "E*TRADE returned no exact position lots.")
        root = _as_mapping(payload, "position lots response")
        response = _as_mapping(root.get("PositionLotsResponse"), "position lots response")
        if "PositionLot" not in response:
            _fail("etrade_read_lots_missing", "E*TRADE position-lot response is incomplete.")
        rows = _as_rows(response["PositionLot"], "position lot")
        if not rows:
            _fail("etrade_read_lots_missing", "E*TRADE returned no exact position lots.")
        return rows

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
        available = _decimal(row.get("availableQty"), "available quantity")
        total_cost = _decimal(row.get("totalCost"), "total cost")
        acquired_value, acquired_source = _acquired_date(row)
        if remaining <= 0 or available < 0 or available > remaining or total_cost < 0:
            _fail("etrade_read_lot_invalid", "E*TRADE returned an invalid lot quantity or cost.")
        unit_basis = _exact_unit_basis(total_cost, remaining)
        basis_approximate = not fraction_is_decimal_terminating(
            Fraction(total_cost) / Fraction(remaining)
        )
        reserved = exact_sum((remaining, available.copy_negate()))
        try:
            return LotInput(
                ticker=position.ticker,
                broker_lot_id=lot_id,
                acquired_date=acquired_value,
                shares=remaining,
                available_shares=available,
                adjusted_unit_basis_usd=unit_basis,
                broker_wash_adjustment_usd=None,
                source="ETRADE",
                as_of=as_of,
                broker_total_cost_usd=total_cost,
                quality_flags=["lot_unit_basis_approximate"] if basis_approximate else [],
                reserved_shares=reserved,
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


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON numeric constant: {value}")


def _fail(code: str, message: str, status_code: int = 422) -> NoReturn:
    raise AppError(code, message, status_code=status_code)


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
    total_count = (
        _page_integer(response["totalCount"], "total transaction count")
        if response.get("totalCount") is not None
        else None
    )
    more_transactions_value = response.get("moreTransactions")
    if more_transactions_value is not None and not isinstance(more_transactions_value, bool):
        _fail("etrade_read_transactions_malformed", "E*TRADE transaction continuation is invalid.")

    return _TransactionPage(
        rows=rows,
        transaction_count=transaction_count,
        total_count=total_count,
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
    page_ordinal: int,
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
    counts = {
        key: sum(name == key for name, _ in query)
        for key in ("startDate", "endDate", "count", "sortOrder", "marker")
    }
    unknown_count = sum(name not in counts for name, _ in query)
    marker_values = [value for name, value in query if name == "marker"]
    marker_matches = len(marker_values) == 1 and marker_values[0] == page.marker
    request_parameter_matches: dict[str, bool | None] = {}
    for key, expected in request_parameters:
        values = [value for name, value in query if name == key]
        request_parameter_matches[key] = values[0] == expected if len(values) == 1 else None
    has_echo_keys = (
        all(counts[key] == 1 for key in ("startDate", "endDate", "count", "marker"))
        and counts["sortOrder"] == 0
        and unknown_count == 0
    )
    marker_only = len(query) == 1 and marker_matches
    request_echo = (
        len(query) == len(expected_echoes)
        and has_echo_keys
        and all(value is True for value in request_parameter_matches.values())
        and marker_matches
    )
    accepted = marker_only or request_echo
    if marker_only:
        reason = "marker_only"
    elif request_echo:
        reason = "request_echo"
    elif not marker_values:
        reason = "missing_marker"
    elif len(marker_values) > 1:
        reason = "duplicate_marker"
    elif not marker_matches:
        reason = "marker_mismatch"
    elif has_echo_keys:
        reason = "request_parameters_mismatch"
    else:
        reason = "extra_parameters"
    evidence = {
        "reason": reason,
        "page_ordinal": page_ordinal,
        "row_count": len(page.rows),
        "parameter_counts": counts,
        "unknown_parameter_count": unknown_count,
        "request_parameter_matches": request_parameter_matches,
        "marker_matches": marker_matches,
        "more_transactions_signal": (
            "more"
            if page.more_transactions is True
            else "no_more"
            if page.more_transactions is False
            else "unspecified"
        ),
    }
    if accepted:
        logger.info("E*TRADE transaction continuation accepted: %s", evidence)
        return page.marker

    logger.info("E*TRADE transaction continuation rejected: %s", evidence)
    raise AppError(
        "etrade_read_transactions_pagination_invalid",
        "E*TRADE transaction continuation query is invalid; see sanitized pagination details in the backend progress terminal.",
        status_code=422,
        details=evidence,
    )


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
    requested_end_date: date,
) -> tuple[EtradeTransactionRecord, bool, set[str]]:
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
    diagnostics: set[str] = set()
    row_complete = True
    if not requested_start_date <= trade_date <= requested_end_date:
        row_complete = False
        diagnostics.add("transaction_outside_requested_interval")

    transaction_kind: Literal["BUY", "SELL", "DIVIDEND", "OTHER"] | None = None
    is_acquisition = False
    wash_relevant = False
    supported_trade_type = normalized_type in {
        "bought",
        "sold",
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
    safe_other_type = normalized_type in {"funds received", "transfer", "ach deposit"}
    if supported_trade_type:
        wash_relevant = True
        transaction_kind = "SELL" if normalized_type == "sold" else "BUY"
        is_acquisition = transaction_kind == "BUY"
    elif dividend_type:
        transaction_kind = "DIVIDEND"
    elif safe_other_type:
        transaction_kind = "OTHER"
    else:
        row_complete = False
        wash_relevant = True
        diagnostics.add("unsupported_transaction_type")

    transaction: TransactionInput | None = None
    if transaction_kind in {"BUY", "SELL"}:
        asset_supported = False
        if product:
            try:
                _asset_type(product)
                asset_supported = True
            except AppError:
                pass
        quantity = _optional_transaction_decimal(quantity_source, "transaction quantity")
        amount = _optional_transaction_decimal(amount_source, "transaction amount")
        expected_cash_sign = -1 if transaction_kind == "BUY" else 1
        kind_consistent = (
            quantity is not None
            and quantity > 0
            and amount is not None
            and ((amount < 0) if expected_cash_sign < 0 else (amount > 0))
        )
        if not kind_consistent:
            row_complete = False
            diagnostics.add("transaction_kind_inconsistent")
        if (
            ticker is None
            or not asset_supported
            or not _transaction_currency_is_usd(brokerage)
            or not kind_consistent
        ):
            row_complete = False
            diagnostics.add("wash_transaction_unrepresentable")
        else:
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
                row_complete = False
                diagnostics.add("wash_transaction_unrepresentable")
    elif transaction_kind == "DIVIDEND":
        quantity = _optional_transaction_decimal(quantity_source, "transaction quantity")
        amount = _optional_transaction_decimal(amount_source, "transaction amount")
        if amount is not None and amount <= 0:
            row_complete = False
            diagnostics.add("transaction_kind_inconsistent")
        elif (
            ticker is not None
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
    elif transaction_kind == "OTHER" and ticker is not None:
        quantity = _optional_transaction_decimal(quantity_source, "transaction quantity")
        amount = _optional_transaction_decimal(amount_source, "transaction amount")
        if quantity is not None and amount is not None and _transaction_currency_is_usd(brokerage):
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

    record = EtradeTransactionRecord(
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
    )
    return record, row_complete, diagnostics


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
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    try:
        return _UTC_EPOCH + timedelta(seconds=value)
    except OverflowError, ValueError:
        return None


def _optional_quote_price(value: object, field: str) -> Decimal | None:
    return None if value is None else _decimal(value, f"quote {field}")


def _asset_type(product: Mapping[str, object]) -> Literal["EQUITY", "ETF"]:
    security_type = product.get("securityType")
    if not isinstance(security_type, str) or security_type.strip().upper() != "EQ":
        field = "securityType"
    elif "securitySubType" not in product:
        return "EQUITY"
    else:
        security_subtype = product["securitySubType"]
        if isinstance(security_subtype, str) and security_subtype.strip().upper() == "ETF":
            return "ETF"
        field = "securitySubType"
    raise AppError(
        "etrade_read_security_type_unsupported",
        f"E*TRADE position {field} is missing or unsupported.",
        status_code=422,
        details={"field": field},
    )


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
