from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Literal

from app.domain.decimal_math import (
    exact_difference,
    exact_product,
    exact_sum,
    fraction_to_decimal,
)
from app.domain.financial_inputs import PolicySettings

_ZERO = Decimal(0)
_ONE = Decimal(1)
_DEFAULT_RETAINED_LOSS = Decimal(3000)
_DEFAULT_ORDINARY_DEDUCTION = Decimal(3000)
_DEFAULT_CARRYFORWARD_DISCOUNT = Decimal("0.50")


def _finite_decimal(value: object, name: str) -> Decimal:
    if not isinstance(value, Decimal):
        raise TypeError(f"{name} must be a Decimal")
    if not value.is_finite():
        raise ValueError(f"{name} must be finite")
    return value


def _exact_amount_fraction(value: Decimal | Fraction, name: str) -> Fraction:
    if isinstance(value, Decimal):
        return Fraction(_finite_decimal(value, name))
    if isinstance(value, Fraction):
        return value
    raise TypeError(f"{name} must be a Decimal or Fraction")


def _affine_value(
    st_coefficient: Decimal,
    lt_coefficient: Decimal,
    constant: Decimal,
    short_term_net_usd: Decimal,
    long_term_net_usd: Decimal,
) -> Decimal:
    return exact_sum(
        (
            exact_product(st_coefficient, short_term_net_usd),
            exact_product(lt_coefficient, long_term_net_usd),
            constant,
        )
    )


@dataclass(frozen=True, slots=True)
class TaxProfile:
    """Immutable, validated tax assumptions and pre-trade realized tax positions."""

    short_term_tax_rate: Decimal | None = None
    long_term_tax_rate: Decimal | None = None
    st_loss_carryforward_usd: Decimal = _ZERO
    lt_loss_carryforward_usd: Decimal = _ZERO
    ytd_realized_st_usd: Decimal = _ZERO
    ytd_realized_lt_usd: Decimal = _ZERO
    target_retained_net_loss_usd: Decimal = _DEFAULT_RETAINED_LOSS

    def __post_init__(self) -> None:
        for name, rate in (
            ("short_term_tax_rate", self.short_term_tax_rate),
            ("long_term_tax_rate", self.long_term_tax_rate),
        ):
            if rate is not None:
                _finite_decimal(rate, name)
                if not _ZERO <= rate <= _ONE:
                    raise ValueError(f"{name} must be between 0 and 1")
        if (
            self.short_term_tax_rate is not None
            and self.long_term_tax_rate is not None
            and self.short_term_tax_rate < self.long_term_tax_rate
        ):
            raise ValueError("short_term_tax_rate must be at least long_term_tax_rate")

        for name, value in (
            ("st_loss_carryforward_usd", self.st_loss_carryforward_usd),
            ("lt_loss_carryforward_usd", self.lt_loss_carryforward_usd),
            ("ytd_realized_st_usd", self.ytd_realized_st_usd),
            ("ytd_realized_lt_usd", self.ytd_realized_lt_usd),
            ("target_retained_net_loss_usd", self.target_retained_net_loss_usd),
        ):
            _finite_decimal(value, name)

        if self.st_loss_carryforward_usd < 0 or self.lt_loss_carryforward_usd < 0:
            raise ValueError("loss carryforwards cannot be negative")
        if self.target_retained_net_loss_usd < 0:
            raise ValueError("target_retained_net_loss_usd cannot be negative")

    @classmethod
    def from_policy_settings(cls, settings: PolicySettings) -> TaxProfile:
        """Build a tax profile from immutable policy settings, applying documented defaults."""
        return cls(
            short_term_tax_rate=settings.short_term_tax_rate,
            long_term_tax_rate=settings.long_term_tax_rate,
            st_loss_carryforward_usd=settings.st_loss_carryforward_usd,
            lt_loss_carryforward_usd=settings.lt_loss_carryforward_usd,
            ytd_realized_st_usd=settings.ytd_realized_st_usd,
            ytd_realized_lt_usd=settings.ytd_realized_lt_usd,
            target_retained_net_loss_usd=settings.target_retained_net_loss_usd,
        )

    @property
    def tax_rates_complete(self) -> bool:
        return self.short_term_tax_rate is not None and self.long_term_tax_rate is not None

    @property
    def baseline_st_net_usd(self) -> Decimal:
        return exact_difference(self.ytd_realized_st_usd, self.st_loss_carryforward_usd)

    @property
    def baseline_lt_net_usd(self) -> Decimal:
        return exact_difference(self.ytd_realized_lt_usd, self.lt_loss_carryforward_usd)

    @property
    def carryforward_tax_rate(self) -> Decimal | None:
        if self.long_term_tax_rate is None:
            return None
        return exact_product(_DEFAULT_CARRYFORWARD_DISCOUNT, self.long_term_tax_rate)


