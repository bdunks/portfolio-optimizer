"""Frozen direct-stock comparisons against synthetic IVV holdings."""

from dataclasses import replace
from datetime import timedelta
from fractions import Fraction

from app.domain.portfolio_accounting import evaluate_portfolio
from app.domain.us_exposure import compare_stock_exposure
from tests.us_exposure_cases import alignment_inputs, conversion


def test_direct_weights_ignore_completion_and_transition_funds_and_cash() -> None:
    inputs = alignment_inputs((("A", 60), ("B", 40), ("VB", 50), ("ITOT", 100)), cash=200)
    evaluation = evaluate_portfolio(inputs, conversion({"A": 20}, 100))
    alignment = compare_stock_exposure(inputs, evaluation)
    assert alignment
    assert alignment.proposed
    assert alignment.opening.tickers == {"A": Fraction(1, 10), "B": Fraction(-1, 10)}
    assert alignment.proposed.total_usd == 80
    assert alignment.proposed.tickers == {"A": 0, "B": 0}
    assert alignment.proposed.sectors == {"Technology": 0, "Health": 0}
    assert not alignment.warnings


def test_unmatched_stock_stays_in_denominator_and_stale_data_is_advisory() -> None:
    inputs = alignment_inputs((("A", 60), ("X", 40)))
    inputs = replace(inputs, proposed_trade_date=inputs.proposed_trade_date + timedelta(days=95))
    alignment = compare_stock_exposure(inputs, evaluate_portfolio(inputs))
    assert alignment
    assert alignment.opening.tickers == {
        "A": Fraction(1, 10),
        "B": Fraction(-1, 2),
        "X": Fraction(2, 5),
    }
    assert alignment.opening.sectors["Technology"] == Fraction(1, 10)
    assert alignment.opening.unclassified_usd == 40
    assert any("partial" in warning for warning in alignment.warnings)
    assert any("stale" in warning for warning in alignment.warnings)


def test_warning_thresholds_are_strict_and_independent() -> None:
    inputs = alignment_inputs((("A", 51), ("B", 51)))
    # Selling two leaves 49/51, exactly one point off IVV. No warning at equality.
    at_limit = compare_stock_exposure(inputs, evaluate_portfolio(inputs, conversion({"A": 2}, 2)))
    assert at_limit
    assert not at_limit.warnings
    beyond = compare_stock_exposure(inputs, evaluate_portfolio(inputs, conversion({"A": 3}, 3)))
    assert beyond
    assert len(beyond.warnings) == 1
    assert "ticker" in beyond.warnings[0]
