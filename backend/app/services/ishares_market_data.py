"""Bounded iShares holdings adapter for ITOT and IVV."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import ROUND_FLOOR, Decimal, InvalidOperation, localcontext

import httpx

from app.domain.decimal_math import exact_sum
from app.domain.exposure import DimensionCoverage
from app.schemas import ExposureInput

ITOT_URL = "https://www.ishares.com/us/products/239724/ishares-core-s-p-total-u-s-stock-market-etf/latest-holdings.csv"
IVV_URL = "https://www.ishares.com/us/products/239726/ishares-core-sp-500-etf/latest-holdings.csv"
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_WEIGHT_PLACES = 24
_REQUIRED = {"Ticker", "Name", "Sector", "Asset Class", "Market Value", "Location", "Exchange"}
_ALLOWED_ASSET_CLASSES = {
    "Equity",
    "Cash",
    "Cash Collateral and Margins",
    "Money Market",
    "Futures",
}
_US_EXCHANGES = {"nasdaq", "nyse", "nyse mkt llc", "cboe bzx", "txe"}
_NON_STOCK_NAME = re.compile(r"\b(?:ESCROW|WARRANTS?)\b|\b(?:CVR|PRVT)$", re.IGNORECASE)
_FOOTER_START = "The content contained herein is owned or licensed by BlackRock"


class IsharesMarketDataError(ValueError):
    """The configured iShares request or response cannot be used safely."""


@dataclass(frozen=True, slots=True)
class IsharesFundConfig:
    ticker: str
    url: str

    def __post_init__(self) -> None:
        if (self.ticker, self.url) not in {("ITOT", ITOT_URL), ("IVV", IVV_URL)}:
            raise IsharesMarketDataError("Expected the configured ITOT or IVV holdings URL")


DEFAULT_ISHARES_FUNDS = (IsharesFundConfig("ITOT", ITOT_URL), IsharesFundConfig("IVV", IVV_URL))


@dataclass(frozen=True, slots=True)
class IsharesHolding:
    ticker: str
    name: str
    sector: str
    asset_class: str
    location: str
    exchange: str
    market_value: Decimal
    weight: Decimal


@dataclass(frozen=True, slots=True)
class IsharesExposureResult:
    exposures: tuple[ExposureInput, ...]
    holdings: tuple[IsharesHolding, ...]
    fund_ticker: str
    source_url: str
    as_of_date: date
    fetched_at: datetime
    total_equity_market_value: Decimal
    coverage: tuple[DimensionCoverage, ...]


def _date_from_preamble(text: str) -> date:
    matches = re.findall(
        r'^Fund Holdings as of,"([A-Za-z]{3} \d{1,2}, \d{4})"\s*$', text, re.MULTILINE
    )
    if len(matches) != 1:
        raise IsharesMarketDataError("iShares Fund Holdings as of date is missing or ambiguous")
    try:
        return datetime.strptime(matches[0], "%b %d, %Y").date()
    except ValueError as exc:
        raise IsharesMarketDataError("iShares Fund Holdings as of date is invalid") from exc


def _market_value(value: str, context: str, asset_class: str) -> Decimal:
    raw = value.strip()
    try:
        if not re.fullmatch(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", raw):
            raise InvalidOperation
        amount = Decimal(raw.replace(",", ""))
    except (InvalidOperation, ValueError) as exc:
        raise IsharesMarketDataError(f"{context} has invalid Market Value") from exc
    exponent = amount.as_tuple().exponent
    if not amount.is_finite() or not isinstance(exponent, int) or not -1000 <= exponent <= 1000:
        raise IsharesMarketDataError(f"{context} has non-finite or unbounded Market Value")
    if asset_class.casefold() == "equity" and amount < 0:
        raise IsharesMarketDataError(f"{context} has negative equity Market Value")
    return amount


def _parse_csv(text: str) -> tuple[date, tuple[IsharesHolding, ...]]:
    lines = text.splitlines(keepends=True)
    header_index: int | None = None
    for index, line in enumerate(lines):
        try:
            candidate = next(csv.reader([line], strict=True))
        except csv.Error:
            continue
        if _REQUIRED.issubset(candidate):
            header_index = index
            break
    if header_index is None:
        raise IsharesMarketDataError("iShares holdings CSV header is missing")
    as_of = _date_from_preamble("".join(lines[:header_index]))
    try:
        header = next(csv.reader([lines[header_index]], strict=True))
    except (csv.Error, StopIteration) as exc:
        raise IsharesMarketDataError("iShares holdings CSV header is malformed") from exc
    if len(header) != len(set(header)) or not _REQUIRED.issubset(header):
        raise IsharesMarketDataError("iShares holdings CSV header lacks required columns")

    reader = csv.reader(io.StringIO("".join(lines[header_index + 1 :])), strict=True)
    rows: list[IsharesHolding] = []
    seen: dict[tuple[str, ...], int] = {}
    footer_seen = False
    for row_number, fields in enumerate(reader, start=header_index + 2):
        if not fields or (len(fields) == 1 and not fields[0].strip()):
            continue
        if footer_seen:
            raise IsharesMarketDataError("unexpected nonblank record after iShares legal footer")
        if len(fields) == 1 and fields[0].startswith(_FOOTER_START):
            footer_seen = True
            continue
        if len(fields) != len(header):
            raise IsharesMarketDataError(
                f"iShares row {row_number} has {len(fields)} columns; expected {len(header)}"
            )
        record = dict(zip(header, fields, strict=True))
        ticker, name = record["Ticker"].strip(), record["Name"].strip()
        sector, asset_class = record["Sector"].strip(), record["Asset Class"].strip()
        location, exchange = record["Location"].strip(), record["Exchange"].strip()
        if not all((name, asset_class, exchange)):
            raise IsharesMarketDataError(f"iShares row {row_number} is a partial holding")
        if asset_class not in _ALLOWED_ASSET_CLASSES:
            raise IsharesMarketDataError(f"iShares row {row_number} has unknown Asset Class")
        market_value = _market_value(
            record["Market Value"], f"iShares row {row_number}", asset_class
        )
        identity = tuple(fields)
        if identity in seen:
            raise IsharesMarketDataError(
                f"duplicate iShares holdings rows {seen[identity]} and {row_number}"
            )
        seen[identity] = row_number
        rows.append(
            IsharesHolding(
                ticker, name, sector, asset_class, location, exchange, market_value, Decimal(0)
            )
        )
    if not rows:
        raise IsharesMarketDataError("iShares holdings CSV contains no positions")
    if not footer_seen:
        raise IsharesMarketDataError(
            "iShares holdings CSV is missing the terminal BlackRock footer"
        )
    return as_of, tuple(rows)


def _normalized_weights(
    rows: tuple[IsharesHolding, ...], denominator: Decimal
) -> tuple[Decimal, ...]:
    eligible = [
        i
        for i, row in enumerate(rows)
        if row.asset_class.casefold() == "equity" and row.market_value > 0
    ]
    unit = Decimal(1).scaleb(-_WEIGHT_PLACES)
    with localcontext() as context:
        context.prec = 80
        values = [Decimal(0)] * len(rows)
        remainders: list[tuple[Decimal, int]] = []
        for index in eligible:
            quota = rows[index].market_value / denominator / unit
            floor = quota.to_integral_value(rounding=ROUND_FLOOR)
            values[index] = floor * unit
            remainders.append((quota - floor, index))
        remaining = int((Decimal(1) - exact_sum(values)) / unit)
        # Stable index tie-break keeps the largest-remainder allocation reproducible.
        for _, index in sorted(remainders, key=lambda item: (-item[0], item[1]))[:remaining]:
            values[index] += unit
    return tuple(values)


def share_class_ticker_key(ticker: str) -> str:
    return re.sub(r"^([A-Z]{1,8})[ /-]([A-Z])$", r"\1.\2", ticker.strip().upper())


def us_listed_equity_ticker(
    ticker: str | None, exchange: str | None, name: str | None
) -> str | None:
    if (
        not ticker
        or not exchange
        or exchange.strip().casefold() not in _US_EXCHANGES
        or not name
        or _NON_STOCK_NAME.search(name.strip())
    ):
        return None
    key = share_class_ticker_key(ticker)
    return key if re.fullmatch(r"[A-Z][A-Z0-9.]{0,9}", key) else None


def fetch_ishares_exposures(
    config: IsharesFundConfig,
    client: httpx.Client,
    *,
    clock: Callable[[], datetime],
    timeout: float = 10.0,
) -> IsharesExposureResult:
    """Fetch one bounded configured URL using injected HTTP and UTC clock dependencies."""
    try:
        content = bytearray()
        with client.stream(
            "GET",
            config.url,
            timeout=timeout,
            headers={"Accept-Encoding": "identity"},
            follow_redirects=False,
        ) as response:
            if response.status_code != 200:
                raise IsharesMarketDataError(f"iShares response HTTP {response.status_code}")
            if str(response.request.url) != config.url or response.history:
                raise IsharesMarketDataError("iShares response request identity changed")
            if response.headers.get("content-range") is not None:
                raise IsharesMarketDataError("iShares response contains a partial content range")

            encoding = response.headers.get("content-encoding", "identity").strip().casefold()
            if encoding not in {"", "identity"}:
                raise IsharesMarketDataError("iShares response used unsupported content encoding")
            for chunk in response.iter_bytes():
                if len(chunk) > MAX_RESPONSE_BYTES - len(content):
                    raise IsharesMarketDataError("iShares response exceeds 8 MiB limit")
                content.extend(chunk)
        text = bytes(content).decode("utf-8-sig", errors="strict")
    except IsharesMarketDataError:
        raise
    except Exception as exc:
        raise IsharesMarketDataError("iShares request failed or response was not UTF-8") from exc
    try:
        as_of_date, parsed = _parse_csv(text)
    except (csv.Error, UnicodeError) as exc:
        raise IsharesMarketDataError("iShares holdings CSV is malformed") from exc
    equities = [row for row in parsed if row.asset_class.casefold() == "equity"]
    denominator = exact_sum(row.market_value for row in equities if row.market_value > 0)
    if denominator <= 0:
        raise IsharesMarketDataError("iShares holdings have no positive equity Market Value")
    weights = _normalized_weights(parsed, denominator)
    holdings = tuple(
        replace(row, weight=weight) for row, weight in zip(parsed, weights, strict=True)
    )
    fetched_at = clock()
    offset = fetched_at.utcoffset()
    if fetched_at.tzinfo is None or offset is None or offset.total_seconds() != 0:
        raise IsharesMarketDataError("iShares fetch clock must return an aware UTC datetime")
    fetched_at = fetched_at.astimezone(UTC)

    eligible = [
        row for row in holdings if row.asset_class.casefold() == "equity" and row.market_value > 0
    ]
    dimensions: dict[tuple[str, str], list[Decimal]] = {}
    for row in eligible:
        ticker = us_listed_equity_ticker(row.ticker, row.exchange, row.name)
        if ticker:
            dimensions.setdefault(("security", ticker), []).append(row.weight)
        if row.sector not in {"", "-", "—"}:
            dimensions.setdefault(("sector", row.sector), []).append(row.weight)
        if row.location not in {"", "-", "—"}:
            dimensions.setdefault(("country", row.location), []).append(row.weight)
    exposures = tuple(
        ExposureInput(
            ticker=config.ticker,
            dimension=dimension,
            exposure_key=key,
            weight=exact_sum(weights),
            provider="ishares",
            as_of_date=as_of_date,
        )
        for (dimension, key), weights in sorted(dimensions.items())
    )
    coverage_rows: list[DimensionCoverage] = []
    for dimension in ("security", "sector", "country"):
        matching_groups = [
            weights
            for (weight_dimension, _), weights in dimensions.items()
            if weight_dimension == dimension
        ]
        observed_count = sum(len(weights) for weights in matching_groups)
        covered_weight = exact_sum(weight for weights in matching_groups for weight in weights)
        coverage_rows.append(
            DimensionCoverage(
                dimension=dimension,
                covered_weight=covered_weight,
                complete=observed_count == len(eligible) and covered_weight == Decimal(1),
                observed_item_count=observed_count,
                scope_item_count=len(eligible),
            )
        )
    coverage = tuple(coverage_rows)
    return IsharesExposureResult(
        exposures,
        holdings,
        config.ticker.upper(),
        config.url,
        as_of_date,
        fetched_at,
        denominator,
        coverage,
    )
