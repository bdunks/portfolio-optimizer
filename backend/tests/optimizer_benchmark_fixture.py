"""Deterministic, realistic-sized inputs for the optimizer benchmark harness."""

from __future__ import annotations

import hashlib
import random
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

TRADE_DATE = date(2026, 11, 5)
AS_OF = datetime(2026, 11, 5, 15, tzinfo=UTC)


def _apply_benchmark_scenario(inputs: FinancialInputs, scenario: str) -> FinancialInputs:
    if scenario == "baseline":
        return inputs
    if scenario not in {"replacement_buy", "recent_loss"}:
        raise ValueError(f"unsupported optimizer benchmark scenario: {scenario}")

    source_lot_id = "EQ000-LOT-002"
    recent_lot_id = "EQ000-LOT-001"
    quote = inputs.quote_for("EQ000")
    if quote is None or quote.last_usd is None:
        raise ValueError("scenario requires the EQ000 quote")
    price = quote.last_usd
    recent_date = TRADE_DATE - timedelta(days=10)
    lots: list[LotInput] = []
    for lot in inputs.lots:
        if lot.broker_lot_id == source_lot_id:
            lot = replace(
                lot,
                acquired_date=date(2025, 10, 1),
                shares=Decimal(20),
                adjusted_unit_basis_usd=price * Decimal(2),
            )
        elif scenario == "recent_loss" and lot.broker_lot_id == recent_lot_id:
            lot = replace(
                lot,
                acquired_date=recent_date,
                shares=Decimal(1),
                adjusted_unit_basis_usd=price * Decimal("0.95"),
            )
        else:
            lot = replace(lot, shares=Decimal("0.5"))
        lots.append(lot)

    target_pct = {
        "us": Decimal(100),
        "intl": Decimal(0),
        "cash": Decimal(0),
    }
    allocation = replace(
        inputs.policy.allocation,
        sleeves=tuple(
            replace(sleeve, target_pct=target_pct[sleeve.key])
            if sleeve.key in target_pct
            else sleeve
            for sleeve in inputs.policy.allocation.sleeves
        ),
        allowed_securities=(AllowedSecurity("VTI", "us", 0),),
    )
    transactions = inputs.transactions
    if scenario == "recent_loss":
        transactions = (
            *transactions,
            TransactionInput(
                "SCENARIO-RECENT-EQ000",
                "EQ000",
                "BUY",
                datetime(recent_date.year, recent_date.month, recent_date.day, tzinfo=UTC),
                recent_date,
                Decimal(1),
                -(price * Decimal(1)),
                True,
                recent_lot_id,
                "FAKE",
            ),
        )
    return replace(
        inputs,
        source_checksum=hashlib.sha256(f"{inputs.source_checksum}:{scenario}".encode()).hexdigest(),
        policy=replace(
            inputs.policy,
            revision_id=f"benchmark-policy-{scenario}-r1",
            allocation=allocation,
            settings=replace(
                inputs.policy.settings,
                max_sell_tickers_per_batch=1,
                max_sell_lots_per_batch=2,
                max_total_orders_per_batch=2,
            ),
        ),
        positions=tuple(
            replace(position, assignment=SleeveAssignment("us", "direct_index"))
            for position in inputs.positions
        ),
        lots=tuple(lots),
        transactions=transactions,
    )


