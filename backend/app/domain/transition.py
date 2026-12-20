"""Immutable opening facts and exact provisional amounts, never broker actuals."""

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Annotated, ClassVar

from pydantic import ConfigDict, Field

ORDINARY_DEDUCTION_USD = Decimal(3000)
RETAINED_LOSS_DISCOUNT = Decimal("0.50")

LOCKED_POLICY_FIELDS = (
    "short_term_tax_rate",
    "long_term_tax_rate",
    "st_loss_carryforward_usd",
    "lt_loss_carryforward_usd",
    "ytd_realized_st_usd",
    "ytd_realized_lt_usd",
    "target_retained_net_loss_usd",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class OpeningTaxFacts:
    __pydantic_config__: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    short_term_tax_rate: Decimal | None
    long_term_tax_rate: Decimal | None
    st_loss_carryforward_usd: Decimal
    lt_loss_carryforward_usd: Decimal
    ytd_realized_st_usd: Decimal
    ytd_realized_lt_usd: Decimal
    target_retained_net_loss_usd: Decimal
    ordinary_deduction_usd: Decimal
    retained_loss_discount: Decimal


@dataclass(frozen=True, slots=True, kw_only=True)
class TransitionOpening:
    __pydantic_config__: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    tax: OpeningTaxFacts
    gain_budget_usd: Decimal | None
    max_incremental_tax_cost_usd: Decimal | None
    source_generation: int
    direct_stock_value_usd: Decimal | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ProvisionalTotals:
    __pydantic_config__: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    gross_gain_usd: Annotated[Fraction, Field(ge=0)]
    realized_st_usd: Fraction
    realized_lt_usd: Fraction


ZERO_PROVISIONAL_TOTALS = ProvisionalTotals(
    gross_gain_usd=Fraction(0), realized_st_usd=Fraction(0), realized_lt_usd=Fraction(0)
)


@dataclass(frozen=True, slots=True, kw_only=True)
class TransitionBudget:
    __pydantic_config__: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    transition_id: str
    tax_year: int
    opening: TransitionOpening
    counted: ProvisionalTotals

    def remaining_gain_budget(self, current: Decimal | None) -> Fraction | None:
        cap = tighter_cap(self.opening.gain_budget_usd, current)
        return (
            max(Fraction(0), Fraction(cap) - self.counted.gross_gain_usd)
            if cap is not None
            else None
        )


def tighter_cap(opening: Decimal | None, current: Decimal | None) -> Decimal | None:
    if opening is None:
        return current
    if current is None:
        return opening
    return min(opening, current)
