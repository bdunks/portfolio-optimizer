"""Pure, independently recomputed account and sleeve effects for a consolidated basket.

The input is the frozen account/policy state plus canonical run-level legs. No solver totals,
web framework, persistence, or broker state are accepted by this module.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC
from decimal import Decimal, localcontext
from fractions import Fraction
from typing import Literal, cast

from app.domain.allocation import AllocationPolicy, SleeveAssignment, resolve_cash, resolve_holding
from app.domain.decimal_math import (
    BUY_SHARE_INCREMENT,
    exact_difference,
    exact_product,
    exact_sum,
    fraction_to_decimal,
    fraction_to_decimal_preserving_sign,
    is_multiple_of_increment,
    percentage,
)
from app.domain.financial_inputs import (
    FinancialInputs,
    LotInput,
    PositionInput,
    QuoteInput,
    lot_realized_pl_fraction,
    valid_authoritative_lot_total,
)
from app.domain.trade_dates import classify_holding_period

LegSide = Literal["BUY", "SELL"]


@dataclass(frozen=True, slots=True)
class LotAllocation:
    broker_lot_id: str
    shares: Decimal


@dataclass(frozen=True, slots=True)
class ConsolidatedLeg:
    """One executable ticker leg; SELL lots and BUY funding dependencies are explicit."""

    leg_id: str
    side: LegSide
    ticker: str
    shares: Decimal
    estimated_unit_price_usd: Decimal
    selected_lots: tuple[LotAllocation, ...] = ()
    depends_on_leg_ids: tuple[str, ...] = ()
    sequence: int = 0
    group_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PositionBalance:
    ticker: str
    asset_type: str
    shares: Decimal
    market_value_usd: Decimal
    assignment: SleeveAssignment | None


@dataclass(frozen=True, slots=True)
class LotBalance:
    ticker: str
    broker_lot_id: str
    shares: Decimal


@dataclass(frozen=True, slots=True)
class AccountSnapshot:
    cash_usd: Decimal
    portfolio_total_usd: Decimal
    positions: tuple[PositionBalance, ...]
    lots: tuple[LotBalance, ...]
    sleeve_values_usd: tuple[tuple[str, Decimal], ...]
    us_etf_values_usd: tuple[tuple[str, Decimal], ...]
    sleeve_weights_pct: tuple[tuple[str, Decimal], ...]


@dataclass(frozen=True, slots=True)
class ExactAccountSnapshot:
    cash_usd: Fraction
    portfolio_total_usd: Fraction
    position_values_usd: tuple[tuple[str, Fraction], ...]
    sleeve_values_usd: tuple[tuple[str, Fraction], ...]
    us_etf_values_usd: tuple[tuple[str, Fraction], ...]


@dataclass(frozen=True, slots=True)
class PositionEffect:
    ticker: str
    shares_before: Decimal
    shares_after: Decimal
    market_value_before_usd: Decimal
    market_value_after_usd: Decimal
    position_exited: bool


@dataclass(frozen=True, slots=True)
class LotEffect:
    ticker: str
    broker_lot_id: str
    shares_before: Decimal
    shares_sold: Decimal
    shares_after: Decimal
    realized_pl_usd: Decimal
    term: Literal["ST", "LT"]
    lot_closed: bool

    realized_pl_exact_usd: Fraction | None = None


@dataclass(frozen=True, slots=True)
class SleeveTarget:
    sleeve_key: str
    target_within_parent_pct: Decimal
    target_whole_portfolio_pct: Decimal


@dataclass(frozen=True, slots=True)
class AllocationTarget:
    top_level_sleeve_weights_pct: tuple[tuple[str, Decimal], ...]
    sleeves: tuple[SleeveTarget, ...]


@dataclass(frozen=True, slots=True)
class AllocationEvaluation:
    current: AccountSnapshot
    proposed: AccountSnapshot
    target: AllocationTarget


@dataclass(frozen=True, slots=True)
class TransitionSnapshot:
    us_sleeve_value_usd: Decimal
    us_sleeve_whole_portfolio_pct: Decimal
    etf_value_usd: Decimal
    etf_pct: Decimal | None
    direct_index_value_usd: Decimal
    direct_index_pct: Decimal | None
    completion_etf_value_usd: Fraction


@dataclass(frozen=True, slots=True)
class StockExit:
    opening_usd: Fraction
    remaining_usd: Fraction
    opening_tickers: tuple[str, ...]
    exited_tickers: tuple[str, ...]

    @property
    def already_exited(self) -> bool:
        return self.opening_usd == 0

    @property
    def retired_usd(self) -> Fraction:
        return self.opening_usd - self.remaining_usd

    @property
    def retired_fraction(self) -> Fraction | None:
        return None if self.already_exited else self.retired_usd / self.opening_usd


@dataclass(frozen=True, slots=True)
class TransitionTarget:
    us_sleeve_whole_portfolio_pct: Decimal
    etf_pct: Decimal
    direct_index_pct: Decimal


@dataclass(frozen=True, slots=True)
class TransitionEvaluation:
    sleeve_key: str
    current: TransitionSnapshot
    proposed_basket: TransitionSnapshot | None
    target: TransitionTarget
    direct_equity_count: int
    completion_etf_tickers: tuple[str, ...]
    stock_exit: StockExit | None
    net_out_of_us_usd: Fraction


@dataclass(frozen=True, slots=True)
class PortfolioEvaluation:
    """Current and independently calculated proposed portfolio plus auditable deltas."""

    current: AccountSnapshot
    proposed: AccountSnapshot
    current_exact: ExactAccountSnapshot
    proposed_exact: ExactAccountSnapshot
    allocation: AllocationEvaluation
    transition: TransitionEvaluation | None
    position_effects: tuple[PositionEffect, ...]
    lot_effects: tuple[LotEffect, ...]
    position_count_before: int
    position_count_after: int
    lot_count_before: int
    lot_count_after: int
    selected_lots_count: int
    sell_proceeds_usd: Decimal
    realized_st_usd: Decimal
    realized_lt_usd: Decimal

    realized_st_exact_usd: Fraction | None = None
    realized_lt_exact_usd: Fraction | None = None

    @property
    def gross_gain_usd(self) -> Fraction:
        return sum(
            (
                max(
                    Fraction(),
                    effect.realized_pl_exact_usd
                    if effect.realized_pl_exact_usd is not None
                    else Fraction(effect.realized_pl_usd),
                )
                for effect in self.lot_effects
            ),
            Fraction(),
        )

    @property
    def retired_usd(self) -> Fraction:
        progress = self.transition.stock_exit if self.transition else None
        return progress.retired_usd if progress else Fraction()


class BasketValidationError(ValueError):
    """A structurally inconsistent or independently infeasible proposed basket."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _invalid(code: str, message: str) -> BasketValidationError:
    return BasketValidationError(code, message)