@dataclass(frozen=True, slots=True)
class TaxEvaluation:
    """Exact realized deltas and, when rates are complete, their incremental tax value."""

    realized_st_usd: Decimal
    realized_lt_usd: Decimal
    baseline_st_net_usd: Decimal
    baseline_lt_net_usd: Decimal
    post_trade_st_net_usd: Decimal
    post_trade_lt_net_usd: Decimal
    baseline_tax_usd: Decimal | None
    post_trade_tax_usd: Decimal | None
    incremental_tax_cost_usd: Decimal | None
    estimated_tax_benefit_usd: Decimal | None
    status: Literal["tax_profile_complete", "tax_profile_incomplete"]

    realized_st_exact_usd: Fraction | None = None
    realized_lt_exact_usd: Fraction | None = None
    incremental_tax_cost_exact_usd: Fraction | None = None


def marginal_harvest_value(
    profile: TaxProfile, basket: TaxEvaluation, harvest_st: Fraction, harvest_lt: Fraction
) -> Fraction | None:
    """Tax saved by this sale bundle, not the value of a feasible alternative basket."""
    cost = basket.incremental_tax_cost_exact_usd
    if cost is None or basket.realized_st_exact_usd is None or basket.realized_lt_exact_usd is None:
        return None
    without = evaluate_tax(
        profile,
        basket.realized_st_exact_usd - harvest_st,
        basket.realized_lt_exact_usd - harvest_lt,
    ).incremental_tax_cost_exact_usd
    return None if without is None else without - cost


def tax_value(
    profile: TaxProfile,
    short_term_net_usd: Decimal,
    long_term_net_usd: Decimal,
) -> Decimal | None:
    """Return the exact configured T(S, L), or None when either marginal rate is absent."""
    short_term_net_usd = _finite_decimal(short_term_net_usd, "short_term_net_usd")
    long_term_net_usd = _finite_decimal(long_term_net_usd, "long_term_net_usd")
    if not profile.tax_rates_complete:
        return None

    st_rate = profile.short_term_tax_rate
    lt_rate = profile.long_term_tax_rate
    cf_rate = profile.carryforward_tax_rate
    assert st_rate is not None
    assert lt_rate is not None
    assert cf_rate is not None

    if short_term_net_usd >= 0 and long_term_net_usd >= 0:
        return exact_sum(
            (
                exact_product(st_rate, short_term_net_usd),
                exact_product(lt_rate, long_term_net_usd),
            )
        )

    net_capital = exact_sum((short_term_net_usd, long_term_net_usd))
    if net_capital >= 0:
        if short_term_net_usd > 0 and long_term_net_usd < 0:
            return exact_product(st_rate, net_capital)
        if long_term_net_usd > 0 and short_term_net_usd < 0:
            return exact_product(lt_rate, net_capital)
        # The only remaining net-gain boundary is a zero bucket, where both formulations agree.
        return exact_sum(
            (
                exact_product(st_rate, short_term_net_usd),
                exact_product(lt_rate, long_term_net_usd),
            )
        )

    net_loss = net_capital.copy_negate()
    ordinary_loss = min(net_loss, _DEFAULT_ORDINARY_DEDUCTION)
    retained_loss = min(net_loss, profile.target_retained_net_loss_usd)
    carryforward_loss = max(_ZERO, exact_difference(retained_loss, ordinary_loss))
    tax_credit = exact_sum(
        (
            exact_product(st_rate, ordinary_loss),
            exact_product(cf_rate, carryforward_loss),
        )
    )
    return tax_credit.copy_negate()


