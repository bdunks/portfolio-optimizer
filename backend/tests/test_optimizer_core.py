from __future__ import annotations

import time
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
from typing import Any, cast

import pytest

import app.optimizer.core as core_module
import app.optimizer.validation as validation_module
from app.domain.allocation import (
    AllocationPolicy,
    AllocationSleeve,
    AllowedSecurity,
    SecurityIdentity,
    SleeveAssignment,
)
from app.domain.decimal_math import exact_difference
from app.domain.financial_inputs import (
    ETRADE_SYNC_CANDIDATE_QUOTES_MODE,
    FinancialInputs,
    LookThroughExposureInput,
    LotInput,
    PositionInput,
    QuoteInput,
    SecurityInput,
    TransactionInput,
    financial_inputs_from_provenance,
)
from app.domain.portfolio_accounting import (
    ConsolidatedLeg,
    LotAllocation,
    evaluate_portfolio,
    mark_price_from_quote,
    planning_mark_fraction_from_inputs,
)
from app.domain.wash import (
    ProposedBuy,
    ProposedLotSale,
    WashAssessmentDeadlineError,
    WashSaleAssessment,
)
from app.optimizer.core import OptimizerRequest, optimize_worker, resolve_subset
from app.optimizer.validation import (
    read_objective_policy,
    validate_candidate,
)
from tests.optimizer_test_support import fee_safety_inputs as _fee_safety_inputs
from tests.optimizer_test_support import fund_inputs as _fund_inputs
from tests.optimizer_test_support import inputs as _inputs
from tests.optimizer_test_support import shared_funding_case as _shared_funding_case
from tests.optimizer_test_support import wash_clearance_inputs as _wash_clearance_inputs

TRADE_DATE = date(2026, 11, 13)
NOW = datetime(2026, 11, 13, 16, 0, tzinfo=UTC)


def _ranked_buy_inputs(cash_usd: Decimal) -> FinancialInputs:
    inputs = _inputs()
    allocation = replace(
        inputs.policy.allocation,
        allowed_securities=(
            AllowedSecurity("NEWETF", "equity", 0),
            AllowedSecurity("ALTETF", "equity", 1),
        ),
    )
    settings = replace(
        inputs.policy.settings,
        objective_allocation_weight=Decimal(1),
        objective_tax_weight=Decimal(0),
    )
    return replace(
        inputs,
        account=replace(inputs.account, cash_usd=cash_usd, settled_buying_power_usd=cash_usd),
        policy=replace(inputs.policy, allocation=allocation, settings=settings),
        securities=(*inputs.securities, SecurityInput(SecurityIdentity("ALTETF", "ETF"))),
        positions=(),
        lots=(),
        quotes=(
            *inputs.quotes,
            QuoteInput("ALTETF", Decimal(10), Decimal(10), None, "TEST", NOW, "good", 1),
        ),
    )


def _buy_only_components_case() -> FinancialInputs:
    inputs = _inputs()
    other_etf = SecurityInput(SecurityIdentity("OTHERETF", "ETF"))
    allocation = replace(
        inputs.policy.allocation,
        allowed_securities=(
            *inputs.policy.allocation.allowed_securities,
            AllowedSecurity("OTHERETF", "equity", 0),
        ),
    )
    return replace(
        inputs,
        account=replace(
            inputs.account, cash_usd=Decimal(500), settled_buying_power_usd=Decimal(500)
        ),
        policy=replace(inputs.policy, allocation=allocation),
        securities=(*inputs.securities, other_etf),
        quotes=(
            *inputs.quotes,
            QuoteInput("OTHERETF", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
        ),
        exposures=(
            *inputs.exposures,
            LookThroughExposureInput(
                "OTHERETF", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE
            ),
            LookThroughExposureInput("OTHERETF", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
        ),
    )


def _drift_test_inputs(equity_value: int, cash_value: int) -> FinancialInputs:
    inputs = _inputs()
    shares = Decimal(equity_value) / Decimal(50)
    sleeve_rows = (
        AllocationSleeve(
            "equity",
            direct_index_container=True,
            target_pct=Decimal(50),
            drift_band_pp=Decimal(5),
        ),
        AllocationSleeve(
            "cash",
            cash_sleeve=True,
            target_pct=Decimal(50),
            drift_band_pp=Decimal(5),
        ),
    )
    allocation = replace(
        inputs.policy.allocation,
        sleeves=sleeve_rows,
        us_etf_target_pct=Decimal(0),
    )
    first_position = replace(
        inputs.positions[0],
        shares=shares,
        market_value_usd=Decimal(equity_value),
        assignment=SleeveAssignment("equity", "direct_index"),
    )
    lots = (
        replace(
            inputs.lots[0],
            shares=shares,
            adjusted_unit_basis_usd=Decimal(55),
        ),
    )
    return replace(
        inputs,
        account=replace(
            inputs.account,
            cash_usd=Decimal(cash_value),
            settled_buying_power_usd=Decimal(cash_value),
        ),
        policy=replace(inputs.policy, allocation=allocation),
        positions=(first_position,),
        lots=lots,
        quotes=tuple(
            replace(quote, bid_usd=Decimal(50), ask_usd=Decimal(50)) for quote in inputs.quotes
        ),
    )


def _us_mix_sale_inputs(
    *,
    cash_usd: Decimal = Decimal(0),
    min_tlh_loss_usd: Decimal = Decimal(0),
    min_tlh_loss_pct: Decimal = Decimal(0),
) -> FinancialInputs:
    inputs = _inputs()
    equity = replace(inputs.positions[0], shares=Decimal(3), market_value_usd=Decimal(300))
    equity_lot = replace(inputs.lots[0], shares=Decimal(1))
    etf = replace(
        equity,
        ticker="VTI",
        asset_type="ETF",
        shares=Decimal(7),
        market_value_usd=Decimal(700),
        assignment=SleeveAssignment("equity", "etf"),
    )
    etf_lot = replace(
        inputs.lots[0],
        ticker="VTI",
        broker_lot_id="vti-loss-lot",
        shares=Decimal(1),
    )
    allocation = replace(
        inputs.policy.allocation,
        us_etf_target_pct=Decimal(50),
        allowed_securities=(
            *inputs.policy.allocation.allowed_securities,
            AllowedSecurity("VTI", "equity", 1),
        ),
    )
    settings = replace(
        inputs.policy.settings,
        max_sell_tickers_per_batch=1,
        min_tlh_loss_usd=min_tlh_loss_usd,
        min_tlh_loss_pct=min_tlh_loss_pct,
        objective_band_weight=Decimal(0),
        objective_allocation_weight=Decimal(1),
        objective_tax_weight=Decimal(0),
        objective_cleanup_weight=Decimal(0),
    )
    return replace(
        inputs,
        account=replace(inputs.account, cash_usd=cash_usd),
        policy=replace(
            inputs.policy,
            allocation=allocation,
            settings=settings,
        ),
        securities=(*inputs.securities, SecurityInput(SecurityIdentity("VTI", "ETF"))),
        positions=(equity, etf),
        lots=(equity_lot, etf_lot),
        quotes=(
            *inputs.quotes,
            QuoteInput("VTI", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
        ),
        exposures=(
            *inputs.exposures,
            LookThroughExposureInput(
                "VTI", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE
            ),
            LookThroughExposureInput("VTI", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
        ),
    )


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("gain_sale", "buy_not_highest_ranked_eligible:equity:ALTETF:NEWETF"),
        ("nontradable", "buy_not_highest_ranked_eligible:equity:ALTETF:NEWETF"),
        ("missing_mark", "buy_not_highest_ranked_eligible:equity:ALTETF:NEWETF"),
        ("missing_security", "buy_not_highest_ranked_eligible:equity:ALTETF:NEWETF"),
        ("unfundable", "buy_not_highest_ranked_eligible:equity:ALTETF:NEWETF"),
        ("unsold_loss_lot", "buy_not_highest_ranked_eligible:equity:ALTETF:NEWETF"),
        ("split", "multiple_buy_tickers_in_sleeve:equity"),
        ("orphan_harvest", "etf_tlh_replacement_missing:NEWETF:ALTETF"),
    ],
)
def test_owner_rejects_rank_split_and_orphan_violations(case: str, reason: str) -> None:
    cash = Decimal(1 if case == "unfundable" else 100)
    inputs = _ranked_buy_inputs(cash)
    lower_buy = ConsolidatedLeg(
        "buy:ALTETF", "BUY", "ALTETF", Decimal("0.01"), Decimal(10), sequence=1
    )
    legs = (lower_buy,)
    if case in {"gain_sale", "orphan_harvest", "unsold_loss_lot"}:
        base = _inputs()
        lot = replace(
            base.lots[0],
            ticker="NEWETF",
            adjusted_unit_basis_usd=Decimal(99 if case == "gain_sale" else 110),
        )
        inputs = replace(
            inputs,
            lots=(lot,),
            positions=(
                replace(
                    base.positions[0],
                    ticker="NEWETF",
                    asset_type="ETF",
                    assignment=SleeveAssignment("equity", "etf"),
                ),
            ),
            policy=replace(
                inputs.policy,
                settings=replace(
                    inputs.policy.settings,
                    gain_budget_usd=Decimal(1),
                    max_incremental_tax_cost_usd=Decimal(1),
                ),
            ),
        )
        if case != "unsold_loss_lot":
            quantity = Decimal("0.01")
            sale = ConsolidatedLeg(
                "sell:NEWETF",
                "SELL",
                "NEWETF",
                quantity,
                Decimal(100),
                (LotAllocation(lot.broker_lot_id, quantity),),
            )
            if case == "gain_sale":
                legs = (sale, lower_buy)
            else:
                legs = (sale,)
                # The same actual partial loss unlocks its ranked replacement.
                replacement = replace(
                    lower_buy, shares=Decimal("0.10"), depends_on_leg_ids=(sale.leg_id,)
                )
                replaced = validate_candidate(inputs, (sale, replacement))
                assert replaced.accepted, replaced.reasons
    elif case in {"nontradable", "missing_security"}:
        inputs = replace(
            inputs,
            securities=tuple(
                replace(row, tradable=False) if row.identity.ticker == "NEWETF" else row
                for row in inputs.securities
                if case != "missing_security" or row.identity.ticker != "NEWETF"
            ),
        )
    elif case == "missing_mark":
        inputs = replace(
            inputs, quotes=tuple(row for row in inputs.quotes if row.ticker != "NEWETF")
        )
    elif case == "unfundable":
        price = Decimal("100.01")
        inputs = replace(
            inputs,
            quotes=tuple(
                replace(row, bid_usd=price, ask_usd=price) if row.ticker == "NEWETF" else row
                for row in inputs.quotes
            ),
        )
    elif case == "split":
        legs = (
            ConsolidatedLeg("buy:NEWETF", "BUY", "NEWETF", Decimal("0.01"), Decimal(100)),
            lower_buy,
        )

    validation = validate_candidate(inputs, legs)
    assert not validation.accepted
    assert reason in validation.reasons


@pytest.mark.parametrize("basis", [90, 100, 110])
def test_completion_funds_are_held_at_any_sign(basis: int) -> None:
    inputs = _inputs()
    lot = replace(inputs.lots[0], ticker="VB", adjusted_unit_basis_usd=Decimal(basis))
    inputs = replace(
        inputs,
        securities=(
            *inputs.securities,
            SecurityInput(SecurityIdentity("VB", "ETF", is_completion_etf=True)),
        ),
        positions=(
            replace(inputs.positions[0], ticker="VB", asset_type="ETF", is_completion_etf=True),
        ),
        lots=(lot,),
        quotes=(*inputs.quotes, replace(inputs.quotes[0], ticker="VB")),
    )
    sale = ConsolidatedLeg(
        "sell:VB",
        "SELL",
        "VB",
        Decimal(1),
        Decimal(100),
        (LotAllocation(lot.broker_lot_id, Decimal(1)),),
    )
    validation = validate_candidate(inputs, (sale,))
    assert "protected_completion_fund:VB:loss-lot" in validation.reasons
    assert not optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10).legs


@pytest.mark.parametrize(
    ("basis", "position_type"), [(90, "EQUITY"), (100, "EQUITY"), (110, "EQUITY"), (110, "ETF")]
)
def test_unknown_whole_us_alignment_defers_all_stock_sales_but_not_cash(
    basis: int, position_type: str
) -> None:
    inputs = _inputs()
    inputs = replace(
        inputs,
        positions=(replace(inputs.positions[0], asset_type=position_type),),
        lots=(replace(inputs.lots[0], adjusted_unit_basis_usd=Decimal(basis)),),
        account=replace(
            inputs.account, cash_usd=Decimal(500), settled_buying_power_usd=Decimal(500)
        ),
    )
    inputs = _with_policy_settings(
        inputs,
        gain_budget_usd=None,
        max_incremental_tax_cost_usd=None,
        objective_allocation_weight=Decimal(1),
    )
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    assert [(leg.side, leg.ticker) for leg in result.legs] == [("BUY", "NEWETF")]
    assert any("whole-US alignment is unknown" in warning for warning in result.metadata.warnings)
    assert result.status == "ready"
    assert result.metadata.tax_region_search_complete
    assert result.metadata.tax_regions_considered == result.metadata.tax_regions_solved == 0
    assert result.metadata.solver_statuses == ()
    sale = ConsolidatedLeg(
        "sell", "SELL", "AAPL", Decimal(1), Decimal(100), (LotAllocation("loss-lot", Decimal(1)),)
    )
    assert (
        "di_sale_deferred_whole_us_alignment_unknown:AAPL:loss-lot"
        in validate_candidate(inputs, (sale,)).reasons
    )
    assert (
        resolve_subset(OptimizerRequest(inputs), ("loss-lot",), time.monotonic() + 10).status
        == "infeasible"
    )


def test_worker_uses_marked_value_when_sale_quote_differs() -> None:
    inputs = _us_mix_sale_inputs()
    equity, cash = inputs.policy.allocation.sleeves
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            replace(equity, target_pct=Decimal(100), drift_band_pp=Decimal(5)),
            replace(cash, target_pct=Decimal(0), drift_band_pp=Decimal(5)),
        ),
    )
    inputs = replace(
        inputs,
        policy=replace(
            inputs.policy,
            allocation=allocation,
            settings=replace(inputs.policy.settings, objective_tax_weight=Decimal(1)),
        ),
        positions=(
            replace(inputs.positions[0], shares=Decimal(30), market_value_usd=Decimal(30)),
            replace(inputs.positions[1], shares=Decimal(70), market_value_usd=Decimal(70)),
        ),
        lots=(
            replace(
                inputs.lots[0],
                shares=Decimal(30),
                adjusted_unit_basis_usd=Decimal(2),
            ),
            replace(
                inputs.lots[1],
                shares=Decimal(56),
                adjusted_unit_basis_usd=Decimal("2.04"),
            ),
        ),
        quotes=tuple(
            replace(quote, bid_usd=Decimal(1), ask_usd=Decimal(1))
            if quote.ticker == "AAPL"
            else replace(quote, bid_usd=Decimal("1.04"), ask_usd=Decimal("1.04"))
            if quote.ticker == "VTI"
            else quote
            for quote in inputs.quotes
        ),
    )
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    assert {leg.ticker for leg in result.legs if leg.side == "SELL"} == {"VTI"}
    sell = next(leg for leg in result.legs if leg.side == "SELL")
    assert sell.estimated_unit_price_usd == Decimal("1.04")
    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted, validation.reasons
    assert validation.evaluation is not None
    vti = next(
        position
        for position in validation.evaluation.proposed.positions
        if position.ticker == "VTI"
    )
    assert vti.market_value_usd == Decimal(70) - sell.shares


def test_worker_excludes_immaterial_etf_loss_from_cleanup() -> None:
    inputs = _us_mix_sale_inputs(
        cash_usd=Decimal(100),
        min_tlh_loss_usd=Decimal(100),
        min_tlh_loss_pct=Decimal(3),
    )
    inputs = replace(
        inputs,
        lots=tuple(
            replace(lot, adjusted_unit_basis_usd=Decimal("100.5")) if lot.ticker == "VTI" else lot
            for lot in inputs.lots
        ),
    )
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "no_trade"
    assert result.legs == ()


def test_worker_requires_persisted_objective_settings() -> None:

    result = optimize_worker(
        OptimizerRequest(_inputs(objective_settings=False)), time.monotonic() + 1
    )

    assert result.status == "configuration_required"
    assert "configuration_required:objective_band_weight" in result.metadata.warnings
    assert result.legs == ()


