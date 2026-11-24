from __future__ import annotations

import time
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import cast

import cvxpy as cp
import numpy as np
import pytest

import app.domain.wash as wash_module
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
    ExposureCacheInput,
    ExposureDimensionCoverageInput,
    FinancialInputs,
    LookThroughExposureInput,
    LotInput,
    PolicySettings,
    PositionInput,
    QuoteInput,
    SecurityInput,
    TransactionInput,
)
from app.domain.portfolio_accounting import (
    ConsolidatedLeg,
    LotAllocation,
    PortfolioEvaluation,
    mark_price_from_quote,
)
from app.domain.tax import TaxAffineRegion, TaxProfile
from app.domain.wash import (
    ProposedBuy,
    ProposedLotSale,
    WashAssessmentDeadlineError,
    WashSaleAssessment,
)
from app.optimizer.core import (
    OptimizerRequest,
    TradeGroupPriority,
    _decimal_solution,
    _Screen,
    optimize_worker,
    resolve_subset,
)
from app.optimizer.validation import (
    CandidateValidation,
    ObjectivePolicy,
    read_itot_sector_targets,
    read_objective_policy,
    validate_candidate,
)
from tests.optimizer_test_support import fee_safety_inputs as _fee_safety_inputs
from tests.optimizer_test_support import inputs as _inputs
from tests.optimizer_test_support import shared_funding_case as _shared_funding_case
from tests.optimizer_test_support import wash_clearance_inputs as _wash_clearance_inputs

TRADE_DATE = date(2026, 11, 13)
NOW = datetime(2026, 11, 13, 16, 0, tzinfo=UTC)


def _buy_only_components_case() -> tuple[
    FinancialInputs, CandidateValidation, core_module._Screen, tuple[ConsolidatedLeg, ...]
]:
    inputs = _inputs()
    other_etf = SecurityInput(SecurityIdentity("OTHERETF", "ETF"))
    allocation = replace(
        inputs.policy.allocation,
        allowed_securities=(
            *inputs.policy.allocation.allowed_securities,
            AllowedSecurity("OTHERETF", "equity", None, 0, True),
        ),
    )
    inputs = replace(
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
    baseline = validate_candidate(inputs, ())
    assert baseline.accepted, baseline.reasons
    assert baseline.evaluation is not None
    screen = core_module._Screen(baseline.evaluation, (), (), (), (), 0)
    legs = (
        ConsolidatedLeg(
            "buy:NEWETF", "BUY", "NEWETF", Decimal(1), Decimal(100), group_ids=("buy:NEWETF",)
        ),
        ConsolidatedLeg(
            "buy:OTHERETF", "BUY", "OTHERETF", Decimal(1), Decimal(100), group_ids=("buy:OTHERETF",)
        ),
    )
    return inputs, baseline, screen, legs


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
            available_shares=shares,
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
        quotes=tuple(replace(quote, bid_usd=Decimal(50), ask_usd=Decimal(50)) for quote in inputs.quotes),
    )