def _proportional_amount(total: Decimal, part: Decimal, whole: Decimal) -> Decimal:
    if part == 0 or total == 0:
        return Decimal(0)
    if part == whole:
        return total
    precision = max(
        80,
        len(total.as_tuple().digits)
        + len(part.as_tuple().digits)
        + len(whole.as_tuple().digits)
        + 16,
    )
    with localcontext() as context:
        context.prec = precision
        return exact_product(total, part) / whole


def _allocate_order_fee(fee: Decimal, allocations: Sequence[LotAllocation]) -> dict[str, Decimal]:
    """Allocate one consolidated SELL fee by shares, with an exact final-lot residual."""
    ordered = sorted(allocations, key=lambda allocation: allocation.broker_lot_id)
    total_shares = exact_sum(allocation.shares for allocation in ordered)
    fees_by_lot: dict[str, Decimal] = {}
    allocated_fees: list[Decimal] = []
    for allocation in ordered[:-1]:
        allocated_fee = _proportional_amount(fee, allocation.shares, total_shares)
        fees_by_lot[allocation.broker_lot_id] = allocated_fee
        allocated_fees.append(allocated_fee)
    if ordered:
        fees_by_lot[ordered[-1].broker_lot_id] = exact_difference(fee, exact_sum(allocated_fees))
    return fees_by_lot


def _normalized_legs(legs: Sequence[ConsolidatedLeg]) -> tuple[ConsolidatedLeg, ...]:
    if len({leg.leg_id for leg in legs}) != len(legs) or any(not leg.leg_id for leg in legs):
        raise _invalid(
            "duplicate_or_empty_leg_id", "Consolidated leg IDs must be nonempty and unique"
        )
    by_id = {leg.leg_id: leg for leg in legs}
    seen_tickers: set[tuple[str, str]] = set()
    sides_by_ticker: dict[str, set[str]] = {}
    for leg in legs:
        ticker = leg.ticker.strip().upper()
        if not ticker or leg.side not in ("BUY", "SELL"):
            raise _invalid(
                "invalid_leg", "Every consolidated leg needs a ticker and BUY or SELL side"
            )
        if not leg.shares.is_finite() or leg.shares <= 0:
            raise _invalid("invalid_leg_shares", f"{leg.leg_id} shares must be positive and finite")
        if not leg.estimated_unit_price_usd.is_finite() or leg.estimated_unit_price_usd <= 0:
            raise _invalid(
                "invalid_leg_price", f"{leg.leg_id} unit price must be positive and finite"
            )
        if leg.sequence < 0:
            raise _invalid("invalid_leg_sequence", f"{leg.leg_id} sequence cannot be negative")
        side_ticker = (leg.side, ticker)
        if side_ticker in seen_tickers:
            raise _invalid(
                "unconsolidated_ticker_legs", f"{leg.side} legs for {ticker} must be consolidated"
            )
        seen_tickers.add(side_ticker)
        sides_by_ticker.setdefault(ticker, set()).add(leg.side)
        if len(set(leg.group_ids)) != len(leg.group_ids):
            raise _invalid("duplicate_leg_group", f"{leg.leg_id} group references must be unique")
        if leg.side == "BUY":
            if leg.selected_lots:
                raise _invalid(
                    "buy_has_lot_allocations", f"BUY leg {leg.leg_id} cannot allocate broker lots"
                )
            if not is_multiple_of_increment(leg.shares, BUY_SHARE_INCREMENT):
                raise _invalid(
                    "buy_shares_not_in_0_01_increments",
                    f"BUY leg {leg.leg_id} must use 0.01-share increments",
                )
        elif leg.depends_on_leg_ids:
            raise _invalid(
                "sell_has_funding_dependencies",
                f"SELL leg {leg.leg_id} cannot depend on funding legs",
            )
        if len({allocation.broker_lot_id for allocation in leg.selected_lots}) != len(
            leg.selected_lots
        ):
            raise _invalid(
                "duplicate_lot_allocation", f"SELL leg {leg.leg_id} repeats a broker lot ID"
            )
        if len(set(leg.depends_on_leg_ids)) != len(leg.depends_on_leg_ids):
            raise _invalid(
                "duplicate_funding_dependency", f"BUY leg {leg.leg_id} repeats a dependency"
            )

    for ticker, sides in sides_by_ticker.items():
        if len(sides) > 1:
            raise _invalid("buy_sell_same_ticker", f"A basket cannot both buy and sell {ticker}")

    for leg in legs:
        if leg.side != "BUY":
            continue
        for dependency_id in leg.depends_on_leg_ids:
            dependency = by_id.get(dependency_id)
            if dependency is None or dependency.side != "SELL":
                raise _invalid(
                    "invalid_funding_dependency",
                    f"BUY leg {leg.leg_id} must depend only on included SELL leg IDs",
                )
            if dependency.sequence >= leg.sequence:
                raise _invalid(
                    "funding_dependency_not_prior",
                    f"Funding SELL {dependency_id} must precede BUY leg {leg.leg_id}",
                )
    return tuple(legs)