def _tax_value_fraction(
    profile: TaxProfile, short_term_net_usd: Fraction, long_term_net_usd: Fraction
) -> Fraction | None:
    if not profile.tax_rates_complete:
        return None
    st_rate_value = profile.short_term_tax_rate
    lt_rate_value = profile.long_term_tax_rate
    carryforward_rate_value = profile.carryforward_tax_rate
    assert st_rate_value is not None
    assert lt_rate_value is not None
    assert carryforward_rate_value is not None
    st_rate = Fraction(st_rate_value)
    lt_rate = Fraction(lt_rate_value)
    carryforward_rate = Fraction(carryforward_rate_value)
    if short_term_net_usd >= 0 and long_term_net_usd >= 0:
        return st_rate * short_term_net_usd + lt_rate * long_term_net_usd
    net_capital = short_term_net_usd + long_term_net_usd
    if net_capital >= 0:
        if short_term_net_usd > 0 and long_term_net_usd < 0:
            return st_rate * net_capital
        if long_term_net_usd > 0 and short_term_net_usd < 0:
            return lt_rate * net_capital
        return st_rate * short_term_net_usd + lt_rate * long_term_net_usd
    net_loss = -net_capital
    ordinary_loss = min(net_loss, Fraction(_DEFAULT_ORDINARY_DEDUCTION))
    retained_loss = min(net_loss, Fraction(profile.target_retained_net_loss_usd))
    carryforward_loss = max(Fraction(0), retained_loss - ordinary_loss)
    return -(st_rate * ordinary_loss + carryforward_rate * carryforward_loss)


def evaluate_tax(
    profile: TaxProfile,
    realized_st_usd: Decimal | Fraction,
    realized_lt_usd: Decimal | Fraction,
) -> TaxEvaluation:
    """Evaluate realized deltas exactly; nonterminating reports are fixed half-even decimals."""
    realized_st_exact = _exact_amount_fraction(realized_st_usd, "realized_st_usd")
    realized_lt_exact = _exact_amount_fraction(realized_lt_usd, "realized_lt_usd")
    reported_st = (
        realized_st_usd
        if isinstance(realized_st_usd, Decimal)
        else fraction_to_decimal(realized_st_exact)
    )
    reported_lt = (
        realized_lt_usd
        if isinstance(realized_lt_usd, Decimal)
        else fraction_to_decimal(realized_lt_exact)
    )
    if Fraction(reported_st) == realized_st_exact and Fraction(reported_lt) == realized_lt_exact:
        baseline_st = profile.baseline_st_net_usd
        baseline_lt = profile.baseline_lt_net_usd
        post_st = exact_sum((baseline_st, reported_st))
        post_lt = exact_sum((baseline_lt, reported_lt))
        baseline_tax = tax_value(profile, baseline_st, baseline_lt)
        post_tax = tax_value(profile, post_st, post_lt)
        incremental_cost = (
            exact_difference(post_tax, baseline_tax)
            if baseline_tax is not None and post_tax is not None
            else None
        )
        benefit = incremental_cost.copy_negate() if incremental_cost is not None else None
        return TaxEvaluation(
            realized_st_usd=reported_st,
            realized_lt_usd=reported_lt,
            baseline_st_net_usd=baseline_st,
            baseline_lt_net_usd=baseline_lt,
            post_trade_st_net_usd=post_st,
            post_trade_lt_net_usd=post_lt,
            baseline_tax_usd=baseline_tax,
            post_trade_tax_usd=post_tax,
            incremental_tax_cost_usd=incremental_cost,
            estimated_tax_benefit_usd=benefit,
            status="tax_profile_complete"
            if profile.tax_rates_complete
            else "tax_profile_incomplete",
            realized_st_exact_usd=realized_st_exact,
            realized_lt_exact_usd=realized_lt_exact,
            incremental_tax_cost_exact_usd=(
                Fraction(incremental_cost) if incremental_cost is not None else None
            ),
        )

    baseline_st = profile.baseline_st_net_usd
    baseline_lt = profile.baseline_lt_net_usd
    baseline_tax = tax_value(profile, baseline_st, baseline_lt)
    post_st_exact = Fraction(baseline_st) + realized_st_exact
    post_lt_exact = Fraction(baseline_lt) + realized_lt_exact
    baseline_tax_exact = Fraction(baseline_tax) if baseline_tax is not None else None
    post_tax_exact = _tax_value_fraction(profile, post_st_exact, post_lt_exact)
    incremental_exact = (
        post_tax_exact - baseline_tax_exact
        if post_tax_exact is not None and baseline_tax_exact is not None
        else None
    )
    benefit_exact = -incremental_exact if incremental_exact is not None else None
    return TaxEvaluation(
        realized_st_usd=reported_st,
        realized_lt_usd=reported_lt,
        baseline_st_net_usd=baseline_st,
        baseline_lt_net_usd=baseline_lt,
        post_trade_st_net_usd=fraction_to_decimal(post_st_exact),
        post_trade_lt_net_usd=fraction_to_decimal(post_lt_exact),
        baseline_tax_usd=baseline_tax,
        post_trade_tax_usd=(
            fraction_to_decimal(post_tax_exact) if post_tax_exact is not None else None
        ),
        incremental_tax_cost_usd=(
            fraction_to_decimal(incremental_exact) if incremental_exact is not None else None
        ),
        estimated_tax_benefit_usd=(
            fraction_to_decimal(benefit_exact) if benefit_exact is not None else None
        ),
        status="tax_profile_complete" if profile.tax_rates_complete else "tax_profile_incomplete",
        realized_st_exact_usd=realized_st_exact,
        realized_lt_exact_usd=realized_lt_exact,
        incremental_tax_cost_exact_usd=incremental_exact,
    )


