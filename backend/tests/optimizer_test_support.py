from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import app.optimizer.core as core_module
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
from app.optimizer.validation import CandidateValidation, validate_candidate

TRADE_DATE = date(2026, 11, 13)
NOW = datetime(2026, 11, 13, 16, 0, tzinfo=UTC)


def _inputs(*, objective_settings: bool = True) -> FinancialInputs:
    settings: dict[str, Decimal | bool | int | None] = {
        "short_term_tax_rate": Decimal("0.30"),
        "long_term_tax_rate": Decimal("0.15"),
        "min_tlh_loss_pct": Decimal(0),
        "min_tlh_loss_usd": Decimal(0),
        "gain_budget_usd": Decimal(0),
        "max_incremental_tax_cost_usd": Decimal(0),
        "st_gain_limit_usd": Decimal(0),
        "lt_gain_limit_usd": Decimal(0),
        "max_batch_turnover_pct": Decimal(100),
        "max_sector_drift_pp": None,
        "max_sell_tickers_per_batch": 1,
        "max_sell_lots_per_batch": 2,
        "max_total_orders_per_batch": 2,
    }
    if objective_settings:
        settings.update(
            {
                "objective_band_weight": Decimal(0),
                "objective_allocation_weight": Decimal(0),
                "objective_tax_weight": Decimal(1),
                "objective_cleanup_weight": Decimal(0),
            }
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
        allowed_securities=(AllowedSecurity("NEWETF", "equity", None, 0, True),),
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
            PolicySettings(tuple(sorted(settings.items()))),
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


def _shared_funding_case() -> tuple[
    FinancialInputs,
    CandidateValidation,
    core_module._Screen,
    tuple[ConsolidatedLeg, ...],
]:
    inputs = _inputs()
    settings = dict(inputs.policy.settings.values)
    settings["max_sell_tickers_per_batch"] = 2
    settings["max_total_orders_per_batch"] = 3
    inputs = replace(
        inputs,
        policy=replace(
            inputs.policy,
            settings=PolicySettings(tuple(sorted(settings.items()))),
        ),
    )
    msft = SecurityInput(SecurityIdentity("MSFT", "EQUITY"))
    msft_position = PositionInput(
        "MSFT", "EQUITY", False, Decimal(10), 1, NOW, Decimal(1000), SleeveAssignment("equity", "direct_index")
    )
    msft_lot = LotInput(
        "MSFT",
        "msft-loss-lot",
        TRADE_DATE - timedelta(days=100),
        Decimal(10),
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
        securities=(*inputs.securities, msft),
        positions=(*inputs.positions, msft_position),
        lots=(*inputs.lots, msft_lot),
        quotes=(
            *inputs.quotes,
            QuoteInput("MSFT", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
        ),
        exposures=(
            *inputs.exposures,
            LookThroughExposureInput("MSFT", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
        ),
    )
    baseline = validate_candidate(inputs, ())
    assert baseline.accepted, baseline.reasons
    assert baseline.evaluation is not None
    sale_candidates = tuple(
        core_module._SaleCandidate(
            lot,
            Decimal(10),
            Decimal(100),
            Decimal(100),
            Decimal(-10),
            "LT",
            ("stock_tlh",),
            Decimal(1),
        )
        for lot in inputs.lots
    )
    screen = core_module._Screen(
        baseline.evaluation, sale_candidates, (), (), ("stock_tlh",), len(sale_candidates)
    )
    legs = (
        ConsolidatedLeg(
            "sell:AAPL",
            "SELL",
            "AAPL",
            Decimal(1),
            Decimal(100),
            (LotAllocation("loss-lot", Decimal(1)),),
            (),
            0,
            ("sale:AAPL",),
        ),
        ConsolidatedLeg(
            "sell:MSFT",
            "SELL",
            "MSFT",
            Decimal(1),
            Decimal(100),
            (LotAllocation("msft-loss-lot", Decimal(1)),),
            (),
            0,
            ("sale:MSFT",),
        ),
        ConsolidatedLeg(
            "buy:NEWETF",
            "BUY",
            "NEWETF",
            Decimal(2),
            Decimal(100),
            (),
            ("sell:AAPL", "sell:MSFT"),
            1,
            ("sale:AAPL", "sale:MSFT"),
        ),
    )
    return inputs, baseline, screen, legs


def _wash_clearance_inputs(
    *,
    recent_shares: Decimal = Decimal(1),
    recent_available_shares: Decimal | None = None,
    add_second_loss: bool = False,
    lot_limit: int = 2,
) -> FinancialInputs:
    inputs = _inputs()
    recent_date = TRADE_DATE - timedelta(days=10)
    recent_lot = replace(
        inputs.lots[0],
        broker_lot_id="recent-aapl-clearance-lot",
        acquired_date=recent_date,
        shares=recent_shares,
        available_shares=(
            recent_shares if recent_available_shares is None else recent_available_shares
        ),
        adjusted_unit_basis_usd=Decimal(95),
    )
    settings = dict(inputs.policy.settings.values)
    settings.update(
        {
            "gain_budget_usd": Decimal(100),
            "max_incremental_tax_cost_usd": Decimal(100),
            "st_gain_limit_usd": Decimal(100),
            "lt_gain_limit_usd": Decimal(100),
            "max_sell_lots_per_batch": lot_limit,
            "max_sell_tickers_per_batch": 1,
            "max_total_orders_per_batch": 2,
        }
    )
    extra_lots = (recent_lot,)
    extra_shares = recent_shares
    if add_second_loss:
        extra_lots = (
            *extra_lots,
            replace(
                inputs.lots[0],
                broker_lot_id="older-aapl-loss-b",
                shares=Decimal(1),
                available_shares=Decimal(1),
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
                "recent-aapl-buy",
                "AAPL",
                "BUY",
                NOW - timedelta(days=10),
                recent_date,
                recent_shares,
                Decimal(95),
                True,
                recent_lot.broker_lot_id,
                "TEST",
                None,
            ),
        ),
        policy=replace(
            inputs.policy,
            settings=PolicySettings(tuple(sorted(settings.items()))),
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