def _assignment_sleeve_key(
    policy: AllocationPolicy, assignment: SleeveAssignment | None, ticker: str
) -> str:
    if assignment is None:
        raise _invalid(
            "unassigned_holding", f"Held security {ticker} has no policy sleeve assignment"
        )
    if not any(sleeve.key == assignment.sleeve_key for sleeve in policy.sleeves):
        raise _invalid(
            "invalid_holding_assignment", f"Held security {ticker} has an unknown sleeve"
        )
    return assignment.sleeve_key


def _snapshot(
    policy: AllocationPolicy,
    positions: Mapping[str, PositionBalance],
    lots: Mapping[str, LotBalance],
    cash_usd: Decimal,
) -> AccountSnapshot:
    portfolio_total = exact_sum((*[p.market_value_usd for p in positions.values()], cash_usd))
    sleeve_values: dict[str, Decimal] = {}
    etf_values: dict[str, Decimal] = {}
    for position in positions.values():
        if position.assignment is None:
            continue
        key = _assignment_sleeve_key(policy, position.assignment, position.ticker)
        sleeve_values[key] = exact_sum(
            (sleeve_values.get(key, Decimal(0)), position.market_value_usd)
        )
        if position.assignment.us_bucket == "etf":
            etf_values[key] = exact_sum(
                (etf_values.get(key, Decimal(0)), position.market_value_usd)
            )
    cash_resolution = resolve_cash(policy)
    if cash_resolution.assignment is not None:
        key = cash_resolution.assignment.sleeve_key
        sleeve_values[key] = exact_sum((sleeve_values.get(key, Decimal(0)), cash_usd))
    elif cash_resolution.reason != "cash_sleeve_not_configured":
        raise _invalid("invalid_cash_assignment", "Configured cash sleeve is ambiguous or invalid")

    sleeves = sorted(policy.sleeves, key=lambda item: (item.sort_order, item.key))
    return AccountSnapshot(
        cash_usd=cash_usd,
        portfolio_total_usd=portfolio_total,
        positions=tuple(sorted(positions.values(), key=lambda item: item.ticker)),
        lots=tuple(sorted(lots.values(), key=lambda item: (item.ticker, item.broker_lot_id))),
        sleeve_values_usd=tuple((s.key, sleeve_values.get(s.key, Decimal(0))) for s in sleeves),
        us_etf_values_usd=tuple(
            (s.key, etf_values.get(s.key, Decimal(0))) for s in sleeves if s.direct_index_container
        ),
        sleeve_weights_pct=tuple(
            (s.key, percentage(sleeve_values.get(s.key, Decimal(0)), portfolio_total))
            for s in sleeves
        ),
    )


