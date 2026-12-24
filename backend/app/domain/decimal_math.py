from __future__ import annotations

from collections.abc import Iterable
from decimal import MAX_EMAX, MIN_EMIN, ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction

BUY_SHARE_INCREMENT = Decimal("0.01")
SELL_SHARE_INCREMENT = Decimal("0.001")


def _required_precision(values: tuple[Decimal, ...]) -> int:
    if not values:
        return 28
    exponents: list[int] = []
    for value in values:
        exponent = value.as_tuple().exponent
        if not isinstance(exponent, int):
            raise TypeError("Decimal exponent must be an integer")
        exponents.append(exponent)
    min_exponent = min(exponents)
    max_adjusted = max(value.adjusted() if value else 0 for value in values)
    return max(28, max_adjusted - min_exponent + len(str(len(values))) + 4)


def exact_sum(values: Iterable[Decimal]) -> Decimal:
    items = tuple(values)
    with localcontext() as context:
        context.prec = _required_precision(items)
        return sum(items, Decimal(0))


def exact_product(left: Decimal, right: Decimal) -> Decimal:
    with localcontext() as context:
        context.prec = max(28, len(left.as_tuple().digits) + len(right.as_tuple().digits) + 2)
        return left * right


def exact_difference(left: Decimal, right: Decimal) -> Decimal:
    return exact_sum((left, right.copy_negate()))


def fraction_is_decimal_terminating(value: Fraction) -> bool:
    denominator = value.denominator
    while denominator % 2 == 0:
        denominator //= 2
    while denominator % 5 == 0:
        denominator //= 5
    return denominator == 1


def decimal_or_fraction(value: Fraction) -> Decimal | Fraction:
    return fraction_to_decimal(value) if fraction_is_decimal_terminating(value) else value


def fraction_to_decimal(value: Fraction, *, places: int = 12) -> Decimal:
    """Convert exact ratios losslessly when terminating, else half-even at fixed places."""
    if places < 0:
        raise ValueError("places must be nonnegative")
    numerator = value.numerator
    denominator = value.denominator
    sign = 1 if numerator < 0 else 0
    if fraction_is_decimal_terminating(value):
        scale = 0
        while denominator % 2 == 0:
            denominator //= 2
            scale += 1
        fives = 0
        while denominator % 5 == 0:
            denominator //= 5
            fives += 1
        scale = max(scale, fives)
        coefficient = abs(numerator) * (10**scale // value.denominator)
        exponent = -scale
    else:
        scaled_numerator = abs(numerator) * 10**places
        coefficient, remainder = divmod(scaled_numerator, value.denominator)
        if remainder * 2 > value.denominator or (
            remainder * 2 == value.denominator and coefficient % 2
        ):
            coefficient += 1
        exponent = -places
    if coefficient == 0:
        return Decimal(0)
    digits = tuple(int(digit) for digit in str(coefficient))
    return Decimal((sign, digits, exponent))


def fraction_to_decimal_preserving_sign(value: Fraction) -> Decimal:
    """Avoid reporting a nonzero exact ratio as zero after fixed-place rounding."""
    reported = fraction_to_decimal(value)
    if value == 0 or reported != 0:
        return reported
    with localcontext() as context:
        context.prec = 28
        context.rounding = ROUND_HALF_EVEN
        context.Emin = MIN_EMIN
        context.Emax = MAX_EMAX
        return Decimal(value.numerator) / Decimal(value.denominator)


def percentage(value: Decimal, denominator: Decimal, *, places: int = 2) -> Decimal:
    if denominator == 0:
        return Decimal(0)
    quantum = Decimal(1).scaleb(-places)
    with localcontext() as context:
        context.prec = 80
        return (value / denominator * Decimal(100)).quantize(quantum)


def exact_percent_product(value: Decimal, percent: Decimal) -> Decimal:
    """Return value * percent / 100 without ambient-context division rounding."""
    return exact_product(exact_product(value, percent), Decimal("0.01"))


def whole_share_floor(amount: Decimal | Fraction, unit_price: Decimal | Fraction) -> Decimal:
    """Floor a nonnegative funding amount to whole shares using exact integer ratios."""
    if amount < 0 or unit_price <= 0:
        raise ValueError("amount must be nonnegative and unit_price must be positive")
    amount_numerator, amount_denominator = (
        (amount.numerator, amount.denominator)
        if isinstance(amount, Fraction)
        else amount.as_integer_ratio()
    )
    price_numerator, price_denominator = (
        (unit_price.numerator, unit_price.denominator)
        if isinstance(unit_price, Fraction)
        else unit_price.as_integer_ratio()
    )
    return Decimal((amount_numerator * price_denominator) // (amount_denominator * price_numerator))


def floor_to_increment(value: Decimal | Fraction, increment: Decimal) -> Decimal:
    """Floor a nonnegative exact share quantity to the requested increment."""
    if (isinstance(value, Decimal) and not value.is_finite()) or value < 0:
        raise ValueError("value must be finite and nonnegative")
    if not increment.is_finite() or increment <= 0:
        raise ValueError("increment must be finite and positive")
    increment_fraction = Fraction(increment)
    units = Fraction(value) // increment_fraction
    return fraction_to_decimal(increment_fraction * units)


def ceil_to_increment(value: Decimal | Fraction, increment: Decimal) -> Decimal:
    """Ceil a nonnegative exact share quantity to the requested increment."""
    floored = floor_to_increment(value, increment)
    if Fraction(floored) == Fraction(value):
        return floored
    return fraction_to_decimal(Fraction(floored) + Fraction(increment))


def share_quantity_floor(
    amount: Decimal | Fraction, unit_price: Decimal | Fraction, increment: Decimal
) -> Decimal:
    """Floor an exact funding amount to a share quantity on the requested increment."""
    if amount < 0 or unit_price <= 0:
        raise ValueError("amount must be nonnegative and unit_price must be positive")
    return floor_to_increment(Fraction(amount) / Fraction(unit_price), increment)


def is_multiple_of_increment(value: Decimal, increment: Decimal) -> bool:
    if not value.is_finite() or not increment.is_finite() or increment <= 0:
        return False
    return (Fraction(value) / Fraction(increment)).denominator == 1
