"""Synthetic, explicitly scoped holdings. No claims about any actual fund."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from app.domain.allocation import AllowedSecurity, SecurityIdentity, SleeveAssignment
from app.domain.financial_inputs import (
    ExposureCacheInput,
    ExposureDimensionCoverageInput,
    FinancialInputs,
    LookThroughExposureInput,
    PositionInput,
    SecurityInput,
)
from app.domain.portfolio_accounting import ConsolidatedLeg, LotAllocation
from tests.optimizer_test_support import NOW, TRADE_DATE, inputs


def alignment_inputs(
    positions: tuple[tuple[str, int], ...] = (("A", 40), ("B", 40), ("VB", 20)),
    *,
    cash: int = 0,
) -> FinancialInputs:
    base = inputs()
    holdings = {"ITOT", "ALT", "VB", "VXF", "IVV"}
    as_of = TRADE_DATE - timedelta(days=1)
    half = Decimal("0.5")
    sectors = {"A": "Technology", "B": "Health"}
    coverage = ExposureDimensionCoverageInput("security", True, Decimal(1), 2, 2)
    cache = ExposureCacheInput("IVV", "ishares", as_of, (coverage,), 1, tuple(sectors.items()))
    exposures = tuple(
        LookThroughExposureInput("IVV", dim, key, half, "ishares", as_of)
        for ticker, sector in sectors.items()
        for dim, key in (("security", ticker), ("sector", sector))
    )

    tickers = sorted(set(dict(positions)) | {"ITOT", "ALT"})
    securities = tuple(
        SecurityInput(SecurityIdentity(key, "ETF" if key in holdings else "EQUITY", key == "VB"))
        for key in tickers
    )
    allocation = replace(
        base.policy.allocation,
        allowed_securities=(
            AllowedSecurity("ITOT", "equity", 1),
            AllowedSecurity("ALT", "equity", 2),
        ),
    )
    settings = replace(
        base.policy.settings,
        max_sell_tickers_per_batch=2,
        max_total_orders_per_batch=3,
        gain_budget_usd=Decimal(20),
        max_incremental_tax_cost_usd=Decimal(5),
    )
    return replace(
        base,
        account=replace(
            base.account, cash_usd=Decimal(cash), settled_buying_power_usd=Decimal(cash)
        ),
        policy=replace(base.policy, allocation=allocation, settings=settings),
        positions=tuple(
            PositionInput(
                key,
                "ETF" if key in holdings else "EQUITY",
                key == "VB",
                Decimal(value),
                1,
                NOW,
                Decimal(value),
                SleeveAssignment("equity", "etf" if key in {"ITOT", "ALT"} else "direct_index"),
            )
            for key, value in positions
        ),
        lots=tuple(
            replace(
                base.lots[0],
                ticker=key,
                broker_lot_id=key,
                shares=Decimal(value),
                acquired_date=TRADE_DATE - timedelta(days=400),
                adjusted_unit_basis_usd=Decimal({"A": "1.1", "B": "0.5"}.get(key, "1")),
            )
            for key, value in positions
        ),
        securities=securities,
        quotes=tuple(
            replace(base.quotes[0], ticker=key, bid_usd=Decimal(1), ask_usd=Decimal(1))
            for key in tickers
        ),
        exposures=exposures,
        exposure_cache=(cache,),
        source_checksum=None,
    )


def conversion(sells: dict[str, int], buy: int, fund: str = "ITOT") -> tuple[ConsolidatedLeg, ...]:
    legs = [
        ConsolidatedLeg(
            key, "SELL", key, Decimal(value), Decimal(1), (LotAllocation(key, Decimal(value)),)
        )
        for key, value in sells.items()
        if value
    ]
    if buy:
        legs.append(
            ConsolidatedLeg(
                fund,
                "BUY",
                fund,
                Decimal(buy),
                Decimal(1),
                depends_on_leg_ids=tuple(leg.leg_id for leg in legs),
                sequence=1,
            )
        )
    return tuple(legs)