@dataclass(frozen=True, slots=True)
class LinearInequality:
    """A closed linear half-plane: a*S + b*L <= bound."""

    short_term_coefficient: Decimal
    long_term_coefficient: Decimal
    upper_bound_usd: Decimal

    def __post_init__(self) -> None:
        _finite_decimal(self.short_term_coefficient, "short_term_coefficient")
        _finite_decimal(self.long_term_coefficient, "long_term_coefficient")
        _finite_decimal(self.upper_bound_usd, "upper_bound_usd")

    def contains(self, short_term_net_usd: Decimal, long_term_net_usd: Decimal) -> bool:
        short_term_net_usd = _finite_decimal(short_term_net_usd, "short_term_net_usd")
        long_term_net_usd = _finite_decimal(long_term_net_usd, "long_term_net_usd")
        left = exact_sum(
            (
                exact_product(self.short_term_coefficient, short_term_net_usd),
                exact_product(self.long_term_coefficient, long_term_net_usd),
            )
        )
        return left <= self.upper_bound_usd


@dataclass(frozen=True, slots=True)
class TaxAffineRegion:
    """Closed region and affine T(S, L) coefficients, suitable for a convex subproblem."""

    name: str
    short_term_coefficient: Decimal
    long_term_coefficient: Decimal
    constant_usd: Decimal
    inequalities: tuple[LinearInequality, ...]

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("tax region name cannot be empty")
        _finite_decimal(self.short_term_coefficient, "short_term_coefficient")
        _finite_decimal(self.long_term_coefficient, "long_term_coefficient")
        _finite_decimal(self.constant_usd, "constant_usd")
        if not all(isinstance(item, LinearInequality) for item in self.inequalities):
            raise TypeError("tax region inequalities must be LinearInequality values")

    def value(self, short_term_net_usd: Decimal, long_term_net_usd: Decimal) -> Decimal:
        short_term_net_usd = _finite_decimal(short_term_net_usd, "short_term_net_usd")
        long_term_net_usd = _finite_decimal(long_term_net_usd, "long_term_net_usd")
        return _affine_value(
            self.short_term_coefficient,
            self.long_term_coefficient,
            self.constant_usd,
            short_term_net_usd,
            long_term_net_usd,
        )

    def contains(self, short_term_net_usd: Decimal, long_term_net_usd: Decimal) -> bool:
        short_term_net_usd = _finite_decimal(short_term_net_usd, "short_term_net_usd")
        long_term_net_usd = _finite_decimal(long_term_net_usd, "long_term_net_usd")
        return all(
            constraint.contains(short_term_net_usd, long_term_net_usd)
            for constraint in self.inequalities
        )


def _inequality(
    short_term_coefficient: Decimal,
    long_term_coefficient: Decimal,
    upper_bound_usd: Decimal,
) -> LinearInequality:
    return LinearInequality(short_term_coefficient, long_term_coefficient, upper_bound_usd)


