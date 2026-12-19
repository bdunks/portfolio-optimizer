"""Advisory IVV comparisons for the remaining direct stocks, never the ETF sleeve."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

from app.domain.exposure import EXPOSURE_CACHE_MAX_AGE_DAYS
from app.domain.financial_inputs import FinancialInputs
from app.domain.portfolio_accounting import ExactAccountSnapshot, PortfolioEvaluation


@dataclass(frozen=True, slots=True)
class StockGaps:
    total_usd: Fraction
    tickers: dict[str, Fraction]
    sectors: dict[str, Fraction]
    unclassified_usd: Fraction

    @property
    def largest_ticker(self) -> str:
        return max(self.tickers, key=lambda key: abs(self.tickers[key]))

    @property
    def largest_sector(self) -> str | None:
        return max(self.sectors, key=lambda key: abs(self.sectors[key]), default=None)


@dataclass(frozen=True, slots=True)
class StockAlignment:
    as_of_date: date
    opening: StockGaps
    proposed: StockGaps | None
    sector_by_ticker: dict[str, str]
    warnings: tuple[str, ...]

    def overweight(self, ticker: str) -> Fraction:
        sector = self.sector_by_ticker.get(ticker, "")
        return max(Fraction(), self.opening.tickers[ticker]) + max(
            Fraction(), self.opening.sectors.get(sector, Fraction())
        )


def compare_stock_exposure(
    inputs: FinancialInputs, evaluation: PortfolioEvaluation
) -> StockAlignment | None:
    """Compare both books to one frozen publication, without rescaling partial weights."""
    progress = evaluation.transition.stock_exit if evaluation.transition else None
    if not progress or not progress.opening_usd:
        return None
    limits = inputs.policy.stock_exit_limits
    cache = next((c for c in inputs.exposure_cache if c.ticker == limits.benchmark), None)
    if cache is None or cache.as_of_date > inputs.proposed_trade_date:
        return None
    targets: dict[str, dict[str, Fraction]] = {"security": {}, "sector": {}}
    for row in inputs.exposures:
        if (
            row.ticker == cache.ticker
            and row.provider == cache.provider
            and row.as_of_date == cache.as_of_date
            and row.dimension in targets
            and row.weight > 0
        ):
            targets[row.dimension][row.exposure_key] = Fraction(row.weight)
    reference = targets["security"]
    if not reference:
        return None
    sectors = {
        ticker: sector
        for ticker, sector in cache.sector_by_ticker
        if ticker in reference and sector in targets["sector"]
    }

    def measure(state: ExactAccountSnapshot, total: Fraction) -> StockGaps:
        values = dict(state.position_values_usd)
        tickers = {key: -weight for key, weight in reference.items()}
        classified: defaultdict[str, Fraction] = defaultdict(Fraction)
        unknown = Fraction()
        for key in progress.opening_tickers:
            value = values.get(key, Fraction())
            tickers[key] = value / total - reference.get(key, Fraction())
            if key in sectors:
                classified[sectors[key]] += value
            else:
                unknown += value
        gaps = (
            {
                label: classified[label] / total - target
                for label, target in targets["sector"].items()
            }
            if unknown < total
            else {}
        )
        return StockGaps(total, tickers, gaps, unknown)

    before = measure(evaluation.current_exact, progress.opening_usd)
    after = before
    if progress.retired_usd:
        after = (
            measure(evaluation.proposed_exact, progress.remaining_usd)
            if progress.remaining_usd
            else None
        )
    warnings: list[str] = []
    if (inputs.proposed_trade_date - cache.as_of_date).days > EXPOSURE_CACHE_MAX_AGE_DAYS:
        warnings.append("IVV holdings are stale. Refresh ETF look-through.")
    if before.unclassified_usd or any(sum(weights.values()) < 1 for weights in targets.values()):
        warnings.append(
            "IVV comparison is partial. Stocks with unknown sectors still count in the total."
        )
    if after and progress.retired_usd:
        for label, prior, current, threshold in (
            ("ticker", before.tickers, after.tickers, limits.ticker_warning_pp),
            ("sector", before.sectors, after.sectors, limits.sector_warning_pp),
        ):
            wider = [
                key
                for key, gap in current.items()
                if abs(gap) > abs(prior[key]) and abs(gap) * 100 > threshold
            ]
            if wider:
                key = max(wider, key=lambda k: abs(current[k]))
                more = f" and {len(wider) - 1} more" if len(wider) > 1 else ""
                warnings.append(
                    f"IVV {label} gap widened above {threshold} pp: {key} "
                    f"({prior[key] * 100:+.2f} to {current[key] * 100:+.2f} pp){more}."
                )
    return StockAlignment(cache.as_of_date, before, after, sectors, tuple(warnings))