def _exact_snapshot(
    policy: AllocationPolicy,
    position_values: Mapping[str, Fraction],
    assignments: Mapping[str, SleeveAssignment | None],
    cash_usd: Fraction,
) -> ExactAccountSnapshot:
    portfolio_total = cash_usd + sum(position_values.values(), Fraction(0))
    sleeve_values: dict[str, Fraction] = {}
    etf_values: dict[str, Fraction] = {}
    for ticker, value in position_values.items():
        assignment = assignments.get(ticker)
        if assignment is None:
            continue
        key = _assignment_sleeve_key(policy, assignment, ticker)
        sleeve_values[key] = sleeve_values.get(key, Fraction(0)) + value
        if assignment.us_bucket == "etf":
            etf_values[key] = etf_values.get(key, Fraction(0)) + value
    cash_resolution = resolve_cash(policy)
    if cash_resolution.assignment is not None:
        key = cash_resolution.assignment.sleeve_key
        sleeve_values[key] = sleeve_values.get(key, Fraction(0)) + cash_usd
    elif cash_resolution.reason != "cash_sleeve_not_configured":
        raise _invalid("invalid_cash_assignment", "Configured cash sleeve is ambiguous or invalid")
    sleeves = sorted(policy.sleeves, key=lambda item: (item.sort_order, item.key))
    return ExactAccountSnapshot(
        cash_usd=cash_usd,
        portfolio_total_usd=portfolio_total,
        position_values_usd=tuple(position_values.items()),
        sleeve_values_usd=tuple((s.key, sleeve_values.get(s.key, Fraction(0))) for s in sleeves),
        us_etf_values_usd=tuple(
            (s.key, etf_values.get(s.key, Fraction(0))) for s in sleeves if s.direct_index_container
        ),
    )


def _allocation_target(policy: AllocationPolicy) -> AllocationTarget:
    sleeves = sorted(policy.sleeves, key=lambda item: (item.sort_order, item.key))
    targets = tuple(
        SleeveTarget(sleeve.key, sleeve.target_pct or Decimal(0), sleeve.target_pct or Decimal(0))
        for sleeve in sleeves
    )
    top_weights = tuple((row.sleeve_key, row.target_whole_portfolio_pct) for row in targets)
    return AllocationTarget(top_weights, targets)


def _transition_evaluation(
    inputs: FinancialInputs,
    current: ExactAccountSnapshot,
    proposed: ExactAccountSnapshot,
    opening: Mapping[str, Fraction],
    remaining: Mapping[str, Fraction],
    proposed_legs: Sequence[ConsolidatedLeg],
) -> TransitionEvaluation | None:
    policy = inputs.policy.allocation
    container = next((sleeve for sleeve in policy.sleeves if sleeve.direct_index_container), None)
    if container is None:
        return None

    # The legacy direct-index bucket includes completion funds, not just individual stocks.
    stocks: set[str] = set()
    completion: set[str] = set()
    resolved = True
    for position in inputs.positions:
        assignment = position.assignment
        if assignment is None:
            resolved = False
            continue
        if assignment.sleeve_key != container.key or assignment.us_bucket != "direct_index":
            continue
        ticker = position.ticker.strip().upper()
        if position.is_completion_etf or ticker in {"VB", "VXF"} or position.asset_type == "ETF":
            completion.add(ticker)
        elif position.asset_type == "EQUITY":
            stocks.add(ticker)
        else:
            resolved = False

    def snapshot(state: ExactAccountSnapshot, values: Mapping[str, Fraction]) -> TransitionSnapshot:
        us = dict(state.sleeve_values_usd)[container.key]
        etf = dict(state.us_etf_values_usd)[container.key]
        us_value = fraction_to_decimal_preserving_sign(us)
        etf_value = fraction_to_decimal_preserving_sign(etf)
        direct_value = fraction_to_decimal_preserving_sign(us - etf)
        return TransitionSnapshot(
            us_sleeve_value_usd=us_value,
            us_sleeve_whole_portfolio_pct=percentage(
                us_value, fraction_to_decimal_preserving_sign(state.portfolio_total_usd)
            ),
            etf_value_usd=etf_value,
            etf_pct=percentage(etf_value, us_value) if us else None,
            direct_index_value_usd=direct_value,
            direct_index_pct=percentage(direct_value, us_value) if us else None,
            completion_etf_value_usd=sum(
                (values[t] for t in completion if t in values), Fraction(0)
            ),
        )

    stock_exit = None
    if resolved:
        stock_exit = StockExit(
            opening_usd=sum((opening[t] for t in stocks), Fraction(0)),
            remaining_usd=sum((remaining[t] for t in stocks if t in remaining), Fraction(0)),
            opening_tickers=tuple(sorted(stocks)),
            exited_tickers=tuple(sorted(stocks.difference(remaining))),
        )
    etf_target = policy.us_etf_target_pct
    return TransitionEvaluation(
        sleeve_key=container.key,
        current=snapshot(current, opening),
        proposed_basket=snapshot(proposed, remaining) if proposed_legs else None,
        target=TransitionTarget(
            container.target_pct or Decimal(0),
            etf_target,
            exact_difference(Decimal(100), etf_target),
        ),
        direct_equity_count=len(stocks),
        completion_etf_tickers=tuple(sorted(completion)),
        stock_exit=stock_exit,
        net_out_of_us_usd=dict(current.sleeve_values_usd)[container.key]
        - dict(proposed.sleeve_values_usd)[container.key],
    )