def _loss_region_affine(
    profile: TaxProfile, lower_loss: Decimal, upper_loss: Decimal | None
) -> tuple[Decimal, Decimal]:
    """Return the shared S/L coefficient and constant on a loss-magnitude interval."""
    if upper_loss is None:
        sample = exact_sum((lower_loss, _ONE))
    else:
        sample = exact_product(exact_sum((lower_loss, upper_loss)), Decimal("0.5"))

    deduction = _DEFAULT_ORDINARY_DEDUCTION
    retained = profile.target_retained_net_loss_usd
    ordinary_slope, ordinary_intercept = (1, _ZERO) if sample < deduction else (0, deduction)
    capped_slope, capped_intercept = (1, _ZERO) if sample < retained else (0, retained)
    carry_slope = capped_slope - ordinary_slope
    carry_intercept = exact_difference(capped_intercept, ordinary_intercept)
    carry_at_sample = exact_sum((exact_product(Decimal(carry_slope), sample), carry_intercept))
    if carry_at_sample <= 0:
        carry_slope, carry_intercept = 0, _ZERO

    st_rate = profile.short_term_tax_rate
    lt_rate = profile.long_term_tax_rate
    assert st_rate is not None
    assert lt_rate is not None
    cf_rate = profile.carryforward_tax_rate
    assert cf_rate is not None
    magnitude_slope = exact_sum(
        (
            exact_product(st_rate, Decimal(ordinary_slope)),
            exact_product(cf_rate, Decimal(carry_slope)),
        )
    )
    magnitude_intercept = exact_sum(
        (
            exact_product(st_rate, ordinary_intercept),
            exact_product(cf_rate, carry_intercept),
        )
    )
    # N = -(S+L); T = -tax_credit(N) = slope*(S+L) - intercept.
    return magnitude_slope, magnitude_intercept.copy_negate()


def enumerate_tax_regions(profile: TaxProfile) -> tuple[TaxAffineRegion, ...] | None:
    """Enumerate closed affine regions covering the (S, L) plane.

    Adjacent regions deliberately share boundary points. Their affine formulas agree there,
    including zero net gain/loss and ordinary-deduction/retained-loss breakpoints.
    """
    if not profile.tax_rates_complete:
        return None

    st_rate = profile.short_term_tax_rate
    lt_rate = profile.long_term_tax_rate
    assert st_rate is not None
    assert lt_rate is not None
    regions: list[TaxAffineRegion] = [
        TaxAffineRegion(
            "both_buckets_nonnegative",
            st_rate,
            lt_rate,
            _ZERO,
            (
                _inequality(_ONE.copy_negate(), _ZERO, _ZERO),
                _inequality(_ZERO, _ONE.copy_negate(), _ZERO),
            ),
        ),
        TaxAffineRegion(
            "short_term_gain_offsets_long_term_loss",
            st_rate,
            st_rate,
            _ZERO,
            (
                _inequality(_ONE.copy_negate(), _ZERO, _ZERO),
                _inequality(_ZERO, _ONE, _ZERO),
                _inequality(_ONE.copy_negate(), _ONE.copy_negate(), _ZERO),
            ),
        ),
        TaxAffineRegion(
            "long_term_gain_offsets_short_term_loss",
            lt_rate,
            lt_rate,
            _ZERO,
            (
                _inequality(_ONE, _ZERO, _ZERO),
                _inequality(_ZERO, _ONE.copy_negate(), _ZERO),
                _inequality(_ONE.copy_negate(), _ONE.copy_negate(), _ZERO),
            ),
        ),
    ]

    breakpoints = sorted(
        {
            value
            for value in (
                _ZERO,
                _DEFAULT_ORDINARY_DEDUCTION,
                profile.target_retained_net_loss_usd,
            )
            if value >= 0
        }
    )
    for index, lower in enumerate(breakpoints):
        upper = breakpoints[index + 1] if index + 1 < len(breakpoints) else None
        slope, constant = _loss_region_affine(profile, lower, upper)
        constraints: list[LinearInequality] = [
            # N >= lower  <=>  S + L <= -lower.
            _inequality(_ONE, _ONE, lower.copy_negate())
        ]
        if upper is not None:
            # N <= upper  <=>  -(S + L) <= upper.
            constraints.append(_inequality(_ONE.copy_negate(), _ONE.copy_negate(), upper))
        regions.append(
            TaxAffineRegion(f"net_loss_{index}", slope, slope, constant, tuple(constraints))
        )
    return tuple(regions)


def matching_tax_regions(
    regions: Iterable[TaxAffineRegion],
    short_term_net_usd: Decimal,
    long_term_net_usd: Decimal,
) -> tuple[TaxAffineRegion, ...]:
    """Return every closed region containing the point (usually one, boundaries may overlap)."""
    short_term_net_usd = _finite_decimal(short_term_net_usd, "short_term_net_usd")
    long_term_net_usd = _finite_decimal(long_term_net_usd, "long_term_net_usd")
    return tuple(
        region for region in regions if region.contains(short_term_net_usd, long_term_net_usd)
    )