def build_optimizer_benchmark_inputs(
    seed: int = 4602500, scenario: str = "baseline"
) -> FinancialInputs:
    """Build deterministic full-size inputs for baseline or controlled BUY scenarios."""
    rng = random.Random(seed)
    stock_tickers = tuple(f"EQ{i:03d}" for i in range(458))
    tickers = (*stock_tickers, "VB", "VXF")
    prices = {ticker: Decimal(35 + (i * 17 % 265)) for i, ticker in enumerate(tickers)}
    policy = AllocationPolicy(
        sleeves=(
            AllocationSleeve(
                "us",
                direct_index_container=True,
                display_name="US equities",
                target_pct=Decimal(60),
                drift_band_pp=Decimal(5),
            ),
            AllocationSleeve(
                "intl",
                display_name="International",
                target_pct=Decimal(30),
                drift_band_pp=Decimal(5),
            ),
            AllocationSleeve(
                "cash",
                cash_sleeve=True,
                display_name="Cash",
                target_pct=Decimal(10),
                drift_band_pp=Decimal(2),
            ),
        ),
        allowed_securities=tuple(
            [AllowedSecurity("VTI", "us", i) for i in range(1)]
            + [AllowedSecurity("VXUS", "intl", 0)]
        ),
    )
    settings = PolicySettings(
        short_term_tax_rate=Decimal("0.37"),
        long_term_tax_rate=Decimal("0.20"),
        st_loss_carryforward_usd=Decimal(1200),
        lt_loss_carryforward_usd=Decimal(800),
        ytd_realized_st_usd=Decimal(2400),
        ytd_realized_lt_usd=Decimal(-900),
        target_retained_net_loss_usd=Decimal(500),
        min_tlh_loss_pct=Decimal(0),
        min_tlh_loss_usd=Decimal(0),
        gain_budget_usd=Decimal(1800),
        max_incremental_tax_cost_usd=Decimal(600),
        max_sell_tickers_per_batch=10,
        max_sell_lots_per_batch=20,
        max_total_orders_per_batch=12,
        objective_band_weight=Decimal("1.0"),
        objective_allocation_weight=Decimal("0.7"),
        objective_tax_weight=Decimal("0.8"),
        objective_cleanup_weight=Decimal("0.3"),
    )
    policy_input = PolicyInput(
        "benchmark-policy-r1",
        policy,
        settings,
        revision_number=1,
        status="active",
    )
    securities = [
        SecurityInput(SecurityIdentity(ticker, "EQUITY"), i + 1)
        for i, ticker in enumerate(stock_tickers)
    ]
    securities.extend(
        (
            SecurityInput(SecurityIdentity("VB", "ETF", True), 459),
            SecurityInput(SecurityIdentity("VXF", "ETF", True), 460),
            SecurityInput(SecurityIdentity("VTI", "ETF"), 461),
            SecurityInput(SecurityIdentity("VXUS", "ETF"), 462),
        )
    )
    positions: list[PositionInput] = []
    lots: list[LotInput] = []
    transactions: list[TransactionInput] = []
    for index, ticker in enumerate(tickers):
        price = prices[ticker]
        assignment = SleeveAssignment("us", "direct_index")
        position_shares = Decimal(2500) / price
        positions.append(
            PositionInput(
                ticker,
                "EQUITY" if index < len(stock_tickers) else "ETF",
                index >= len(stock_tickers),
                position_shares
                + (
                    position_shares / Decimal(2500 // len(tickers) + (index < 2500 % len(tickers)))
                    - Decimal("0.01")
                    if index % 13 == 0
                    else Decimal("1e-24")
                ),
                1,
                AS_OF,
                Decimal(2500),
                assignment,
            )
        )
        count = 2500 // len(tickers) + (index < 2500 % len(tickers))
        for lot_index in range(count):
            shares = position_shares / Decimal(count)
            # Deliberate ST/LT gains/losses, near-basis lots and tiny DRIP cleanup lots.
            basis_factor = (
                Decimal("1.30")
                if (index + lot_index) % 11 == 0
                else Decimal("0.72")
                if (index + lot_index) % 7 == 0
                else Decimal("0.99")
                if lot_index % 3 == 0
                else Decimal("1.06")
            )
            basis_factor *= Decimal(1000 + rng.randint(-5, 5)) / Decimal(1000)
            acquired = date(2026, 8, 1) if lot_index % 4 == 0 else date(2023, 3, 1)
            if lot_index == count - 1 and index % 13 == 0:
                shares = Decimal("0.01")
                basis_factor = Decimal("0.95")
            lot_id = f"{ticker}-LOT-{lot_index:03d}"
            lots.append(
                LotInput(
                    ticker,
                    lot_id,
                    acquired,
                    shares,
                    price * basis_factor,
                    None,
                    "FAKE",
                    AS_OF,
                    False,
                    (),
                    1,
                )
            )
            if index < 40 and lot_index == 0:
                transactions.append(
                    TransactionInput(
                        f"HIST-{ticker}",
                        ticker,
                        "BUY",
                        datetime(2026, 9, 1, tzinfo=UTC),
                        date(2026, 9, 1),
                        shares,
                        -(price * shares),
                        True,
                        lot_id,
                        "FAKE",
                    )
                )
    quotes = [
        QuoteInput(
            t,
            prices[t] - Decimal("0.05"),
            prices[t] + Decimal("0.05"),
            prices[t],
            "FAKE",
            AS_OF,
            "good",
            1,
        )
        for t in tickers
    ]
    quotes.extend(
        (
            QuoteInput(
                "VTI", Decimal(250), Decimal("250.1"), Decimal("250.05"), "FAKE", AS_OF, "good", 1
            ),
            QuoteInput(
                "VXUS", Decimal(70), Decimal("70.1"), Decimal("70.05"), "FAKE", AS_OF, "good", 1
            ),
        )
    )
    exposures_list = []
    for ticker in ("VB", "VXF", "VTI", "VXUS"):
        exposures_list.extend(
            LookThroughExposureInput(ticker, dimension, key, weight, "fixture-v1", TRADE_DATE)
            for dimension, key, weight in (
                ("sector", "technology", Decimal("0.25")),
                ("sector", "healthcare", Decimal("0.20")),
                ("sector", "other", Decimal("0.55")),
                ("benchmark", "US_TOTAL", Decimal("1.00")),
            )
        )
        if ticker == "VB":
            members = stock_tickers[-50:]
        elif ticker == "VXF":
            members = stock_tickers[200:300]
        elif ticker == "VTI":
            members = stock_tickers[:100]
        else:
            members = tuple(f"INTL{i:03d}" for i in range(100))
        member_weight = Decimal(1) / Decimal(len(members))
        exposures_list.extend(
            LookThroughExposureInput(
                ticker,
                "security",
                member,
                Decimal(1) - member_weight * (len(members) - 1)
                if index == len(members) - 1
                else member_weight,
                "fixture-v1",
                TRADE_DATE,
            )
            for index, member in enumerate(members)
        )
    exposures_list.extend(
        LookThroughExposureInput("ITOT", dimension, key, weight, "fixture-v1", TRADE_DATE)
        for dimension, key, weight in (
            ("sector", "technology", Decimal("0.34")),
            ("sector", "healthcare", Decimal("0.33")),
            ("sector", "other", Decimal("0.33")),
            ("benchmark", "US_TOTAL", Decimal("1.00")),
        )
    )
    sector_keys = ("technology", "healthcare", "other")
    exposures_list.extend(
        LookThroughExposureInput(
            ticker,
            "sector",
            sector_keys[index % len(sector_keys)],
            Decimal(1),
            "fixture-v1",
            TRADE_DATE,
        )
        for index, ticker in enumerate(stock_tickers)
    )
    exposures = tuple(exposures_list)
    fingerprint = ";".join(
        f"{lot.broker_lot_id}:{lot.adjusted_unit_basis_usd}:{lot.shares}" for lot in lots
    )
    inputs = FinancialInputs(
        account=AccountInput(
            1,
            "benchmark-single-account",
            "Synthetic benchmark brokerage",
            "BROKERAGE",
            "taxable",
            "FAKE",
            AS_OF,
            Decimal(12000),
            Decimal(12000),
        ),
        source_generation=1,
        proposed_trade_date=TRADE_DATE,
        policy=policy_input,
        securities=tuple(securities),
        positions=tuple(positions),
        lots=tuple(lots),
        quotes=tuple(quotes),
        transactions=tuple(transactions),
        source_checksum=hashlib.sha256(fingerprint.encode()).hexdigest(),
        exposures=exposures,
        source_metadata=InputSourceMetadata(
            sync_complete=True,
            sync_started_at=AS_OF,
            sync_completed_at=AS_OF,
            transaction_history_complete=True,
            transaction_history_start_date=date(2025, 11, 5),
            transaction_history_end_date=TRADE_DATE,
            lookthrough_complete=True,
        ),
    )
    return _apply_benchmark_scenario(inputs, scenario)


ETF_PREFERENCE_SCENARIOS = (
    "harvest_replacement",
    "executed_loss_day_30",
    "executed_loss_day_31",
    "two_same_sleeve_losses",
)


def build_etf_preference_benchmark_inputs(scenario: str) -> FinancialInputs:
    """Build small deterministic ETF cases separately from the 21 full-size cases."""
    if scenario not in ETF_PREFERENCE_SCENARIOS:
        raise ValueError(f"unsupported ETF preference benchmark scenario: {scenario}")
    tickers = ("NEWETF", "ALTETF", "THIRDETF")
    held = {
        "harvest_replacement": tickers[:1],
        "two_same_sleeve_losses": tickers[:2],
    }.get(scenario, ())
    price = Decimal(100)
    cash = Decimal(0) if held else Decimal("1.25")
    transactions: tuple[TransactionInput, ...] = ()
    if not held:
        days = 30 if scenario == "executed_loss_day_30" else 31
        loss_date = TRADE_DATE - timedelta(days=days)
        transactions = (
            TransactionInput(
                "preferred-etf-loss",
                tickers[0],
                "SELL",
                AS_OF - timedelta(days=days),
                loss_date,
                Decimal(1),
                price,
                False,
                None,
                "FAKE",
                Decimal(-20),
            ),
        )
    allocation = AllocationPolicy(
        sleeves=(
            AllocationSleeve(
                "equity", target_pct=Decimal(100 if held else 90), drift_band_pp=Decimal(20)
            ),
            AllocationSleeve(
                "cash",
                cash_sleeve=True,
                target_pct=Decimal(0 if held else 10),
                drift_band_pp=Decimal(20),
            ),
        ),
        allowed_securities=tuple(
            AllowedSecurity(ticker, "equity", rank) for rank, ticker in enumerate(tickers)
        ),
    )
    settings = PolicySettings(
        short_term_tax_rate=Decimal("0.30"),
        long_term_tax_rate=Decimal("0.15"),
        min_tlh_loss_pct=Decimal(0),
        min_tlh_loss_usd=Decimal(0),
        gain_budget_usd=Decimal(0),
        max_incremental_tax_cost_usd=Decimal(0),
        max_sell_tickers_per_batch=max(1, len(held)),
        max_sell_lots_per_batch=max(1, len(held)),
        max_total_orders_per_batch=len(held) + 1,
        objective_band_weight=Decimal(0),
        objective_allocation_weight=Decimal(0 if held else 1),
        objective_tax_weight=Decimal(1 if held else 0),
        objective_cleanup_weight=Decimal(0),
    )
    prices = (price, price if held else Decimal(10), price)
    inputs = FinancialInputs(
        account=AccountInput(
            1,
            "benchmark-single-account",
            "Synthetic ETF benchmark",
            "BROKERAGE",
            "taxable",
            "FAKE",
            AS_OF,
            cash,
            cash,
        ),
        source_generation=1,
        proposed_trade_date=TRADE_DATE,
        policy=PolicyInput(f"benchmark-etf-preference-{scenario}-r1", allocation, settings),
        securities=tuple(SecurityInput(SecurityIdentity(ticker, "ETF")) for ticker in tickers),
        positions=tuple(
            PositionInput(
                ticker, "ETF", False, Decimal(1), 1, AS_OF, price, SleeveAssignment("equity", "etf")
            )
            for ticker in held
        ),
        lots=tuple(
            LotInput(
                ticker,
                f"{ticker}-LOSS",
                TRADE_DATE - timedelta(days=365),
                Decimal(1),
                price + Decimal(20),
                None,
                "FAKE",
                AS_OF,
                False,
                (),
                1,
            )
            for ticker in held
        ),
        quotes=tuple(
            QuoteInput(ticker, quote, quote, None, "FAKE", AS_OF, "good", 1)
            for ticker, quote in zip(tickers, prices, strict=True)
        ),
        transactions=transactions,
        source_checksum="",
        exposures=(),
        source_metadata=InputSourceMetadata(
            sync_complete=True,
            sync_started_at=AS_OF,
            sync_completed_at=AS_OF,
            transaction_history_complete=True,
            transaction_history_start_date=TRADE_DATE - timedelta(days=365),
            transaction_history_end_date=TRADE_DATE,
            lookthrough_complete=True,
        ),
    )
    return replace(inputs, source_checksum=hashlib.sha256(repr(inputs).encode()).hexdigest())
