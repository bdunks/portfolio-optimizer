"""Run with uv run python -m tests.optimizer_alignment_comparison. Hypotheses, not recommendations."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from fractions import Fraction
from itertools import product
from time import monotonic

from app.domain.financial_inputs import FinancialInputs
from app.domain.portfolio_accounting import evaluate_portfolio
from app.domain.tax import TaxProfile, evaluate_tax
from app.domain.us_exposure import compare_stock_exposure
from app.optimizer.validation import validate_candidate
from tests.us_exposure_cases import alignment_inputs, conversion

BROAD = {"A": Fraction(2, 5), "B": Fraction(2, 5), "C": Fraction(1, 5)}
CASES = {
    "balanced": (40, 40, 0, 20),
    "concentrated": (60, 20, 0, 20),
    "proxy-blind": (45, 40, 15, 0),
    "extra-name": (37, 38, 5, 20),
    "completion-heavy": (30, 30, 5, 35),
}


@dataclass(frozen=True)
class Outcome:
    sales: dict[str, int]
    whole: Fraction
    proxy: Fraction
    gross_gain: Fraction
    tax: Fraction


def measure(inputs: FinancialInputs, sales: dict[str, int]) -> Outcome:
    legs = conversion(sales, sum(sales.values()))
    result = validate_candidate(inputs, legs)
    if sales:
        assert not result.accepted
        assert any(reason.startswith("di_sale_deferred") for reason in result.reasons), (
            result.reasons
        )
    evaluation = evaluate_portfolio(inputs, legs)
    alignment = compare_stock_exposure(inputs, evaluation)
    assert alignment
    assert alignment.proposed
    proxy_share = sum(abs(g) for g in alignment.proposed.tickers.values()) / Fraction(2)
    # Retain the original toy whole-sleeve comparison only in this historical experiment.
    values = dict(evaluation.proposed_exact.position_values_usd)
    whole = sum(
        abs(
            values.get(key, 0)
            + (values.get("VB", 0) if key == "C" else 0)
            - (100 - values.get("ITOT", 0)) * target
        )
        for key, target in BROAD.items()
    ) / Fraction(200)
    assert evaluation.realized_st_exact_usd is not None
    assert evaluation.realized_lt_exact_usd is not None
    tax = evaluate_tax(
        TaxProfile.from_policy_settings(inputs.policy.settings),
        evaluation.realized_st_exact_usd,
        evaluation.realized_lt_exact_usd,
    )
    assert tax.incremental_tax_cost_exact_usd is not None
    return Outcome(
        sales, whole, proxy_share, evaluation.gross_gain_usd, tax.incremental_tax_cost_exact_usd
    )


def compare(case: str, positions: tuple[int, ...]) -> None:
    inputs = alignment_inputs(
        tuple(
            (key, value)
            for key, value in zip(("A", "B", "C", "VB"), positions, strict=True)
            if value
        ),
    )
    checksum = hashlib.sha256(
        json.dumps(inputs.to_provenance(), sort_keys=True).encode()
    ).hexdigest()
    start = monotonic()
    values = dict(evaluate_portfolio(inputs).current_exact.position_values_usd)
    direct = {key: value for key, value in values.items() if key != "VB"}
    broad = {
        key: value + (values.get("VB", 0) if key == "C" else 0) - 80 * BROAD[key]
        for key, value in direct.items()
    }
    narrow = {
        key: value - (sum(direct.values()) - 20) * (Fraction(1, 2) if key in {"A", "B"} else 0)
        for key, value in direct.items()
    }

    def shortlist(excess: dict[str, Fraction]) -> set[str]:
        return set(sorted(direct, key=lambda key: (-excess[key], key))[:2])

    whole, stock = shortlist(broad), shortlist(narrow)
    # One long-term lot per ticker at the same price, so highest basis is cheapest.
    cheap = max(
        (lot for lot in inputs.lots if lot.ticker in direct),
        key=lambda lot: lot.adjusted_unit_basis_usd,
    )
    candidates: list[Outcome] = []
    for quantities in product(range(0, 21, 5), repeat=len(direct)):
        if monotonic() - start > 2:
            raise TimeoutError(f"{case}: incomplete comparison")
        if sum(quantities) != 20:
            continue
        sales = {key: q for key, q in zip(direct, quantities, strict=True) if q}
        if len(sales) <= 2 and all(q <= direct[key] for key, q in sales.items()):
            candidates.append(measure(inputs, sales))

    print(case, checksum, "assignments", 5 ** len(direct), "distinct", len(candidates))
    print("opening", measure(inputs, {}))
    if case == "balanced":
        for amount in (5, 10, 15, 20):
            print("loss only", measure(inputs, {"A": amount}))
    for label, pool in (
        ("ITOT", whole),
        ("IVV", stock),
        ("guided", whole | stock),
        ("low-cost", whole | {cheap.ticker}),
    ):
        rows = [row for row in candidates if row.sales.keys() <= pool]
        chosen = min(rows, key=lambda row: (row.proxy if label == "IVV" else row.whole, row.tax))
        print(label, sorted(pool), len(rows), chosen)
    elapsed = monotonic() - start
    assert elapsed <= 2
    print("elapsed seconds", round(elapsed, 4))


if __name__ == "__main__":
    for name, values in CASES.items():
        compare(name, values)
