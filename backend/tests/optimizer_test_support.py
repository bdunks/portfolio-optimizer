from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.domain.allocation import (
    AllocationPolicy,
    AllocationSleeve,
    AllowedSecurity,
    SecurityIdentity,
    SleeveAssignment,
)
from app.domain.financial_inputs import (
    AccountInput,
    FinancialInputs,
    InputSourceMetadata,
    LookThroughExposureInput,
    LotInput,
    PolicyInput,
    PolicySettings,
    PositionInput,
    QuoteInput,
    SecurityInput,
    TransactionInput,
)
from app.domain.portfolio_accounting import ConsolidatedLeg, LotAllocation
from app.optimizer.validation import validate_candidate

TRADE_DATE = date(2026, 11, 13)
NOW = datetime(2026, 11, 13, 16, 0, tzinfo=UTC)


def _inputs(*, objective_settings: bool = True) -> FinancialInputs:
    settings = PolicySettings(
        short_term_tax_rate=Decimal("0.30"),
        long_term_tax_rate=Decimal("0.15"),
        min_tlh_loss_pct=Decimal(0),
        min_tlh_loss_usd=Decimal(0),
        gain_budget_usd=Decimal(0),
        max_incremental_tax_cost_usd=Decimal(0),
        max_sell_tickers_per_batch=1,
        max_sell_lots_per_batch=2,
        max_total_orders_per_batch=2,
        objective_band_weight=Decimal(0) if objective_settings else None,
        objective_allocation_weight=Decimal(0) if objective_settings else None,
        objective_tax_weight=Decimal(1) if objective_settings else None,
        objective_cleanup_weight=Decimal(0) if objective_settings else None,
    )

    allocation = AllocationPolicy(
        sleeves=(
            AllocationSleeve(
                "equity",
                direct_index_container=True,
                target_pct=Decimal(90),
                drift_band_pp=Decimal(10),
            ),
            AllocationSleeve(
                "cash",
                cash_sleeve=True,
                target_pct=Decimal(10),
                drift_band_pp=Decimal(10),
            ),
        ),
        allowed_securities=(AllowedSecurity("NEWETF", "equity", 0),),
    )
    return FinancialInputs(
        account=AccountInput(
            1, "test-account", "Test", "BROKERAGE", None, "TEST", NOW, Decimal(0), Decimal(0)
        ),
        source_generation=1,
        proposed_trade_date=TRADE_DATE,
        policy=PolicyInput(
            "test-policy",
            allocation,
            settings,
            status="ACTIVE",
        ),
        securities=(
            SecurityInput(SecurityIdentity("AAPL", "EQUITY")),
            SecurityInput(SecurityIdentity("NEWETF", "ETF")),
        ),
        positions=(
            PositionInput(
                "AAPL",
                "EQUITY",
                False,
                Decimal(10),
                1,
                NOW,
                Decimal(1000),
                SleeveAssignment("equity", "direct_index"),
            ),
        ),
        lots=(
            LotInput(
                "AAPL",
                "loss-lot",
                TRADE_DATE - timedelta(days=100),
                Decimal(10),
                Decimal(110),
                None,
                "TEST",
                NOW,
                False,
                (),
                1,
            ),
        ),
        quotes=(
            QuoteInput("AAPL", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
            QuoteInput("NEWETF", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
        ),
        transactions=(),
        source_checksum="test-checksum",
        exposures=(
            LookThroughExposureInput(
                "NEWETF", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE
            ),
            LookThroughExposureInput("AAPL", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput("NEWETF", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
        ),
        source_metadata=InputSourceMetadata(
            sync_complete=True,
            transaction_history_complete=True,
            transaction_history_start_date=TRADE_DATE - timedelta(days=30),
            transaction_history_end_date=TRADE_DATE,
            lookthrough_complete=True,
        ),
    )


def fund_inputs(*, retired: bool = False) -> FinancialInputs:
    inputs = _inputs()
    equity, cash = inputs.policy.allocation.sleeves
    allocation = replace(
        inputs.policy.allocation,
        allowed_securities=(
            *inputs.policy.allocation.allowed_securities,
            AllowedSecurity("FUND", "equity", 1),
        ),
        sleeves=(replace(equity, target_pct=Decimal(0)), replace(cash, target_pct=Decimal(100)))
        if retired
        else (equity, cash),
    )
    return replace(
        inputs,
        policy=replace(inputs.policy, allocation=allocation),
        securities=(SecurityInput(SecurityIdentity("FUND", "ETF")), inputs.securities[1]),
        positions=(
            replace(
                inputs.positions[0],
                ticker="FUND",
                asset_type="ETF",
                assignment=SleeveAssignment("equity", "etf"),
            ),
        ),
        lots=(replace(inputs.lots[0], ticker="FUND"),),
        quotes=(replace(inputs.quotes[0], ticker="FUND"), inputs.quotes[1]),
        exposures=tuple(
            replace(row, ticker="FUND") if row.ticker == "AAPL" else row for row in inputs.exposures
        ),
    )


def _shared_funding_case() -> tuple[FinancialInputs, tuple[ConsolidatedLeg, ...]]:
    inputs = fund_inputs()
    inputs = replace(
        inputs,
        policy=replace(
            inputs.policy,
            allocation=replace(
                inputs.policy.allocation,
                allowed_securities=(
                    *inputs.policy.allocation.allowed_securities,
                    AllowedSecurity("SECOND", "equity", 2),
                ),
            ),
            settings=replace(
                inputs.policy.settings,
                max_sell_tickers_per_batch=2,
                max_total_orders_per_batch=3,
            ),
        ),
    )
    second = SecurityInput(SecurityIdentity("SECOND", "ETF"))
    second_position = PositionInput(
        "SECOND",
        "ETF",
        False,
        Decimal(10),
        1,
        NOW,
        Decimal(1000),
        SleeveAssignment("equity", "etf"),
    )
    second_lot = LotInput(
        "SECOND",
        "second-loss-lot",
        TRADE_DATE - timedelta(days=100),
        Decimal(10),
        Decimal(110),
        None,
        "TEST",
        NOW,
        False,
        (),
        1,
    )
    inputs = replace(
        inputs,
        securities=(*inputs.securities, second),
        positions=(*inputs.positions, second_position),
        lots=(*inputs.lots, second_lot),
        quotes=(
            *inputs.quotes,
            QuoteInput("SECOND", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
        ),
        exposures=(
            *inputs.exposures,
            LookThroughExposureInput("SECOND", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
        ),
    )
    legs = (
        ConsolidatedLeg(
            "sell:FUND",
            "SELL",
            "FUND",
            Decimal(1),
            Decimal(100),
            (LotAllocation("loss-lot", Decimal(1)),),
            (),
            0,
            ("sale:FUND",),
        ),
        ConsolidatedLeg(
            "sell:SECOND",
            "SELL",
            "SECOND",
            Decimal(1),
            Decimal(100),
            (LotAllocation("second-loss-lot", Decimal(1)),),
            (),
            0,
            ("sale:SECOND",),
        ),
        ConsolidatedLeg(
            "buy:NEWETF",
            "BUY",
            "NEWETF",
            Decimal(2),
            Decimal(100),
            (),
            ("sell:FUND", "sell:SECOND"),
            1,
            ("sale:FUND", "sale:SECOND"),
        ),
    )
    validation = validate_candidate(inputs, legs)
    assert validation.accepted, validation.reasons
    return inputs, legs


def _wash_clearance_inputs(
    *,
    recent_shares: Decimal = Decimal(1),
    add_second_loss: bool = False,
    lot_limit: int = 2,
) -> FinancialInputs:
    inputs = fund_inputs()
    recent_date = TRADE_DATE - timedelta(days=10)
    recent_lot = replace(
        inputs.lots[0],
        broker_lot_id="recent-fund-clearance-lot",
        acquired_date=recent_date,
        shares=recent_shares,
        adjusted_unit_basis_usd=Decimal(105),
    )
    settings = replace(
        inputs.policy.settings,
        gain_budget_usd=Decimal(100),
        max_incremental_tax_cost_usd=Decimal(100),
        max_sell_lots_per_batch=lot_limit,
        max_sell_tickers_per_batch=1,
        max_total_orders_per_batch=2,
    )
    extra_lots = (recent_lot,)
    extra_shares = recent_shares
    if add_second_loss:
        extra_lots = (
            *extra_lots,
            replace(
                inputs.lots[0],
                broker_lot_id="older-fund-loss-b",
                shares=Decimal(1),
                adjusted_unit_basis_usd=Decimal(101),
            ),
        )
        extra_shares += Decimal(1)
    return replace(
        inputs,
        positions=(
            replace(
                inputs.positions[0],
                shares=Decimal(10) + extra_shares,
                market_value_usd=Decimal(1000) + extra_shares * Decimal(100),
            ),
        ),
        lots=(*inputs.lots, *extra_lots),
        transactions=(
            TransactionInput(
                "recent-fund-buy",
                "FUND",
                "BUY",
                NOW - timedelta(days=10),
                recent_date,
                recent_shares,
                Decimal(105),
                True,
                recent_lot.broker_lot_id,
                "TEST",
                None,
            ),
        ),
        policy=replace(
            inputs.policy,
            settings=settings,
        ),
    )


def _fee_safety_inputs() -> FinancialInputs:
    inputs = _wash_clearance_inputs()
    lots = tuple(
        replace(lot, acquired_date=TRADE_DATE - timedelta(days=400))
        if lot.broker_lot_id == "loss-lot"
        else lot
        for lot in inputs.lots
    )
    return replace(inputs, lots=lots)


inputs = _inputs
shared_funding_case = _shared_funding_case
wash_clearance_inputs = _wash_clearance_inputs
fee_safety_inputs = _fee_safety_inputs