def test_objective_policy_reads_typed_objective_decimals() -> None:
    config, reasons = read_objective_policy(_inputs())

    assert config is not None
    assert reasons == ()
    assert config.weight("objective_tax_weight") == Decimal(1)
    assert set(dict(config.weights)) == {
        "objective_band_weight",
        "objective_allocation_weight",
        "objective_tax_weight",
        "objective_cleanup_weight",
    }


def test_owner_applies_market_value_pricing_with_zero_fee_and_wash_check() -> None:

    inputs = _fund_inputs(retired=True)
    inputs = replace(
        inputs,
        lots=(replace(inputs.lots[0], adjusted_unit_basis_usd=Decimal(101)),),
        quotes=tuple(
            replace(row, bid_usd=Decimal(99), ask_usd=Decimal(101)) if row.ticker == "FUND" else row
            for row in inputs.quotes
        ),
    )
    sale = ConsolidatedLeg(
        "sell:FUND",
        "SELL",
        "FUND",
        Decimal(1),
        Decimal(100),
        (LotAllocation("loss-lot", Decimal(1)),),
        (),
        0,
        ("sale:FUND",),
    )

    result = validate_candidate(inputs, (sale,))

    assert result.accepted, result.reasons
    assert result.evaluation is not None
    assert result.evaluation.realized_st_usd == Decimal(-1)
    assert result.evaluation.proposed.cash_usd == Decimal(100)
    assert result.evaluation.proposed.portfolio_total_usd == Decimal(1000)
    assert result.estimated_trading_cost_usd == Decimal(0)

    wash_inputs = replace(
        inputs,
        transactions=(
            TransactionInput(
                "recent-fund-buy",
                "FUND",
                "BUY",
                NOW - timedelta(days=10),
                TRADE_DATE - timedelta(days=10),
                Decimal(1),
                Decimal(100),
                True,
                "untracked-recent-lot",
                "TEST",
            ),
        ),
    )
    wash_result = validate_candidate(wash_inputs, (sale,))

    assert not wash_result.accepted
    assert any(
        reason.startswith("wash_sale_ineligible:FUND:loss-lot:") for reason in wash_result.reasons
    )


def test_worker_blocks_positive_gain_lots_under_zero_gain_budget() -> None:

    inputs = _fund_inputs()

    assert inputs.policy.settings.gain_budget_usd == Decimal(0)
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            replace(
                inputs.policy.allocation.sleeves[0],
                target_pct=Decimal(0),
                drift_band_pp=Decimal(100),
            ),
            replace(
                inputs.policy.allocation.sleeves[1],
                target_pct=Decimal(100),
                drift_band_pp=Decimal(100),
            ),
        ),
    )
    inputs = replace(
        inputs,
        positions=(replace(inputs.positions[0], shares=Decimal(1), market_value_usd=Decimal(100)),),
        lots=(
            replace(
                inputs.lots[0],
                shares=Decimal(1),
                adjusted_unit_basis_usd=Decimal(99),
            ),
        ),
        policy=replace(
            inputs.policy,
            allocation=allocation,
        ),
    )

    blocked = optimize_worker(
        OptimizerRequest(inputs, sell_lot_ids=("loss-lot",)), time.monotonic() + 10
    )
    assert blocked.status == "infeasible"
    assert "selected_lot_not_eligible:loss-lot" in blocked.metadata.warnings

    loss_inputs = replace(
        inputs,
        lots=(replace(inputs.lots[0], adjusted_unit_basis_usd=Decimal(101)),),
    )
    result = optimize_worker(
        OptimizerRequest(loss_inputs, sell_lot_ids=("loss-lot",)), time.monotonic() + 10
    )

    assert result.status == "ready", (result.metadata.warnings, result.metadata.solver_statuses)
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    assert len(sells) == 1
    assert sells[0].shares == Decimal(1)
    validation = validate_candidate(loss_inputs, result.legs)
    assert validation.accepted, validation.reasons
    assert validation.evaluation is not None
    assert validation.evaluation.realized_st_usd == Decimal(-1)
    assert "etf_tlh" in result.metadata.candidate_types


def test_nonterminating_lot_gain_validation_uses_exact_sign_and_tax() -> None:
    inputs = _fund_inputs()
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            replace(
                inputs.policy.allocation.sleeves[0],
                target_pct=Decimal(0),
                drift_band_pp=Decimal(100),
            ),
            replace(
                inputs.policy.allocation.sleeves[1],
                target_pct=Decimal(100),
                drift_band_pp=Decimal(100),
            ),
        ),
    )
    base_inputs = replace(
        inputs,
        positions=(replace(inputs.positions[0], shares=Decimal(3), market_value_usd=Decimal(1)),),
        lots=(
            replace(
                inputs.lots[0],
                shares=Decimal(3),
                adjusted_unit_basis_usd=Decimal("0.333333333333"),
                broker_total_cost_usd=Decimal(1),
            ),
        ),
        policy=replace(
            inputs.policy,
            allocation=allocation,
            settings=replace(inputs.policy.settings, short_term_tax_rate=Decimal("0.29")),
        ),
    )

    def at_price(price: Decimal) -> FinancialInputs:
        return replace(
            base_inputs,
            quotes=tuple(
                replace(quote, bid_usd=price, ask_usd=price) if quote.ticker == "FUND" else quote
                for quote in base_inputs.quotes
            ),
        )

    positive_price = Decimal("0.3333333333335")
    sale = ConsolidatedLeg(
        "tiny-positive-sale",
        "SELL",
        "FUND",
        Decimal(1),
        positive_price,
        selected_lots=(LotAllocation("loss-lot", Decimal(1)),),
    )
    rejected = validate_candidate(at_price(positive_price), (sale,))
    assert not rejected.accepted
    assert "gain_budget_usd_exceeded" in rejected.reasons
    assert "max_incremental_tax_cost_exceeded" in rejected.reasons
    assert rejected.evaluation is not None
    assert rejected.evaluation.realized_st_exact_usd == Fraction(1, 6_000_000_000_000)
    assert "nonterminating_lot_realized_pl_reported_to_12_decimal_places" in rejected.warnings

    negative_price = Decimal("0.3333333333332")
    loss_sale = replace(sale, leg_id="tiny-negative-sale", estimated_unit_price_usd=negative_price)
    validation = validate_candidate(at_price(negative_price), (loss_sale,))
    assert validation.accepted, validation.reasons
    assert validation.evaluation is not None
    assert validation.evaluation.realized_st_exact_usd == Fraction(negative_price) - Fraction(1, 3)
    assert validation.objective_value_exact is not None
    assert validation.objective_value_exact < 0
    assert "nonterminating_lot_realized_pl_reported_to_12_decimal_places" in validation.warnings


def test_consolidated_multi_lot_sell_preserves_exact_gross_and_zero_fee() -> None:

    inputs = _fund_inputs()
    settings = replace(
        inputs.policy.settings,
        gain_budget_usd=Decimal(4),
        max_incremental_tax_cost_usd=Decimal(2),
    )
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            replace(
                inputs.policy.allocation.sleeves[0],
                target_pct=Decimal(0),
                drift_band_pp=Decimal(100),
            ),
            replace(
                inputs.policy.allocation.sleeves[1],
                target_pct=Decimal(100),
                drift_band_pp=Decimal(100),
            ),
        ),
    )
    short_lot = replace(
        inputs.lots[0],
        shares=Decimal(1),
        adjusted_unit_basis_usd=Decimal(102),
    )
    long_lot = replace(
        short_lot,
        broker_lot_id="long-lot",
        acquired_date=TRADE_DATE - timedelta(days=400),
    )
    inputs = replace(
        inputs,
        positions=(replace(inputs.positions[0], shares=Decimal(2), market_value_usd=Decimal(200)),),
        lots=(short_lot, long_lot),
        policy=replace(
            inputs.policy,
            allocation=allocation,
            settings=settings,
        ),
    )
    sale = ConsolidatedLeg(
        "sell:FUND",
        "SELL",
        "FUND",
        Decimal(2),
        Decimal(100),
        (LotAllocation("loss-lot", Decimal(1)), LotAllocation("long-lot", Decimal(1))),
        (),
        0,
        ("sale:FUND",),
    )

    result = validate_candidate(inputs, (sale,))

    assert result.accepted, result.reasons
    assert result.evaluation is not None
    assert result.evaluation.realized_st_usd == Decimal(-2)
    assert result.evaluation.realized_lt_usd == Decimal(-2)
    assert result.evaluation.proposed.cash_usd == Decimal(200)
    assert result.evaluation.proposed.portfolio_total_usd == Decimal(200)
    assert result.estimated_trading_cost_usd == Decimal(0)


def test_buy_allowed_security_validation_preserves_unrelated_equity_and_cash_exactly() -> None:
    inputs = _inputs()
    cash = Decimal("500.000000000000000000000000001")
    sleeves = (
        AllocationSleeve(
            "equity",
            direct_index_container=True,
            target_pct=Decimal(65),
            drift_band_pp=Decimal(50),
        ),
        AllocationSleeve("international", target_pct=Decimal(15), drift_band_pp=Decimal(50)),
        AllocationSleeve(
            "cash",
            cash_sleeve=True,
            target_pct=Decimal(20),
            drift_band_pp=Decimal(50),
        ),
    )
    allocation = replace(
        inputs.policy.allocation,
        sleeves=sleeves,
        allowed_securities=(
            *(row for row in inputs.policy.allocation.allowed_securities if row.ticker != "NEWETF"),
            AllowedSecurity("NEWETF", "international", 0),
        ),
    )
    inputs = replace(
        inputs,
        account=replace(inputs.account, cash_usd=cash, settled_buying_power_usd=cash),
        policy=replace(inputs.policy, allocation=allocation),
    )
    buy = ConsolidatedLeg("buy:NEWETF", "BUY", "NEWETF", Decimal(2), Decimal(100))

    validation = validate_candidate(inputs, (buy,))

    assert validation.accepted, validation.reasons
    assert validation.evaluation is not None
    proposed = validation.evaluation.proposed
    assert dict(proposed.sleeve_values_usd)["international"] == Decimal(200)
    assert proposed.cash_usd == Decimal("300.000000000000000000000000001")
    assert dict(proposed.sleeve_values_usd)["equity"] == Decimal(1000)
    assert next(
        position.assignment for position in proposed.positions if position.ticker == "NEWETF"
    ) == SleeveAssignment("international")


def test_validator_rejects_buy_funding_shortfall_with_zero_fee() -> None:

    inputs = _inputs()
    inputs = replace(
        inputs,
        account=replace(
            inputs.account,
            cash_usd=Decimal(99),
            settled_buying_power_usd=Decimal(99),
        ),
    )
    buy = ConsolidatedLeg(
        "buy:NEWETF",
        "BUY",
        "NEWETF",
        Decimal(1),
        Decimal(100),
        (),
        (),
        1,
        ("buy:NEWETF",),
    )

    result = validate_candidate(inputs, (buy,))

    assert not result.accepted
    assert result.reasons == ("accounting:insufficient_cash",)
    assert result.evaluation is None

    exact_cash_inputs = replace(
        inputs,
        account=replace(
            inputs.account,
            cash_usd=Decimal(100),
            settled_buying_power_usd=Decimal(100),
        ),
    )
    assert validate_candidate(exact_cash_inputs, (buy,)).accepted


@pytest.mark.parametrize(
    ("equity_value", "cash_value", "side", "shares", "in_bounds"),
    [
        (700, 300, "SELL", 5, True),
        (700, 300, "SELL", 6, False),
        (300, 700, "BUY", 5, True),
        (300, 700, "BUY", 6, False),
    ],
)
def test_validator_enforces_asymmetric_sleeve_bounds_and_boundaries(
    equity_value: int,
    cash_value: int,
    side: str,
    shares: int,
    in_bounds: bool,
) -> None:

    inputs = _drift_test_inputs(equity_value, cash_value)
    leg = (
        ConsolidatedLeg(
            "sell:AAPL",
            "SELL",
            "AAPL",
            Decimal(shares),
            Decimal(50),
            (LotAllocation("loss-lot", Decimal(shares)),),
            (),
            0,
            ("sale:AAPL",),
        )
        if side == "SELL"
        else ConsolidatedLeg(
            "buy:NEWETF", "BUY", "NEWETF", Decimal(shares), Decimal(50), (), (), 1, ("buy:NEWETF",)
        )
    )

    validation = validate_candidate(inputs, (leg,))

    assert ("sleeve_drift_worsened:equity" not in validation.reasons) is in_bounds
    if side == "BUY":
        assert validation.accepted is in_bounds
    else:
        assert not validation.accepted  # DI sales are deferred even inside bounds.


@pytest.mark.parametrize(
    ("case", "expected_reason"),
    [
        ("untradable", "security_not_tradable:AAPL"),
        ("bad_quote", "frozen_quote_stale_or_unusable:AAPL"),
        ("future_quote", "frozen_quote_stale_or_unusable:AAPL"),
        ("wrong_quote_generation", "frozen_quote_stale_or_unusable:AAPL"),
        ("execution_price", "execution_price_not_frozen_quote_derivation:AAPL"),
        ("unknown_sync", "source_sync_incomplete_or_unknown"),
        ("stale_position", "frozen_position_stale:AAPL"),
        ("stale_lot", "frozen_lot_stale:AAPL:loss-lot"),
    ],
)
def test_owner_rechecks_frozen_tradability_and_quote_provenance(
    case: str, expected_reason: str
) -> None:

    inputs = _drift_test_inputs(700, 300)
    leg = ConsolidatedLeg(
        "sell:AAPL",
        "SELL",
        "AAPL",
        Decimal(1),
        Decimal(50),
        (LotAllocation("loss-lot", Decimal(1)),),
        (),
        0,
        ("sale:AAPL",),
    )
    if case == "untradable":
        inputs = replace(
            inputs,
            securities=tuple(
                replace(row, tradable=False) if row.identity.ticker == "AAPL" else row
                for row in inputs.securities
            ),
        )
    elif case in {"bad_quote", "future_quote", "wrong_quote_generation"}:
        inputs = replace(
            inputs,
            quotes=tuple(
                replace(
                    row,
                    quality="bad" if case == "bad_quote" and row.ticker == "AAPL" else row.quality,
                    as_of=NOW + timedelta(seconds=1)
                    if case == "future_quote" and row.ticker == "AAPL"
                    else row.as_of,
                    sync_generation=0
                    if case == "wrong_quote_generation" and row.ticker == "AAPL"
                    else row.sync_generation,
                )
                if row.ticker == "AAPL"
                else row
                for row in inputs.quotes
            ),
        )
    elif case == "execution_price":
        leg = replace(leg, estimated_unit_price_usd=Decimal("50.01"))
    elif case == "unknown_sync":
        inputs = replace(
            inputs, source_metadata=replace(inputs.source_metadata, sync_complete=None)
        )
    elif case == "stale_position":
        inputs = replace(
            inputs,
            positions=tuple(
                replace(row, sync_generation=0) if row.ticker == "AAPL" else row
                for row in inputs.positions
            ),
        )
    elif case == "stale_lot":
        inputs = replace(inputs, lots=(replace(inputs.lots[0], sync_generation=0),))

    validation = validate_candidate(inputs, (leg,))

    assert not validation.accepted
    assert expected_reason in validation.reasons


def test_validation_catches_wash_owner_deadline_and_rejects_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    deadline = time.monotonic() + 10
    forwarded_deadlines: list[float | None] = []

    def expired_assessment(
        _inputs: FinancialInputs,
        proposed_sales: tuple[ProposedLotSale, ...],
        proposed_buys: tuple[ProposedBuy, ...] = (),
        *,
        deadline: float | None = None,
    ) -> tuple[WashSaleAssessment, ...]:
        assert proposed_sales == ()
        assert proposed_buys == ()
        forwarded_deadlines.append(deadline)
        raise WashAssessmentDeadlineError("wash-sale assessment deadline exceeded")

    monkeypatch.setattr(validation_module, "assess_wash_sales", expired_assessment)
    validation = validate_candidate(_inputs(), (), deadline)

    assert not validation.accepted
    assert validation.reasons == ("validation_deadline_exceeded",)
    assert validation.wash_assessments == ()
    assert forwarded_deadlines == [deadline]


