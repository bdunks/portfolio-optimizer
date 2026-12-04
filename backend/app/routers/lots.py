from __future__ import annotations

from collections import Counter
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Account,
    CurrentPosition,
    CurrentQuote,
    CurrentTaxLot,
    Policy,
    Security,
    SyncState,
)
from app.dependencies import get_session
from app.domain.allocation import SecurityIdentity, resolve_holding
from app.domain.decimal_math import (
    exact_difference,
    exact_product,
    fraction_to_decimal,
    fraction_to_decimal_preserving_sign,
    percentage,
)
from app.domain.financial_inputs import lot_unit_basis_report, valid_authoritative_lot_total
from app.domain.trade_dates import classify_holding_period, resolve_proposed_trade_date
from app.routers.responses import API_ERROR_RESPONSES
from app.schemas import LotPageResponse
from app.services.errors import AppError
from app.services.financial_input_loader import load_allocation_policy
from app.services.sync import get_lot_cache_status

router = APIRouter()
session_dependency = Depends(get_session)


@router.get("/api/v1/lots", response_model=LotPageResponse, responses=API_ERROR_RESPONSES)
def lots(
    session: Session = session_dependency,
    ticker: str | None = None,
    term: str | None = Query(default=None, pattern="^(ST|LT)$"),
    fractional: bool | None = None,
    search: str | None = Query(
        default=None,
        max_length=128,
        description="Case-insensitive substring search across ticker and broker lot ID before pagination; combines with other filters.",
    ),
    sort_by: Literal[
        "ticker",
        "broker_lot_id",
        "acquired_date",
        "remaining_shares",
        "available_shares",
        "adjusted_unit_basis_usd",
        "adjusted_total_basis_usd",
        "current_price_usd",
        "unrealized_pl_usd",
        "unrealized_pl_pct",
        "term",
        "sleeve_key",
        "sub_sleeve_key",
    ] = Query(
        default="acquired_date",
        description="Account-wide sort field; ties use ticker and broker lot ID ascending, with null values last.",
    ),
    sort_direction: Literal["asc", "desc"] = Query(default="asc"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    sync_state = session.get(SyncState, 1)
    account = session.get(Account, 1)
    position_mark_source = (
        account is not None
        and account.source.upper() == "ETRADE"
        and sync_state is not None
        and sync_state.complete
        and sync_state.coverage.get("quotes") is False
    )
    cache_status = get_lot_cache_status(session).model_dump()
    source_generation = (
        sync_state.current_generation if sync_state is not None and sync_state.complete else None
    )
    search_text = search.strip().casefold() if search else ""
    query = select(CurrentTaxLot).where(CurrentTaxLot.account_id == 1)
    if ticker:
        security = session.scalar(select(Security).where(Security.ticker == ticker.upper()))
        if security is None:
            return {
                "items": [],
                "total": 0,
                "offset": offset,
                "limit": limit,
                "source_generation": source_generation,
                "cache": cache_status,
            }
        query = query.where(CurrentTaxLot.security_id == security.id)
    rows = session.scalars(query).all()
    active = session.scalar(select(Policy).where(Policy.id == 1))
    securities = {s.id: s for s in session.scalars(select(Security)).all()}
    quotes = {q.security_id: q for q in session.scalars(select(CurrentQuote)).all()}
    positions = (
        {
            position.security_id: position
            for position in session.scalars(
                select(CurrentPosition).where(CurrentPosition.account_id == 1)
            ).all()
        }
        if position_mark_source
        else {}
    )

    proposed_trade_date = resolve_proposed_trade_date(
        None,
    )
    allocation_policy = load_allocation_policy(session, active.id) if active else None
    assignments = {
        security.id: (
            resolve_holding(
                allocation_policy,
                SecurityIdentity(security.ticker, security.asset_type, security.is_completion_etf),
            ).assignment
            if allocation_policy is not None
            else None
        )
        for security in securities.values()
    }
    position_lot_counts: Counter[int] = Counter(lot.security_id for lot in rows)
    filtered: list[dict[str, Any]] = []
    for lot in rows:
        if not valid_authoritative_lot_total(lot.broker_total_cost_usd):
            raise AppError(
                "invalid_lot_basis",
                f"Broker lot {lot.broker_lot_id} has an invalid basis",
                status_code=409,
            )
        security = securities[lot.security_id]
        quote = quotes.get(security.id)
        price = quote.last_usd if quote else None
        position_mark: Fraction | None = None
        position = positions.get(security.id)
        if (
            price is None
            and position_mark_source
            and account is not None
            and source_generation is not None
            and position is not None
            and position.sync_generation == source_generation
            and lot.sync_generation == source_generation
            and position.as_of == lot.as_of
            and position.shares.is_finite()
            and position.shares > 0
            and position.market_value_usd.is_finite()
            and position.market_value_usd > 0
        ):
            position_mark = Fraction(position.market_value_usd) / Fraction(position.shares)
            price = fraction_to_decimal_preserving_sign(position_mark)
        basis_total = (
            lot.broker_total_cost_usd
            if lot.broker_total_cost_usd is not None
            else exact_product(lot.adjusted_unit_basis_usd, lot.shares)
        )
        unit_basis, basis_approximate = lot_unit_basis_report(
            lot.broker_total_cost_usd, lot.shares, lot.adjusted_unit_basis_usd
        )
        quality_flags = [
            flag
            for flag in lot.quality_flags
            if flag not in {"lot_unit_basis_approximate", "position_value_mark_estimated"}
        ]
        if basis_approximate:
            quality_flags.append("lot_unit_basis_approximate")
        if position_mark is not None:
            quality_flags.append("position_value_mark_estimated")
        if price is None:
            unrealized = None
            unrealized_pct_value: Decimal | Fraction | None = None
        elif position_mark is not None:
            unrealized_exact = position_mark * Fraction(lot.shares) - Fraction(basis_total)
            unrealized = fraction_to_decimal(unrealized_exact)
            unrealized_pct_value = unrealized_exact
        else:
            unrealized = exact_difference(exact_product(price, lot.shares), basis_total)
            unrealized_pct_value = unrealized
        sleeve = assignments.get(security.id)
        lot_term = classify_holding_period(lot.acquired_date, proposed_trade_date)
        shares = lot.shares
        available = lot.available_shares
        lot_dict = {
            "ticker": security.ticker,
            "asset_type": security.asset_type,
            "broker_lot_id": lot.broker_lot_id,
            "acquired_date": lot.acquired_date,
            "remaining_shares": str(shares),
            "available_shares": str(available),
            "adjusted_unit_basis_usd": str(unit_basis),
            "adjusted_total_basis_usd": str(basis_total),
            "current_price_usd": str(price) if price is not None else None,
            "unrealized_pl_usd": str(unrealized) if unrealized is not None else None,
            "unrealized_pl_pct": _percent(unrealized_pct_value, basis_total)
            if unrealized is not None
            else None,
            "source": lot.source,
            "as_of": lot.as_of,
            "term": lot_term,
            "sleeve_key": sleeve.sleeve_key if sleeve else None,
            "sub_sleeve_key": None,
            "quality_flags": quality_flags,
            "small_lot_cleanup_candidate": shares < 1,
            "position_cleanup_candidate": position_lot_counts[security.id] == 1,
            **_whole_share_fields(available),
        }
        if term and lot_term != term:
            continue
        if fractional is not None and lot_dict["fractional_cleanup_unsupported"] is not fractional:
            continue
        if (
            search_text
            and search_text not in security.ticker.casefold()
            and search_text not in lot.broker_lot_id.casefold()
        ):
            continue
        filtered.append(lot_dict)
    filtered.sort(key=lambda row: (row["ticker"], row["broker_lot_id"]))
    null_rows = [row for row in filtered if row[sort_by] is None]
    sortable_rows = [row for row in filtered if row[sort_by] is not None]
    numeric_sort_fields = {
        "remaining_shares",
        "available_shares",
        "adjusted_unit_basis_usd",
        "adjusted_total_basis_usd",
        "current_price_usd",
        "unrealized_pl_usd",
        "unrealized_pl_pct",
    }
    if sort_by in numeric_sort_fields:
        sortable_rows.sort(
            key=lambda row: Decimal(str(row[sort_by])),
            reverse=sort_direction == "desc",
        )
    else:
        sortable_rows.sort(key=lambda row: row[sort_by], reverse=sort_direction == "desc")
    filtered = sortable_rows + null_rows
    total = len(filtered)
    return {
        "items": filtered[offset : offset + limit],
        "total": total,
        "offset": offset,
        "limit": limit,
        "source_generation": source_generation,
        "cache": cache_status,
    }


def _percent(value: Decimal | Fraction | None, denominator: Decimal) -> str | None:
    if value is None:
        return None
    if isinstance(value, Fraction):
        if denominator == 0:
            return str(percentage(Decimal(0), denominator))
        reported = fraction_to_decimal(value * 100 / Fraction(denominator), places=2)
        with localcontext() as context:
            context.prec = max(80, reported.adjusted() + 3, len(reported.as_tuple().digits) + 2)
            context.rounding = ROUND_HALF_EVEN
            return format(reported, ".2f")
    return str(percentage(value, denominator))


def _whole_share_fields(shares: Decimal) -> dict[str, Any]:
    whole = shares.to_integral_value(rounding=ROUND_DOWN)
    return {
        "whole_shares_available": str(whole),
        "fractional_shares": str(exact_difference(shares, whole)),
        "fractional_cleanup_unsupported": shares != whole,
    }
