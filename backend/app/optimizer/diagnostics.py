"""Bounded, private evidence from decisions the optimizer already makes."""

from collections.abc import Iterable
from fractions import Fraction
from itertools import islice

from app.domain.portfolio_accounting import ConsolidatedLeg
from app.optimizer.validation import CandidateValidation

DIAGNOSTICS_KEY = "_decision_diagnostics"
DETAIL_LIMIT = 12


class Samples:
    def __init__(self, limit: int = DETAIL_LIMIT) -> None:
        self.limit = limit
        self.count = 0
        self.rows: list[object] = []

    @property
    def has_room(self) -> bool:
        return len(self.rows) < self.limit

    def add(self, row: object = None) -> None:
        self.count += 1
        if self.has_room:
            self.rows.append(row)

    def payload(self) -> dict[str, object]:
        return {"count": self.count, "rows": self.rows, "omitted": self.count - len(self.rows)}


def bounded(rows: Iterable[object], count: int | None = None) -> dict[str, object]:
    sample = list(islice(rows, DETAIL_LIMIT + (count is None)))
    return {
        "rows": sample[:DETAIL_LIMIT],
        "omitted": max(0, count - DETAIL_LIMIT) if count is not None else None,
        "truncated": (count if count is not None else len(sample)) > DETAIL_LIMIT,
    }


class ScreeningCounts:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, str | None, str | None], tuple[int, set[str]]] = {}
        self.ungrouped_events = 0
        self.wash_blocks = Samples()

    def record(
        self,
        stage: str,
        side: str,
        ticker: str,
        sleeve: str | None,
        types: tuple[str, ...] = (),
    ) -> None:
        for key in (
            (stage, side, None, None),
            *((stage, side, sleeve or "unassigned", kind) for kind in (None, *types)),
        ):
            if key in self.rows:
                count, tickers = self.rows[key]
            elif key[2] is None or len(self.rows) < 256:
                count, tickers = 0, set()
            else:
                self.ungrouped_events += 1
                continue
            tickers.add(ticker)
            self.rows[key] = count + 1, tickers

    def payload(self) -> dict[str, object]:
        return {
            "counts": [
                {
                    "stage": stage,
                    "side": side,
                    "sleeve": sleeve,
                    "type": kind,
                    "lots" if side == "SELL" else "buy_candidates": count,
                    "tickers": len(tickers),
                }
                for (stage, side, sleeve, kind), (count, tickers) in self.rows.items()
            ],
            "omitted_group_increments": self.ungrouped_events,
        }


def quantities(legs: tuple[ConsolidatedLeg, ...]) -> dict[str, object]:
    return bounded(
        {"side": leg.side, "ticker": leg.ticker, "lot_id": lot_id, "shares": str(shares)}
        for leg in legs
        for lot_id, shares in (
            ((lot.broker_lot_id, lot.shares) for lot in leg.selected_lots)
            if leg.side == "SELL"
            else ((None, leg.shares),)
        )
    )


def exact_text(value: Fraction) -> str | None:
    # Detail must not fail or grow without bound on large rational denominators.
    if max(value.numerator.bit_length(), value.denominator.bit_length()) > 1024:
        return None
    return str(value)


def objective(validation: CandidateValidation | None) -> dict[str, object] | None:
    if validation is None or not validation.accepted or validation.objective_value_exact is None:
        return None
    return {
        "total_exact": exact_text(validation.objective_value_exact),
        "components_exact": {
            key: exact_text(value) for key, value in validation.objective_components_exact
        },
    }