def test_cash_only_repairs_a_breach_even_when_a_swap_would_fill_all_orders() -> None:
    inputs = _harvest_inputs((("FUND", "alpha", 150), ("B", "beta", 90)), (("NEW", "FUND"), ("B",)))
    alpha, beta, cash = inputs.policy.allocation.sleeves
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            replace(alpha, target_pct=Decimal(35), drift_band_pp=Decimal(5)),
            replace(beta, target_pct=Decimal(55), drift_band_pp=Decimal(5)),
            replace(cash, target_pct=Decimal(10), drift_band_pp=Decimal(10)),
        ),
    )
    inputs = replace(
        inputs,
        policy=replace(inputs.policy, allocation=allocation),
        account=replace(
            inputs.account, cash_usd=Decimal(100), settled_buying_power_usd=Decimal(50)
        ),
    )
    inputs = _with_policy_settings(
        inputs, max_total_orders_per_batch=2, objective_cleanup_weight=Decimal(100)
    )
    request = OptimizerRequest(inputs)
    result = optimize_worker(request, time.monotonic() + 10)
    assert result.status == "ready"
    assert result.metadata.cash_only_legs == result.legs
    assert [(leg.side, leg.ticker, leg.shares) for leg in result.legs] == [
        ("BUY", "B", Decimal("0.50"))
    ]
    assert not result.legs[0].depends_on_leg_ids
    fixed = resolve_subset(request, ("FUND",), time.monotonic() + 10)
    assert fixed.metadata.selected_lot_ids == ("FUND",)
    assert fixed.metadata.cash_only_legs is None
    assert [(leg.side, leg.ticker) for leg in fixed.legs] == [("SELL", "FUND"), ("BUY", "NEW")]
    empty = resolve_subset(request, (), time.monotonic() + 10)
    assert empty.status == "ready"
    assert empty.metadata.solver_statuses == ()
    assert empty.metadata.cash_only_legs is None
    assert empty.legs == result.legs
    expanded = _with_policy_settings(inputs, max_total_orders_per_batch=3)
    both = optimize_worker(OptimizerRequest(expanded), time.monotonic() + 10)
    assert both.metadata.cash_only_legs == result.legs
    assert {leg.ticker: leg.shares for leg in both.legs} == {
        "FUND": Decimal(1),
        "NEW": Decimal(1),
        "B": Decimal("0.50"),
    }
    assert validate_candidate(expanded, both.legs).accepted


def test_cash_floor_and_settled_funds_both_limit_a_buy() -> None:
    inputs = _ranked_buy_inputs(Decimal(100))
    equity, cash = inputs.policy.allocation.sleeves
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            replace(equity, target_pct=Decimal(60), drift_band_pp=Decimal(0)),
            replace(cash, target_pct=Decimal(40), drift_band_pp=Decimal(0)),
        ),
    )
    inputs = replace(inputs, policy=replace(inputs.policy, allocation=allocation))
    funded = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    assert [buy.shares for buy in funded.legs] == [Decimal("0.60")]
    blocked = replace(
        inputs, account=replace(inputs.account, settled_buying_power_usd=Decimal("0.99"))
    )
    waited = optimize_worker(OptimizerRequest(blocked), time.monotonic() + 10)
    assert waited.status == "no_trade"
    assert waited.legs == ()


def test_no_trade_preserves_baseline_objective() -> None:

    inputs = _inputs()
    inputs = replace(inputs, lots=(replace(inputs.lots[0], adjusted_unit_basis_usd=Decimal(100)),))

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "no_trade"
    assert result.legs == ()
    assert result.metadata.objective_value == result.metadata.baseline_objective_value


def test_uncapped_gain_budget_and_cleanup_weight_cannot_sell_etf_gains() -> None:
    inputs = _fund_inputs(retired=True)
    inputs = replace(inputs, lots=(replace(inputs.lots[0], adjusted_unit_basis_usd=Decimal(10)),))
    inputs = _with_policy_settings(
        inputs,
        gain_budget_usd=None,
        max_incremental_tax_cost_usd=None,
        objective_cleanup_weight=Decimal(100),
    )
    assert not optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10).legs