def _us_mix_sale_inputs(
    *,
    cash_usd: Decimal = Decimal(0),
    min_tlh_loss_usd: Decimal = Decimal(0),
    min_tlh_loss_pct: Decimal = Decimal(0),
) -> FinancialInputs:
    inputs = _inputs()
    equity = replace(inputs.positions[0], shares=Decimal(3), market_value_usd=Decimal(300))
    equity_lot = replace(
        inputs.lots[0], shares=Decimal(1), available_shares=Decimal(1)
    )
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
        available_shares=Decimal(1),
    )
    allocation = replace(
        inputs.policy.allocation,
        us_etf_target_pct=Decimal(50),
        allowed_securities=(
            *inputs.policy.allocation.allowed_securities,
            AllowedSecurity("VTI", "equity", None, 1, True),
        ),
    )
    settings = dict(inputs.policy.settings.values)
    settings.update(
        {
            "max_sell_tickers_per_batch": 1,
            "max_batch_turnover_pct": Decimal(100),
            "min_tlh_loss_usd": min_tlh_loss_usd,
            "min_tlh_loss_pct": min_tlh_loss_pct,
            "objective_band_weight": Decimal(0),
            "objective_allocation_weight": Decimal(1),
            "objective_tax_weight": Decimal(0),
            "objective_cleanup_weight": Decimal(0),
        }
    )
    return replace(
        inputs,
        account=replace(inputs.account, cash_usd=cash_usd),
        policy=replace(
            inputs.policy,
            allocation=allocation,
            settings=PolicySettings(tuple(sorted(settings.items()))),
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
            LookThroughExposureInput("VTI", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput("VTI", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
        ),
    )


def test_screen_cutoff_prefers_eligible_sale_improving_us_etf_mix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _us_mix_sale_inputs()
    config, config_errors = read_objective_policy(inputs)
    assert config is not None
    assert config_errors == ()

    screen, screen_errors = core_module._screen(
        OptimizerRequest(inputs), config, time.monotonic() + 10
    )

    assert screen_errors == ()
    assert screen is not None
    assert {candidate.lot.ticker for candidate in screen.sales} == {"VTI"}


def test_screen_cutoff_uses_marked_value_when_sale_quote_differs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _us_mix_sale_inputs()
    equity, cash = inputs.policy.allocation.sleeves
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            replace(equity, target_pct=Decimal(100)),
            replace(cash, target_pct=Decimal(0)),
        ),
    )
    inputs = replace(
        inputs,
        policy=replace(inputs.policy, allocation=allocation),
        positions=(
            replace(inputs.positions[0], shares=Decimal(30), market_value_usd=Decimal(30)),
            replace(inputs.positions[1], shares=Decimal(70), market_value_usd=Decimal(70)),
        ),
        lots=(
            replace(
                inputs.lots[0],
                shares=Decimal(30),
                available_shares=Decimal(1),
                adjusted_unit_basis_usd=Decimal(2),
            ),
            replace(
                inputs.lots[1],
                shares=Decimal(70),
                available_shares=Decimal(56),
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
    config, config_errors = read_objective_policy(inputs)
    assert config is not None
    assert config_errors == ()

    screen, screen_errors = core_module._screen(
        OptimizerRequest(inputs), config, time.monotonic() + 10
    )

    assert screen_errors == ()
    assert screen is not None
    assert {candidate.lot.ticker for candidate in screen.sales} == {"VTI"}


def test_immaterial_etf_loss_is_not_cleanup_eligible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _us_mix_sale_inputs(
        cash_usd=Decimal(100),
        min_tlh_loss_usd=Decimal(100),
        min_tlh_loss_pct=Decimal(3),
    )
    inputs = replace(
        inputs,
        lots=tuple(
            replace(lot, adjusted_unit_basis_usd=Decimal("100.5"))
            if lot.ticker == "VTI"
            else lot
            for lot in inputs.lots
        ),
    )
    config, config_errors = read_objective_policy(inputs)
    assert config is not None
    assert config_errors == ()

    screen, screen_errors = core_module._screen(
        OptimizerRequest(inputs), config, time.monotonic() + 10
    )

    assert screen_errors == ()
    assert screen is not None
    assert all(candidate.lot.ticker != "VTI" for candidate in screen.sales)

def _install_objective_accessor(monkeypatch: pytest.MonkeyPatch) -> None:
    def decimal_value(settings: PolicySettings, key: str) -> Decimal | None:
        value = settings.get(key)
        return value if isinstance(value, Decimal) else None

    monkeypatch.setattr(PolicySettings, "decimal", decimal_value, raising=False)


def test_worker_requires_persisted_objective_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_objective_accessor(monkeypatch)
    result = optimize_worker(
        OptimizerRequest(_inputs(objective_settings=False)), time.monotonic() + 1
    )

    assert result.status == "configuration_required"
    assert "configuration_required:objective_band_weight" in result.metadata.warnings
    assert result.legs == ()


def test_policy_settings_get_provides_typed_objective_decimals() -> None:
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


def test_owner_applies_market_value_pricing_with_zero_fee_and_wash_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _inputs()
    inputs = replace(
        inputs,
        lots=(replace(inputs.lots[0], adjusted_unit_basis_usd=Decimal(101)),),
        quotes=tuple(
            replace(row, bid_usd=Decimal(99), ask_usd=Decimal(101)) if row.ticker == "AAPL" else row
            for row in inputs.quotes
        ),
    )
    sale = ConsolidatedLeg(
        "sell:AAPL",
        "SELL",
        "AAPL",
        Decimal(1),
        Decimal(100),
        (LotAllocation("loss-lot", Decimal(1)),),
        (),
        0,
        ("sale:AAPL",),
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
                "recent-aapl-buy",
                "AAPL",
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
        reason.startswith("wash_sale_ineligible:AAPL:loss-lot:") for reason in wash_result.reasons
    )


def test_worker_blocks_positive_gain_lots_under_zero_gain_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _inputs()
    settings = dict(inputs.policy.settings.values)
    assert (
        settings["gain_budget_usd"]
        == settings["st_gain_limit_usd"]
        == settings["lt_gain_limit_usd"]
        == 0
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
    inputs = replace(
        inputs,
        positions=(replace(inputs.positions[0], shares=Decimal(1), market_value_usd=Decimal(100)),),
        lots=(
            replace(
                inputs.lots[0],
                shares=Decimal(1),
                available_shares=Decimal(1),
                adjusted_unit_basis_usd=Decimal(99),
            ),
        ),
        policy=replace(
            inputs.policy,
            allocation=allocation,
            settings=PolicySettings(tuple(sorted(settings.items()))),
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
    assert "stock_tlh" in result.metadata.candidate_types


def test_consolidated_multi_lot_sell_preserves_exact_gross_and_zero_fee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _inputs()
    settings = dict(inputs.policy.settings.values)
    settings.update(
        {
            "gain_budget_usd": Decimal(4),
            "st_gain_limit_usd": Decimal(2),
            "lt_gain_limit_usd": Decimal(2),
            "max_incremental_tax_cost_usd": Decimal(2),
        }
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
        available_shares=Decimal(1),
        adjusted_unit_basis_usd=Decimal(98),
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
            settings=PolicySettings(tuple(sorted(settings.items()))),
        ),
    )
    sale = ConsolidatedLeg(
        "sell:AAPL",
        "SELL",
        "AAPL",
        Decimal(2),
        Decimal(100),
        (LotAllocation("loss-lot", Decimal(1)), LotAllocation("long-lot", Decimal(1))),
        (),
        0,
        ("sale:AAPL",),
    )

    result = validate_candidate(inputs, (sale,))

    assert result.accepted, result.reasons
    assert result.evaluation is not None
    assert result.evaluation.realized_st_usd == Decimal(2)
    assert result.evaluation.realized_lt_usd == Decimal(2)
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
        AllocationSleeve(
            "international", target_pct=Decimal(15), drift_band_pp=Decimal(50)
        ),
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
            AllowedSecurity("NEWETF", "international", None, 0, True),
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


@pytest.mark.parametrize(
    ("turnover_pct", "expected_accepted", "expected_reason"),
    [
        ("100", True, None),
        ("99.9999999999999999999999999998", False, "max_batch_turnover_exceeded"),
    ],
)
def test_turnover_cap_uses_exact_decimal_boundary(
    turnover_pct: str, expected_accepted: bool, expected_reason: str | None
) -> None:
    inputs = _inputs()
    settings = tuple(
        (key, Decimal(turnover_pct) if key == "max_batch_turnover_pct" else value)
        for key, value in inputs.policy.settings.values
    )
    allocation = replace(
        inputs.policy.allocation,
        sleeves=tuple(
            replace(sleeve, drift_band_pp=Decimal(100))
            for sleeve in inputs.policy.allocation.sleeves
        ),
    )
    inputs = replace(
        inputs,
        account=replace(inputs.account, cash_usd=Decimal(0), settled_buying_power_usd=Decimal(0)),
        policy=replace(inputs.policy, settings=PolicySettings(settings), allocation=allocation),
    )
    sale = ConsolidatedLeg(
        "sell:AAPL",
        "SELL",
        "AAPL",
        Decimal(5),
        Decimal(100),
        (LotAllocation("loss-lot", Decimal(5)),),
        (),
        0,
        ("sale:AAPL",),
    )
    buy = ConsolidatedLeg(
        "buy:NEWETF", "BUY", "NEWETF", Decimal(5), Decimal(100), (), (), 1, ("sale:AAPL",)
    )

    validation = validate_candidate(inputs, (sale, buy))
    assert validation.evaluation is not None
    assert validation.evaluation.current.portfolio_total_usd == Decimal(1000)

    assert validation.accepted is expected_accepted, validation.reasons
    if expected_reason is not None:
        assert validation.reasons == (expected_reason,)


def test_validator_rejects_buy_funding_shortfall_with_zero_fee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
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


def test_execution_validation_rejects_incomplete_cache_managed_buy_candidate() -> None:
    inputs = _inputs()
    inputs = replace(
        inputs,
        securities=tuple(
            replace(row, identity=replace(row.identity, asset_type="EQUITY"))
            if row.identity.ticker == "NEWETF"
            else row
            for row in inputs.securities
        ),
        account=replace(
            inputs.account,
            cash_usd=Decimal(1000),
            settled_buying_power_usd=Decimal(1000),
        ),
        exposures=tuple(
            replace(row, provider="manual_csv") if row.ticker == "NEWETF" else row
            for row in inputs.exposures
        ),
        exposure_cache=(
            ExposureCacheInput(
                "NEWETF",
                "manual_csv",
                TRADE_DATE,
                (
                    ExposureDimensionCoverageInput("security", False),
                    ExposureDimensionCoverageInput("sector", True),
                ),
            ),
        ),
    )
    buy = ConsolidatedLeg("buy:NEWETF", "BUY", "NEWETF", Decimal(1), Decimal(100))

    validation = validate_candidate(inputs, (buy,))

    assert not validation.accepted
    assert "buy_exposure_incomplete:NEWETF" in validation.reasons


@pytest.mark.parametrize(
    ("equity_value", "cash_value", "side", "shares", "accepted"),
    [
        (700, 300, "SELL", 5, True),
        (700, 300, "SELL", 6, False),
        (300, 700, "BUY", 5, True),
        (300, 700, "BUY", 6, False),
    ],
)
def test_validator_enforces_asymmetric_sleeve_bounds_and_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    equity_value: int,
    cash_value: int,
    side: str,
    shares: int,
    accepted: bool,
) -> None:
    _install_objective_accessor(monkeypatch)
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

    assert validation.accepted is accepted
    if not accepted:
        assert "sleeve_drift_worsened:equity" in validation.reasons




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
    monkeypatch: pytest.MonkeyPatch, case: str, expected_reason: str
) -> None:
    _install_objective_accessor(monkeypatch)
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


@pytest.mark.parametrize("solver", ["OSQP", "CLARABEL"])
def test_decimal_solution_converts_positive_cvxpy_scalar(solver: str) -> None:
    variable = cp.Variable()
    problem = cp.Problem(cp.Minimize(cp.square(variable - 2)), [variable >= 1.5])
    problem.solve(solver=solver)

    assert problem.status == cp.OPTIMAL
    assert np.asarray(variable.value).shape == ()
    assert _decimal_solution(variable.value, Decimal(3)) == Decimal(2)


@pytest.mark.parametrize(
    ("value", "maximum", "expected"),
    [
        (np.array(2.75), Decimal(3), Decimal(2)),
        (np.array(8.0), Decimal(3), Decimal(3)),
        (np.array(float("nan")), Decimal(3), Decimal(0)),
        (np.array(-1.0), Decimal(3), Decimal(0)),
        (None, Decimal(3), Decimal(0)),
        (np.array([2.0]), Decimal(3), Decimal(0)),
        (np.array([[2.0]]), Decimal(3), Decimal(0)),
    ],
)
def test_decimal_solution_rejects_invalid_or_nonscalar_values(
    value: object, maximum: Decimal, expected: Decimal
) -> None:
    assert _decimal_solution(value, maximum) == expected


def test_validation_rejects_deadline_exceeded_during_wash(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]
    deadline = 5.0

    def delayed_wash(
        *_args: object, **_kwargs: object
    ) -> tuple[list[str], tuple[object, ...], tuple[object, ...]]:
        clock[0] = deadline
        return [], (), ()

    monkeypatch.setattr(validation_module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(validation_module, "_wash_validation", delayed_wash)
    _install_objective_accessor(monkeypatch)

    validation = validate_candidate(_inputs(), (), deadline)

    assert not validation.accepted
    assert "validation_deadline_exceeded" in validation.reasons
    assert validation.objective_value is None


def test_validation_catches_wash_owner_deadline_and_rejects_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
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


def test_worker_owner_rechecks_deadline_after_group_priorities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [0.0]
    deadline = 5.0
    fake_time = SimpleNamespace(monotonic=lambda: clock[0])
    monkeypatch.setattr(core_module, "time", fake_time)
    monkeypatch.setattr(validation_module, "time", fake_time)

    monkeypatch.setattr(wash_module, "time", fake_time)
    _install_objective_accessor(monkeypatch)

    def expire_after_ranking(*_args: object) -> tuple[tuple[object, ...], tuple[str, ...]]:
        clock[0] = deadline
        return (), ()

    monkeypatch.setattr(core_module, "_group_priorities", expire_after_ranking)

    result = optimize_worker(OptimizerRequest(_inputs()), deadline)

    assert result.status == "deadline_exceeded"
    assert result.legs == ()
    assert "computation_deadline_exceeded" in result.metadata.warnings


def test_worker_metadata_separates_solve_and_repair_rank_timings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [0.0]
    fake_time = SimpleNamespace(monotonic=lambda: clock[0])
    monkeypatch.setattr(core_module, "time", fake_time)
    monkeypatch.setattr(validation_module, "time", fake_time)

    monkeypatch.setattr(wash_module, "time", fake_time)
    _install_objective_accessor(monkeypatch)
    calls = {"model": 0, "solve": 0, "repair": 0, "rank": 0}
    original_model = core_module._model_region
    original_solve = core_module._solve_problem
    original_repair = core_module._repair_and_validate
    original_rank = core_module._group_priorities

    def timed_model(
        request: OptimizerRequest,
        screen: _Screen,
        config: ObjectivePolicy,
        limits: tuple[int, int, int, Decimal],
        profile: TaxProfile,
        region: TaxAffineRegion | None,
    ) -> tuple[cp.Problem, tuple[cp.Variable, ...], tuple[cp.Variable, ...]]:
        result = original_model(request, screen, config, limits, profile, region)
        calls["model"] += 1
        clock[0] += 2
        return result

    def timed_solve(
        problem: cp.Problem, deadline: float, regions_remaining: int
    ) -> tuple[str | None, str]:
        result = original_solve(problem, deadline, regions_remaining)
        calls["solve"] += 1
        clock[0] += 3
        return result

    def timed_repair(
        inputs: FinancialInputs,
        legs: tuple[ConsolidatedLeg, ...],
        deadline: float,
        mandatory_clearance_shares: tuple[tuple[str, Decimal], ...] = (),
    ) -> tuple[tuple[ConsolidatedLeg, ...] | None, CandidateValidation | None, int]:
        result = original_repair(inputs, legs, deadline, mandatory_clearance_shares)
        calls["repair"] += 1
        clock[0] += 4
        return result

    def timed_rank(
        inputs: FinancialInputs,
        screen: _Screen,
        baseline: CandidateValidation,
        legs: tuple[ConsolidatedLeg, ...],
        deadline: float,
    ) -> tuple[tuple[TradeGroupPriority, ...], tuple[str, ...]]:
        result = original_rank(inputs, screen, baseline, legs, deadline)
        calls["rank"] += 1
        clock[0] += 5
        return result

    monkeypatch.setattr(core_module, "_model_region", timed_model)
    monkeypatch.setattr(core_module, "_solve_problem", timed_solve)
    monkeypatch.setattr(core_module, "_repair_and_validate", timed_repair)
    monkeypatch.setattr(core_module, "_group_priorities", timed_rank)

    result = optimize_worker(OptimizerRequest(_inputs()), 100.0)

    assert result.status == "ready"
    assert calls["model"] == calls["solve"] > 0
    assert calls["repair"] > 0
    assert calls["rank"] == 1
    assert result.metadata.solve_seconds == float(5 * calls["solve"])
    assert result.metadata.repair_validate_rank_seconds == float(4 * calls["repair"] + 5)
    assert result.metadata.elapsed_seconds == (
        result.metadata.solve_seconds + result.metadata.repair_validate_rank_seconds
    )


def test_no_trade_preserves_baseline_objective(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _inputs()
    inputs = replace(inputs, lots=(replace(inputs.lots[0], adjusted_unit_basis_usd=Decimal(100)),))

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "no_trade"
    assert result.legs == ()
    assert result.metadata.objective_value == result.metadata.baseline_objective_value


def test_worker_uncapped_gain_budget_allows_positive_gain_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _inputs()
    inputs = replace(
        inputs,
        account=replace(
            inputs.account, cash_usd=Decimal(100), settled_buying_power_usd=Decimal(100)
        ),
        positions=(
            replace(inputs.positions[0], shares=Decimal(4), market_value_usd=Decimal(400)),
            PositionInput(
                "NEWETF",
                "ETF",
                False,
                Decimal(5),
                1,
                NOW,
                Decimal(500),
                SleeveAssignment("equity", "etf"),
            ),
        ),
        lots=(
            replace(
                inputs.lots[0],
                shares=Decimal(4),
                available_shares=Decimal(4),
                adjusted_unit_basis_usd=Decimal(10),
            ),
            LotInput(
                "NEWETF",
                "newetf-base",
                TRADE_DATE - timedelta(days=400),
                Decimal(5),
                Decimal(5),
                Decimal(100),
                None,
                "TEST",
                NOW,
                False,
                (),
                1,
            ),
        ),
    )
    overrides: dict[str, Decimal | None] = {
        "gain_budget_usd": None,
        "max_incremental_tax_cost_usd": None,
        "st_gain_limit_usd": None,
        "lt_gain_limit_usd": None,
        "objective_tax_weight": Decimal(0),
        "objective_cleanup_weight": Decimal(1),
    }
    settings = tuple(
        (key, overrides.get(key, value)) for key, value in inputs.policy.settings.values
    )
    inputs = replace(inputs, policy=replace(inputs.policy, settings=PolicySettings(settings)))

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    assert result.legs
    assert any(leg.side == "SELL" for leg in result.legs)
    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted
    assert validation.evaluation is not None
    assert validation.evaluation.realized_st_usd > Decimal(0)
    assert result.metadata.objective_value is not None
    assert result.metadata.baseline_objective_value is not None
    assert result.metadata.objective_value < result.metadata.baseline_objective_value


def test_worker_never_publishes_no_trade_when_baseline_is_infeasible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _inputs()
    inputs = replace(inputs, lots=(replace(inputs.lots[0], adjusted_unit_basis_usd=Decimal(100)),))
    settings = tuple(
        (key, Decimal(-1) if key == "max_incremental_tax_cost_usd" else value)
        for key, value in inputs.policy.settings.values
    )
    inputs = replace(inputs, policy=replace(inputs.policy, settings=PolicySettings(settings)))

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "infeasible"
    assert result.legs == ()
    assert "max_incremental_tax_cost_exceeded" in result.metadata.warnings
    assert not result.metadata.tax_region_search_complete
    assert result.metadata.solver_statuses == ()


def test_connected_sell_groups_and_shared_buy_emit_one_exactly_scored_opportunity() -> None:
    inputs, baseline, screen, legs = _shared_funding_case()
    deadline = time.monotonic() + 5
    exact_validation = validate_candidate(inputs, legs, deadline)
    assert exact_validation.accepted, exact_validation.reasons
    assert exact_validation.objective_components

    priorities, warnings = core_module._group_priorities(inputs, screen, baseline, legs, deadline)
    assert warnings == ()
    assert len(priorities) == 1
    priority = priorities[0]
    assert priority.group_id == "sale:AAPL"
    assert priority.rank == 1
    assert priority.priority_score == sum(
        (
            dict(baseline.objective_components)[key]
            - dict(exact_validation.objective_components)[key]
            for key, _ in baseline.objective_components
        ),
        Decimal(0),
    )
    assert any(
        "Original member group IDs: sale:AAPL, sale:MSFT." in item for item in priority.rationale
    )
    assert any(
        "Funding and replacement BUYs included: NEWETF." in item for item in priority.rationale
    )

    coherent = core_module._cohere_trade_group_legs(legs)
    assert tuple(leg.group_ids for leg in coherent) == (("sale:AAPL",),) * 3
    assert coherent[2].depends_on_leg_ids == ("sell:AAPL", "sell:MSFT")
    assert tuple(leg.selected_lots for leg in coherent[:2]) == tuple(
        leg.selected_lots for leg in legs[:2]
    )
    assert tuple(leg.shares for leg in coherent) == tuple(leg.shares for leg in legs)
    assert tuple(leg.estimated_unit_price_usd for leg in coherent) == tuple(
        leg.estimated_unit_price_usd for leg in legs
    )
    assert len({row.priority_score for row in priorities}) == 1


def test_independent_buy_only_components_keep_deterministic_separate_ranks() -> None:
    inputs, baseline, screen, legs = _buy_only_components_case()
    deadline = time.monotonic() + 5
    forward, forward_warnings = core_module._group_priorities(
        inputs, screen, baseline, legs, deadline
    )
    reverse, reverse_warnings = core_module._group_priorities(
        inputs, screen, baseline, tuple(reversed(legs)), deadline
    )

    assert forward_warnings == reverse_warnings == ()
    assert len(forward) == len(reverse) == 2
    assert [(item.group_id, item.rank, item.priority_score) for item in forward] == [
        (item.group_id, item.rank, item.priority_score) for item in reverse
    ]
    assert {item.group_id for item in forward} == {"buy:NEWETF", "buy:OTHERETF"}
    assert {item.group_id for item in forward} == {
        leg.group_ids[0] for leg in core_module._cohere_trade_group_legs(legs)
    }
    assert all(item.priority_score is not None for item in forward)


def test_joint_loss_harvest_is_independently_validated_and_prioritized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _inputs()
    request = OptimizerRequest(inputs)

    result = optimize_worker(request, time.monotonic() + 10)

    assert result.status == "ready"
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    buys = [leg for leg in result.legs if leg.side == "BUY"]
    assert len(buys) == 1
    assert buys[0].depends_on_leg_ids == (sells[0].leg_id,)
    assert buys[0].shares * buys[0].estimated_unit_price_usd >= Decimal(100)
    assert len(sells) == 1
    assert sells[0].ticker == "AAPL"
    assert sells[0].selected_lots
    assert {allocation.broker_lot_id for allocation in sells[0].selected_lots} == {"loss-lot"}
    assert all(leg.shares == leg.shares.to_integral_value() for leg in result.legs)

    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted
    assert validation.estimated_tax_benefit_usd is not None
    assert result.metadata.tax_region_search_complete
    assert not result.metadata.integer_search_complete
    assert result.metadata.solver_versions
    assert result.metadata.implementation_version
    assert len(result.metadata.trade_group_priorities) == 1
    priority = result.metadata.trade_group_priorities[0]
    assert priority.group_id == "sale:AAPL"
    assert priority.rank == 1
    assert all(leg.group_ids == (priority.group_id,) for leg in result.legs)
    assert priority.priority_score is not None
    assert dict(priority.objective_components)["objective_tax_weight"] > 0
    assert any(
        "Funding and replacement BUYs included: NEWETF." in line for line in priority.rationale
    )
    assert any("stock_tlh" in line for line in priority.rationale)

    tampered_sell = replace(
        sells[0], selected_lots=(LotAllocation("unknown-lot", sells[0].shares),)
    )
    tampered = tuple(tampered_sell if leg.side == "SELL" else leg for leg in result.legs)
    assert not validate_candidate(inputs, tampered).accepted

    subset = resolve_subset(request, ("loss-lot",), time.monotonic() + 10)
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


def test_subset_requires_a_positive_whole_share_for_each_selected_lot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _inputs()
    inputs = replace(
        inputs,
        lots=(replace(inputs.lots[0], available_shares=Decimal(1)),),
    )

    result = resolve_subset(OptimizerRequest(inputs), ("loss-lot",), time.monotonic() + 10)

    assert result.status == "ready", (result.metadata.warnings, result.metadata.solver_statuses)
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    assert len(sells) == 1
    assert sells[0].shares == Decimal(1)
    assert sells[0].selected_lots == (LotAllocation("loss-lot", Decimal(1)),)


def test_subset_rejects_repair_that_drops_a_requested_lot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _inputs()
    empty_validation = validate_candidate(inputs, ())

    def drop_selected_lot(
        _inputs: FinancialInputs,
        _legs: tuple[ConsolidatedLeg, ...],
        _deadline: float,
        _mandatory_clearance_shares: tuple[tuple[str, Decimal], ...] = (),
    ) -> tuple[tuple[ConsolidatedLeg, ...] | None, CandidateValidation | None, int]:
        return (), empty_validation, 0

    monkeypatch.setattr(core_module, "_repair_and_validate", drop_selected_lot)
    result = optimize_worker(OptimizerRequest(inputs, ("loss-lot",)), time.monotonic() + 10)

    assert result.status != "ready"
    assert result.legs == ()
    assert "selected_lot_set_mismatch" in result.metadata.solver_statuses


def test_worker_fills_buy_slot_after_filtering_wash_blocked_priority_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _inputs()
    settings = tuple(
        (key, Decimal(1) if key == "objective_allocation_weight" else value)
        for key, value in inputs.policy.settings.values
    )
    allocation = replace(
        inputs.policy.allocation,
        allowed_securities=(
            AllowedSecurity("NEWETF", "equity", None, 0, True),
            AllowedSecurity("ALTETF", "equity", None, 1, True),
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
        policy=replace(inputs.policy, allocation=allocation, settings=PolicySettings(settings)),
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
    assert any(
        "buy_wash_sale_ineligible:NEWETF:executed_loss_restriction" in warning
        for warning in result.metadata.warnings
    )
    assert validate_candidate(inputs, result.legs).accepted


def _add_msft_loss_candidate(inputs: FinancialInputs) -> FinancialInputs:
    return replace(
        inputs,
        securities=(*inputs.securities, SecurityInput(SecurityIdentity("MSFT", "EQUITY"))),
        positions=(
            *inputs.positions,
            PositionInput(
                "MSFT",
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
            *inputs.lots,
            LotInput(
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
            ),
        ),
        quotes=(
            *inputs.quotes,
            QuoteInput("MSFT", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
        ),
        exposures=(
            *inputs.exposures,
            LookThroughExposureInput("MSFT", "sector", "TEST", Decimal(1), "TEST", TRADE_DATE),
        ),
    )


def _strict_equity_order_budget_inputs(inputs: FinancialInputs) -> FinancialInputs:
    settings = tuple(
        (key, 2 if key in {"max_sell_tickers_per_batch", "max_total_orders_per_batch"} else value)
        for key, value in inputs.policy.settings.values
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
            settings=PolicySettings(settings),
        ),
    )


def _small_cash_funding_inputs() -> FinancialInputs:
    inputs = _strict_equity_order_budget_inputs(_add_msft_loss_candidate(_inputs()))
    positions = tuple(
        replace(row, shares=Decimal(25), market_value_usd=Decimal(500)) for row in inputs.positions
    )
    lots = tuple(
        replace(
            row,
            shares=Decimal(1),
            available_shares=Decimal(1),
            adjusted_unit_basis_usd=Decimal(40),
        )
        for row in inputs.lots
    )
    quotes = tuple(
        replace(row, bid_usd=Decimal(20), ask_usd=Decimal(20))
        if row.ticker in {"AAPL", "MSFT"}
        else row
        for row in inputs.quotes
    )
    settings = tuple(
        (
            key,
            Decimal(10)
            if key == "objective_cleanup_weight"
            else Decimal(1)
            if key == "objective_allocation_weight"
            else Decimal(0)
            if key == "objective_tax_weight"
            else value,
        )
        for key, value in inputs.policy.settings.values
    )
    return replace(
        inputs,
        account=replace(
            inputs.account,
            cash_usd=Decimal(100),
            settled_buying_power_usd=Decimal(100),
        ),
        policy=replace(inputs.policy, settings=PolicySettings(settings)),
        positions=positions,
        lots=lots,
        quotes=quotes,
    )


def test_total_order_cap_keeps_feasible_single_sell(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _add_msft_loss_candidate(_inputs())
    settings = tuple(
        (
            key,
            2
            if key == "max_sell_tickers_per_batch"
            else 1
            if key == "max_total_orders_per_batch"
            else value,
        )
        for key, value in inputs.policy.settings.values
    )
    inputs = replace(inputs, policy=replace(inputs.policy, settings=PolicySettings(settings)))

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    sells = [leg for leg in result.legs if leg.side == "SELL"]
    assert result.status == "ready"
    assert len(sells) == 1
    assert len({leg.ticker for leg in sells}) == 1
    assert len(result.legs) <= 1
    assert validate_candidate(inputs, result.legs).accepted


def test_total_order_budget_keeps_fundable_replacement_ahead_of_unrelated_priority_buy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _strict_equity_order_budget_inputs(_add_msft_loss_candidate(_inputs()))
    unrelated = SecurityInput(SecurityIdentity("OTHERETF", "ETF"))
    allocation = replace(
        inputs.policy.allocation,
        sleeves=(
            *inputs.policy.allocation.sleeves,
            AllocationSleeve(
                "unrelated", target_pct=Decimal(0), drift_band_pp=Decimal(0)
            ),
        ),
        allowed_securities=(
            AllowedSecurity("OTHERETF", "unrelated", None, 0, True),
            AllowedSecurity("NEWETF", "equity", None, 1, True),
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




def test_order_budget_funds_minimum_buy_with_existing_cash_and_small_loss_sale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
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
    assert validation.evaluation.proposed.cash_usd == Decimal(20)




def test_replacement_reservation_respects_joint_turnover_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _add_msft_loss_candidate(_inputs())
    settings = dict(inputs.policy.settings.values)
    settings.update(
        {
            "max_sell_tickers_per_batch": 2,
            "max_batch_turnover_pct": Decimal(10),
        }
    )
    allocation = replace(
        inputs.policy.allocation,
        allowed_securities=(AllowedSecurity("NEWETF", "equity", None, 0, True),),
    )
    inputs = replace(
        inputs,
        account=replace(
            inputs.account,
            cash_usd=Decimal(100),
            settled_buying_power_usd=Decimal(100),
        ),
        policy=replace(
            inputs.policy,
            allocation=allocation,
            settings=PolicySettings(tuple(sorted(settings.items()))),
        ),
        positions=tuple(
            replace(
                row,
                shares=Decimal(20),
                market_value_usd=Decimal(400 if row.ticker == "AAPL" else 600),
                assignment=SleeveAssignment("equity", "direct_index"),
            )
            for row in inputs.positions
        ),
        lots=tuple(
            replace(
                row,
                shares=Decimal(1),
                available_shares=Decimal(1),
                adjusted_unit_basis_usd=Decimal(40),
            )
            for row in inputs.lots
        ),
        quotes=tuple(
            replace(
                row,
                bid_usd=Decimal(
                    20 if row.ticker == "AAPL" else 30 if row.ticker == "MSFT" else 100
                ),
                ask_usd=Decimal(
                    20 if row.ticker == "AAPL" else 30 if row.ticker == "MSFT" else 100
                ),
            )
            for row in inputs.quotes
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    sells = [leg for leg in result.legs if leg.side == "SELL"]
    assert result.status == "ready", (
        result.metadata.warnings,
        result.metadata.solver_statuses,
        result.legs,
    )
    assert {leg.ticker for leg in sells} == {"AAPL", "MSFT"}
    assert all(leg.shares == Decimal(1) for leg in sells)
    assert sum(leg.shares * leg.estimated_unit_price_usd for leg in result.legs) == Decimal(50)
    assert not any(leg.side == "BUY" for leg in result.legs)
    validation = validate_candidate(inputs, result.legs)
    assert validation.accepted, validation.reasons


@pytest.mark.parametrize(
    ("cash_usd", "settled_buying_power_usd"),
    [
        (Decimal(0), Decimal(100)),
        (Decimal(100), Decimal(0)),
    ],
    ids=("unsettled-cash-is-not-available-cash", "settled-buying-power-below-buy-price"),
)
def test_screen_does_not_reserve_unfundable_buy_capacity(
    monkeypatch: pytest.MonkeyPatch,
    cash_usd: Decimal,
    settled_buying_power_usd: Decimal,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _small_cash_funding_inputs()
    inputs = replace(
        inputs,
        account=replace(
            inputs.account,
            cash_usd=cash_usd,
            settled_buying_power_usd=settled_buying_power_usd,
        ),
    )
    config, config_errors = read_objective_policy(inputs)
    assert config is not None
    assert config_errors == ()

    screen, screen_errors = core_module._screen(
        OptimizerRequest(inputs), config, time.monotonic() + 10
    )

    assert screen_errors == ()
    assert screen is not None
    assert len(screen.sales) == 2
    assert screen.buys == ()


def test_ineligible_replacement_does_not_reserve_buy_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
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
    config, config_errors = read_objective_policy(inputs)
    assert config is not None
    assert config_errors == ()

    screen, screen_errors = core_module._screen(
        OptimizerRequest(inputs), config, time.monotonic() + 10
    )

    assert screen_errors == ()
    assert screen is not None
    assert len(screen.sales) == 2
    assert screen.buys == ()
    assert any("buy_wash_sale_ineligible:NEWETF" in warning for warning in screen.warnings)


def test_total_order_budget_keeps_sale_only_candidates_when_buy_is_unneeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _add_msft_loss_candidate(_inputs())
    settings = tuple(
        (key, 2 if key == "max_sell_tickers_per_batch" else value)
        for key, value in inputs.policy.settings.values
    )
    inputs = replace(
        inputs,
        policy=replace(inputs.policy, settings=PolicySettings(settings)),
    )
    config, config_errors = read_objective_policy(inputs)
    assert config is not None
    assert config_errors == ()

    screen, screen_errors = core_module._screen(
        OptimizerRequest(inputs), config, time.monotonic() + 10
    )

    assert screen_errors == ()
    assert screen is not None
    assert {candidate.lot.ticker for candidate in screen.sales} == {"AAPL", "MSFT"}
    assert screen.buys == ()


def test_wash_clearance_bundle_is_atomic_under_lot_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _add_msft_loss_candidate(_inputs())
    recent_date = TRADE_DATE - timedelta(days=10)
    recent_lot = replace(
        inputs.lots[0],
        broker_lot_id="recent-aapl-clearance-lot",
        acquired_date=recent_date,
        shares=Decimal(1),
        available_shares=Decimal(1),
        adjusted_unit_basis_usd=Decimal(95),
    )
    base_settings = tuple(
        (
            key,
            Decimal(100)
            if key
            in {
                "gain_budget_usd",
                "max_incremental_tax_cost_usd",
                "st_gain_limit_usd",
                "lt_gain_limit_usd",
            }
            else 2
            if key == "max_sell_tickers_per_batch"
            else value,
        )
        for key, value in inputs.policy.settings.values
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
                "recent-aapl-buy",
                "AAPL",
                "BUY",
                NOW - timedelta(days=10),
                recent_date,
                Decimal(1),
                Decimal(95),
                True,
                "recent-aapl-clearance-lot",
                "TEST",
                None,
            ),
        ),
        policy=replace(inputs.policy, settings=PolicySettings(base_settings)),
    )

    clearance_sale = ConsolidatedLeg(
        "sell:AAPL",
        "SELL",
        "AAPL",
        Decimal(2),
        Decimal(100),
        (
            LotAllocation("loss-lot", Decimal(1)),
            LotAllocation("recent-aapl-clearance-lot", Decimal(1)),
        ),
        (),
        0,
        ("sale:AAPL",),
    )
    assert validate_candidate(inputs, (clearance_sale,)).accepted

    for lot_limit, expected_lots in (
        (1, {"msft-loss-lot"}),
        (2, {"loss-lot", "recent-aapl-clearance-lot"}),
    ):
        settings = tuple(
            (key, lot_limit if key == "max_sell_lots_per_batch" else value)
            for key, value in base_settings
        )
        case_inputs = replace(
            inputs,
            policy=replace(
                inputs.policy,
                settings=PolicySettings(settings),
            ),
        )
        config, config_errors = read_objective_policy(case_inputs)
        assert config is not None
        assert config_errors == ()
        screen, screen_errors = core_module._screen(
            OptimizerRequest(case_inputs), config, time.monotonic() + 10
        )

        assert screen_errors == ()
        assert screen is not None
        assert {candidate.lot.broker_lot_id for candidate in screen.sales} == expected_lots


def test_wash_blocked_sell_does_not_consume_sell_screen_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _add_msft_loss_candidate(_inputs())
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
        broker_lot_id="recent-aapl-lot",
        acquired_date=recent_date,
        shares=Decimal(1),
        available_shares=Decimal(1),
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
                "recent-aapl-buy",
                "AAPL",
                "BUY",
                NOW - timedelta(days=10),
                recent_date,
                Decimal(1),
                Decimal(100),
                True,
                "recent-aapl-lot",
                "TEST",
                None,
            ),
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    assert {leg.ticker for leg in result.legs if leg.side == "SELL"} == {"MSFT"}
    assert any(
        warning.startswith("sell_wash_sale_ineligible:AAPL:loss-lot:")
        for warning in result.metadata.warnings
    )
    assert validate_candidate(inputs, result.legs).accepted


def test_allocation_objective_uses_squared_decimal_drift(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _drift_test_inputs(700, 300)
    settings = tuple(
        (
            key,
            Decimal(1)
            if key == "objective_allocation_weight"
            else Decimal(0)
            if key.startswith("objective_")
            else value,
        )
        for key, value in inputs.policy.settings.values
    )
    inputs = replace(inputs, policy=replace(inputs.policy, settings=PolicySettings(settings)))
    leg = ConsolidatedLeg(
        "sell:AAPL",
        "SELL",
        "AAPL",
        Decimal(1),
        Decimal(50),
        (LotAllocation(inputs.lots[0].broker_lot_id, Decimal(1)),),
        (),
        0,
        ("sale:AAPL",),
    )

    result = validate_candidate(inputs, (leg,))

    assert result.accepted
    assert dict(result.objective_components)["objective_allocation_weight"] == Decimal("0.045")



def test_us_etf_mix_objective_uses_exact_proposed_dollar_values() -> None:
    inputs = _inputs()
    allocation = replace(inputs.policy.allocation, us_etf_target_pct=Decimal(0))
    inputs = replace(inputs, policy=replace(inputs.policy, allocation=allocation))
    targets = tuple(
        SimpleNamespace(
            sleeve_key=sleeve.key,
            target_whole_portfolio_pct=sleeve.target_pct,
        )
        for sleeve in allocation.sleeves
    )

    def distance(etf_value: Decimal) -> Decimal:
        values = (("equity", Decimal(100_000)), ("cash", Decimal(0)))
        evaluation = cast(
            PortfolioEvaluation,
            SimpleNamespace(
                current=SimpleNamespace(
                    sleeve_values_usd=values,
                    portfolio_total_usd=Decimal(100_000),
                ),
                proposed=SimpleNamespace(
                    sleeve_values_usd=values,
                    portfolio_total_usd=Decimal(100_000),
                    us_etf_values_usd=(("equity", etf_value),),
                ),
                allocation=SimpleNamespace(target=SimpleNamespace(sleeves=targets)),
            ),
        )
        return validation_module._distance_sum(inputs, evaluation)[0]

    no_etf_distance = distance(Decimal(0))
    four_dollar_distance = distance(Decimal(4))
    assert four_dollar_distance - no_etf_distance == Decimal("1.6e-9")


def test_mix_term_handles_zero_current_us_value_and_positive_proposed_us(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _inputs()
    settings = tuple(
        (
            key,
            Decimal(1)
            if key == "objective_allocation_weight"
            else Decimal(0)
            if key.startswith("objective_")
            else value,
        )
        for key, value in inputs.policy.settings.values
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
        policy=replace(inputs.policy, settings=PolicySettings(settings)),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    assert any(leg.side == "BUY" and leg.ticker == "NEWETF" for leg in result.legs)



def test_zero_current_us_mix_term_changes_fixed_buy_objective(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)

    def fixed_buy_objective(us_etf_target_pct: Decimal) -> float:
        inputs = _inputs()
        settings = tuple(
            (
                key,
                Decimal(1)
                if key == "objective_allocation_weight"
                else Decimal(0)
                if key.startswith("objective_")
                else value,
            )
            for key, value in inputs.policy.settings.values
        )
        allocation = replace(
            inputs.policy.allocation,
            us_etf_target_pct=us_etf_target_pct,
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
            policy=replace(
                inputs.policy,
                allocation=allocation,
                settings=PolicySettings(settings),
            ),
        )
        config, config_errors = read_objective_policy(inputs)
        assert config is not None
        assert config_errors == ()
        screen, screen_errors = core_module._screen(
            OptimizerRequest(inputs), config, time.monotonic() + 10
        )
        assert screen is not None
        assert screen_errors == ()
        assert screen.buys
        limits = core_module._configured_limits(inputs)
        assert limits is not None
        problem, sell_vars, buy_vars = core_module._model_region(
            OptimizerRequest(inputs),
            screen,
            config,
            limits,
            TaxProfile.from_policy_settings(inputs.policy.settings),
            None,
        )
        assert sell_vars == ()
        buy_vars[0].value = 1
        objective = problem.objective.value
        assert objective is not None
        return float(objective)

    zero_target_objective = fixed_buy_objective(Decimal(0))
    full_target_objective = fixed_buy_objective(Decimal(100))

    assert zero_target_objective - full_target_objective > 0.01

def test_mix_term_conditions_tiny_positive_us_strategic_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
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
    settings = tuple(
        (
            key,
            Decimal(1)
            if key == "objective_allocation_weight"
            else Decimal(0)
            if key.startswith("objective_")
            else value,
        )
        for key, value in inputs.policy.settings.values
    )
    inputs = replace(
        inputs,
        policy=replace(
            inputs.policy,
            allocation=allocation,
            settings=PolicySettings(settings),
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"


def test_buy_only_trade_group_is_ranked(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _inputs()
    settings = tuple(
        (
            key,
            Decimal(1)
            if key == "objective_allocation_weight"
            else Decimal(0)
            if key.startswith("objective_")
            else value,
        )
        for key, value in inputs.policy.settings.values
    )
    inputs = replace(
        inputs,
        account=replace(
            inputs.account, cash_usd=Decimal(500), settled_buying_power_usd=Decimal(500)
        ),
        positions=(),
        lots=(),
        policy=replace(inputs.policy, settings=PolicySettings(settings)),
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


def test_optimizer_buy_screen_rejects_incomplete_cache_equity() -> None:
    inputs, _, _, _ = _buy_only_components_case()
    inputs = replace(
        inputs,
        securities=tuple(
            replace(row, identity=replace(row.identity, asset_type="EQUITY"))
            if row.identity.ticker == "NEWETF"
            else row
            for row in inputs.securities
        ),
        exposure_cache=(
            ExposureCacheInput(
                "NEWETF",
                "manual_csv",
                TRADE_DATE,
                (
                    ExposureDimensionCoverageInput("security", False),
                    ExposureDimensionCoverageInput("sector", True),
                ),
            ),
        ),
    )

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    assert result.legs
    assert "NEWETF" not in {leg.ticker for leg in result.legs}
    assert "OTHERETF" in {leg.ticker for leg in result.legs}
    assert any(leg.ticker == "OTHERETF" and leg.side == "BUY" for leg in result.legs)


def test_solver_fallback_preserves_downstream_deadline_reserve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [20.0]
    monkeypatch.setattr(core_module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    calls: list[tuple[str, float]] = []

    class FakeProblem:
        status = cp.INFEASIBLE_INACCURATE

        def solve(self, *, solver: str, **kwargs: object) -> None:
            calls.append((solver, cast(float, kwargs["time_limit"])))
            if solver == cp.OSQP:
                clock[0] += 4.0
            else:
                self.status = cp.OPTIMAL

    solver_name, status = core_module._solve_problem(
        cast(cp.Problem, FakeProblem()), 30.0, regions_remaining=1
    )

    assert calls == [(cp.OSQP, 9.0), (cp.CLARABEL, 5.0)]
    assert solver_name == cp.CLARABEL
    assert status == cp.OPTIMAL


def test_worker_rejects_ready_basket_when_metadata_work_exceeds_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = time.monotonic()
    clock = [started]
    deadline = started + 10.0
    monkeypatch.setattr(core_module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    _install_objective_accessor(monkeypatch)

    def delayed_versions() -> tuple[tuple[str, str], ...]:
        clock[0] = deadline + 0.1
        return (("cvxpy", "test"),)

    monkeypatch.setattr(core_module, "_package_versions", delayed_versions)
    result = optimize_worker(OptimizerRequest(_inputs()), deadline)

    assert result.status == "deadline_exceeded"
    assert result.legs == ()
    assert result.metadata.status == "deadline_exceeded"
    assert result.metadata.selected_lot_ids == ()
    assert result.metadata.objective_value is None
    assert result.metadata.elapsed_seconds >= clock[0] - started
    assert "computation_deadline_exceeded" in result.metadata.warnings


def test_infeasible_inaccurate_status_retries_with_clarabel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class FakeProblem:
        status = cp.INFEASIBLE_INACCURATE

        def solve(self, *, solver: str, **kwargs: object) -> None:
            calls.append(solver)
            if solver == cp.CLARABEL:
                self.status = cp.OPTIMAL

    solver_name, status = core_module._solve_problem(
        cast(cp.Problem, FakeProblem()), time.monotonic() + 5, regions_remaining=1
    )

    assert calls == [cp.OSQP, cp.CLARABEL]
    assert solver_name == cp.CLARABEL
    assert status == cp.OPTIMAL


def test_unproven_infeasible_status_remains_incomplete(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_objective_accessor(monkeypatch)

    def unproven_solve(
        problem: cp.Problem, deadline: float, regions_remaining: int
    ) -> tuple[str | None, str]:
        del problem, deadline, regions_remaining
        return None, cp.INFEASIBLE_INACCURATE

    monkeypatch.setattr(core_module, "_solve_problem", unproven_solve)

    result = optimize_worker(OptimizerRequest(_inputs()), time.monotonic() + 10)

    assert result.status == "search_incomplete"
    assert result.legs == ()
    assert not result.metadata.tax_region_search_complete
    assert any("infeasible_inaccurate" in status for status in result.metadata.solver_statuses)


def test_all_regions_inaccurate_multi_solver_is_search_incomplete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _inputs()

    def both_solvers_inaccurate(
        problem: cp.Problem, deadline: float, regions_remaining: int
    ) -> tuple[str | None, str]:
        del problem, deadline, regions_remaining
        return f"{cp.OSQP}+{cp.CLARABEL}", cp.INFEASIBLE_INACCURATE

    monkeypatch.setattr(core_module, "_solve_problem", both_solvers_inaccurate)

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "search_incomplete"
    assert result.legs == ()
    assert not result.metadata.tax_region_search_complete
    assert all(
        "infeasible_inaccurate" in solver_status
        for solver_status in result.metadata.solver_statuses
    )


def test_expired_deadline_returns_no_legs(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_objective_accessor(monkeypatch)
    result = optimize_worker(OptimizerRequest(_inputs()), time.monotonic() - 1)

    assert result.status == "deadline_exceeded"
    assert result.legs == ()
    assert "computation_deadline_exceeded" in result.metadata.warnings


def _sector_constrained_inputs(
    *, max_sector_drift_pp: Decimal | None = Decimal(0), include_itot: bool = True
) -> FinancialInputs:
    inputs = _inputs()
    settings = dict(inputs.policy.settings.values)
    settings["max_sector_drift_pp"] = max_sector_drift_pp
    exposures = [
        *(row for row in inputs.exposures if row.dimension != "sector"),
        LookThroughExposureInput("AAPL", "sector", "Technology", Decimal(1), "TEST", TRADE_DATE),
        LookThroughExposureInput("NEWETF", "sector", "Healthcare", Decimal(1), "TEST", TRADE_DATE),
    ]
    if include_itot:
        exposures.append(
            LookThroughExposureInput("ITOT", "sector", "Technology", Decimal(1), "TEST", TRADE_DATE)
        )
    return replace(
        inputs,
        policy=replace(
            inputs.policy,
            settings=PolicySettings(tuple(sorted(settings.items()))),
        ),
        exposures=tuple(exposures),
    )


def test_max_sector_drift_pp_null_disables_sector_checks() -> None:
    inputs = _sector_constrained_inputs(max_sector_drift_pp=None, include_itot=False)

    result = validate_candidate(inputs, ())
    assert result.accepted, result.reasons

    worker_result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    assert worker_result.status == "ready"
    assert any(leg.side == "BUY" and leg.ticker == "NEWETF" for leg in worker_result.legs)


def test_missing_itot_sector_exposure_fails_closed() -> None:
    inputs = _sector_constrained_inputs(max_sector_drift_pp=Decimal(5), include_itot=False)

    validation = validate_candidate(inputs, ())
    assert not validation.accepted
    assert "itot_sector_exposure_unavailable" in validation.reasons

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)
    assert result.status == "infeasible"
    assert result.legs == ()
    assert "itot_sector_exposure_unavailable" in result.metadata.warnings


def test_validator_rejects_replacement_that_worsens_sector_bands() -> None:
    inputs = _sector_constrained_inputs()
    sell = ConsolidatedLeg(
        "sell:AAPL",
        "SELL",
        "AAPL",
        Decimal(1),
        Decimal(100),
        (LotAllocation("loss-lot", Decimal(1)),),
        (),
        0,
        ("sale:AAPL",),
    )
    buy = ConsolidatedLeg(
        "buy:NEWETF",
        "BUY",
        "NEWETF",
        Decimal(1),
        Decimal(100),
        (),
        ("sell:AAPL",),
        1,
        ("sale:AAPL",),
    )

    result = validate_candidate(inputs, (sell, buy))

    assert not result.accepted
    assert "sector_drift_worsened:Technology" in result.reasons
    assert "sector_drift_worsened:Healthcare" in result.reasons


def test_worker_does_not_select_sector_band_violating_replacement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _sector_constrained_inputs()

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    assert not any(leg.side == "BUY" and leg.ticker == "NEWETF" for leg in result.legs)
    assert validate_candidate(inputs, result.legs).accepted


def test_worker_sells_full_recent_wash_clearance_quantity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _fee_safety_inputs()

    result = optimize_worker(OptimizerRequest(inputs), time.monotonic() + 10)

    assert result.status == "ready"
    sells = [leg for leg in result.legs if leg.side == "SELL"]
    buys = [leg for leg in result.legs if leg.side == "BUY"]
    assert len(sells) == 1
    assert len(buys) == 1
    max_orders = inputs.policy.settings.get("max_total_orders_per_batch")
    max_tickers = inputs.policy.settings.get("max_sell_tickers_per_batch")
    max_lots = inputs.policy.settings.get("max_sell_lots_per_batch")
    assert isinstance(max_orders, int)
    assert isinstance(max_tickers, int)
    assert isinstance(max_lots, int)
    assert len(result.legs) <= max_orders
    assert len(sells) <= max_tickers
    assert len(sells[0].selected_lots) <= max_lots
    sold_lots = {
        allocation.broker_lot_id: allocation.shares for allocation in sells[0].selected_lots
    }
    assert sold_lots == {
        "loss-lot": Decimal(5),
        "recent-aapl-clearance-lot": Decimal(1),
    }
    assert buys[0].depends_on_leg_ids == (sells[0].leg_id,)
    assert all(leg.shares == leg.shares.to_integral_value() for leg in result.legs)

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


def test_shared_wash_clearance_does_not_merge_independent_losses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _wash_clearance_inputs(add_second_loss=True, lot_limit=2)
    config, config_errors = read_objective_policy(inputs)
    assert config is not None
    assert config_errors == ()

    screen, screen_errors = core_module._screen(
        OptimizerRequest(inputs), config, time.monotonic() + 10
    )

    assert screen_errors == ()
    assert screen is not None
    selected_ids = {candidate.lot.broker_lot_id for candidate in screen.sales}
    assert "recent-aapl-clearance-lot" in selected_ids
    assert len(selected_ids) == 2
    assert selected_ids & {"loss-lot", "older-aapl-loss-b"}


def test_recent_loss_clearance_over_batch_cap_skips_owner_assessment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _wash_clearance_inputs(lot_limit=2)
    recent_date = TRADE_DATE - timedelta(days=10)
    recent_lots = tuple(
        replace(
            inputs.lots[0],
            broker_lot_id=f"recent-loss-{index}",
            acquired_date=recent_date,
            shares=Decimal(1),
            available_shares=Decimal(1),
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
    owner_calls = 0

    def unexpected_owner_assessment(
        _inputs: FinancialInputs,
        proposed_sales: tuple[ProposedLotSale, ...],
        *,
        deadline: float | None = None,
    ) -> tuple[WashSaleAssessment, ...]:
        nonlocal owner_calls
        owner_calls += 1
        pytest.fail(
            f"over-cap clearance materialized {len(proposed_sales)} owner proposals; {deadline=}"
        )

    monkeypatch.setattr(core_module, "assess_wash_sales", unexpected_owner_assessment)
    config, config_errors = read_objective_policy(inputs)
    assert config is not None
    assert config_errors == ()

    screen, screen_errors = core_module._screen(
        OptimizerRequest(inputs), config, time.monotonic() + 60
    )

    assert screen_errors == ()
    assert screen is not None
    assert screen.sales == ()
    assert owner_calls == 0
    assert (
        sum("clearance_exceeds_max_sell_lots_per_batch" in warning for warning in screen.warnings)
        == 2500
    )


def test_wash_dependency_owner_assessment_call_count_is_bounded_for_2500_lots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _wash_clearance_inputs()
    recent_lot = inputs.lots[-1]
    lots = tuple(
        replace(
            inputs.lots[0],
            broker_lot_id=f"loss-{index}",
            shares=Decimal(1),
            available_shares=Decimal(1),
            adjusted_unit_basis_usd=Decimal(101),
        )
        for index in range(2499)
    )
    inputs = replace(
        inputs,
        positions=(
            replace(
                inputs.positions[0],
                shares=Decimal(2500),
                market_value_usd=Decimal(250000),
            ),
        ),
        lots=(*lots, recent_lot),
    )
    calls: list[int] = []

    def counted_assessment(
        _inputs: FinancialInputs,
        proposed_sales: tuple[ProposedLotSale, ...],
        *,
        deadline: float | None = None,
    ) -> tuple[WashSaleAssessment, ...]:
        assert deadline is not None
        calls.append(len(proposed_sales))
        return tuple(
            WashSaleAssessment(
                sale.ticker,
                sale.broker_lot_id,
                sale.trade_group_id,
                True,
                (),
                (),
                None,
                None,
            )
            for sale in proposed_sales
        )

    monkeypatch.setattr(core_module, "assess_wash_sales", counted_assessment)
    config, config_errors = read_objective_policy(inputs)
    assert config is not None
    assert config_errors == ()

    screen, screen_errors = core_module._screen(
        OptimizerRequest(inputs), config, time.monotonic() + 10
    )

    assert screen_errors == ()
    assert screen is not None
    assert len(calls) == 1
    assert sum(calls) <= 2


def test_wash_dependency_checks_deadline_after_owner_assessment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    clock = [0.0]
    deadline = 5.0
    monkeypatch.setattr(core_module, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def expire_during_assessment(
        _inputs: FinancialInputs,
        proposed_sales: tuple[ProposedLotSale, ...],
        *,
        deadline: float | None = None,
    ) -> tuple[WashSaleAssessment, ...]:
        assert deadline is not None
        assert deadline == 5.0
        clock[0] = deadline
        return tuple(
            WashSaleAssessment(
                sale.ticker,
                sale.broker_lot_id,
                sale.trade_group_id,
                True,
                (),
                (),
                None,
                None,
            )
            for sale in proposed_sales
        )

    monkeypatch.setattr(core_module, "assess_wash_sales", expire_during_assessment)
    config, config_errors = read_objective_policy(_inputs())
    assert config is not None
    assert config_errors == ()

    screen, errors = core_module._screen(OptimizerRequest(_inputs()), config, deadline)

    assert screen is None
    assert any("deadline" in error for error in errors)


def test_wash_owner_deadline_exception_stops_screen_without_partial_assessment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    monkeypatch.setattr(core_module, "time", SimpleNamespace(monotonic=lambda: 0.0))

    def expired_assessment(
        _inputs: FinancialInputs,
        proposed_sales: tuple[ProposedLotSale, ...],
        *,
        deadline: float | None = None,
    ) -> tuple[WashSaleAssessment, ...]:
        assert proposed_sales
        assert deadline == 5.0
        raise WashAssessmentDeadlineError("wash-sale assessment deadline exceeded")

    monkeypatch.setattr(core_module, "assess_wash_sales", expired_assessment)
    config, config_errors = read_objective_policy(_inputs())
    assert config is not None
    assert config_errors == ()

    screen, errors = core_module._screen(OptimizerRequest(_inputs()), config, 5.0)

    assert screen is None
    assert errors == ("deadline_during_sell_wash_screening",)


def test_fractional_recent_lot_cannot_clear_an_older_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    inputs = _wash_clearance_inputs(recent_shares=Decimal("1.5"), lot_limit=2)
    config, config_errors = read_objective_policy(inputs)
    assert config is not None
    assert config_errors == ()

    screen, screen_errors = core_module._screen(
        OptimizerRequest(inputs), config, time.monotonic() + 10
    )

    assert screen_errors == ()
    assert screen is not None
    assert "loss-lot" not in {candidate.lot.broker_lot_id for candidate in screen.sales}


def _with_policy_settings(
    inputs: FinancialInputs,
    updates: dict[str, Decimal | int | bool | None],
) -> FinancialInputs:
    merged: dict[str, object] = dict(inputs.policy.settings.values)
    merged.update(updates)
    return replace(
        inputs,
        policy=replace(inputs.policy, settings=PolicySettings.from_mapping(merged)),
    )


def test_market_value_pricing_uses_bid_ask_midpoint_last_and_single_sided_fallbacks() -> None:
    midpoint_quote = QuoteInput(
        "AAPL", Decimal("99.50"), Decimal("100.50"), Decimal(98), "TEST", NOW, "good", 1
    )
    assert mark_price_from_quote(midpoint_quote) == Decimal("100.00")

    last_fallback_quote = QuoteInput("NEWETF", None, None, Decimal("50.25"), "TEST", NOW, "good", 1)
    assert mark_price_from_quote(last_fallback_quote) == Decimal("50.25")

    single_bid_quote = QuoteInput("AAPL", Decimal("99.50"), None, None, "TEST", NOW, "good", 1)
    assert mark_price_from_quote(single_bid_quote) == Decimal("99.50")

    crossed_quote = QuoteInput(
        "AAPL", Decimal(101), Decimal(99), Decimal(100), "TEST", NOW, "good", 1
    )
    assert mark_price_from_quote(crossed_quote) is None

    inputs = _inputs()
    inputs = replace(
        inputs,
        lots=(replace(inputs.lots[0], adjusted_unit_basis_usd=Decimal(105)),),
        quotes=(midpoint_quote, last_fallback_quote),
    )
    valid_legs = (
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
            "buy:NEWETF",
            "BUY",
            "NEWETF",
            Decimal(1),
            Decimal("50.25"),
            (),
            ("sell:AAPL",),
            1,
            ("sale:AAPL",),
        ),
    )
    accepted = validate_candidate(inputs, valid_legs)
    assert accepted.accepted, accepted.reasons
    assert accepted.estimated_trading_cost_usd == Decimal(0)
    assert accepted.evaluation is not None
    assert accepted.evaluation.proposed.cash_usd == Decimal("49.75")

    spread_haircut_leg = (
        replace(valid_legs[0], estimated_unit_price_usd=Decimal("99.97")),
        valid_legs[1],
    )
    rejected = validate_candidate(inputs, spread_haircut_leg)
    assert not rejected.accepted
    assert "execution_price_not_frozen_quote_derivation:AAPL" in rejected.reasons

    wrong_buy_leg = (
        valid_legs[0],
        replace(valid_legs[1], estimated_unit_price_usd=Decimal("50.30")),
    )
    rejected_buy = validate_candidate(inputs, wrong_buy_leg)
    assert not rejected_buy.accepted
    assert "execution_price_not_frozen_quote_derivation:NEWETF" in rejected_buy.reasons


def test_gain_budget_usd_regimes_cover_negative_zero_capped_and_uncapped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    base = _inputs()
    base = replace(base, lots=(replace(base.lots[0], adjusted_unit_basis_usd=Decimal(10)),))

    negative_budget_inputs = _with_policy_settings(base, {"gain_budget_usd": Decimal(-1)})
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

    zero_budget_inputs = _with_policy_settings(base, {"gain_budget_usd": Decimal(0)})
    zero_val = validate_candidate(zero_budget_inputs, one_share_gain)
    assert not zero_val.accepted
    assert "gain_budget_usd_exceeded" in zero_val.reasons

    capped_inputs = _with_policy_settings(
        base,
        {
            "gain_budget_usd": Decimal(150),
            "st_gain_limit_usd": None,
            "lt_gain_limit_usd": None,
            "max_incremental_tax_cost_usd": None,
        },
    )
    assert validate_candidate(capped_inputs, one_share_gain).accepted
    over_cap = validate_candidate(capped_inputs, two_share_gain)
    assert not over_cap.accepted
    assert "gain_budget_usd_exceeded" in over_cap.reasons

    uncapped_inputs = _with_policy_settings(
        base,
        {
            "gain_budget_usd": None,
            "st_gain_limit_usd": None,
            "lt_gain_limit_usd": None,
            "max_incremental_tax_cost_usd": None,
        },
    )
    assert validate_candidate(uncapped_inputs, two_share_gain).accepted


def test_min_tlh_loss_thresholds_filter_small_losses_and_respect_zero_disabling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
    base = _inputs()
    base = replace(
        base,
        policy=replace(
            base.policy,
            allocation=replace(base.policy.allocation, us_etf_target_pct=Decimal(0)),
        ),
    )
    # Keep portfolio exactly on allocation target (90% equity / 10% cash) so band/0%-rebalancing does not apply.
    base = replace(
        base,
        account=replace(base.account, cash_usd=Decimal(100), settled_buying_power_usd=Decimal(100)),
        positions=(replace(base.positions[0], shares=Decimal(9), market_value_usd=Decimal(900)),),
        lots=(
            replace(
                base.lots[0],
                shares=Decimal(9),
                available_shares=Decimal(9),
                adjusted_unit_basis_usd=Decimal(101),  # $9 total loss (~0.99% of $909 cost basis)
            ),
        ),
    )

    both_block = _with_policy_settings(
        base, {"min_tlh_loss_pct": Decimal(2), "min_tlh_loss_usd": Decimal(5)}
    )
    config_block, _ = read_objective_policy(both_block)
    assert config_block is not None
    screen_pct_block, errs = core_module._screen(
        OptimizerRequest(both_block), config_block, time.monotonic() + 10
    )
    assert errs == ()
    assert screen_pct_block is not None
    assert screen_pct_block.sales == ()

    pct_disabled = _with_policy_settings(
        base, {"min_tlh_loss_pct": Decimal(0), "min_tlh_loss_usd": Decimal(5)}
    )
    config_pct_off, _ = read_objective_policy(pct_disabled)
    assert config_pct_off is not None
    screen_pct_off, errs = core_module._screen(
        OptimizerRequest(pct_disabled), config_pct_off, time.monotonic() + 10
    )
    assert errs == ()
    assert screen_pct_off is not None
    assert {row.lot.broker_lot_id for row in screen_pct_off.sales} == {"loss-lot"}

    usd_blocks = _with_policy_settings(
        base, {"min_tlh_loss_pct": Decimal(0), "min_tlh_loss_usd": Decimal(20)}
    )
    config_usd_block, _ = read_objective_policy(usd_blocks)
    assert config_usd_block is not None
    screen_usd_block, errs = core_module._screen(
        OptimizerRequest(usd_blocks), config_usd_block, time.monotonic() + 10
    )
    assert errs == ()
    assert screen_usd_block is not None
    assert screen_usd_block.sales == ()

    usd_disabled = _with_policy_settings(
        base, {"min_tlh_loss_pct": Decimal("0.5"), "min_tlh_loss_usd": Decimal(0)}
    )
    config_usd_off, _ = read_objective_policy(usd_disabled)
    assert config_usd_off is not None
    screen_usd_off, errs = core_module._screen(
        OptimizerRequest(usd_disabled), config_usd_off, time.monotonic() + 10
    )
    assert errs == ()
    assert screen_usd_off is not None
    assert {row.lot.broker_lot_id for row in screen_usd_off.sales} == {"loss-lot"}

    invalid_pct = _with_policy_settings(base, {"min_tlh_loss_pct": Decimal(101)})
    res_invalid = optimize_worker(OptimizerRequest(invalid_pct), time.monotonic() + 10)
    assert res_invalid.status == "configuration_required"
    assert "invalid_configuration:min_tlh_loss_pct" in res_invalid.metadata.warnings


def test_sub_centipercentage_overweight_keeps_allocation_exit_eligible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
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
    settings = dict(inputs.policy.settings.values)
    settings.update(
        {
            "min_tlh_loss_pct": Decimal(100),
            "min_tlh_loss_usd": Decimal(100),
        }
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
            settings=PolicySettings(tuple(sorted(settings.items()))),
        ),
        positions=(
            replace(inputs.positions[0], shares=Decimal(100), market_value_usd=Decimal("50.004")),
        ),
        lots=(
            replace(
                inputs.lots[0],
                shares=Decimal(100),
                available_shares=Decimal(1),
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
    config, config_errors = read_objective_policy(inputs)
    assert config is not None
    assert config_errors == ()

    screen, screen_errors = core_module._screen(
        OptimizerRequest(inputs), config, time.monotonic() + 10
    )

    assert screen_errors == ()
    assert screen is not None
    assert len(screen.sales) == 1
    assert screen.sales[0].lot.broker_lot_id == "loss-lot"
    assert "allocation_exit" in screen.sales[0].categories


def test_tlh_thresholds_preserve_di_cleanup_rebalancing_etf_tlh_and_etf_only_buys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_objective_accessor(monkeypatch)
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
            AllowedSecurity("NEWETF", "us_equities", None, 0, True),
            AllowedSecurity("BADSTOCK", "us_equities", None, 1, True),
        ),
    )
    inputs = replace(
        base,
        account=replace(base.account, cash_usd=Decimal(100), settled_buying_power_usd=Decimal(100)),
        policy=replace(
            base.policy,
            allocation=allocation,
            settings=PolicySettings(
                tuple(
                    sorted(
                        {
                            **dict(base.policy.settings.values),
                            "min_tlh_loss_pct": Decimal(25),
                            "min_tlh_loss_usd": Decimal(500),
                            "gain_budget_usd": Decimal(100),
                            "max_sell_tickers_per_batch": 3,
                            "max_sell_lots_per_batch": 3,
                            "max_total_orders_per_batch": 4,
                        }.items()
                    )
                )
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
            # Tiny 1% loss in DI container: bypassed by gain_aware_stock_cleanup
            replace(
                base.lots[0],
                ticker="AAPL",
                broker_lot_id="di-small-loss",
                shares=Decimal(5),
                available_shares=Decimal(5),
                adjusted_unit_basis_usd=Decimal(101),
            ),
            # Zero-target muni sleeve: bypassed by allocation_exit without permit_muni_exit
            replace(
                base.lots[0],
                ticker="MUNI",
                broker_lot_id="muni-zero-target",
                shares=Decimal(3),
                available_shares=Decimal(3),
                adjusted_unit_basis_usd=Decimal(101),
            ),
            # Large ETF loss ($600 loss / 85.7%): passes etf_tlh without permit_etf_harvest
            replace(
                base.lots[0],
                ticker="VTI",
                broker_lot_id="etf-large-loss",
                shares=Decimal(1),
                available_shares=Decimal(1),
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
        exposures=(
            *(
                LookThroughExposureInput(ticker, "sector", "TEST", Decimal(1), "TEST", TRADE_DATE)
                for ticker in ("AAPL", "MUNI", "VTI", "NEWETF", "BADSTOCK")
            ),
            LookThroughExposureInput(
                "NEWETF", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE
            ),
        ),
    )

    config, errs = read_objective_policy(inputs)
    assert config is not None
    assert errs == ()
    screen, screen_errs = core_module._screen(
        OptimizerRequest(inputs), config, time.monotonic() + 10
    )
    assert screen_errs == ()
    assert screen is not None
    categories_by_lot = {row.lot.broker_lot_id: row.categories for row in screen.sales}
    assert "gain_aware_stock_cleanup" in categories_by_lot["di-small-loss"]
    assert "allocation_exit" in categories_by_lot["muni-zero-target"]
    assert "etf_tlh" in categories_by_lot["etf-large-loss"]
    assert [row.ticker for row in screen.buys] == ["NEWETF"]

    equity_buy = ConsolidatedLeg(
        "buy:BADSTOCK", "BUY", "BADSTOCK", Decimal(1), Decimal(100), (), (), 0, ("buy:BADSTOCK",)
    )
    buy_validation = validate_candidate(inputs, (equity_buy,))
    assert not buy_validation.accepted
    assert "buy_not_etf:BADSTOCK" in buy_validation.reasons


def test_sector_drift_handles_held_itot_unrepresented_sectors_staleness_and_invalid_bounds() -> (
    None
):
    base = _inputs()
    inputs = replace(
        base,
        securities=(
            *base.securities,
            SecurityInput(SecurityIdentity("ITOT", "ETF")),
            SecurityInput(SecurityIdentity("XLE", "ETF")),
        ),
        positions=(
            replace(base.positions[0], shares=Decimal(2), market_value_usd=Decimal(200)),
            PositionInput(
                "ITOT", "ETF", False, Decimal(6), 1, NOW, Decimal(600), SleeveAssignment("equity", "etf")
            ),
            PositionInput(
                "XLE", "ETF", False, Decimal(2), 1, NOW, Decimal(200), SleeveAssignment("equity", "etf")
            ),
        ),
        lots=(
            replace(
                base.lots[0],
                shares=Decimal(2),
                available_shares=Decimal(2),
                adjusted_unit_basis_usd=Decimal(105),
            ),
            replace(
                base.lots[0],
                ticker="ITOT",
                broker_lot_id="itot-lot",
                shares=Decimal(6),
                available_shares=Decimal(6),
                adjusted_unit_basis_usd=Decimal(100),
            ),
            replace(
                base.lots[0],
                ticker="XLE",
                broker_lot_id="xle-lot",
                shares=Decimal(2),
                available_shares=Decimal(2),
                adjusted_unit_basis_usd=Decimal(105),
            ),
        ),
        quotes=(
            *base.quotes,
            QuoteInput("ITOT", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
            QuoteInput("XLE", Decimal(100), Decimal(100), None, "TEST", NOW, "good", 1),
        ),
        policy=replace(
            base.policy,
            allocation=replace(
                base.policy.allocation,
                allowed_securities=(
                    AllowedSecurity("NEWETF", "equity", None, 0, True),
                    AllowedSecurity("XLE", "equity", None, 1, True),
                ),
            ),
            settings=PolicySettings(
                tuple(
                    sorted(
                        {
                            **dict(base.policy.settings.values),
                            "max_sector_drift_pp": Decimal(3),
                        }.items()
                    )
                )
            ),
        ),
        exposures=(
            LookThroughExposureInput(
                "AAPL", "sector", "Technology", Decimal(1), "TEST", TRADE_DATE
            ),
            LookThroughExposureInput(
                "NEWETF", "sector", "Technology", Decimal("0.60"), "TEST", TRADE_DATE
            ),
            LookThroughExposureInput(
                "NEWETF", "sector", "Healthcare", Decimal("0.40"), "TEST", TRADE_DATE
            ),
            LookThroughExposureInput(
                "ITOT", "sector", "Technology", Decimal("0.60"), "TEST", TRADE_DATE
            ),
            LookThroughExposureInput(
                "ITOT", "sector", "Healthcare", Decimal("0.40"), "TEST", TRADE_DATE
            ),
            LookThroughExposureInput("XLE", "sector", "Energy", Decimal(1), "TEST", TRADE_DATE),
            LookThroughExposureInput(
                "ITOT", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE
            ),
            LookThroughExposureInput(
                "NEWETF", "security", "US_MARKET", Decimal(1), "TEST", TRADE_DATE
            ),
            LookThroughExposureInput(
                "XLE", "security", "ENERGY_BUCKET", Decimal(1), "TEST", TRADE_DATE
            ),
        ),
    )

    # Even with ITOT held at $600, read_itot_sector_targets evaluates unit ITOT weights.
    targets, tolerance, errors = read_itot_sector_targets(inputs)
    assert errors == ()
    assert tolerance == Decimal("0.03")
    assert dict(targets or ()) == {"Technology": Decimal("0.60"), "Healthcare": Decimal("0.40")}
    assert validate_candidate(inputs, ()).accepted

    # Non-ITOT sector ("Energy", target=0): selling XLE moves Energy down toward 0 -> accepted.
    sell_xle = (
        ConsolidatedLeg(
            "sell:XLE",
            "SELL",
            "XLE",
            Decimal(1),
            Decimal(100),
            (LotAllocation("xle-lot", Decimal(1)),),
            (),
            0,
            ("sale:XLE",),
        ),
    )
    sell_val = validate_candidate(inputs, sell_xle)
    assert sell_val.accepted, sell_val.reasons

    # Buying more XLE pushes Energy above current 20% (> max(0.20, 0 + 0.03)) -> rejected.
    funded = replace(
        inputs,
        account=replace(
            inputs.account, cash_usd=Decimal(200), settled_buying_power_usd=Decimal(200)
        ),
    )
    buy_xle = (
        ConsolidatedLeg("buy:XLE", "BUY", "XLE", Decimal(1), Decimal(100), (), (), 0, ("buy:XLE",)),
    )
    buy_val = validate_candidate(funded, buy_xle)
    assert not buy_val.accepted
    assert "sector_drift_worsened:Energy" in buy_val.reasons

    # Stale ITOT exposure fails closed.
    stale_date = TRADE_DATE - timedelta(days=120)
    stale_inputs = replace(
        inputs,
        exposures=tuple(
            replace(row, as_of_date=stale_date) if row.ticker == "ITOT" else row
            for row in inputs.exposures
        ),
    )
    stale_val = validate_candidate(stale_inputs, ())
    assert not stale_val.accepted
    assert "itot_sector_exposure_unavailable" in stale_val.reasons
    stale_res = optimize_worker(OptimizerRequest(stale_inputs), time.monotonic() + 10)
    assert stale_res.status == "infeasible"
    assert "itot_sector_exposure_unavailable" in stale_res.metadata.warnings

    # Invalid max_sector_drift_pp < 0 or > 100 yields configuration_required.
    for bad_pp in (Decimal(-1), Decimal(101)):
        bad_inputs = _with_policy_settings(inputs, {"max_sector_drift_pp": bad_pp})
        bad_val = validate_candidate(bad_inputs, ())
        assert not bad_val.accepted
        assert "invalid_configuration:max_sector_drift_pp" in bad_val.reasons
        bad_res = optimize_worker(OptimizerRequest(bad_inputs), time.monotonic() + 10)
        assert bad_res.status == "configuration_required"
        assert "invalid_configuration:max_sector_drift_pp" in bad_res.metadata.warnings


def test_objective_policy_normalizes_four_core_weights_and_ignores_removed_settings() -> None:
    inputs = _with_policy_settings(
        _inputs(),
        {
            "objective_band_weight": Decimal(2),
            "objective_allocation_weight": Decimal(1),
            "objective_tax_weight": Decimal(1),
            "objective_cleanup_weight": Decimal(0),
            # Legacy keys must be cleanly ignored when still present in snapshots.
            "objective_trading_cost_weight": Decimal(99),
            "objective_turnover_weight": Decimal(99),
            "estimated_spread_bps": Decimal(25),
            "estimated_fee_per_order_usd": Decimal(10),
            "cash_reserve_usd": Decimal(5000),
            "min_buy_order_notional_usd": Decimal(5000),
        },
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

    negative_weight = _with_policy_settings(inputs, {"objective_cleanup_weight": Decimal(-1)})
    bad_config, bad_reasons = read_objective_policy(negative_weight)
    assert bad_config is None
    assert "invalid_configuration:objective_cleanup_weight" in bad_reasons