def mark_price_from_quote(quote: QuoteInput) -> Decimal | None:
    """Return market-value price from a quote: bid/ask midpoint, else last, else single-sided."""
    if quote.bid_usd is not None and quote.ask_usd is not None:
        if quote.bid_usd > 0 and quote.ask_usd > 0 and quote.bid_usd <= quote.ask_usd:
            return exact_product(exact_sum((quote.bid_usd, quote.ask_usd)), Decimal("0.5"))
        return None
    if quote.last_usd is not None and quote.last_usd > 0:
        return quote.last_usd
    if quote.bid_usd is not None and quote.bid_usd > 0:
        return quote.bid_usd
    if quote.ask_usd is not None and quote.ask_usd > 0:
        return quote.ask_usd
    return None


def etrade_candidate_mark_price_from_quote(quote: QuoteInput) -> Decimal | None:
    """Apply the E*TRADE candidate midpoint, last-trade, then single-sided mark order."""
    bid, ask, last = quote.bid_usd, quote.ask_usd, quote.last_usd
    if any(
        price is not None and (not price.is_finite() or price <= 0) for price in (bid, ask, last)
    ):
        return None
    if bid is not None and ask is not None:
        if bid > ask:
            return None
        return exact_product(exact_sum((bid, ask)), Decimal("0.5"))
    if last is not None:
        return last
    if bid is not None:
        return bid
    if ask is not None:
        return ask
    return None


def quote_is_current_for_inputs(inputs: FinancialInputs, quote: QuoteInput | None) -> bool:
    if quote is not None and inputs.uses_etrade_market_quotes:
        return (
            quote.quality == "good"
            and quote.sync_generation == inputs.source_generation
            and quote.source.upper() == "ETRADE"
            and quote.as_of.utcoffset() == UTC.utcoffset(quote.as_of)
            and quote.last_usd is not None
            and quote.last_usd.is_finite()
            and quote.last_usd > 0
        )
    if quote is None or quote.quality.lower() != "good":
        return False
    mark = (
        etrade_candidate_mark_price_from_quote(quote)
        if inputs.uses_etrade_candidate_marks
        else mark_price_from_quote(quote)
    )
    if quote.sync_generation != inputs.source_generation or mark is None:
        return False
    if inputs.uses_etrade_candidate_marks:
        return quote.source.upper() == "ETRADE" and quote.as_of.utcoffset() == UTC.utcoffset(
            quote.as_of
        )
    return quote.as_of <= inputs.account.as_of


def planning_mark_fraction_from_inputs(inputs: FinancialInputs, ticker: str) -> Fraction | None:
    if inputs.uses_etrade_market_quotes:
        quote = inputs.quote_for(ticker)
        if (
            quote is not None
            and quote.last_usd is not None
            and quote_is_current_for_inputs(inputs, quote)
        ):
            return Fraction(quote.last_usd)
        return None
    if inputs.uses_etrade_candidate_marks and inputs.position_for(ticker) is not None:
        return inputs.implied_position_mark_for(ticker)
    if inputs.uses_implied_position_marks:
        return inputs.implied_position_mark_for(ticker)
    quote = inputs.quote_for(ticker)
    if quote is None or not quote_is_current_for_inputs(inputs, quote):
        return None
    mark = (
        etrade_candidate_mark_price_from_quote(quote)
        if inputs.uses_etrade_candidate_marks
        else mark_price_from_quote(quote)
    )
    return Fraction(mark) if mark is not None else None


def position_market_value(inputs: FinancialInputs, position: PositionInput) -> Decimal | None:
    if not inputs.uses_etrade_market_quotes:
        return position.market_value_usd
    quote = inputs.quote_for(position.ticker)
    if quote is None or quote.last_usd is None or not quote_is_current_for_inputs(inputs, quote):
        return None
    return exact_product(position.shares, quote.last_usd)