def test_worker_never_publishes_no_trade_when_baseline_is_infeasible() -> None:

    inputs = _inputs()
    inputs = replace(inputs, lots=(replace(inputs.lots[0], adjusted_unit_basis_usd=Decimal(100)),))
    inputs = replace(
        inputs,
        policy=replace(
            inputs.policy,
            settings=replace(inputs.policy.settings, max_incremental_tax_cost_usd=Decimal(-1)),
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "infeasible"
    assert result.legs == ()
    assert "max_incremental_tax_cost_exceeded" in result.metadata.warnings
    assert not result.metadata.tax_region_search_complete
    assert result.metadata.solver_statuses == ()


def test_connected_sell_groups_and_shared_buy_emit_one_exactly_scored_opportunity() -> None:
    inputs, _fixture_legs = _shared_funding_case()
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    buys = [leg for leg in result.legs if leg.side == "BUY"]
    assert {leg.ticker for leg in sells} == {"FUND", "SECOND"}
    assert len(buys) == 1
    buy = buys[0]
    assert buy.ticker == "NEWETF"
    assert set(buy.depends_on_leg_ids) == {leg.leg_id for leg in sells}
    assert {leg.group_ids for leg in result.legs} == {("sale:FUND",)}

    baseline = validate_candidate(inputs, ())
    exact_validation = validate_candidate(inputs, result.legs)
    assert baseline.accepted, baseline.reasons
    assert exact_validation.accepted, exact_validation.reasons
    assert baseline.objective_components
    assert exact_validation.objective_components
    priorities = result.metadata.trade_group_priorities
    assert len(priorities) == 1
    priority = priorities[0]
    assert (priority.group_id, priority.rank) == ("sale:FUND", 1)
    assert priority.priority_score == sum(
        (
            dict(baseline.objective_components)[key]
            - dict(exact_validation.objective_components)[key]
            for key, _ in baseline.objective_components
        ),
        Decimal(0),
    )
    assert any(
        "Original member group IDs: sale:FUND, sale:SECOND." in line for line in priority.rationale
    )
    assert any(
        "Funding and replacement BUYs included: NEWETF." in line for line in priority.rationale
    )


def test_independent_sales_receive_deterministic_public_priority_ranks() -> None:
    inputs = _add_second_loss_candidate(_fund_inputs(retired=True))
    inputs = replace(
        inputs,
        policy=replace(
            inputs.policy,
            settings=replace(inputs.policy.settings, max_sell_tickers_per_batch=2),
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    repeated = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == repeated.status == "ready"
    assert result.legs == repeated.legs
    priorities = result.metadata.trade_group_priorities
    assert priorities
    assert [item.rank for item in priorities] == list(range(1, len(priorities) + 1))
    assert {item.group_id for item in priorities} == {
        group_id for leg in result.legs if leg.side == "SELL" for group_id in leg.group_ids
    }
    assert [(item.group_id, item.rank, item.priority_score) for item in priorities] == [
        (item.group_id, item.rank, item.priority_score)
        for item in repeated.metadata.trade_group_priorities
    ]
    assert validate_candidate(inputs, result.legs).accepted


def test_joint_loss_harvest_is_independently_validated_and_prioritized() -> None:

    inputs = _fund_inputs()
    request = OptimizerRequest(inputs)

    result = optimize_worker(request, time.monotonic() + 10)

    assert result.status == "ready"
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    buys = [leg for leg in result.legs if leg.side == "BUY"]
    assert len(buys) == 1
    assert buys[0].depends_on_leg_ids == (sells[0].leg_id,)
    assert buys[0].shares * buys[0].estimated_unit_price_usd >= Decimal(100)
    assert len(sells) == 1
    assert sells[0].ticker == "FUND"
    assert sells[0].selected_lots
    assert {allocation.broker_lot_id for allocation in sells[0].selected_lots} == {"loss-lot"}
    assert all(leg.side == "SELL" or leg.shares % Decimal("0.01") == 0 for leg in result.legs)
    assert (
        sum((allocation.shares for allocation in sells[0].selected_lots), Decimal(0))
        == sells[0].shares
    )

    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted
    assert validation.estimated_tax_benefit_usd is not None
    assert result.metadata.tax_region_search_complete
    assert not result.metadata.quantity_grid_search_complete
    assert result.metadata.solver_versions
    assert result.metadata.implementation_version
    assert len(result.metadata.trade_group_priorities) == 1
    priority = result.metadata.trade_group_priorities[0]
    assert priority.group_id == "sale:FUND"
    assert priority.rank == 1
    assert all(leg.group_ids == (priority.group_id,) for leg in result.legs)
    assert priority.priority_score is not None
    assert dict(priority.objective_components)["objective_tax_weight"] > 0
    assert any(
        "Funding and replacement BUYs included: NEWETF." in line for line in priority.rationale
    )
    assert any("etf_tlh" in line for line in priority.rationale)

    tampered_sell = replace(
        sells[0], selected_lots=(LotAllocation("unknown-lot", sells[0].shares),)
    )
    tampered = tuple(tampered_sell if leg.side == "SELL" else leg for leg in result.legs)
    assert not validate_candidate(inputs, tampered).accepted

    subset = optimize_worker(OptimizerRequest(inputs, ("loss-lot",)), time.monotonic() + 10)
    assert subset.status == "ready"
    assert subset.metadata.selected_lot_ids == ("loss-lot",)
    assert len(subset.metadata.trade_group_priorities) == 1
    assert all(
        leg.group_ids == (subset.metadata.trade_group_priorities[0].group_id,)
        for leg in subset.legs
    )
    assert {
        allocation.broker_lot_id
        for leg in subset.legs
        if leg.side == "SELL"
        for allocation in leg.selected_lots
    } == {"loss-lot"}


def test_normal_optimizer_sells_fractional_remaining_lot_quantity() -> None:
    inputs = _fund_inputs()
    inputs = replace(inputs, lots=(replace(inputs.lots[0], shares=Decimal("0.5")),))

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready", (result.metadata.warnings, result.metadata.solver_statuses)
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    assert len(sells) == 1
    assert sells[0].selected_lots == (LotAllocation("loss-lot", Decimal("0.5")),)
    assert validate_candidate(inputs, result.legs).accepted


def test_optimizer_keeps_legitimate_tiny_automatic_partial_sale() -> None:
    inputs = _fund_inputs(retired=True)
    shares = Decimal("0.00001")
    inputs = replace(
        inputs,
        positions=(
            replace(
                inputs.positions[0],
                shares=shares,
                market_value_usd=shares
                * inputs.positions[0].market_value_usd
                / inputs.positions[0].shares,
            ),
        ),
        lots=(replace(inputs.lots[0], shares=shares),),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    baseline = validate_candidate(inputs, ())
    sells = [leg for leg in result.legs if leg.side == "SELL"]

    assert result.status == "ready", (result.metadata.warnings, result.metadata.solver_statuses)
    assert len(sells) == 1
    assert Decimal(0) < sells[0].shares <= shares
    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted, validation.reasons
    assert baseline.objective_value_exact is not None
    assert validation.objective_value_exact is not None
    assert validation.objective_value_exact < baseline.objective_value_exact


def test_subset_sells_the_full_tiny_requested_lot() -> None:
    inputs = _fund_inputs(retired=True)
    (lot,) = inputs.lots
    shares = Decimal("0.00001")
    inputs = replace(
        inputs,
        lots=(
            replace(lot, shares=shares),
            replace(lot, broker_lot_id="retained-lot", shares=lot.shares - shares),
        ),
    )

    result = resolve_subset(OptimizerRequest(inputs), (lot.broker_lot_id,), time.monotonic() + 10)

    sells = [leg for leg in result.legs if leg.side == "SELL"]
    assert len(sells) == 1
    assert sells[0].shares == shares
    assert sells[0].selected_lots == (LotAllocation(lot.broker_lot_id, shares),)
    assert validate_candidate(inputs, result.legs).accepted


def test_subset_sells_fractional_remaining_quantity_for_each_selected_lot() -> None:

    inputs = _fund_inputs()
    inputs = replace(
        inputs,
        lots=(replace(inputs.lots[0], shares=Decimal("1.5")),),
    )
    result = optimize_worker(OptimizerRequest(inputs, ("loss-lot",)), time.monotonic() + 10)

    assert result.status == "ready", (result.metadata.warnings, result.metadata.solver_statuses)
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    assert len(sells) == 1
    assert sells[0].shares == Decimal("1.5")
    assert sells[0].selected_lots == (LotAllocation("loss-lot", Decimal("1.5")),)


def test_solver_noise_does_not_publish_tiny_gain_lot_sales() -> None:
    inputs = _fund_inputs()
    gain_lots = (
        replace(
            inputs.lots[0],
            broker_lot_id="gain-lot",
            shares=Decimal(10),
            adjusted_unit_basis_usd=Decimal(50),
        ),
        replace(
            inputs.lots[0],
            broker_lot_id="gain-lot-2",
            shares=Decimal(10),
            adjusted_unit_basis_usd=Decimal(20),
        ),
    )
    inputs = replace(
        inputs,
        positions=(
            replace(inputs.positions[0], shares=Decimal(30), market_value_usd=Decimal(3000)),
        ),
        lots=(*inputs.lots, *gain_lots),
        policy=replace(
            inputs.policy,
            settings=replace(
                inputs.policy.settings,
                gain_budget_usd=Decimal(100),
                objective_tax_weight=Decimal(100),
                max_sell_lots_per_batch=5,
            ),
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready", (result.metadata.warnings, result.metadata.solver_statuses)
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    assert len(sells) == 1
    assert sells[0].selected_lots == (LotAllocation("loss-lot", Decimal(10)),)
    assert validate_candidate(inputs, result.legs).accepted


@pytest.mark.parametrize("blocked_by", ["funding", "nontradable", "missing_mark"])
def test_ordinary_buy_does_not_fall_through_to_fundable_lower_rank(blocked_by: str) -> None:
    inputs = _ranked_buy_inputs(Decimal("0.50") if blocked_by == "funding" else Decimal(100))
    if blocked_by == "nontradable":
        inputs = replace(
            inputs,
            securities=tuple(
                replace(security, tradable=False)
                if security.identity.ticker == "NEWETF"
                else security
                for security in inputs.securities
            ),
        )
    elif blocked_by == "missing_mark":
        inputs = replace(
            inputs, quotes=tuple(quote for quote in inputs.quotes if quote.ticker != "NEWETF")
        )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "no_trade"
    assert not result.legs


@pytest.mark.parametrize("preferred_state", ["missing", "UNCLASSIFIED", "nontradable"])
def test_unavailable_frozen_preferred_security_does_not_suppress_other_sleeve(
    preferred_state: str,
) -> None:
    base = _ranked_buy_inputs(Decimal(1000))
    tickers = ("FIRST", "FIRSTALT", "SECOND", "SECONDALT")
    allocation = AllocationPolicy(
        sleeves=(
            AllocationSleeve(
                "first",
                direct_index_container=True,
                target_pct=Decimal(40),
                drift_band_pp=Decimal(10),
            ),
            AllocationSleeve("second", target_pct=Decimal(40), drift_band_pp=Decimal(10)),
            AllocationSleeve(
                "cash", cash_sleeve=True, target_pct=Decimal(20), drift_band_pp=Decimal(10)
            ),
        ),
        allowed_securities=(
            AllowedSecurity("FIRST", "first", 0),
            AllowedSecurity("FIRSTALT", "first", 1),
            AllowedSecurity("SECOND", "second", 0),
            AllowedSecurity("SECONDALT", "second", 1),
        ),
    )
    available = tuple(
        ticker for ticker in tickers if ticker != "FIRST" or preferred_state != "missing"
    )
    frozen = replace(
        base,
        policy=replace(base.policy, allocation=allocation),
        securities=tuple(
            SecurityInput(
                SecurityIdentity(
                    ticker,
                    "UNCLASSIFIED"
                    if ticker == "FIRST" and preferred_state == "UNCLASSIFIED"
                    else "ETF",
                ),
                tradable=ticker != "FIRST" or preferred_state != "nontradable",
            )
            for ticker in available
        ),
        quotes=tuple(
            QuoteInput(ticker, Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1)
            for ticker in available
        ),
    )
    inputs = financial_inputs_from_provenance(frozen.to_provenance())

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert [(leg.side, leg.ticker) for leg in result.legs] == [("BUY", "SECOND")]
    assert validate_candidate(inputs, result.legs).accepted

    fallback = ConsolidatedLeg("fallback", "BUY", "FIRSTALT", Decimal(1), Decimal(100))
    rejected = validate_candidate(inputs, (fallback,))
    assert "buy_not_highest_ranked_eligible:first:FIRSTALT:FIRST" in rejected.reasons


def test_ordinary_buy_keeps_rank_even_when_lower_rank_could_improve_rounded_score() -> None:
    # At the 90% target ($1.125), the preferred grid can invest $1.00 but cannot
    # match a lower-ranked $1.10 buy or top up the $1.00 buy with a $0.10 alternative.
    inputs = _ranked_buy_inputs(Decimal("1.25"))

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    assert [(leg.side, leg.ticker, leg.shares) for leg in result.legs] == [
        ("BUY", "NEWETF", Decimal("0.01"))
    ]
    assert validate_candidate(inputs, result.legs).accepted


@pytest.mark.parametrize("basis", [Decimal(99), Decimal(110)], ids=["gain", "loss"])
def test_fixed_preferred_sale_only_allows_rank_fallback_for_a_loss(basis: Decimal) -> None:
    inputs = _ranked_buy_inputs(Decimal(0))
    inputs = replace(
        inputs,
        policy=replace(
            inputs.policy,
            allocation=replace(
                inputs.policy.allocation,
                sleeves=tuple(
                    replace(sleeve, drift_band_pp=Decimal(100))
                    for sleeve in inputs.policy.allocation.sleeves
                ),
            ),
            settings=replace(
                inputs.policy.settings,
                objective_cleanup_weight=Decimal(10),
                gain_budget_usd=Decimal(100),
                max_incremental_tax_cost_usd=Decimal(100),
            ),
        ),
        positions=(
            PositionInput(
                "NEWETF",
                "ETF",
                False,
                Decimal(1),
                1,
                NOW,
                Decimal(100),
                SleeveAssignment("equity", "etf"),
            ),
        ),
        lots=(
            replace(
                _inputs().lots[0],
                ticker="NEWETF",
                broker_lot_id="preferred-lot",
                shares=Decimal(1),
                adjusted_unit_basis_usd=basis,
            ),
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs, ("preferred-lot",)), time.monotonic() + 10)

    if basis < 100:
        assert result.status == "infeasible"
        assert not result.legs
        return
    assert result.status == "ready", (result.metadata.warnings, result.metadata.solver_statuses)
    assert [leg.ticker for leg in result.legs if leg.side == "SELL"] == ["NEWETF"]
    assert [leg.ticker for leg in result.legs if leg.side == "BUY"] == ["ALTETF"]
    assert validate_candidate(inputs, result.legs).accepted


def _harvest_inputs(
    held: tuple[tuple[str, str, int], ...], allowed: tuple[tuple[str, ...], ...]
) -> FinancialInputs:
    inputs = _inputs()
    tickers = sorted({ticker for ranks in allowed for ticker in ranks} | {row[0] for row in held})
    cash = inputs.policy.allocation.sleeves[-1]
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            *(
                AllocationSleeve(
                    sleeve,
                    target_pct=Decimal(100 if len(allowed) == 1 else 30),
                    drift_band_pp=Decimal(20),
                )
                for sleeve in sorted({row[1] for row in held})
            ),
            replace(
                cash, target_pct=Decimal(0 if len(allowed) == 1 else 10), drift_band_pp=Decimal(0)
            ),
        ),
        allowed_securities=tuple(
            AllowedSecurity(ticker, sleeve, rank)
            for sleeve, ranks in zip(sorted({row[1] for row in held}), allowed, strict=True)
            for rank, ticker in enumerate(ranks)
        ),
    )
    return replace(
        inputs,
        policy=replace(
            inputs.policy,
            allocation=allocation,
            settings=replace(
                inputs.policy.settings,
                max_sell_tickers_per_batch=len(held),
                max_sell_lots_per_batch=len(held),
                max_total_orders_per_batch=2 * len(held),
            ),
        ),
        securities=tuple(
            SecurityInput(SecurityIdentity(ticker, "EQUITY" if ticker == "AAPL" else "ETF"))
            for ticker in tickers
        ),
        positions=tuple(
            PositionInput(
                ticker,
                "EQUITY" if ticker == "AAPL" else "ETF",
                False,
                Decimal(1),
                1,
                NOW,
                Decimal(100),
                SleeveAssignment(sleeve),
            )
            for ticker, sleeve, _ in held
        ),
        lots=tuple(
            replace(
                inputs.lots[0],
                ticker=ticker,
                broker_lot_id=ticker,
                shares=Decimal(1),
                adjusted_unit_basis_usd=Decimal(basis),
            )
            for ticker, _, basis in held
        ),
        quotes=tuple(replace(inputs.quotes[0], ticker=ticker) for ticker in tickers),
    )


def test_owner_checks_harvest_floors_on_actual_partial_quantity() -> None:
    inputs = _fund_inputs(retired=True)
    sale = ConsolidatedLeg(
        "sale", "SELL", "FUND", Decimal(1), Decimal(100), (LotAllocation("loss-lot", Decimal(1)),)
    )
    for pct, usd in (("10.001", "0"), ("0", "10.001"), ("10", "10")):
        case = _with_policy_settings(
            inputs, min_tlh_loss_pct=Decimal(pct), min_tlh_loss_usd=Decimal(usd)
        )
        review = validate_candidate(case, (sale,))
        assert review.accepted == (usd == "10"), review.reasons
        if not review.accepted:
            assert "below_harvest_threshold:FUND:loss-lot" in review.reasons


def test_harvest_value_is_marginal_and_rechecked_on_selection() -> None:
    inputs, (first, second, buy) = _shared_funding_case()
    inputs = _with_policy_settings(inputs, ytd_realized_st_usd=Decimal(-2990))
    saturated = validate_candidate(inputs, (first, second, buy))
    assert not saturated.accepted
    assert "no_verified_harvest_value:FUND" in saturated.reasons
    # Either sale alone still earns the last $10 deduction.
    subset = resolve_subset(OptimizerRequest(inputs), ("loss-lot",), time.monotonic() + 10)
    assert subset.status == "ready"
    assert validate_candidate(inputs, subset.legs).harvest_values_usd == (("FUND", Fraction(3)),)
    assert subset.legs[-1].depends_on_leg_ids == (subset.legs[0].leg_id,)
    missing = _with_policy_settings(
        inputs, short_term_tax_rate=None, max_incremental_tax_cost_usd=None
    )
    assert "no_verified_harvest_value:FUND" in validate_candidate(missing, subset.legs).reasons


def test_shared_buy_must_replace_aggregate_notional_and_keep_dependencies() -> None:
    inputs, (first, second, buy) = _shared_funding_case()
    for shares in ("0.01", "1", "1.99"):
        short = validate_candidate(inputs, (first, second, replace(buy, shares=Decimal(shares))))
        assert "etf_tlh_replacement_shortfall:equity:NEWETF" in short.reasons
    missing = replace(buy, depends_on_leg_ids=(first.leg_id,))
    assert (
        "etf_tlh_missing_dependency:equity:NEWETF"
        in validate_candidate(inputs, (first, second, missing)).reasons
    )


def test_mixed_etf_order_cannot_hide_a_protected_lot() -> None:
    inputs = _harvest_inputs((("OLD", "equity", 150),), (("OLD", "NEW"),))
    inputs = replace(
        inputs,
        positions=(replace(inputs.positions[0], shares=Decimal(3), market_value_usd=Decimal(300)),),
        lots=(
            *inputs.lots,
            replace(inputs.lots[0], broker_lot_id="flat", adjusted_unit_basis_usd=Decimal(100)),
            replace(inputs.lots[0], broker_lot_id="gain", adjusted_unit_basis_usd=Decimal(90)),
        ),
        policy=replace(
            inputs.policy,
            settings=replace(
                inputs.policy.settings, gain_budget_usd=None, max_sell_lots_per_batch=3
            ),
        ),
    )
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    assert result.metadata.selected_lot_ids == ("OLD",)
    sell, buy = result.legs
    mixed = replace(
        sell,
        shares=Decimal(3),
        selected_lots=tuple(LotAllocation(lot.broker_lot_id, lot.shares) for lot in inputs.lots),
    )
    review = validate_candidate(inputs, (mixed, replace(buy, shares=Decimal(3))))
    assert not review.accepted
    assert set(review.reasons) == {"protected_etf_lot:OLD:flat", "protected_etf_lot:OLD:gain"}


@pytest.mark.parametrize("rank_count", [2, 3])
def test_same_sleeve_harvest_uses_deepest_replaceable_rank(rank_count: int) -> None:
    ranks = ("NEWETF", "ALTETF", "THIRDETF")[:rank_count]
    inputs = _harvest_inputs((("NEWETF", "equity", 120), ("ALTETF", "equity", 120)), (ranks,))

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready", result.metadata
    assert {leg.ticker for leg in result.legs if leg.side == "SELL"} == set(ranks[:-1])
    assert [leg.ticker for leg in result.legs if leg.side == "BUY"] == [ranks[-1]]
    assert validate_candidate(inputs, result.legs).accepted


def test_unfundable_etf_harvest_never_falls_back_to_a_di_loss() -> None:
    inputs = _harvest_inputs(
        (("NEWETF", "equity", 120), ("AAPL", "equity", 115)), (("NEWETF", "ALTETF"),)
    )
    inputs = replace(
        inputs,
        quotes=tuple(
            replace(quote, bid_usd=Decimal(15000), ask_usd=Decimal(15000))
            if quote.ticker == "ALTETF"
            else quote
            for quote in inputs.quotes
        ),
    )
    inputs = _with_policy_settings(inputs, max_sell_tickers_per_batch=1, max_sell_lots_per_batch=1)

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert not result.legs
    assert any("whole-US alignment" in warning for warning in result.metadata.warnings)


@pytest.mark.parametrize("has_replacement", [True, False])
def test_harvest_with_tax_value_requires_replacement_even_when_tax_weight_is_zero(
    has_replacement: bool,
) -> None:
    ranks = ("NEWETF", "ALTETF") if has_replacement else ("NEWETF",)
    inputs = _harvest_inputs((("NEWETF", "equity", 120),), (ranks,))
    if has_replacement:
        inputs = _with_policy_settings(
            inputs, objective_allocation_weight=Decimal(1), objective_tax_weight=Decimal(0)
        )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == ("ready" if has_replacement else "no_trade")
    assert bool(result.legs) is has_replacement


def test_infeasible_harvest_does_not_invalidate_no_trade_on_a_fresh_run() -> None:
    inputs = _harvest_inputs((("FUND", "equity", 110),), (("FUND", "NEWETF"),))
    # The recent lot must clear in full, but a $75 BUY step cannot reinvest $100 at zero cash drift.
    inputs = replace(
        inputs,
        lots=(replace(inputs.lots[0], acquired_date=TRADE_DATE - timedelta(days=2)),),
        quotes=tuple(
            replace(quote, bid_usd=Decimal(7500), ask_usd=Decimal(7500))
            if quote.ticker == "NEWETF"
            else quote
            for quote in inputs.quotes
        ),
    )
    request = OptimizerRequest(inputs)
    fresh = optimize_worker(request, time.monotonic() + 10)
    assert fresh.status == "no_trade"
    assert fresh.metadata.cash_only_legs == ()
    assert resolve_subset(request, ("FUND",), time.monotonic() + 10).status == "infeasible"


def test_single_order_cap_cannot_orphan_an_above_band_swap() -> None:
    inputs = _harvest_inputs((("NEWETF", "equity", 120),), (("NEWETF", "ALTETF"),))
    allocation = inputs.policy.allocation
    equity, cash = allocation.sleeves
    allocation = replace(
        allocation,
        sleeves=(
            replace(equity, target_pct=Decimal(80), drift_band_pp=Decimal(0)),
            replace(cash, target_pct=Decimal(20)),
        ),
    )
    inputs = replace(inputs, policy=replace(inputs.policy, allocation=allocation))
    inputs = _with_policy_settings(inputs, max_total_orders_per_batch=1)

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "no_trade"
    assert not result.legs


@pytest.mark.parametrize(
    ("other", "basis", "orders", "expected_sales"),
    [
        ("AAPL", 120, 2, {"NEWETF"}),
        ("ALTETF", 90, 5, {"NEWETF"}),
    ],
)
def test_zero_target_cleanup_does_not_require_a_replacement(
    other: str, basis: int, orders: int, expected_sales: set[str]
) -> None:
    inputs = _harvest_inputs(
        (("NEWETF", "equity", 120), (other, "equity", basis)), (("NEWETF", "ALTETF"),)
    )
    allocation = inputs.policy.allocation
    equity, cash = allocation.sleeves
    allocation = replace(
        allocation,
        sleeves=(replace(equity, target_pct=Decimal(0)), replace(cash, target_pct=Decimal(100))),
    )
    inputs = replace(inputs, policy=replace(inputs.policy, allocation=allocation))
    inputs = _with_policy_settings(
        inputs, max_total_orders_per_batch=orders, gain_budget_usd=Decimal(5000)
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready", result.metadata
    assert {leg.ticker for leg in result.legs if leg.side == "SELL"} == expected_sales


def test_drift_reserve_pairs_lower_rank_harvest_with_preferred_buy() -> None:
    inputs = _harvest_inputs(
        (("ALTETF", "equity", 130), ("AAPL", "equity", 110)), (("NEWETF", "ALTETF"),)
    )
    inputs = _with_policy_settings(inputs, max_total_orders_per_batch=2)

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert [(leg.side, leg.ticker) for leg in result.legs] == [
        ("SELL", "ALTETF"),
        ("BUY", "NEWETF"),
    ]
    assert validate_candidate(inputs, result.legs).accepted


def test_drift_reserve_restores_retained_preferred_etf_despite_history_gap() -> None:
    inputs = _harvest_inputs(
        (("NEWETF", "equity", 120), ("ALTETF", "equity", 140)),
        (("BLOCKED", "NEWETF", "ALTETF", "THIRDETF"),),
    )
    inputs = _with_policy_settings(inputs, max_total_orders_per_batch=2)
    equity, cash = inputs.policy.allocation.sleeves
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            replace(equity, target_pct=Decimal(99), drift_band_pp=Decimal(0)),
            replace(cash, target_pct=Decimal(1)),
        ),
    )
    inputs = replace(
        inputs,
        policy=replace(inputs.policy, allocation=allocation),
        quotes=tuple(
            replace(quote, bid_usd=Decimal(15000), ask_usd=Decimal(15000))
            if quote.ticker == "THIRDETF"
            else quote
            for quote in inputs.quotes
        ),
        source_metadata=replace(
            inputs.source_metadata, transaction_history_start_date=TRADE_DATE - timedelta(days=23)
        ),
        transactions=(
            TransactionInput(
                "executed-loss",
                "BLOCKED",
                "SELL",
                NOW - timedelta(days=10),
                TRADE_DATE - timedelta(days=10),
                Decimal(1),
                Decimal(100),
                False,
                None,
                "TEST",
                Decimal(-10),
            ),
        ),
    )

    # With two orders, sell the deeper loss and buy the retained preferred ETF.
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    assert [(leg.side, leg.ticker) for leg in result.legs] == [
        ("SELL", "ALTETF"),
        ("BUY", "NEWETF"),
    ]
    assert validate_candidate(inputs, result.legs).accepted
    assert [
        (row.ticker, row.broker_lot_id, row.history.reason) for row in result.wash_history_reviews
    ] == [
        ("ALTETF", "ALTETF", "incomplete_acquisition_history"),
        ("NEWETF", None, "incomplete_executed_loss_history"),
    ]
    sell, buy = result.legs
    blocked = validate_candidate(inputs, (sell, replace(buy, ticker="BLOCKED")))
    assert "buy_wash_sale_ineligible:BLOCKED:executed_loss_restriction" in blocked.reasons


def test_drift_reserve_funds_partial_sale_at_exact_implied_mark() -> None:
    inputs = _harvest_inputs(
        (("FUND", "equity", 70), ("ALTETF", "equity", 110)), (("NEWETF", "ALTETF", "FUND"),)
    )
    inputs = _with_policy_settings(inputs, max_total_orders_per_batch=2)
    equity, cash = inputs.policy.allocation.sleeves
    allocation = replace(
        inputs.policy.allocation, sleeves=(replace(equity, drift_band_pp=Decimal(0)), cash)
    )
    inputs = replace(
        inputs,
        account=replace(inputs.account, source="ETRADE"),
        pricing_mode=ETRADE_SYNC_CANDIDATE_QUOTES_MODE,
        policy=replace(inputs.policy, allocation=allocation),
        positions=(replace(inputs.positions[0], shares=Decimal(3)), inputs.positions[1]),
        lots=(replace(inputs.lots[0], shares=Decimal(3)), inputs.lots[1]),
        quotes=(
            QuoteInput(
                "NEWETF", Decimal(300), Decimal(300), None, "ETRADE", NOW, "good", 1, "REALTIME"
            ),
        ),
    )

    # Cash must stay at zero. The $100 lot cannot fund an equal-notional BUY on
    # the grid, but 2.97 shares at $100/3 exactly fund a $99 BUY.
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    assert [(leg.side, leg.ticker, leg.shares) for leg in result.legs] == [
        ("SELL", "FUND", Decimal("2.97")),
        ("BUY", "NEWETF", Decimal("0.33")),
    ]
    assert validate_candidate(inputs, result.legs).accepted


def test_many_harvest_sleeves_with_tight_order_cap_reach_the_solver() -> None:
    tickers = tuple(f"ETF{i:02}" for i in range(36))
    inputs = _harvest_inputs(
        tuple((ticker, ticker, 120) for ticker in tickers),
        tuple((ticker, f"{ticker}X") for ticker in tickers),
    )
    allocation = inputs.policy.allocation
    allocation = replace(
        allocation,
        sleeves=tuple(
            replace(sleeve, target_pct=Decimal(1) if sleeve.cash_sleeve else Decimal("2.75"))
            for sleeve in allocation.sleeves
        ),
    )
    inputs = replace(inputs, policy=replace(inputs.policy, allocation=allocation))
    inputs = _with_policy_settings(inputs, max_total_orders_per_batch=len(tickers))

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "search_incomplete", result.metadata
    assert "etf_harvest_variants_truncated" in result.metadata.warnings
    assert result.legs
    assert validate_candidate(inputs, result.legs).accepted


def test_worker_fills_buy_slot_after_filtering_wash_blocked_priority_candidate() -> None:

    inputs = _fund_inputs()

    settings = replace(inputs.policy.settings, objective_allocation_weight=Decimal(1))
    allocation = replace(
        inputs.policy.allocation,
        allowed_securities=(
            AllowedSecurity("NEWETF", "equity", 0),
            AllowedSecurity("ALTETF", "equity", 1),
        ),
    )
    blocked_loss = TransactionInput(
        "executed-loss",
        "NEWETF",
        "SELL",
        NOW - timedelta(days=10),
        TRADE_DATE - timedelta(days=10),
        Decimal(1),
        Decimal(100),
        False,
        None,
        "TEST",
        Decimal(-10),
    )
    inputs = replace(
        inputs,
        policy=replace(inputs.policy, allocation=allocation, settings=settings),
        securities=(*inputs.securities, SecurityInput(SecurityIdentity("ALTETF", "ETF"))),
        quotes=(
            *inputs.quotes,
            QuoteInput("ALTETF", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
        ),
        transactions=(blocked_loss,),
        exposures=(
            *inputs.exposures,
            LookThroughExposureInput(
                "ALTETF", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE
            ),
            LookThroughExposureInput("ALTETF", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    assert any(leg.side == "BUY" and leg.ticker == "ALTETF" for leg in result.legs)
    assert not any(leg.side == "BUY" and leg.ticker == "NEWETF" for leg in result.legs)
    assert validate_candidate(inputs, result.legs).accepted


def _add_second_loss_candidate(inputs: FinancialInputs) -> FinancialInputs:
    return replace(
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
        ),
        securities=(*inputs.securities, SecurityInput(SecurityIdentity("SECOND", "ETF"))),
        positions=(
            *inputs.positions,
            PositionInput(
                "SECOND",
                "ETF",
                False,
                Decimal(10),
                1,
                NOW,
                Decimal(1000),
                SleeveAssignment("equity", "etf"),
            ),
        ),
        lots=(
            *inputs.lots,
            LotInput(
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
            ),
        ),
        quotes=(
            *inputs.quotes,
            QuoteInput("SECOND", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
        ),
        exposures=(
            *inputs.exposures,
            LookThroughExposureInput("SECOND", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
        ),
    )


def _strict_equity_order_budget_inputs(inputs: FinancialInputs) -> FinancialInputs:
    settings = replace(
        inputs.policy.settings,
        max_sell_tickers_per_batch=2,
        max_total_orders_per_batch=2,
    )

    equity, cash = inputs.policy.allocation.sleeves
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            replace(equity, target_pct=Decimal(100), drift_band_pp=Decimal(0)),
            replace(cash, target_pct=Decimal(0), drift_band_pp=Decimal(0)),
        ),
    )
    return replace(
        inputs,
        policy=replace(
            inputs.policy,
            allocation=allocation,
            settings=settings,
        ),
    )


def test_worker_reconciles_sell_to_exactly_fund_grid_sized_buy() -> None:
    lot_shares = Decimal("10.005")
    cash_sleeve_key = "reserve"
    inputs = _strict_equity_order_budget_inputs(_add_second_loss_candidate(_fund_inputs()))
    sleeves = tuple(
        replace(sleeve, key=cash_sleeve_key) if sleeve.cash_sleeve else sleeve
        for sleeve in inputs.policy.allocation.sleeves
    )
    inputs = replace(
        inputs,
        policy=replace(
            inputs.policy,
            allocation=replace(inputs.policy.allocation, sleeves=sleeves),
        ),
        positions=tuple(
            replace(row, shares=lot_shares, market_value_usd=lot_shares * 100)
            for row in inputs.positions
        ),
        lots=tuple(
            replace(row, shares=lot_shares, adjusted_unit_basis_usd=Decimal(110))
            for row in inputs.lots
        ),
        quotes=tuple(
            replace(row, bid_usd=Decimal(100), ask_usd=Decimal(100)) for row in inputs.quotes
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    buys = [leg for leg in result.legs if leg.side == "BUY"]

    assert result.status == "ready", (result.metadata.warnings, result.metadata.solver_statuses)
    assert len(sells) == len(buys) == 1
    assert sells[0].selected_lots[0].shares == Decimal("10.00")
    assert buys[0].shares == Decimal("10.00")
    evidence = result.metadata.decision_diagnostics
    assert evidence is not None
    winner = evidence["winning_region"]
    assert isinstance(winner, dict)
    repair = winner["repair"][winner["best_repair_index"]]
    lot_id = sells[0].selected_lots[0].broker_lot_id
    after = {row["lot_id"]: Decimal(row["shares"]) for row in repair["after"]["rows"]}
    assert after[lot_id] == sells[0].shares
    if repair["before"] != repair["after"]:
        assert any(step["accepted"] and step["trigger"]["rows"] for step in repair["steps"]["rows"])
    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted, validation.reasons
    assert validation.evaluation is not None
    assert validation.evaluation.proposed_exact.cash_usd == Fraction(0)


def _small_cash_funding_inputs() -> FinancialInputs:
    inputs = _strict_equity_order_budget_inputs(_add_second_loss_candidate(_fund_inputs()))
    positions = tuple(
        replace(row, shares=Decimal(25), market_value_usd=Decimal(500)) for row in inputs.positions
    )
    lots = tuple(
        replace(
            row,
            shares=Decimal(1),
            adjusted_unit_basis_usd=Decimal(40),
        )
        for row in inputs.lots
    )
    quotes = tuple(
        replace(row, bid_usd=Decimal(20), ask_usd=Decimal(20))
        if row.ticker in {"FUND", "SECOND"}
        else row
        for row in inputs.quotes
    )
    settings = replace(
        inputs.policy.settings,
        objective_cleanup_weight=Decimal(10),
        objective_allocation_weight=Decimal(1),
        objective_tax_weight=Decimal(1),
    )
    return replace(
        inputs,
        account=replace(
            inputs.account,
            cash_usd=Decimal(100),
            settled_buying_power_usd=Decimal(100),
        ),
        policy=replace(inputs.policy, settings=settings),
        positions=positions,
        lots=lots,
        quotes=quotes,
    )


def test_total_order_cap_keeps_feasible_single_sell() -> None:

    inputs = _add_second_loss_candidate(_fund_inputs(retired=True))
    settings = replace(
        inputs.policy.settings,
        max_sell_tickers_per_batch=2,
        max_total_orders_per_batch=1,
    )
    inputs = replace(inputs, policy=replace(inputs.policy, settings=settings))

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    sells = [leg for leg in result.legs if leg.side == "SELL"]
    assert result.status == "ready"
    assert len(sells) == 1
    assert len({leg.ticker for leg in sells}) == 1
    assert len(result.legs) <= 1
    assert validate_candidate(inputs, result.legs).accepted


def test_order_budget_can_buy_preferred_etf_after_dropping_its_gain_sale() -> None:
    inputs = _strict_equity_order_budget_inputs(_fund_inputs())
    inputs = replace(
        inputs,
        policy=replace(
            inputs.policy,
            settings=replace(inputs.policy.settings, gain_budget_usd=Decimal(100)),
        ),
        positions=(
            *inputs.positions,
            replace(
                inputs.positions[0],
                ticker="NEWETF",
                asset_type="ETF",
                assignment=SleeveAssignment("equity", "etf"),
            ),
        ),
        lots=(
            *inputs.lots,
            replace(
                inputs.lots[0],
                ticker="NEWETF",
                broker_lot_id="preferred-etf-gain",
                adjusted_unit_basis_usd=Decimal(99),
            ),
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready", (result.metadata.warnings, result.metadata.solver_statuses)
    assert [(leg.side, leg.ticker) for leg in result.legs] == [("SELL", "FUND"), ("BUY", "NEWETF")]
    assert validate_candidate(inputs, result.legs).accepted


def test_total_order_budget_keeps_fundable_replacement_ahead_of_unrelated_priority_buy() -> None:

    inputs = _strict_equity_order_budget_inputs(_add_second_loss_candidate(_fund_inputs()))
    unrelated = SecurityInput(SecurityIdentity("OTHERETF", "ETF"))
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            *inputs.policy.allocation.sleeves,
            AllocationSleeve("unrelated", target_pct=Decimal(0), drift_band_pp=Decimal(0)),
        ),
        allowed_securities=(
            AllowedSecurity("OTHERETF", "unrelated", 0),
            AllowedSecurity("NEWETF", "equity", 1),
        ),
    )
    inputs = replace(
        inputs,
        policy=replace(inputs.policy, allocation=allocation),
        securities=(*inputs.securities, unrelated),
        quotes=(
            *inputs.quotes,
            QuoteInput("OTHERETF", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
        ),
        exposures=(
            *inputs.exposures,
            LookThroughExposureInput(
                "OTHERETF", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE
            ),
            LookThroughExposureInput("OTHERETF", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    assert len(result.legs) == 2
    assert [leg.side for leg in result.legs].count("SELL") == 1
    assert [leg.side for leg in result.legs].count("BUY") == 1
    assert next(leg for leg in result.legs if leg.side == "BUY").ticker == "NEWETF"
    assert validate_candidate(inputs, result.legs).accepted


def test_etrade_reserved_replacement_uses_exact_sale_funding_and_witness_bounds() -> None:
    inputs = _strict_equity_order_budget_inputs(_add_second_loss_candidate(_fund_inputs()))
    positions = (
        *tuple(
            replace(position, shares=Decimal(1), market_value_usd=Decimal(2))
            for position in inputs.positions
        ),
        PositionInput(
            "NEWETF",
            "ETF",
            False,
            Decimal(3),
            1,
            NOW,
            Decimal(2),
            SleeveAssignment("equity", "etf"),
        ),
    )
    lots = tuple(
        replace(
            lot,
            shares=Decimal(1),
            adjusted_unit_basis_usd=Decimal(3),
        )
        for lot in inputs.lots
    )
    inputs = replace(
        inputs,
        account=replace(
            inputs.account,
            source="ETRADE",
            cash_usd=Decimal(0),
            settled_buying_power_usd=Decimal(0),
        ),
        positions=positions,
        lots=lots,
        quotes=(),
    )
    assert inputs.implied_position_mark_for("NEWETF") == Fraction(2, 3)

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    buys = [leg for leg in result.legs if leg.side == "BUY"]

    assert result.status == "ready", result.metadata.warnings
    assert len(sells) == len(buys) == 1
    assert buys[0].ticker == "NEWETF"
    assert buys[0].shares == Decimal(3)
    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted, validation.reasons
    assert validation.evaluation is not None
    assert validation.evaluation.proposed_exact.cash_usd == Fraction(0)


def test_order_budget_funds_minimum_buy_with_existing_cash_and_small_loss_sale() -> None:

    inputs = _small_cash_funding_inputs()

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready", (
        result.metadata.warnings,
        result.metadata.solver_statuses,
        result.legs,
    )
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    buys = [leg for leg in result.legs if leg.side == "BUY"]
    assert len(sells) == len(buys) == 1
    assert sells[0].shares == Decimal(1)
    assert sells[0].shares * sells[0].estimated_unit_price_usd == Decimal(20)
    assert buys[0].shares * buys[0].estimated_unit_price_usd >= Decimal(100)
    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted, validation.reasons
    assert validation.evaluation is not None
    assert validation.evaluation.proposed.cash_usd == Decimal(0)
    assert buys[0].shares == Decimal("1.2")
    assert buys[0].shares % Decimal("0.01") == 0


@pytest.mark.parametrize(
    ("cash_usd", "settled_buying_power_usd"),
    [
        (Decimal(0), Decimal(100)),
        (Decimal(100), Decimal(0)),
    ],
    ids=("zero-cash-uses-sale-proceeds", "zero-settled-power-uses-sale-proceeds"),
)
def test_fractional_buying_power_uses_only_exact_cash_and_settled_sale_proceeds(
    cash_usd: Decimal,
    settled_buying_power_usd: Decimal,
) -> None:
    inputs = _small_cash_funding_inputs()
    inputs = replace(
        inputs,
        account=replace(
            inputs.account,
            cash_usd=cash_usd,
            settled_buying_power_usd=settled_buying_power_usd,
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    buys = [leg for leg in result.legs if leg.side == "BUY"]
    assert len(sells) == len(buys) == 1
    assert sells[0].shares == Decimal(1)
    assert buys[0].shares == Decimal("0.2")
    assert buys[0].depends_on_leg_ids == (sells[0].leg_id,)
    sale_proceeds = sells[0].shares * sells[0].estimated_unit_price_usd
    buy_cost = buys[0].shares * buys[0].estimated_unit_price_usd
    assert buy_cost == min(cash_usd, settled_buying_power_usd) + sale_proceeds
    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted, validation.reasons
    assert validation.evaluation is not None
    assert validation.evaluation.proposed.cash_usd == cash_usd + sale_proceeds - buy_cost


@pytest.mark.parametrize(
    ("funding", "expected_shares"),
    [
        (Decimal("0.010000000000000000000000000004"), Decimal("0.01")),
        (Decimal("0.010000000000000000000000000003"), Decimal(0)),
    ],
    ids=("exact-high-precision-funding", "funding-just-below-price"),
)
def test_validator_uses_exact_funding_and_hundredth_share_boundary(
    funding: Decimal, expected_shares: Decimal
) -> None:
    inputs = _inputs()
    last_only_price = Decimal("1.0000000000000000000000000004")
    inputs = replace(
        inputs,
        account=replace(inputs.account, cash_usd=funding, settled_buying_power_usd=funding),
        positions=(),
        lots=(),
        quotes=tuple(
            replace(quote, bid_usd=None, ask_usd=None, last_usd=last_only_price)
            if quote.ticker == "NEWETF"
            else quote
            for quote in inputs.quotes
        ),
    )
    buy = ConsolidatedLeg(
        "buy:NEWETF", "BUY", "NEWETF", Decimal("0.01"), last_only_price, (), (), 0, ("buy:NEWETF",)
    )

    validation = validate_candidate(inputs, (buy,))

    assert validation.accepted is (expected_shares == Decimal("0.01"))
    if expected_shares == 0:
        assert validation.reasons
    else:
        assert not validation.reasons


def test_optimizer_buys_etf_in_hundredth_share_units_with_exact_cash_and_wash_checks() -> None:
    inputs = _inputs()
    settings = replace(
        inputs.policy.settings,
        objective_allocation_weight=Decimal(1),
        objective_tax_weight=Decimal(0),
    )
    inputs = replace(
        inputs,
        account=replace(inputs.account, cash_usd=Decimal(50), settled_buying_power_usd=Decimal(50)),
        policy=replace(inputs.policy, settings=settings),
        positions=(),
        lots=(),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready", (result.metadata.warnings, result.metadata.solver_statuses)
    buys = [leg for leg in result.legs if leg.side == "BUY"]
    assert len(buys) == 1
    assert buys[0].ticker == "NEWETF"
    assert buys[0].shares == Decimal("0.45")
    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted, validation.reasons
    assert validation.evaluation is not None
    assert validation.evaluation.proposed.cash_usd == Decimal(5)
    assert all(getattr(row, "eligible", False) is True for row in validation.buy_wash_assessments)


def test_wash_ineligible_replacement_is_not_recommended() -> None:
    inputs = _small_cash_funding_inputs()
    blocked_loss = TransactionInput(
        "recent-loss",
        "NEWETF",
        "SELL",
        NOW - timedelta(days=10),
        TRADE_DATE - timedelta(days=10),
        Decimal(1),
        Decimal(100),
        False,
        None,
        "TEST",
        Decimal(-10),
    )
    inputs = replace(inputs, transactions=(blocked_loss,))

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status in {"ready", "no_trade"}
    assert not any(leg.side == "BUY" and leg.ticker == "NEWETF" for leg in result.legs)


def test_wash_clearance_bundle_is_atomic_under_lot_capacity() -> None:

    inputs = _add_second_loss_candidate(_fund_inputs(retired=True))
    recent_date = TRADE_DATE - timedelta(days=10)
    recent_lot = replace(
        inputs.lots[0],
        broker_lot_id="recent-fund-clearance-lot",
        acquired_date=recent_date,
        shares=Decimal(1),
        adjusted_unit_basis_usd=Decimal(105),
    )
    base_settings = replace(
        inputs.policy.settings,
        gain_budget_usd=Decimal(100),
        max_incremental_tax_cost_usd=Decimal(100),
        max_sell_tickers_per_batch=2,
    )

    inputs = replace(
        inputs,
        positions=(
            replace(inputs.positions[0], shares=Decimal(11), market_value_usd=Decimal(1100)),
            inputs.positions[1],
        ),
        lots=(*inputs.lots, recent_lot),
        transactions=(
            TransactionInput(
                "recent-fund-buy",
                "FUND",
                "BUY",
                NOW - timedelta(days=10),
                recent_date,
                Decimal(1),
                Decimal(105),
                True,
                "recent-fund-clearance-lot",
                "TEST",
                None,
            ),
        ),
        policy=replace(inputs.policy, settings=base_settings),
    )

    clearance_sale = ConsolidatedLeg(
        "sell:FUND",
        "SELL",
        "FUND",
        Decimal(2),
        Decimal(100),
        (
            LotAllocation("loss-lot", Decimal(1)),
            LotAllocation("recent-fund-clearance-lot", Decimal(1)),
        ),
        (),
        0,
        ("sale:FUND",),
    )
    assert validate_candidate(inputs, (clearance_sale,)).accepted

    clearance_lots = {"loss-lot", "recent-fund-clearance-lot"}
    for lot_limit in (1, 2):
        settings = replace(base_settings, max_sell_lots_per_batch=lot_limit)
        case_inputs = replace(
            inputs,
            policy=replace(inputs.policy, settings=settings),
        )
        result = optimize_worker(OptimizerRequest(case_inputs), time.monotonic() + 10)
        sold_lots = {
            allocation.broker_lot_id
            for leg in result.legs
            if leg.side == "SELL"
            for allocation in leg.selected_lots
        }

        assert result.status == "ready"
        assert sold_lots == ({"second-loss-lot"} if lot_limit == 1 else clearance_lots)
        assert validate_candidate(case_inputs, result.legs).accepted


def test_wash_blocked_sell_does_not_consume_sell_screen_slot() -> None:

    inputs = _add_second_loss_candidate(_fund_inputs())
    inputs = replace(
        inputs,
        policy=replace(
            inputs.policy,
            allocation=replace(inputs.policy.allocation, us_etf_target_pct=Decimal(0)),
        ),
    )
    recent_date = TRADE_DATE - timedelta(days=10)
    recent_lot = replace(
        inputs.lots[0],
        broker_lot_id="recent-fund-lot",
        acquired_date=recent_date,
        shares=Decimal(1),
        adjusted_unit_basis_usd=Decimal(100),
    )
    inputs = replace(
        inputs,
        positions=(
            replace(inputs.positions[0], shares=Decimal(11), market_value_usd=Decimal(1100)),
            inputs.positions[1],
        ),
        lots=(*inputs.lots, recent_lot),
        transactions=(
            TransactionInput(
                "recent-fund-buy",
                "FUND",
                "BUY",
                NOW - timedelta(days=10),
                recent_date,
                Decimal(1),
                Decimal(100),
                True,
                "recent-fund-lot",
                "TEST",
                None,
            ),
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    assert {leg.ticker for leg in result.legs if leg.side == "SELL"} == {"SECOND"}
    assert validate_candidate(inputs, result.legs).accepted


def test_us_etf_share_is_composition_not_allocation_progress() -> None:
    inputs = _inputs()
    inputs = replace(
        inputs,
        account=replace(inputs.account, cash_usd=Decimal(4), settled_buying_power_usd=Decimal(4)),
        positions=(
            replace(
                inputs.positions[0],
                shares=Decimal("10.2"),
                market_value_usd=Decimal(1020),
            ),
        ),
        lots=(
            replace(
                inputs.lots[0],
                shares=Decimal("10.2"),
            ),
        ),
        policy=replace(
            inputs.policy,
            allocation=replace(inputs.policy.allocation, us_etf_target_pct=Decimal(0)),
            settings=replace(
                inputs.policy.settings,
                objective_band_weight=Decimal(0),
                objective_allocation_weight=Decimal(1),
                objective_tax_weight=Decimal(0),
                objective_cleanup_weight=Decimal(0),
            ),
        ),
        quotes=tuple(
            replace(quote, bid_usd=Decimal(4), ask_usd=Decimal(4), last_usd=Decimal(4))
            if quote.ticker == "NEWETF"
            else quote
            for quote in inputs.quotes
        ),
    )
    buy = ConsolidatedLeg(
        "buy:NEWETF", "BUY", "NEWETF", Decimal(1), Decimal(4), (), (), 0, ("buy:NEWETF",)
    )

    def allocation_component(target_pct: Decimal) -> Fraction:
        policy = replace(
            inputs.policy,
            allocation=replace(inputs.policy.allocation, us_etf_target_pct=target_pct),
        )
        validation = validate_candidate(replace(inputs, policy=policy), (buy,))
        assert validation.accepted, validation.reasons
        assert validation.evaluation is not None
        assert dict(validation.evaluation.proposed.sleeve_values_usd)["equity"] == Decimal(1024)
        assert dict(validation.evaluation.proposed.us_etf_values_usd)["equity"] == Decimal(4)
        return dict(validation.objective_components_exact)["objective_allocation_weight"]

    target_zero = allocation_component(Decimal(0))
    target_full = allocation_component(Decimal(100))
    assert target_zero == target_full == Fraction(1, 50)


@pytest.mark.parametrize("clarabel_inaccurate", [False, True])
def test_inaccurate_osqp_falls_back_and_never_claims_incomplete_search_complete(
    monkeypatch: pytest.MonkeyPatch,
    clarabel_inaccurate: bool,
) -> None:
    real_problem = core_module.cp.Problem
    solver_calls: list[str] = []

    class ProblemWithControlledFallback:
        def __init__(
            self,
            objective: core_module.cp.Minimize | core_module.cp.Maximize,
            constraints: list[core_module.cp.Constraint] | None = None,
        ) -> None:
            self.problem = real_problem(objective, constraints)
            self.status: str | None = None

        def solve(
            self,
            *,
            solver: str,
            verbose: bool = False,
            warm_start: bool = False,
            max_iter: int = 20000,
            eps_abs: float = 1e-7,
            eps_rel: float = 1e-7,
            time_limit: float | None = None,
        ) -> None:
            solver_calls.append(solver)
            if solver == core_module.cp.OSQP or (
                solver == core_module.cp.CLARABEL and clarabel_inaccurate
            ):
                self.status = core_module.cp.INFEASIBLE_INACCURATE
            elif solver == core_module.cp.CLARABEL:
                self.problem.solve(solver=solver, verbose=verbose, time_limit=time_limit)
                self.status = self.problem.status
            else:
                raise AssertionError(f"Unexpected solver {solver}")

    monkeypatch.setattr(core_module.cp, "Problem", ProblemWithControlledFallback)
    result = optimize_worker(OptimizerRequest(_fund_inputs()), time.monotonic() + 10)

    assert result.metadata.tax_regions_considered > 0
    assert (
        solver_calls
        == [core_module.cp.OSQP, core_module.cp.CLARABEL] * result.metadata.tax_regions_considered
    )
    if clarabel_inaccurate:
        assert result.status == "search_incomplete"
        assert result.legs == ()
        assert not result.metadata.tax_region_search_complete
    else:
        assert result.status == "ready"
        assert len(result.legs) == 2
        assert result.metadata.tax_region_search_complete


def test_mix_term_handles_zero_current_us_value_and_positive_proposed_us() -> None:

    inputs = _inputs()
    settings = replace(
        inputs.policy.settings,
        objective_band_weight=Decimal(0),
        objective_allocation_weight=Decimal(1),
        objective_tax_weight=Decimal(0),
        objective_cleanup_weight=Decimal(0),
    )

    inputs = replace(
        inputs,
        account=replace(
            inputs.account,
            cash_usd=Decimal(1000),
            settled_buying_power_usd=Decimal(1000),
        ),
        positions=(),
        lots=(),
        policy=replace(inputs.policy, settings=settings),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    assert any(leg.side == "BUY" and leg.ticker == "NEWETF" for leg in result.legs)


def test_buying_from_zero_us_exposure_ignores_legacy_mix_goal() -> None:
    def fixed_buy_validation(us_etf_target_pct: Decimal) -> Fraction:
        inputs = _inputs()
        settings = replace(
            inputs.policy.settings,
            objective_band_weight=Decimal(0),
            objective_allocation_weight=Decimal(1),
            objective_tax_weight=Decimal(0),
            objective_cleanup_weight=Decimal(0),
        )
        allocation = replace(inputs.policy.allocation, us_etf_target_pct=us_etf_target_pct)
        inputs = replace(
            inputs,
            account=replace(
                inputs.account,
                cash_usd=Decimal(1000),
                settled_buying_power_usd=Decimal(1000),
            ),
            positions=(),
            lots=(),
            policy=replace(inputs.policy, allocation=allocation, settings=settings),
        )
        buy = ConsolidatedLeg(
            "buy:NEWETF", "BUY", "NEWETF", Decimal(1), Decimal(100), (), (), 0, ("buy:NEWETF",)
        )
        validation = validate_candidate(inputs, (buy,))
        assert validation.accepted, validation.reasons
        assert validation.objective_value_exact is not None
        return validation.objective_value_exact

    zero_target = fixed_buy_validation(Decimal(0))
    full_target = fixed_buy_validation(Decimal(100))

    assert zero_target == full_target


def test_tiny_positive_us_strategic_target_does_not_force_a_sale() -> None:

    inputs = _drift_test_inputs(50, 50)
    equity, cash = inputs.policy.allocation.sleeves
    tiny_target = Decimal("1e-400")
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            replace(equity, target_pct=tiny_target),
            replace(cash, target_pct=exact_difference(Decimal(100), tiny_target)),
        ),
    )
    settings = replace(
        inputs.policy.settings,
        objective_band_weight=Decimal(0),
        objective_allocation_weight=Decimal(1),
        objective_tax_weight=Decimal(0),
        objective_cleanup_weight=Decimal(0),
    )

    inputs = replace(
        inputs,
        policy=replace(
            inputs.policy,
            allocation=allocation,
            settings=settings,
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "no_trade"

    inputs = _inputs()
    settings = replace(
        inputs.policy.settings,
        objective_band_weight=Decimal(0),
        objective_allocation_weight=Decimal(1),
        objective_tax_weight=Decimal(0),
        objective_cleanup_weight=Decimal(0),
    )

    inputs = replace(
        inputs,
        account=replace(
            inputs.account, cash_usd=Decimal(500), settled_buying_power_usd=Decimal(500)
        ),
        positions=(),
        lots=(),
        policy=replace(inputs.policy, settings=settings),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    assert result.legs
    assert all(leg.side == "BUY" for leg in result.legs)
    assert len(result.metadata.trade_group_priorities) == 1
    assert result.metadata.trade_group_priorities[0].group_id == "buy:NEWETF"
    assert all(
        leg.group_ids == (result.metadata.trade_group_priorities[0].group_id,)
        for leg in result.legs
    )
    assert any(
        "Funding and replacement BUYs included" in line
        for line in result.metadata.trade_group_priorities[0].rationale
    )


def test_etrade_position_value_marks_price_buy_candidates_without_quotes() -> None:
    inputs = _buy_only_components_case()
    settings = replace(
        inputs.policy.settings,
        objective_band_weight=Decimal(0),
        objective_allocation_weight=Decimal(1),
        objective_tax_weight=Decimal(0),
        objective_cleanup_weight=Decimal(0),
    )
    positions = (
        PositionInput(
            "NEWETF",
            "ETF",
            False,
            Decimal(3),
            1,
            NOW,
            Decimal(100),
            SleeveAssignment("equity", "etf"),
        ),
        PositionInput(
            "OTHERETF",
            "ETF",
            False,
            Decimal("1.5"),
            1,
            NOW,
            Decimal(300),
            SleeveAssignment("equity", "etf"),
        ),
    )
    inputs = replace(
        inputs,
        account=replace(
            inputs.account,
            source="ETRADE",
            cash_usd=Decimal(500),
            settled_buying_power_usd=Decimal(500),
        ),
        policy=replace(inputs.policy, settings=settings),
        positions=positions,
        lots=(),
        quotes=(),
    )

    assert inputs.implied_position_mark_for("NEWETF") == Fraction(100, 3)
    assert inputs.implied_position_mark_for("OTHERETF") == Fraction(200)
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    buys = [leg for leg in result.legs if leg.side == "BUY"]

    assert result.status == "ready"
    assert buys
    assert any(leg.ticker == "NEWETF" for leg in buys)
    expected_prices = {"NEWETF": Decimal("33.333333333333"), "OTHERETF": Decimal(200)}
    assert all(leg.estimated_unit_price_usd == expected_prices[leg.ticker] for leg in buys)
    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted, validation.reasons

    held_quote = QuoteInput(
        "NEWETF", Decimal(149), Decimal(151), None, "ETRADE", NOW, "good", 1, "REALTIME"
    )
    current_inputs = replace(
        inputs,
        quotes=(held_quote,),
        pricing_mode=ETRADE_SYNC_CANDIDATE_QUOTES_MODE,
    )
    assert planning_mark_fraction_from_inputs(current_inputs, "NEWETF") == Fraction(100, 3)
    invalid_held = replace(
        current_inputs,
        positions=(replace(positions[0], market_value_usd=Decimal(0)), positions[1]),
    )
    assert planning_mark_fraction_from_inputs(invalid_held, "NEWETF") is None


@pytest.mark.parametrize(
    ("quote", "expected"),
    [
        (
            QuoteInput(
                "NEWETF",
                Decimal("10.01"),
                Decimal("10.03"),
                Decimal(99),
                "ETRADE",
                NOW,
                "good",
                1,
                "REALTIME",
            ),
            Fraction(1002, 100),
        ),
        (
            QuoteInput(
                "NEWETF",
                Decimal("10.03"),
                None,
                Decimal("10.02"),
                "ETRADE",
                NOW,
                "good",
                1,
                "REALTIME",
            ),
            Fraction(1002, 100),
        ),
        (
            QuoteInput(
                "NEWETF", None, Decimal("10.03"), None, "ETRADE", NOW, "good", 1, "REALTIME"
            ),
            Fraction(1003, 100),
        ),
        (
            QuoteInput(
                "NEWETF",
                Decimal("10.03"),
                Decimal("10.01"),
                Decimal("10.02"),
                "ETRADE",
                NOW,
                "good",
                1,
                "REALTIME",
            ),
            None,
        ),
        (
            QuoteInput(
                "NEWETF", Decimal(0), None, Decimal("10.02"), "ETRADE", NOW, "good", 1, "REALTIME"
            ),
            None,
        ),
    ],
)
def test_etrade_sync_candidate_quote_mark_fallback_order(
    quote: QuoteInput, expected: Fraction | None
) -> None:
    inputs = _inputs()
    inputs = replace(
        inputs,
        account=replace(inputs.account, source="ETRADE"),
        quotes=(quote,),
        pricing_mode=ETRADE_SYNC_CANDIDATE_QUOTES_MODE,
    )
    mark = planning_mark_fraction_from_inputs(inputs, "NEWETF")
    assert mark == expected


def test_etrade_nonterminating_mark_preserves_exact_buying_power_funding() -> None:
    inputs = _inputs()
    equity, cash = inputs.policy.allocation.sleeves
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            replace(equity, target_pct=Decimal(100), drift_band_pp=Decimal(0)),
            replace(cash, target_pct=Decimal(0), drift_band_pp=Decimal(0)),
        ),
        us_etf_target_pct=Decimal(100),
    )
    settings = replace(
        inputs.policy.settings,
        objective_band_weight=Decimal(0),
        objective_allocation_weight=Decimal(1),
        objective_tax_weight=Decimal(0),
        objective_cleanup_weight=Decimal(0),
    )
    position = PositionInput(
        "NEWETF",
        "ETF",
        False,
        Decimal(3),
        1,
        NOW,
        Decimal(2),
        SleeveAssignment("equity", "etf"),
    )
    inputs = replace(
        inputs,
        account=replace(
            inputs.account,
            source="ETRADE",
            cash_usd=Decimal(2),
            settled_buying_power_usd=Decimal(2),
        ),
        policy=replace(inputs.policy, allocation=allocation, settings=settings),
        positions=(position,),
        lots=(),
        quotes=(),
    )
    assert inputs.implied_position_mark_for("NEWETF") == Fraction(2, 3)

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    buys = [leg for leg in result.legs if leg.side == "BUY"]

    assert result.status == "ready"
    assert len(buys) == 1
    assert buys[0].ticker == "NEWETF"
    assert buys[0].shares == Decimal(3)
    assert buys[0].estimated_unit_price_usd == Decimal("0.666666666667")
    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted, validation.reasons
    assert validation.objective_value_exact == Fraction(0)

    tiny_inputs = replace(
        inputs,
        account=replace(
            inputs.account,
            cash_usd=Decimal("1e-12"),
            settled_buying_power_usd=Decimal("1e-12"),
        ),
        positions=(replace(position, market_value_usd=Decimal("1e-12")),),
    )
    tiny_mark = Fraction(1, 3 * 10**12)
    assert tiny_inputs.implied_position_mark_for("NEWETF") == tiny_mark

    tiny_result = optimize_worker(OptimizerRequest(tiny_inputs), time.monotonic() + 10)
    tiny_buys = [leg for leg in tiny_result.legs if leg.side == "BUY"]
    assert tiny_result.status == "ready", tiny_result.metadata.warnings
    assert len(tiny_buys) == 1
    assert tiny_buys[0].shares == Decimal(3)
    assert tiny_buys[0].estimated_unit_price_usd == Decimal("3.333333333333333333333333333E-13")
    tiny_validation = validate_candidate(tiny_inputs, tiny_result.legs)
    assert tiny_validation.accepted, tiny_validation.reasons
    tiny_unfundable = validate_candidate(tiny_inputs, (replace(tiny_buys[0], shares=Decimal(4)),))
    assert not tiny_unfundable.accepted
    assert "accounting:insufficient_cash" in tiny_unfundable.reasons

    unfundable = validate_candidate(inputs, (replace(buys[0], shares=Decimal(4)),))
    assert not unfundable.accepted
    assert "accounting:insufficient_cash" in unfundable.reasons


@pytest.mark.parametrize(
    ("cash_usd", "settled_buying_power_usd", "expected_reason"),
    [
        (
            Decimal("499.999999999995"),
            Decimal(500),
            "accounting:insufficient_cash",
        ),
        (
            Decimal(500),
            Decimal("499.999999999995"),
            "settled_buying_power_exceeded:NEWETF",
        ),
    ],
)
def test_etrade_nonterminating_mark_uses_exact_cash_and_settled_buying_power(
    cash_usd: Decimal,
    settled_buying_power_usd: Decimal,
    expected_reason: str,
) -> None:
    inputs = _buy_only_components_case()
    position = PositionInput(
        "NEWETF",
        "ETF",
        False,
        Decimal(3),
        1,
        NOW,
        Decimal(100),
        SleeveAssignment("equity", "etf"),
    )
    inputs = replace(
        inputs,
        account=replace(
            inputs.account,
            source="ETRADE",
            cash_usd=cash_usd,
            settled_buying_power_usd=settled_buying_power_usd,
        ),
        positions=(position,),
        lots=(),
        quotes=(),
    )
    assert inputs.implied_position_mark_for("NEWETF") == Fraction(100, 3)
    leg = ConsolidatedLeg(
        "buy:NEWETF",
        "BUY",
        "NEWETF",
        Decimal(15),
        Decimal("33.333333333333"),
        group_ids=("buy:NEWETF",),
    )

    validation = validate_candidate(inputs, (leg,))

    assert not validation.accepted
    assert expected_reason in validation.reasons


def test_etrade_nonterminating_mark_keeps_realized_pl_and_portfolio_values_exact() -> None:
    inputs = _inputs()
    position = PositionInput(
        "NEWETF",
        "ETF",
        False,
        Decimal(3),
        1,
        NOW,
        Decimal(100),
        SleeveAssignment("equity", "etf"),
    )
    lot = replace(
        inputs.lots[0],
        ticker="NEWETF",
        broker_lot_id="new-lot",
        shares=Decimal(3),
        adjusted_unit_basis_usd=Decimal("33.333333333333"),
        broker_total_cost_usd=Decimal(100),
    )
    inputs = replace(
        inputs,
        account=replace(inputs.account, source="ETRADE"),
        positions=(position,),
        lots=(lot,),
        quotes=(),
    )
    leg = ConsolidatedLeg(
        "sell:NEWETF",
        "SELL",
        "NEWETF",
        Decimal(1),
        Decimal("33.333333333333"),
        selected_lots=(LotAllocation("new-lot", Decimal(1)),),
        group_ids=("sale:NEWETF",),
    )

    evaluation = evaluate_portfolio(inputs, (leg,))

    assert evaluation.lot_effects[0].realized_pl_exact_usd == Fraction(0)
    assert evaluation.proposed_exact.cash_usd == Fraction(100, 3)
    assert evaluation.proposed_exact.portfolio_total_usd == Fraction(100)


def test_expired_deadline_returns_no_legs() -> None:

    result = optimize_worker(OptimizerRequest(_inputs()), time.monotonic() - 1)

    assert result.status == "deadline_exceeded"
    assert result.legs == ()
    assert "computation_deadline_exceeded" in result.metadata.warnings


def test_worker_sells_full_recent_wash_clearance_quantity() -> None:

    inputs = _fee_safety_inputs()

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    buys = [leg for leg in result.legs if leg.side == "BUY"]
    assert len(sells) == 1
    assert len(buys) == 1
    max_orders = inputs.policy.settings.max_total_orders_per_batch
    max_tickers = inputs.policy.settings.max_sell_tickers_per_batch
    max_lots = inputs.policy.settings.max_sell_lots_per_batch
    assert isinstance(max_orders, int)
    assert isinstance(max_tickers, int)
    assert isinstance(max_lots, int)
    assert len(result.legs) <= max_orders
    assert len(sells) <= max_tickers
    assert len(sells[0].selected_lots) <= max_lots
    sold_lots = {
        allocation.broker_lot_id: allocation.shares for allocation in sells[0].selected_lots
    }
    assert sold_lots["loss-lot"] >= Decimal(5)
    assert sold_lots["recent-fund-clearance-lot"] == Decimal(1)
    assert buys[0].depends_on_leg_ids == (sells[0].leg_id,)
    assert all(leg.side == "SELL" or leg.shares % Decimal("0.01") == 0 for leg in result.legs)
    assert (
        sum((allocation.shares for allocation in sells[0].selected_lots), Decimal(0))
        == sells[0].shares
    )

    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted, validation.reasons
    assert validation.evaluation is not None
    assert validation.estimated_trading_cost_usd == Decimal(0)
    assert validation.evaluation.proposed.cash_usd >= Decimal(0)
    expected_cash = (
        inputs.account.cash_usd
        + sum(leg.shares * leg.estimated_unit_price_usd for leg in sells)
        - sum(leg.shares * leg.estimated_unit_price_usd for leg in buys)
    )
    assert validation.evaluation.proposed.cash_usd == expected_cash
    assert {effect.term for effect in validation.evaluation.lot_effects} == {"ST", "LT"}


def test_shared_wash_clearance_keeps_independent_losses_separate() -> None:
    inputs = _wash_clearance_inputs(add_second_loss=True, lot_limit=2)
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    assert len(sells) == 1
    selected_ids = {allocation.broker_lot_id for leg in sells for allocation in leg.selected_lots}
    assert selected_ids == {"loss-lot", "recent-fund-clearance-lot"}
    assert validate_candidate(inputs, result.legs).accepted


def test_recent_loss_clearance_over_batch_cap_is_not_recommended() -> None:
    inputs = _wash_clearance_inputs(lot_limit=2)
    recent_date = TRADE_DATE - timedelta(days=10)
    recent_lots = tuple(
        replace(
            inputs.lots[0],
            broker_lot_id=f"recent-loss-{index}",
            acquired_date=recent_date,
            shares=Decimal(1),
            adjusted_unit_basis_usd=Decimal(101),
        )
        for index in range(2500)
    )
    transactions = tuple(
        replace(
            inputs.transactions[0],
            broker_transaction_key=f"recent-buy-{index}",
            broker_lot_id=lot.broker_lot_id,
            shares=Decimal(1),
        )
        for index, lot in enumerate(recent_lots)
    )
    inputs = replace(
        inputs,
        positions=(
            replace(inputs.positions[0], shares=Decimal(2500), market_value_usd=Decimal(250000)),
        ),
        lots=recent_lots,
        transactions=transactions,
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 60)

    assert result.status == "no_trade"
    assert result.legs == ()
    assert result.metadata.no_trade_message is not None
    assert "more clearance lots than the batch allows" in result.metadata.no_trade_message


def test_wash_owner_deadline_exception_fails_closed_at_the_optimizer_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def expired_assessment(
        _inputs: FinancialInputs,
        proposed_sales: tuple[ProposedLotSale, ...],
        *,
        deadline: float | None = None,
    ) -> tuple[WashSaleAssessment, ...]:
        assert proposed_sales
        assert deadline is not None
        raise WashAssessmentDeadlineError("wash-sale assessment deadline exceeded")

    monkeypatch.setattr(core_module, "assess_wash_sales", expired_assessment)
    result = optimize_worker(OptimizerRequest(_fund_inputs()), time.monotonic() + 10)

    assert result.status == "deadline_exceeded"
    assert result.legs == ()
    assert any("deadline" in warning for warning in result.metadata.warnings)


@pytest.mark.parametrize(
    "recent_shares",
    [Decimal("1.5"), Decimal("0.000000001")],
)
def test_fractional_recent_lot_is_fully_cleared_for_an_older_loss(
    recent_shares: Decimal,
) -> None:
    inputs = _wash_clearance_inputs(recent_shares=recent_shares, lot_limit=2)
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready", (result.metadata.warnings, result.metadata.solver_statuses)
    sold = {
        allocation.broker_lot_id: allocation.shares
        for leg in result.legs
        if leg.side == "SELL"
        for allocation in leg.selected_lots
    }
    assert sold["recent-fund-clearance-lot"] == recent_shares
    assert sold["loss-lot"] > 0
    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted, validation.reasons


def _with_policy_settings(
    inputs: FinancialInputs,
    **updates: Decimal | int | bool | None,
) -> FinancialInputs:
    settings = replace(inputs.policy.settings, **cast(Any, updates))
    return replace(inputs, policy=replace(inputs.policy, settings=settings))


def test_market_value_pricing_uses_bid_ask_midpoint_last_and_single_sided_fallbacks() -> None:
    midpoint_quote = QuoteInput(
        "FUND", Decimal("99.50"), Decimal("100.50"), Decimal(98), "TEST", NOW, "good", 1
    )
    assert mark_price_from_quote(midpoint_quote) == Decimal("100.00")

    constrained_context_quote = QuoteInput(
        "FUND", Decimal("1.234567"), Decimal("1.234569"), None, "TEST", NOW, "good", 1
    )
    with localcontext() as context:
        context.prec = 2
        assert mark_price_from_quote(constrained_context_quote) == Decimal("1.234568")

    last_fallback_quote = QuoteInput("NEWETF", None, None, Decimal("50.25"), "TEST", NOW, "good", 1)
    assert mark_price_from_quote(last_fallback_quote) == Decimal("50.25")

    single_bid_quote = QuoteInput("FUND", Decimal("99.50"), None, None, "TEST", NOW, "good", 1)
    assert mark_price_from_quote(single_bid_quote) == Decimal("99.50")

    crossed_quote = QuoteInput(
        "FUND", Decimal(101), Decimal(99), Decimal(100), "TEST", NOW, "good", 1
    )
    assert mark_price_from_quote(crossed_quote) is None

    inputs = _fund_inputs()
    inputs = replace(
        inputs,
        lots=(replace(inputs.lots[0], adjusted_unit_basis_usd=Decimal(105)),),
        quotes=(midpoint_quote, last_fallback_quote),
    )
    valid_legs = (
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
            "buy:NEWETF",
            "BUY",
            "NEWETF",
            Decimal("1.99"),
            Decimal("50.25"),
            (),
            ("sell:FUND",),
            1,
            ("sale:FUND",),
        ),
    )
    accepted = validate_candidate(inputs, valid_legs)
    assert accepted.accepted, accepted.reasons
    assert accepted.estimated_trading_cost_usd == Decimal(0)
    assert accepted.evaluation is not None
    assert accepted.evaluation.proposed.cash_usd == Decimal("0.0025")

    spread_haircut_leg = (
        replace(valid_legs[0], estimated_unit_price_usd=Decimal("99.97")),
        valid_legs[1],
    )
    rejected = validate_candidate(inputs, spread_haircut_leg)
    assert not rejected.accepted
    assert "execution_price_not_frozen_quote_derivation:FUND" in rejected.reasons

    wrong_buy_leg = (
        valid_legs[0],
        replace(valid_legs[1], estimated_unit_price_usd=Decimal("50.30")),
    )
    rejected_buy = validate_candidate(inputs, wrong_buy_leg)
    assert not rejected_buy.accepted
    assert "execution_price_not_frozen_quote_derivation:NEWETF" in rejected_buy.reasons


def test_gain_budget_usd_regimes_cover_negative_zero_capped_and_uncapped() -> None:

    base = _inputs()
    base = replace(base, lots=(replace(base.lots[0], adjusted_unit_basis_usd=Decimal(10)),))

    negative_budget_inputs = _with_policy_settings(base, gain_budget_usd=Decimal(-1))
    neg_val = validate_candidate(negative_budget_inputs, ())
    assert not neg_val.accepted
    assert "invalid_configuration:gain_budget_usd" in neg_val.reasons
    neg_res = optimize_worker(OptimizerRequest(negative_budget_inputs), time.monotonic() + 10)
    assert neg_res.status == "configuration_required"
    assert "invalid_configuration:gain_budget_usd" in neg_res.metadata.warnings

    one_share_gain = (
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
    )
    two_share_gain = (
        ConsolidatedLeg(
            "sell:AAPL",
            "SELL",
            "AAPL",
            Decimal(2),
            Decimal(100),
            (LotAllocation("loss-lot", Decimal(2)),),
            (),
            0,
            ("sale:AAPL",),
        ),
    )

    zero_budget_inputs = _with_policy_settings(base, gain_budget_usd=Decimal(0))
    zero_val = validate_candidate(zero_budget_inputs, one_share_gain)
    assert not zero_val.accepted
    assert "gain_budget_usd_exceeded" in zero_val.reasons

    capped_inputs = _with_policy_settings(
        base,
        gain_budget_usd=Decimal(150),
        max_incremental_tax_cost_usd=None,
    )
    assert (
        "gain_budget_usd_exceeded" not in validate_candidate(capped_inputs, one_share_gain).reasons
    )
    over_cap = validate_candidate(capped_inputs, two_share_gain)
    assert not over_cap.accepted
    assert "gain_budget_usd_exceeded" in over_cap.reasons

    uncapped_inputs = _with_policy_settings(
        base,
        gain_budget_usd=None,
        max_incremental_tax_cost_usd=None,
    )
    assert (
        "gain_budget_usd_exceeded"
        not in validate_candidate(uncapped_inputs, two_share_gain).reasons
    )


def test_min_tlh_loss_thresholds_filter_small_losses_and_respect_zero_disabling() -> None:
    base = _fund_inputs()
    base = replace(
        base,
        policy=replace(
            base.policy,
            allocation=replace(base.policy.allocation, us_etf_target_pct=Decimal(0)),
        ),
        account=replace(base.account, cash_usd=Decimal(100), settled_buying_power_usd=Decimal(100)),
        positions=(replace(base.positions[0], shares=Decimal(9), market_value_usd=Decimal(900)),),
        lots=(
            replace(
                base.lots[0],
                shares=Decimal(9),
                adjusted_unit_basis_usd=Decimal(101),
            ),
        ),
    )

    def etf_tlh_is_eligible(minimum_pct: Decimal, minimum_usd: Decimal) -> bool:
        inputs = _with_policy_settings(
            base, min_tlh_loss_pct=minimum_pct, min_tlh_loss_usd=minimum_usd
        )
        result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
        return "etf_tlh" in result.metadata.candidate_types

    assert not etf_tlh_is_eligible(Decimal(2), Decimal(5))
    assert etf_tlh_is_eligible(Decimal(0), Decimal(5))
    assert not etf_tlh_is_eligible(Decimal(0), Decimal(20))
    assert etf_tlh_is_eligible(Decimal("0.5"), Decimal(0))

    invalid_pct = _with_policy_settings(base, min_tlh_loss_pct=Decimal(101))
    res_invalid = optimize_worker(OptimizerRequest(invalid_pct), time.monotonic() + 10)
    assert res_invalid.status == "configuration_required"
    assert "invalid_configuration:min_tlh_loss_pct" in res_invalid.metadata.warnings


def test_sub_centipercentage_overweight_cannot_override_protection() -> None:

    inputs = _inputs()
    equity, cash = inputs.policy.allocation.sleeves
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            replace(equity, target_pct=Decimal(50), drift_band_pp=Decimal(0)),
            replace(cash, target_pct=Decimal(50), drift_band_pp=Decimal(0)),
        ),
        us_etf_target_pct=Decimal(0),
    )
    settings = replace(
        inputs.policy.settings,
        min_tlh_loss_pct=Decimal(100),
        min_tlh_loss_usd=Decimal(100),
    )
    quote_price = Decimal("0.50004")
    inputs = replace(
        inputs,
        account=replace(
            inputs.account,
            cash_usd=Decimal("49.996"),
            settled_buying_power_usd=Decimal("49.996"),
        ),
        policy=replace(
            inputs.policy,
            allocation=allocation,
            settings=settings,
        ),
        positions=(
            replace(inputs.positions[0], shares=Decimal(100), market_value_usd=Decimal("50.004")),
        ),
        lots=(
            replace(
                inputs.lots[0],
                shares=Decimal(100),
                adjusted_unit_basis_usd=Decimal("0.60004"),
            ),
        ),
        quotes=tuple(
            replace(quote, bid_usd=quote_price, ask_usd=quote_price)
            if quote.ticker == "AAPL"
            else quote
            for quote in inputs.quotes
        ),
    )
    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status in {"ready", "no_trade"}
    assert not any(leg.side == "SELL" for leg in result.legs)


def test_tlh_thresholds_publish_candidate_categories_and_reject_non_etf_buys() -> None:

    base = _inputs()
    allocation = AllocationPolicy(
        sleeves=(
            AllocationSleeve(
                "us_equities",
                direct_index_container=True,
                target_pct=Decimal(90),
                drift_band_pp=Decimal(10),
            ),
            AllocationSleeve(
                "muni",
                target_pct=Decimal(0),
                drift_band_pp=Decimal(0),
            ),
            AllocationSleeve(
                "cash",
                cash_sleeve=True,
                target_pct=Decimal(10),
                drift_band_pp=Decimal(5),
            ),
        ),
        us_etf_target_pct=Decimal(70),
        allowed_securities=(
            AllowedSecurity("NEWETF", "us_equities", 0),
            AllowedSecurity("BADSTOCK", "us_equities", 1),
        ),
    )
    inputs = replace(
        base,
        account=replace(base.account, cash_usd=Decimal(100), settled_buying_power_usd=Decimal(100)),
        policy=replace(
            base.policy,
            allocation=allocation,
            settings=replace(
                base.policy.settings,
                min_tlh_loss_pct=Decimal(25),
                min_tlh_loss_usd=Decimal(500),
                gain_budget_usd=Decimal(100),
                max_sell_tickers_per_batch=3,
                max_sell_lots_per_batch=3,
                max_total_orders_per_batch=4,
            ),
        ),
        securities=(
            SecurityInput(SecurityIdentity("AAPL", "EQUITY")),
            SecurityInput(SecurityIdentity("MUNI", "ETF")),
            SecurityInput(SecurityIdentity("VTI", "ETF")),
            SecurityInput(SecurityIdentity("NEWETF", "ETF")),
            SecurityInput(SecurityIdentity("BADSTOCK", "EQUITY")),
        ),
        positions=(
            PositionInput(
                "AAPL",
                "EQUITY",
                False,
                Decimal(5),
                1,
                NOW,
                Decimal(500),
                SleeveAssignment("us_equities", "direct_index"),
            ),
            PositionInput(
                "MUNI",
                "ETF",
                False,
                Decimal(3),
                1,
                NOW,
                Decimal(300),
                SleeveAssignment("muni"),
            ),
            PositionInput(
                "VTI",
                "ETF",
                False,
                Decimal(1),
                1,
                NOW,
                Decimal(100),
                SleeveAssignment("us_equities", "etf"),
            ),
        ),
        lots=(
            replace(
                base.lots[0],
                ticker="AAPL",
                broker_lot_id="di-small-loss",
                shares=Decimal(5),
                adjusted_unit_basis_usd=Decimal(101),
            ),
            replace(
                base.lots[0],
                ticker="MUNI",
                broker_lot_id="muni-zero-target",
                shares=Decimal(3),
                adjusted_unit_basis_usd=Decimal(101),
            ),
            replace(
                base.lots[0],
                ticker="VTI",
                broker_lot_id="etf-large-loss",
                shares=Decimal(1),
                adjusted_unit_basis_usd=Decimal(700),
            ),
        ),
        quotes=(
            QuoteInput("AAPL", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
            QuoteInput("MUNI", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
            QuoteInput("VTI", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
            QuoteInput("NEWETF", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
            QuoteInput("BADSTOCK", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    assert result.status in {"ready", "no_trade"}
    assert result.metadata.candidate_types == ("etf_tlh",)

    equity_buy = ConsolidatedLeg(
        "buy:BADSTOCK", "BUY", "BADSTOCK", Decimal(1), Decimal(100), (), (), 0, ("buy:BADSTOCK",)
    )
    buy_validation = validate_candidate(inputs, (equity_buy,))
    assert not buy_validation.accepted
    assert "buy_not_etf:BADSTOCK" in buy_validation.reasons


def test_objective_policy_normalizes_four_core_weights() -> None:
    inputs = _with_policy_settings(
        _inputs(),
        objective_band_weight=Decimal(2),
        objective_allocation_weight=Decimal(1),
        objective_tax_weight=Decimal(1),
        objective_cleanup_weight=Decimal(0),
    )

    config, reasons = read_objective_policy(inputs)
    assert reasons == ()
    assert config is not None
    weight_map = dict(config.weights)
    assert set(weight_map) == {
        "objective_band_weight",
        "objective_allocation_weight",
        "objective_tax_weight",
        "objective_cleanup_weight",
    }
    assert sum(weight_map.values(), Decimal(0)) == Decimal(1)
    assert weight_map["objective_band_weight"] == Decimal("0.5")
    assert weight_map["objective_allocation_weight"] == Decimal("0.25")
    assert weight_map["objective_tax_weight"] == Decimal("0.25")
    assert weight_map["objective_cleanup_weight"] == Decimal(0)

    baseline = validate_candidate(inputs, ())
    assert baseline.accepted, baseline.reasons
    assert baseline.estimated_trading_cost_usd == Decimal(0)
    assert tuple(key for key, _ in baseline.objective_components) == (
        "objective_band_weight",
        "objective_allocation_weight",
        "objective_tax_weight",
        "objective_cleanup_weight",
    )

    negative_weight = _with_policy_settings(inputs, objective_cleanup_weight=Decimal(-1))
    bad_config, bad_reasons = read_objective_policy(negative_weight)
    assert bad_config is None
    assert "invalid_configuration:objective_cleanup_weight" in bad_reasons


@pytest.mark.parametrize(
    ("allowed", "expected_replacement", "expected_empty_buy"),
    [
        (
            (
                AllowedSecurity("A1", "alpha", 0),
                AllowedSecurity("B1", "beta", 1),
                AllowedSecurity("B2", "beta", 2),
            ),
            "B2",
            "B1",
        ),
        (
            (
                AllowedSecurity("A1", "alpha", 0),
                AllowedSecurity("B0", "beta", 1),
                AllowedSecurity("B1", "beta", 2),
            ),
            "B0",
            "B0",
        ),
    ],
)
@pytest.mark.parametrize("history_gap", [False, True], ids=["covered", "review"])
def test_subset_harvest_and_empty_subset_enforce_strict_preference_under_tight_buy_slots(
    allowed: tuple[AllowedSecurity, ...],
    expected_replacement: str,
    expected_empty_buy: str,
    history_gap: bool,
) -> None:
    inputs = _inputs()
    _equity, cash = inputs.policy.allocation.sleeves
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            AllocationSleeve("alpha", target_pct=Decimal(45), drift_band_pp=Decimal(20)),
            AllocationSleeve("beta", target_pct=Decimal(45), drift_band_pp=Decimal(20)),
            replace(cash, target_pct=Decimal(10), drift_band_pp=Decimal(20)),
        ),
        allowed_securities=allowed,
    )
    settings = replace(
        inputs.policy.settings,
        objective_band_weight=Decimal(0),
        objective_allocation_weight=Decimal(1),
        objective_tax_weight=Decimal(1),
        objective_cleanup_weight=Decimal(0),
        max_sell_tickers_per_batch=1,
        max_sell_lots_per_batch=1,
        max_total_orders_per_batch=2,
    )
    inputs = replace(
        inputs,
        account=replace(
            inputs.account, cash_usd=Decimal(600), settled_buying_power_usd=Decimal(600)
        ),
        policy=replace(inputs.policy, allocation=allocation, settings=settings),
        securities=(
            SecurityInput(SecurityIdentity("A1", "ETF")),
            SecurityInput(SecurityIdentity("B0", "ETF")),
            SecurityInput(SecurityIdentity("B1", "ETF")),
            SecurityInput(SecurityIdentity("B2", "ETF")),
        ),
        positions=(
            PositionInput(
                "A1", "ETF", False, Decimal(9), 1, NOW, Decimal(900), SleeveAssignment("alpha")
            ),
            PositionInput(
                "B1", "ETF", False, Decimal(5), 1, NOW, Decimal(500), SleeveAssignment("beta")
            ),
        ),
        lots=(
            replace(
                inputs.lots[0],
                ticker="B1",
                broker_lot_id="b1-loss-lot",
                shares=Decimal(5),
                adjusted_unit_basis_usd=Decimal(110),
            ),
        ),
        quotes=(
            QuoteInput("A1", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
            QuoteInput("B0", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
            QuoteInput("B1", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
            QuoteInput("B2", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
        ),
        exposures=(
            LookThroughExposureInput("A1", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput("A1", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput("B0", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput("B0", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput("B1", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput("B1", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput("B2", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput("B2", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
        ),
    )

    if history_gap:
        inputs = _with_verified_wash_gap(inputs)
    request = OptimizerRequest(inputs)
    fresh = optimize_worker(request, time.monotonic() + 10)
    subset = resolve_subset(request, ("b1-loss-lot",), time.monotonic() + 10)
    empty_subset = resolve_subset(request, (), time.monotonic() + 10)

    for result, expected_lots, expected_buy in (
        (fresh, ("b1-loss-lot",), expected_replacement),
        (subset, ("b1-loss-lot",), expected_replacement),
        (empty_subset, (), expected_empty_buy),
    ):
        assert result.status == "ready", (result.metadata.warnings, result.metadata.solver_statuses)
        assert result.metadata.selected_lot_ids == expected_lots
        assert [leg.ticker for leg in result.legs if leg.side == "BUY"] == [expected_buy]
        exact = validate_candidate(inputs, result.legs)
        assert exact.accepted, exact.reasons
        assert result.wash_history_reviews == exact.wash_history_reviews
        assert [row.broker_lot_id for row in exact.wash_history_reviews] == (
            [*expected_lots, None] if history_gap else []
        )
    assert all(leg.side == "BUY" for leg in empty_subset.legs)

    if history_gap:
        sell, buy = subset.legs
        orphan = validate_candidate(inputs, (sell,))
        assert f"etf_tlh_replacement_missing:B1:{expected_replacement}" in orphan.reasons
        # A screened but unsold loss cannot authorize falling through to a lower rank.
        if expected_replacement != expected_empty_buy:
            unrelated_buy = replace(empty_subset.legs[0], ticker=buy.ticker)
            wrong_rank = validate_candidate(inputs, (unrelated_buy,))
            assert (
                f"buy_not_highest_ranked_eligible:beta:{expected_replacement}:{expected_empty_buy}"
                in wrong_rank.reasons
            )
            conflicting_buy = replace(buy, ticker=sell.ticker)
            conflict = validate_candidate(inputs, (sell, conflicting_buy))
            assert "accounting:buy_sell_same_ticker" in conflict.reasons
            assert not conflict.wash_history_reviews


def _with_verified_wash_gap(inputs: FinancialInputs) -> FinancialInputs:
    return replace(
        inputs,
        source_metadata=replace(
            inputs.source_metadata,
            transaction_history_end_date=inputs.proposed_trade_date - timedelta(days=7),
        ),
    )


def test_planning_gap_preserves_full_disposal_and_review_for_both_selected_losses() -> None:
    inputs = _with_verified_wash_gap(_fee_safety_inputs())
    request = OptimizerRequest(inputs)
    result = optimize_worker(request, time.monotonic() + 10)
    assert result.status == "ready", result.metadata.warnings
    sell, buy = result.legs
    assert (sell.ticker, buy.ticker) == ("FUND", "NEWETF")
    assert LotAllocation("recent-fund-clearance-lot", Decimal(1)) in sell.selected_lots
    assert buy.depends_on_leg_ids == (sell.leg_id,)

    exact = validate_candidate(inputs, result.legs)
    assert exact.accepted, exact.reasons
    assert result.wash_history_reviews == exact.wash_history_reviews
    assert {
        (row.leg_id, row.ticker, row.broker_lot_id, row.history.reason)
        for row in exact.wash_history_reviews
    } == {
        (sell.leg_id, "FUND", "loss-lot", "incomplete_acquisition_history"),
        (sell.leg_id, "FUND", "recent-fund-clearance-lot", "incomplete_acquisition_history"),
        (buy.leg_id, "NEWETF", None, "incomplete_executed_loss_history"),
    }
    for row in exact.wash_history_reviews:
        assert row.history.proposed_trade_date == TRADE_DATE
        assert row.history.verified_interval == (
            TRADE_DATE - timedelta(days=30),
            TRADE_DATE - timedelta(days=7),
        )
        assert row.history.missing_intervals == ((TRADE_DATE - timedelta(days=6), TRADE_DATE),)
        assert not any(row.history.reason in warning for warning in result.metadata.warnings)

    incomplete_sale = replace(
        sell,
        shares=sell.shares - Decimal(1),
        selected_lots=tuple(lot for lot in sell.selected_lots if lot.broker_lot_id == "loss-lot"),
    )
    blocked = validate_candidate(inputs, (incomplete_sale, replace(buy, shares=buy.shares - 1)))
    assert not blocked.accepted
    assert any(
        reason.startswith("wash_sale_ineligible:FUND:loss-lot:") for reason in blocked.reasons
    )
    assert not blocked.wash_history_reviews
    subset = resolve_subset(request, ("loss-lot",), time.monotonic() + 10)
    assert not subset.legs
    assert not subset.wash_history_reviews
    assert "selected_lot_not_eligible:loss-lot" in subset.metadata.warnings


@pytest.mark.parametrize(
    ("history_verified", "realized_pl", "blocker", "fallback"),
    [
        (True, Decimal(-1), "executed_loss_restriction", "ALTETF"),
        (True, None, "executed_loss_attribution_unknown", "ALTETF"),
        (False, Decimal(1), "incomplete_executed_loss_history", None),
    ],
    ids=["known-loss", "unknown-attribution", "unverified-history"],
)
def test_buy_planning_gap_cannot_override_an_independent_blocker(
    history_verified: bool,
    realized_pl: Decimal | None,
    blocker: str,
    fallback: str | None,
) -> None:
    inputs = _with_verified_wash_gap(_ranked_buy_inputs(Decimal(100)))
    inputs = replace(
        inputs,
        source_metadata=replace(
            inputs.source_metadata, transaction_history_complete=history_verified
        ),
        transactions=(
            TransactionInput(
                "executed-preferred-sale",
                "NEWETF",
                "SELL",
                NOW - timedelta(days=10),
                TRADE_DATE - timedelta(days=10),
                Decimal(1),
                Decimal(100),
                False,
                "executed-preferred-lot",
                "TEST",
                realized_pl,
            ),
        ),
    )
    preferred = ConsolidatedLeg("preferred", "BUY", "NEWETF", Decimal("0.01"), Decimal(100))
    exact = validate_candidate(inputs, (preferred,))
    assert not exact.accepted
    assert not exact.wash_history_reviews
    reason = f"buy_wash_sale_ineligible:NEWETF:{blocker}"
    assert reason in exact.reasons

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    assert [leg.ticker for leg in result.legs] == ([fallback] if fallback else [])
    assert [review.ticker for review in result.wash_history_reviews] == (
        [fallback] if fallback else []
    )
    if fallback:
        fallback_exact = validate_candidate(inputs, result.legs)
        assert fallback_exact.accepted, fallback_exact.reasons
        assert fallback_exact.wash_history_reviews == result.wash_history_reviews