def evaluate_portfolio(
    inputs: FinancialInputs,
    proposed_legs: Sequence[ConsolidatedLeg] = (),
    *,
    estimated_fee_per_order_usd: Decimal = Decimal(0),
    allow_unassigned_current_positions: bool = False,
) -> PortfolioEvaluation:
    """Recompute current and proposed account effects from immutable inputs and unique legs.

    This is suitable for independent validation after solver rounding: it has no parameters for
    solver-reported totals, and every leg, sale allocation, cash movement, and sleeve value is
    recomputed from the frozen financial inputs. `allow_unassigned_current_positions` is only for
    empty-basket display; proposed baskets stay strict.

    `estimated_fee_per_order_usd` is charged once per nonempty consolidated leg. SELL fees are
    allocated by sold shares with a deterministic final-lot residual; BUY fees are reflected in cash
    only. `sell_proceeds_usd` remains gross.
    """
    if (
        not isinstance(estimated_fee_per_order_usd, Decimal)
        or not estimated_fee_per_order_usd.is_finite()
        or estimated_fee_per_order_usd < 0
    ):
        raise _invalid(
            "invalid_estimated_fee",
            "Estimated fee per order must be a finite nonnegative Decimal",
        )
    policy = inputs.policy.allocation
    legs = _normalized_legs(proposed_legs)
    position_mark_source = inputs.uses_implied_position_marks or inputs.uses_etrade_planning_marks
    leg_prices_exact: dict[str, Fraction] = {}
    for leg in legs:
        if position_mark_source:
            price = planning_mark_fraction_from_inputs(inputs, leg.ticker)
            if price is None:
                raise _invalid(
                    "position_mark_unavailable", f"No usable position mark for {leg.ticker}"
                )
        else:
            price = Fraction(leg.estimated_unit_price_usd)
        leg_prices_exact[leg.leg_id] = price
    if allow_unassigned_current_positions and legs:
        raise _invalid(
            "unassigned_current_only",
            "Unassigned current holdings may be omitted from sleeve totals only for an empty-basket display",
        )
    cash_usd = inputs.account.cash_usd
    settled_buying_power_usd = inputs.account.settled_buying_power_usd
    if (
        not cash_usd.is_finite()
        or not settled_buying_power_usd.is_finite()
        or cash_usd < 0
        or settled_buying_power_usd < 0
    ):
        raise _invalid(
            "invalid_account_balance",
            "Account cash and settled buying power must be finite and nonnegative",
        )
    positions_by_ticker: dict[str, PositionInput] = {}
    position_assignments: dict[str, SleeveAssignment | None] = {}
    for position in inputs.positions:
        ticker = position.ticker.strip().upper()
        if ticker in positions_by_ticker:
            raise _invalid(
                "duplicate_position", f"Current position {ticker} appears more than once"
            )
        if (
            not position.shares.is_finite()
            or position.shares <= 0
            or not position.market_value_usd.is_finite()
            or position.market_value_usd < 0
        ):
            raise _invalid(
                "invalid_position", f"Current position {ticker} has invalid shares or market value"
            )
        if position.assignment is None:
            if not allow_unassigned_current_positions:
                raise _invalid(
                    "unassigned_holding", f"Held security {ticker} has no policy sleeve assignment"
                )
        else:
            _assignment_sleeve_key(policy, position.assignment, ticker)
        positions_by_ticker[ticker] = position
        position_assignments[ticker] = position.assignment

    lots_by_id: dict[str, LotInput] = {}
    for lot in inputs.lots:
        if not lot.broker_lot_id or lot.broker_lot_id in lots_by_id:
            raise _invalid(
                "duplicate_or_empty_lot_id", "Broker lot IDs must be nonempty and unique"
            )
        if not lot.shares.is_finite() or lot.shares <= 0:
            raise _invalid(
                "invalid_lot_balance",
                f"Broker lot {lot.broker_lot_id} has invalid remaining shares",
            )
        lots_by_id[lot.broker_lot_id] = lot
    lot_shares_by_ticker: dict[str, Decimal] = {}
    for lot in lots_by_id.values():
        ticker = lot.ticker.strip().upper()
        position = positions_by_ticker.get(ticker)
        if position is None:
            raise _invalid(
                "orphan_lot", f"Broker lot {lot.broker_lot_id} has no current {ticker} position"
            )
        if (
            not lot.adjusted_unit_basis_usd.is_finite()
            or lot.adjusted_unit_basis_usd < 0
            or not valid_authoritative_lot_total(lot.broker_total_cost_usd)
        ):
            raise _invalid(
                "invalid_lot_basis", f"Broker lot {lot.broker_lot_id} has an invalid basis"
            )
        lot_shares_by_ticker[ticker] = exact_sum(
            (lot_shares_by_ticker.get(ticker, Decimal(0)), lot.shares)
        )
    for ticker, lot_shares in lot_shares_by_ticker.items():
        if lot_shares > positions_by_ticker[ticker].shares:
            raise _invalid(
                "lot_shares_exceed_position",
                f"Broker lots exceed current position shares for {ticker}",
            )

    lot_allocations: dict[str, tuple[ConsolidatedLeg, LotAllocation]] = {}
    sell_fee_by_lot_id: dict[str, Decimal] = {}
    sold_by_ticker: dict[str, Decimal] = {}
    bought_assignment: dict[str, SleeveAssignment] = {}
    for leg in legs:
        ticker = leg.ticker.strip().upper()
        if leg.side == "SELL":
            position = positions_by_ticker.get(ticker)
            if position is None:
                raise _invalid(
                    "sell_without_position",
                    f"SELL leg {leg.leg_id} has no current {ticker} position",
                )
            if not leg.selected_lots:
                raise _invalid(
                    "sell_without_lots",
                    f"SELL leg {leg.leg_id} requires explicit broker-lot allocations",
                )
            lot_share_sum: list[Decimal] = []
            for allocation in leg.selected_lots:
                lot = lots_by_id.get(allocation.broker_lot_id)
                if lot is None or lot.ticker.strip().upper() != ticker:
                    raise _invalid(
                        "unknown_or_mismatched_lot",
                        f"SELL leg {leg.leg_id} references an unknown or different-ticker broker lot",
                    )
                if not allocation.shares.is_finite() or allocation.shares <= 0:
                    raise _invalid(
                        "invalid_lot_allocation",
                        f"SELL leg {leg.leg_id} lot shares must be positive",
                    )
                if allocation.shares > lot.shares:
                    raise _invalid(
                        "lot_oversell",
                        f"SELL leg {leg.leg_id} exceeds remaining shares for {allocation.broker_lot_id}",
                    )
                if allocation.broker_lot_id in lot_allocations:
                    raise _invalid(
                        "duplicate_lot_allocation",
                        f"Broker lot {allocation.broker_lot_id} is sold twice",
                    )
                lot_allocations[allocation.broker_lot_id] = (leg, allocation)
                lot_share_sum.append(allocation.shares)
            if exact_sum(lot_share_sum) != leg.shares:
                raise _invalid(
                    "sell_lot_total_mismatch",
                    f"SELL leg {leg.leg_id} shares do not equal its lot allocations",
                )
            sell_fee_by_lot_id.update(
                _allocate_order_fee(estimated_fee_per_order_usd, leg.selected_lots)
            )
            sold_by_ticker[ticker] = leg.shares
            if leg.shares > position.shares:
                raise _invalid(
                    "position_oversell", f"SELL leg {leg.leg_id} exceeds current position shares"
                )
        else:
            security = inputs.security_for(ticker)
            if security is None:
                raise _invalid(
                    "unknown_buy_security",
                    f"BUY leg {leg.leg_id} references unknown security {ticker}",
                )
            resolution = resolve_holding(policy, security.identity)
            if resolution.assignment is None:
                raise _invalid(
                    "unassigned_buy_security",
                    f"BUY security {ticker} has no valid policy assignment ({resolution.reason})",
                )
            existing = positions_by_ticker.get(ticker)
            if existing is not None and existing.assignment != resolution.assignment:
                raise _invalid(
                    "buy_assignment_mismatch",
                    f"BUY security {ticker} differs from its current assignment",
                )
            bought_assignment[ticker] = resolution.assignment

    cash_exact = Fraction(cash_usd)
    fee_exact = Fraction(estimated_fee_per_order_usd)
    leg_by_id = {leg.leg_id: leg for leg in legs}
    for leg in sorted(legs, key=lambda item: (item.sequence, item.leg_id)):
        notional_exact = Fraction(leg.shares) * leg_prices_exact[leg.leg_id]
        if leg.side == "SELL":
            cash_exact += notional_exact - fee_exact
        else:
            cash_exact -= notional_exact + fee_exact
        if cash_exact < 0:
            raise _invalid(
                "insufficient_cash",
                f"{leg.side} leg {leg.leg_id} would make cash negative",
            )
        for dependency_id in leg.depends_on_leg_ids:
            if leg_by_id[dependency_id].sequence >= leg.sequence:
                raise _invalid(
                    "funding_dependency_not_prior",
                    f"Funding SELL {dependency_id} must precede {leg.leg_id}",
                )
    cash = fraction_to_decimal(cash_exact)
    current_positions: dict[str, PositionBalance] = {}
    for ticker, position in positions_by_ticker.items():
        market_value = position_market_value(inputs, position)
        if market_value is None:
            raise _invalid("position_mark_unavailable", f"No usable market quote for {ticker}")
        current_positions[ticker] = PositionBalance(
            position.ticker,
            position.asset_type,
            position.shares,
            market_value,
            position_assignments[ticker],
        )
    current_positions_exact = {
        ticker: Fraction(position.market_value_usd)
        for ticker, position in current_positions.items()
    }
    proposed_positions_exact = dict(current_positions_exact)
    proposed_assignments = dict(position_assignments)
    current_lots = {
        lot_id: LotBalance(lot.ticker, lot_id, lot.shares) for lot_id, lot in lots_by_id.items()
    }
    proposed_positions = dict(current_positions)
    proposed_lots = dict(current_lots)
    position_effects: list[PositionEffect] = []
    lot_effects: list[LotEffect] = []
    realized_st: list[Decimal] = []
    realized_lt: list[Decimal] = []
    realized_st_exact: list[Fraction] = []
    realized_lt_exact: list[Fraction] = []

    for ticker, shares_sold in sold_by_ticker.items():
        before = current_positions[ticker]
        shares_after = exact_difference(before.shares, shares_sold)
        exact_value_reduction = (
            Fraction(before.market_value_usd) * Fraction(shares_sold) / Fraction(before.shares)
        )
        exact_value_after = proposed_positions_exact[ticker] - exact_value_reduction
        if shares_after == 0:
            proposed_positions_exact.pop(ticker, None)
        else:
            proposed_positions_exact[ticker] = exact_value_after
        value_reduction = _proportional_amount(before.market_value_usd, shares_sold, before.shares)
        value_after = exact_difference(before.market_value_usd, value_reduction)
        if value_after < 0:
            raise _invalid(
                "negative_position_value", f"SELL leg leaves {ticker} with a negative market value"
            )
        if shares_after == 0:
            proposed_positions.pop(ticker, None)
            value_after = Decimal(0)
        else:
            proposed_positions[ticker] = PositionBalance(
                before.ticker, before.asset_type, shares_after, value_after, before.assignment
            )
        position_effects.append(
            PositionEffect(
                ticker,
                before.shares,
                shares_after,
                before.market_value_usd,
                value_after,
                shares_after == 0,
            )
        )

    for leg in legs:
        if leg.side != "BUY":
            continue
        ticker = leg.ticker.strip().upper()
        notional = exact_product(leg.shares, leg.estimated_unit_price_usd)
        proposed_positions_exact[ticker] = (
            proposed_positions_exact.get(ticker, Fraction(0))
            + Fraction(leg.shares) * leg_prices_exact[leg.leg_id]
        )
        proposed_assignments[ticker] = bought_assignment[ticker]
        before = proposed_positions.get(ticker)
        if before is None:
            security = inputs.security_for(ticker)
            assert security is not None
            proposed_positions[ticker] = PositionBalance(
                security.identity.ticker,
                security.identity.asset_type,
                leg.shares,
                notional,
                bought_assignment[ticker],
            )
        else:
            proposed_positions[ticker] = PositionBalance(
                before.ticker,
                before.asset_type,
                exact_sum((before.shares, leg.shares)),
                exact_sum((before.market_value_usd, notional)),
                before.assignment,
            )

    for lot_id, (leg, allocation) in lot_allocations.items():
        lot = lots_by_id[lot_id]
        shares_after = exact_difference(lot.shares, allocation.shares)
        realized_exact = lot_realized_pl_fraction(
            lot, allocation.shares, leg_prices_exact[leg.leg_id], sell_fee_by_lot_id[lot_id]
        )
        realized = fraction_to_decimal(realized_exact)
        term = cast(
            Literal["ST", "LT"],
            classify_holding_period(lot.acquired_date, inputs.proposed_trade_date),
        )
        (realized_st if term == "ST" else realized_lt).append(realized)

        (realized_st_exact if term == "ST" else realized_lt_exact).append(realized_exact)
        if shares_after == 0:
            proposed_lots.pop(lot_id, None)
        else:
            proposed_lots[lot_id] = LotBalance(lot.ticker, lot_id, shares_after)
        lot_effects.append(
            LotEffect(
                lot.ticker,
                lot_id,
                lot.shares,
                allocation.shares,
                shares_after,
                realized,
                term,
                shares_after == 0,
                realized_pl_exact_usd=realized_exact,
            )
        )

    effect_tickers = {effect.ticker for effect in position_effects}
    for ticker, before in current_positions.items():
        after = proposed_positions.get(ticker)
        if (
            after is not None
            and ticker not in effect_tickers
            and (before.shares != after.shares or before.market_value_usd != after.market_value_usd)
        ):
            position_effects.append(
                PositionEffect(
                    ticker,
                    before.shares,
                    after.shares,
                    before.market_value_usd,
                    after.market_value_usd,
                    False,
                )
            )
    for ticker, after in proposed_positions.items():
        if ticker not in current_positions:
            position_effects.append(
                PositionEffect(
                    ticker, Decimal(0), after.shares, Decimal(0), after.market_value_usd, False
                )
            )
    current = _snapshot(policy, current_positions, current_lots, cash_usd)
    current_exact = _exact_snapshot(
        policy, current_positions_exact, position_assignments, Fraction(cash_usd)
    )
    proposed_exact = _exact_snapshot(
        policy, proposed_positions_exact, proposed_assignments, cash_exact
    )
    proposed = _snapshot(policy, proposed_positions, proposed_lots, cash)
    target = _allocation_target(policy)
    transition = _transition_evaluation(
        inputs,
        current_exact,
        proposed_exact,
        current_positions_exact,
        proposed_positions_exact,
        legs,
    )
    realized_st_exact_usd = sum(realized_st_exact, Fraction(0))
    realized_lt_exact_usd = sum(realized_lt_exact, Fraction(0))
    realized_st_usd = exact_sum(realized_st)
    realized_lt_usd = exact_sum(realized_lt)
    if Fraction(realized_st_usd) != realized_st_exact_usd:
        realized_st_usd = fraction_to_decimal(realized_st_exact_usd)
    if Fraction(realized_lt_usd) != realized_lt_exact_usd:
        realized_lt_usd = fraction_to_decimal(realized_lt_exact_usd)
    return PortfolioEvaluation(
        current=current,
        proposed=proposed,
        current_exact=current_exact,
        proposed_exact=proposed_exact,
        allocation=AllocationEvaluation(current, proposed, target),
        transition=transition,
        position_effects=tuple(sorted(position_effects, key=lambda item: item.ticker)),
        lot_effects=tuple(sorted(lot_effects, key=lambda item: (item.ticker, item.broker_lot_id))),
        position_count_before=len(current_positions),
        position_count_after=len(proposed_positions),
        lot_count_before=len(current_lots),
        lot_count_after=len(proposed_lots),
        selected_lots_count=len(lot_allocations),
        sell_proceeds_usd=fraction_to_decimal(
            sum(
                (
                    Fraction(leg.shares) * leg_prices_exact[leg.leg_id]
                    for leg in legs
                    if leg.side == "SELL"
                ),
                Fraction(0),
            )
        ),
        realized_st_usd=realized_st_usd,
        realized_lt_usd=realized_lt_usd,
        realized_st_exact_usd=realized_st_exact_usd,
        realized_lt_exact_usd=realized_lt_exact_usd,
    )
