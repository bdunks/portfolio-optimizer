from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal, localcontext
from fractions import Fraction

import pytest

from app.domain.allocation import (
    AllocationPolicy,
    AllocationSleeve,
    AllowedSecurity,
    SecurityIdentity,
    SleeveAssignment,
)
from app.domain.decimal_math import exact_difference, exact_sum
from app.domain.financial_inputs import (
    AccountInput,
    FinancialInputs,
    LotInput,
    PolicyInput,
    PolicySettings,
    PositionInput,
    QuoteInput,
    SecurityInput,
)
from app.domain.portfolio_accounting import (
    BasketValidationError,
    ConsolidatedLeg,
    LotAllocation,
    evaluate_portfolio,
    mark_price_from_quote,
)
from app.services.portfolio_presentation import present_portfolio_evaluation

_NOW = datetime(2026, 11, 5, 12, tzinfo=UTC)


def _inputs() -> FinancialInputs:
    policy = AllocationPolicy(
        sleeves=(
            AllocationSleeve(
                "us",
                direct_index_container=True,
                target_pct=Decimal(60),
                drift_band_pp=Decimal(5),
            ),
            AllocationSleeve(
                "international",
                target_pct=Decimal(30),
                drift_band_pp=Decimal(5),
            ),
            AllocationSleeve(
                "cash",
                cash_sleeve=True,
                target_pct=Decimal(10),
                drift_band_pp=Decimal(2),
            ),
        ),
        allowed_securities=(
            AllowedSecurity("NEWBUY", "us", 0),
            AllowedSecurity("NEWETF", "us", 0),
            AllowedSecurity("BROAD", "us", 0),
            AllowedSecurity("INTL", "international", 0),
        ),
        us_etf_target_pct=Decimal(50),
    )
    policy_input = PolicyInput(
        "policy",
        policy,
        PolicySettings(),
    )
    positions = (
        PositionInput(
            "AAPL",
            "EQUITY",
            False,
            Decimal(10),
            1,
            _NOW,
            Decimal(1000),
            SleeveAssignment("us", "direct_index"),
        ),
        PositionInput(
            "NEWETF",
            "ETF",
            False,
            Decimal(3),
            1,
            _NOW,
            Decimal(300),
            SleeveAssignment("us", "etf"),
        ),
        PositionInput(
            "BROAD",
            "ETF",
            False,
            Decimal(2),
            1,
            _NOW,
            Decimal(200),
            SleeveAssignment("us", "etf"),
        ),
        PositionInput(
            "NEST",
            "EQUITY",
            False,
            Decimal(1),
            1,
            _NOW,
            Decimal(40),
            SleeveAssignment("us", "direct_index"),
        ),
        PositionInput(
            "INTL",
            "ETF",
            False,
            Decimal(3),
            1,
            _NOW,
            Decimal(300),
            SleeveAssignment("international"),
        ),
    )
    lots = (
        LotInput(
            "AAPL",
            "AAPL-short",
            date(2026, 10, 1),
            Decimal(4),
            Decimal(50),
            None,
            "FAKE",
            _NOW,
            False,
            (),
            1,
        ),
        LotInput(
            "AAPL",
            "AAPL-long",
            date(2024, 1, 1),
            Decimal(6),
            Decimal(80),
            None,
            "FAKE",
            _NOW,
            False,
            (),
            1,
        ),
    )
    identities = (
        SecurityIdentity("AAPL", "EQUITY"),
        SecurityIdentity("NEWETF", "ETF"),
        SecurityIdentity("BROAD", "ETF"),
        SecurityIdentity("NEST", "EQUITY"),
        SecurityIdentity("INTL", "ETF"),
        SecurityIdentity("NEWBUY", "ETF"),
    )
    return FinancialInputs(
        account=AccountInput(
            1,
            "fingerprint",
            "Test account",
            "BROKERAGE",
            None,
            "FAKE",
            _NOW,
            Decimal(100),
            Decimal(100),
        ),
        source_generation=1,
        proposed_trade_date=date(2026, 11, 5),
        policy=policy_input,
        securities=tuple(SecurityInput(identity) for identity in identities),
        positions=positions,
        lots=lots,
        quotes=(),
        transactions=(),
    )


def _sell(
    *,
    shares: str = "3",
    allocations: tuple[tuple[str, str], ...] = (("AAPL-short", "2"), ("AAPL-long", "1")),
    sequence: int = 0,
) -> ConsolidatedLeg:
    return ConsolidatedLeg(
        leg_id="sell-aapl",
        side="SELL",
        ticker="AAPL",
        shares=Decimal(shares),
        estimated_unit_price_usd=Decimal(110),
        selected_lots=tuple(
            LotAllocation(lot_id, Decimal(quantity)) for lot_id, quantity in allocations
        ),
        sequence=sequence,
    )


def test_empty_basket_is_current_state_with_flat_us_bucket_metrics() -> None:
    result = evaluate_portfolio(_inputs())

    assert result.current == result.proposed
    assert result.transition is not None
    assert result.transition.proposed_basket is None
    assert result.transition.direct_equity_count == 2
    assert result.transition.completion_etf_tickers == ()
    assert result.current.portfolio_total_usd == Decimal(1940)
    current_values = dict(result.current.sleeve_values_usd)
    assert current_values["us"] == Decimal(1540)
    assert current_values["international"] == Decimal(300)
    assert current_values["cash"] == Decimal(100)
    assert dict(result.current.us_etf_values_usd)["us"] == Decimal(500)
    assert result.transition is not None
    assert result.transition.current.etf_value_usd == Decimal(500)
    assert result.transition.current.direct_index_value_usd == Decimal(1040)
    assert result.transition.current.etf_pct == Decimal("32.47")
    targets = {row.sleeve_key: row for row in result.allocation.target.sleeves}
    assert targets["us"].target_whole_portfolio_pct == Decimal(60)
    assert result.transition.target.etf_pct == Decimal(50)


def test_transition_label_uses_policy_display_name_or_sleeve_key_fallback() -> None:
    inputs = _inputs()
    evaluation = evaluate_portfolio(inputs)
    named_policy = replace(
        inputs.policy.allocation,
        sleeves=tuple(
            replace(sleeve, display_name="United States") if sleeve.key == "us" else sleeve
            for sleeve in inputs.policy.allocation.sleeves
        ),
    )

    named_presentation = present_portfolio_evaluation(evaluation, policy=named_policy)
    named_transition = named_presentation["us_transition"]
    assert isinstance(named_transition, dict)
    assert named_transition["label"] == "United States"

    unnamed_policy = replace(
        named_policy,
        sleeves=tuple(
            replace(sleeve, display_name="") if sleeve.key == "us" else sleeve
            for sleeve in named_policy.sleeves
        ),
    )
    unnamed_presentation = present_portfolio_evaluation(evaluation, policy=unnamed_policy)
    unnamed_transition = unnamed_presentation["us_transition"]
    assert isinstance(unnamed_transition, dict)
    assert unnamed_transition["label"] == "us"


def test_transition_metadata_counts_only_current_direct_index_holdings() -> None:
    inputs = _inputs()
    completion_etfs = (
        PositionInput(
            "VXF",
            "ETF",
            True,
            Decimal(1),
            1,
            _NOW,
            Decimal(20),
            SleeveAssignment("us", "direct_index"),
        ),
        PositionInput(
            "VB",
            "ETF",
            True,
            Decimal(1),
            1,
            _NOW,
            Decimal(20),
            SleeveAssignment("us", "direct_index"),
        ),
    )
    evaluation = evaluate_portfolio(
        replace(inputs, positions=(*inputs.positions, *completion_etfs))
    )

    assert evaluation.transition is not None
    assert evaluation.transition.direct_equity_count == 2
    assert evaluation.transition.completion_etf_tickers == ("VB", "VXF")
    assert evaluation.transition.current.completion_etf_value_usd == 40
    assert evaluation.transition.stock_exit is not None
    assert evaluation.transition.stock_exit.opening_usd == 1040


def test_fractional_stock_retirement_uses_unrounded_position_mark() -> None:
    inputs = _inputs()
    stock = replace(inputs.positions[0], shares=Decimal(3), market_value_usd=Decimal(100))
    lot = replace(inputs.lots[0], shares=stock.shares)
    sale = _sell(shares="0.5", allocations=((lot.broker_lot_id, "0.5"),))
    result = evaluate_portfolio(replace(inputs, positions=(stock,), lots=(lot,)), (sale,))

    assert result.transition is not None
    progress = result.transition.stock_exit
    assert progress is not None
    assert progress.retired_usd == Fraction(50, 3)
    assert progress.remaining_usd == Fraction(250, 3)
    assert progress.retired_fraction == Fraction(1, 6)


def test_changes_to_funds_and_cash_do_not_retire_stocks() -> None:
    inputs = _inputs()
    fund = replace(inputs.positions[1], market_value_usd=Decimal(600))
    lot = replace(inputs.lots[0], ticker=fund.ticker, broker_lot_id="fund", shares=fund.shares)
    appreciated = replace(
        inputs,
        account=replace(
            inputs.account, cash_usd=Decimal(200), settled_buying_power_usd=Decimal(200)
        ),
        positions=(inputs.positions[0], fund, *inputs.positions[2:]),
        lots=(*inputs.lots, lot),
    )
    sell = ConsolidatedLeg(
        "sell",
        "SELL",
        fund.ticker,
        fund.shares,
        Decimal(200),
        (LotAllocation("fund", fund.shares),),
    )
    buy = ConsolidatedLeg("buy", "BUY", "NEWBUY", Decimal(8), Decimal(100), sequence=1)
    transition = evaluate_portfolio(appreciated, (sell, buy)).transition

    assert transition is not None
    assert transition.proposed_basket is not None
    assert transition.proposed_basket.etf_value_usd == 1000
    assert transition.net_out_of_us_usd == -200
    assert transition.stock_exit is not None
    assert transition.stock_exit.opening_usd == transition.stock_exit.remaining_usd == 1040
    assert transition.stock_exit.retired_usd == transition.stock_exit.retired_fraction == 0
    assert transition.stock_exit.exited_tickers == ()


def test_unresolved_opening_book_is_not_an_empty_stock_book() -> None:
    inputs = _inputs()
    unknown = replace(inputs.positions[0], asset_type="UNCLASSIFIED", assignment=None)
    evaluation = evaluate_portfolio(
        replace(inputs, positions=(unknown,)), allow_unassigned_current_positions=True
    )
    assert evaluation.transition is not None
    assert evaluation.transition.stock_exit is None


def test_zero_us_sleeve_has_null_within_sleeve_percentages() -> None:
    inputs = _inputs()
    us_empty = replace(
        inputs,
        positions=tuple(
            position
            for position in inputs.positions
            if position.assignment is None or position.assignment.sleeve_key != "us"
        ),
        lots=(),
    )

    evaluation = evaluate_portfolio(us_empty)

    assert evaluation.transition is not None
    assert evaluation.transition.current.us_sleeve_value_usd == Decimal(0)
    assert evaluation.transition.current.etf_pct is None
    assert evaluation.transition.current.direct_index_pct is None
    assert evaluation.transition.stock_exit is not None
    assert evaluation.transition.stock_exit.already_exited
    assert evaluation.transition.stock_exit.retired_fraction is None


def test_consolidated_lots_funding_cash_and_proposed_transition_are_recomputed_exactly() -> None:
    sale = _sell()
    buy = ConsolidatedLeg(
        leg_id="buy-new",
        side="BUY",
        ticker="NEWBUY",
        shares=Decimal(2),
        estimated_unit_price_usd=Decimal(100),
        depends_on_leg_ids=(sale.leg_id,),
        sequence=1,
    )

    result = evaluate_portfolio(_inputs(), (sale, buy))

    assert result.current.portfolio_total_usd == Decimal(1940)
    assert result.sell_proceeds_usd == Decimal(330)
    assert result.proposed.cash_usd == Decimal(230)
    assert result.proposed.portfolio_total_usd == Decimal(1970)
    proposed_positions = {row.ticker: row for row in result.proposed.positions}
    assert proposed_positions["AAPL"].shares == Decimal(7)
    assert proposed_positions["AAPL"].market_value_usd == Decimal(700)
    assert proposed_positions["NEWBUY"].shares == Decimal(2)
    assert proposed_positions["NEWBUY"].assignment == SleeveAssignment("us", "etf")
    proposed_values = dict(result.proposed.sleeve_values_usd)
    assert proposed_values["us"] == Decimal(1440)
    assert dict(result.proposed.us_etf_values_usd)["us"] == Decimal(700)
    assert result.transition is not None
    assert result.transition.current.etf_pct == Decimal("32.47")
    assert result.transition.proposed_basket is not None
    assert result.transition.proposed_basket.etf_pct == Decimal("48.61")
    assert result.transition.direct_equity_count == 2
    assert result.transition.completion_etf_tickers == ()
    progress = result.transition.stock_exit
    assert progress is not None
    assert progress.opening_usd == 1040
    assert progress.remaining_usd == 740
    assert progress.retired_usd == 300
    assert progress.retired_fraction == Fraction(300, 1040)
    assert progress.exited_tickers == ()
    assert result.transition.net_out_of_us_usd == 100
    assert result.realized_st_usd == Decimal(120)
    assert result.realized_lt_usd == Decimal(30)
    assert result.position_count_before == 5
    assert result.position_count_after == 6
    assert result.lot_count_before == result.lot_count_after == 2
    assert result.selected_lots_count == 2
    assert {row.broker_lot_id: row.shares for row in result.proposed.lots}["AAPL-short"] == Decimal(
        2
    )


def test_high_precision_partial_sale_cash_and_flat_bucket_totals_match_independent_expected_values() -> (
    None
):
    base = _inputs()
    inputs = replace(
        base,
        account=replace(
            base.account,
            cash_usd=Decimal("100.000000000000000000000000009"),
            settled_buying_power_usd=Decimal("100.000000000000000000000000009"),
        ),
        positions=tuple(
            replace(
                position,
                market_value_usd=Decimal("1000.000000000000000000000000007"),
                assignment=SleeveAssignment("us", "direct_index"),
            )
            if position.ticker == "AAPL"
            else position
            for position in base.positions
        ),
    )
    sale = ConsolidatedLeg(
        "sell-aapl",
        "SELL",
        "AAPL",
        Decimal("1.25"),
        Decimal("110.00000000000000000000000003"),
        (LotAllocation("AAPL-short", Decimal("1.25")),),
    )
    buy = ConsolidatedLeg(
        "buy-new",
        "BUY",
        "NEWBUY",
        Decimal(1),
        Decimal("100.00000000000000000000000001"),
        depends_on_leg_ids=(sale.leg_id,),
        sequence=1,
    )

    with localcontext() as context:
        context.prec = 3
        result = evaluate_portfolio(inputs, (sale, buy))

    assert result.sell_proceeds_usd == Decimal("137.5000000000000000000000000375")
    assert result.current.portfolio_total_usd == Decimal("1940.000000000000000000000000016")
    assert result.proposed.cash_usd == Decimal("137.5000000000000000000000000365")
    assert result.proposed.portfolio_total_usd == Decimal("1952.500000000000000000000000052625")
    assert result.current.portfolio_total_usd - Decimal(1940) == Decimal(
        "0.000000000000000000000000016"
    )
    assert result.proposed.portfolio_total_usd - Decimal("1952.5") == Decimal(
        "0.000000000000000000000000052625"
    )

    current_values = dict(result.current.sleeve_values_usd)
    proposed_values = dict(result.proposed.sleeve_values_usd)
    assert current_values["us"] == Decimal("1540.000000000000000000000000007")
    assert dict(result.current.us_etf_values_usd)["us"] == Decimal(500)
    assert dict(result.proposed.us_etf_values_usd)["us"] == Decimal(
        "600.00000000000000000000000001"
    )
    assert exact_difference(current_values["us"], Decimal(500)) == Decimal(
        "1040.000000000000000000000000007"
    )
    assert exact_difference(
        proposed_values["us"], Decimal("600.00000000000000000000000001")
    ) == Decimal("915.000000000000000000000000006125")
    proposed_positions = {row.ticker: row for row in result.proposed.positions}
    assert proposed_positions["AAPL"].shares == Decimal("8.75")
    assert proposed_positions["AAPL"].market_value_usd == Decimal(
        "875.000000000000000000000000006125"
    )
    proposed_lots = {row.broker_lot_id: row for row in result.proposed.lots}
    assert proposed_lots["AAPL-short"].shares == Decimal("2.75")


def test_full_position_exit_closes_lots_and_preserves_exact_account_value() -> None:
    sale = ConsolidatedLeg(
        leg_id="sell-aapl",
        side="SELL",
        ticker="AAPL",
        shares=Decimal(10),
        estimated_unit_price_usd=Decimal(100),
        selected_lots=(
            LotAllocation("AAPL-short", Decimal(4)),
            LotAllocation("AAPL-long", Decimal(6)),
        ),
    )

    result = evaluate_portfolio(_inputs(), (sale,))

    assert (
        result.proposed.portfolio_total_usd == result.current.portfolio_total_usd == Decimal(1940)
    )
    assert result.proposed.cash_usd == Decimal(1100)
    assert "AAPL" not in {row.ticker for row in result.proposed.positions}
    assert result.position_count_before == 5
    assert result.position_count_after == 4
    assert result.lot_count_before == 2
    assert result.lot_count_after == 0
    assert all(row.position_exited for row in result.position_effects if row.ticker == "AAPL")
    assert all(row.lot_closed for row in result.lot_effects)
    assert result.transition is not None
    progress = result.transition.stock_exit
    assert progress is not None
    assert progress.retired_usd == 1000
    assert progress.remaining_usd == 40
    assert progress.exited_tickers == ("AAPL",)


def test_unassigned_current_state_is_explicitly_display_only() -> None:
    inputs = _inputs()
    no_policy = PolicyInput("no-policy", AllocationPolicy((), ()), PolicySettings())
    display_inputs = replace(
        inputs,
        policy=no_policy,
        positions=tuple(replace(position, assignment=None) for position in inputs.positions),
    )

    evaluation = evaluate_portfolio(display_inputs, allow_unassigned_current_positions=True)
    assert evaluation.current.portfolio_total_usd == Decimal(1940)
    assert evaluation.current.sleeve_values_usd == ()
    assert all(position.assignment is None for position in evaluation.current.positions)
    assert evaluation.transition is None

    with pytest.raises(BasketValidationError, match="no policy sleeve assignment") as strict_error:
        evaluate_portfolio(display_inputs)
    assert strict_error.value.code == "unassigned_holding"
    with pytest.raises(
        BasketValidationError, match="only for an empty-basket display"
    ) as proposal_error:
        evaluate_portfolio(display_inputs, (_sell(),), allow_unassigned_current_positions=True)
    assert proposal_error.value.code == "unassigned_current_only"


@pytest.mark.parametrize(
    ("field", "expected_code"),
    [
        ("market_value_usd", "invalid_position"),
        ("cash_usd", "invalid_account_balance"),
        ("settled_buying_power_usd", "invalid_account_balance"),
    ],
)
@pytest.mark.parametrize("amount", [Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")])
def test_nonfinite_monetary_boundaries_raise_structured_errors(
    field: str, expected_code: str, amount: Decimal
) -> None:
    inputs = _inputs()
    if field == "market_value_usd":
        positions = (replace(inputs.positions[0], market_value_usd=amount), *inputs.positions[1:])
        inputs = replace(inputs, positions=positions)
    elif field == "cash_usd":
        inputs = replace(inputs, account=replace(inputs.account, cash_usd=amount))
    else:
        inputs = replace(inputs, account=replace(inputs.account, settled_buying_power_usd=amount))

    with pytest.raises(BasketValidationError) as error:
        evaluate_portfolio(inputs, allow_unassigned_current_positions=True)
    assert error.value.code == expected_code


@pytest.mark.parametrize("field", ["cash_usd", "settled_buying_power_usd"])
def test_negative_account_balances_are_rejected(field: str) -> None:
    inputs = _inputs()
    if field == "cash_usd":
        invalid_account = replace(inputs.account, cash_usd=Decimal(-1))
    else:
        invalid_account = replace(inputs.account, settled_buying_power_usd=Decimal(-1))

    with pytest.raises(BasketValidationError) as error:
        evaluate_portfolio(replace(inputs, account=invalid_account))
    assert error.value.code == "invalid_account_balance"


def test_basket_structure_lots_dependencies_and_funding_are_independently_validated() -> None:
    inputs = _inputs()
    buy = ConsolidatedLeg(
        "buy-new",
        "BUY",
        "NEWBUY",
        Decimal(2),
        Decimal(100),
        depends_on_leg_ids=("missing",),
        sequence=1,
    )
    with pytest.raises(BasketValidationError, match="SELL leg IDs") as unknown_dependency:
        evaluate_portfolio(inputs, (_sell(), buy))
    assert unknown_dependency.value.code == "invalid_funding_dependency"

    bad_total = _sell(shares="4", allocations=(("AAPL-short", "2"), ("AAPL-long", "1")))
    with pytest.raises(BasketValidationError) as mismatch:
        evaluate_portfolio(inputs, (bad_total,))
    assert mismatch.value.code == "sell_lot_total_mismatch"

    oversell = _sell(shares="5", allocations=(("AAPL-short", "5"),))
    with pytest.raises(BasketValidationError) as lot_limit:
        evaluate_portfolio(inputs, (oversell,))
    assert lot_limit.value.code == "lot_oversell"

    underfunded = ConsolidatedLeg("buy-new", "BUY", "NEWBUY", Decimal(2), Decimal(100))
    with pytest.raises(BasketValidationError) as cash_limit:
        evaluate_portfolio(inputs, (underfunded,))
    assert cash_limit.value.code == "insufficient_cash"

    off_grid_buy = ConsolidatedLeg("buy-off-grid", "BUY", "NEWBUY", Decimal("0.005"), Decimal(100))
    with pytest.raises(BasketValidationError) as off_grid:
        evaluate_portfolio(inputs, (off_grid_buy,))
    assert off_grid.value.code == "buy_shares_not_in_0_01_increments"

    duplicate_sales = (
        _sell(),
        ConsolidatedLeg(
            "sell-again",
            "SELL",
            "AAPL",
            Decimal(1),
            Decimal(100),
            (LotAllocation("AAPL-short", Decimal(1)),),
        ),
    )
    with pytest.raises(BasketValidationError) as unconsolidated:
        evaluate_portfolio(inputs, duplicate_sales)
    assert unconsolidated.value.code == "unconsolidated_ticker_legs"


def test_funding_dependencies_must_precede_the_buy() -> None:
    sale = _sell(sequence=1)
    buy = ConsolidatedLeg(
        "buy-new",
        "BUY",
        "NEWBUY",
        Decimal(1),
        Decimal(100),
        depends_on_leg_ids=(sale.leg_id,),
        sequence=1,
    )

    with pytest.raises(BasketValidationError) as failure:
        evaluate_portfolio(_inputs(), (sale, buy))
    assert failure.value.code == "funding_dependency_not_prior"


def test_sell_fee_changes_net_lot_realization_cash_and_portfolio_value() -> None:
    base = _inputs()
    inputs = replace(
        base,
        lots=(replace(base.lots[0], adjusted_unit_basis_usd=Decimal(99)), *base.lots[1:]),
    )
    sale = ConsolidatedLeg(
        "sell-aapl",
        "SELL",
        "AAPL",
        Decimal(1),
        Decimal(100),
        (LotAllocation("AAPL-short", Decimal(1)),),
    )

    result = evaluate_portfolio(inputs, (sale,), estimated_fee_per_order_usd=Decimal(2))

    assert result.sell_proceeds_usd == Decimal(100)
    assert result.realized_st_usd == Decimal(-1)
    assert result.realized_lt_usd == Decimal(0)
    assert result.lot_effects[0].realized_pl_usd == Decimal(-1)
    assert result.proposed.cash_usd == Decimal(198)
    assert result.proposed.portfolio_total_usd == Decimal(1938)


def test_consolidated_sell_fee_is_allocated_once_and_deterministically_across_terms() -> None:
    inputs = _inputs()
    sale = _sell()
    fee = Decimal("0.01")
    without_fee = evaluate_portfolio(inputs, (sale,))
    result = evaluate_portfolio(inputs, (sale,), estimated_fee_per_order_usd=fee)
    reversed_sale = replace(sale, selected_lots=tuple(reversed(sale.selected_lots)))
    reversed_result = evaluate_portfolio(inputs, (reversed_sale,), estimated_fee_per_order_usd=fee)

    gross_by_lot = {
        effect.broker_lot_id: effect.realized_pl_usd for effect in without_fee.lot_effects
    }
    net_by_lot = {effect.broker_lot_id: effect.realized_pl_usd for effect in result.lot_effects}
    allocated_fees = {
        lot_id: exact_sum((gross_by_lot[lot_id], net_by_lot[lot_id].copy_negate()))
        for lot_id in gross_by_lot
    }
    assert exact_sum(allocated_fees.values()) == fee
    assert {
        effect.broker_lot_id: effect.realized_pl_usd for effect in reversed_result.lot_effects
    } == net_by_lot
    assert result.sell_proceeds_usd == Decimal(330)
    assert result.proposed.cash_usd == Decimal("429.99")
    assert exact_sum((result.realized_st_usd, result.realized_lt_usd)) == Decimal("149.99")


def test_buy_fee_reduces_cash_and_portfolio_value_and_enforces_nonnegative_cash() -> None:
    base = _inputs()
    inputs = replace(
        base,
        account=replace(
            base.account,
            cash_usd=Decimal(200),
            settled_buying_power_usd=Decimal(200),
        ),
    )
    buy = ConsolidatedLeg("buy-new", "BUY", "NEWBUY", Decimal(1), Decimal(100))

    result = evaluate_portfolio(inputs, (buy,), estimated_fee_per_order_usd=Decimal(2))

    assert result.proposed.cash_usd == Decimal(98)
    assert result.proposed.portfolio_total_usd == Decimal(2038)
    assert {position.ticker: position.market_value_usd for position in result.proposed.positions}[
        "NEWBUY"
    ] == Decimal(100)

    exact_zero_inputs = replace(
        base,
        account=replace(
            base.account,
            cash_usd=Decimal(102),
            settled_buying_power_usd=Decimal(102),
        ),
    )
    zero_cash_result = evaluate_portfolio(
        exact_zero_inputs, (buy,), estimated_fee_per_order_usd=Decimal(2)
    )
    assert zero_cash_result.proposed.cash_usd == Decimal(0)

    negative_cash_inputs = replace(
        base,
        account=replace(
            base.account,
            cash_usd=Decimal(100),
            settled_buying_power_usd=Decimal(100),
        ),
    )
    with pytest.raises(BasketValidationError) as cash_error:
        evaluate_portfolio(negative_cash_inputs, (buy,), estimated_fee_per_order_usd=Decimal(2))
    assert cash_error.value.code == "insufficient_cash"


def test_sell_fee_cannot_make_cash_negative() -> None:
    base = _inputs()
    inputs = replace(
        base,
        account=replace(base.account, cash_usd=Decimal(0), settled_buying_power_usd=Decimal(0)),
    )
    sale = ConsolidatedLeg(
        "sell-aapl",
        "SELL",
        "AAPL",
        Decimal(1),
        Decimal(110),
        (LotAllocation("AAPL-short", Decimal(1)),),
    )

    result = evaluate_portfolio(inputs, (sale,), estimated_fee_per_order_usd=Decimal(2))
    assert result.proposed.cash_usd == Decimal(108)

    under_fee_sale = replace(sale, estimated_unit_price_usd=Decimal(1))
    with pytest.raises(BasketValidationError) as cash_error:
        evaluate_portfolio(inputs, (under_fee_sale,), estimated_fee_per_order_usd=Decimal(2))
    assert cash_error.value.code == "insufficient_cash"

    empty = evaluate_portfolio(inputs, estimated_fee_per_order_usd=Decimal(2))
    assert empty.proposed == empty.current
    assert empty.proposed.cash_usd == Decimal(0)


def test_mark_price_from_quote_prefers_valid_midpoint_then_last_then_single_sided() -> None:
    assert mark_price_from_quote(
        QuoteInput("AAPL", Decimal(99), Decimal(101), Decimal(105), "T", _NOW, "good", 1)
    ) == Decimal(100)
    assert mark_price_from_quote(
        QuoteInput("AAPL", None, None, Decimal(105), "T", _NOW, "good", 1)
    ) == Decimal(105)
    assert mark_price_from_quote(
        QuoteInput("AAPL", Decimal(99), None, None, "T", _NOW, "good", 1)
    ) == Decimal(99)
    assert mark_price_from_quote(
        QuoteInput("AAPL", None, Decimal(101), None, "T", _NOW, "good", 1)
    ) == Decimal(101)
    assert (
        mark_price_from_quote(
            QuoteInput("AAPL", Decimal(102), Decimal(101), Decimal(100), "T", _NOW, "good", 1)
        )
        is None
    )
    assert (
        mark_price_from_quote(
            QuoteInput("AAPL", Decimal(0), Decimal(101), Decimal(100), "T", _NOW, "good", 1)
        )
        is None
    )


def test_zero_fee_and_empty_basket_preserve_legacy_results() -> None:
    inputs = _inputs()
    sale = _sell()

    assert evaluate_portfolio(inputs, (sale,)) == evaluate_portfolio(
        inputs, (sale,), estimated_fee_per_order_usd=Decimal(0)
    )
    assert evaluate_portfolio(inputs, estimated_fee_per_order_usd=Decimal(2)) == evaluate_portfolio(
        inputs
    )


@pytest.mark.parametrize(
    "fee",
    [Decimal(-1), Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")],
)
def test_invalid_estimated_order_fees_are_rejected(fee: Decimal) -> None:
    with pytest.raises(BasketValidationError) as error:
        evaluate_portfolio(_inputs(), estimated_fee_per_order_usd=fee)
    assert error.value.code == "invalid_estimated_fee"


def test_authoritative_total_basis_allocates_exact_full_and_partial_sale_amounts() -> None:
    inputs = _inputs()
    authoritative_lot = replace(
        inputs.lots[1],
        adjusted_unit_basis_usd=Decimal("0.166666666667"),
        broker_total_cost_usd=Decimal(1),
    )
    inputs = replace(inputs, lots=(inputs.lots[0], authoritative_lot))

    full_sale = ConsolidatedLeg(
        "full-sale",
        "SELL",
        "AAPL",
        Decimal(6),
        Decimal(1),
        selected_lots=(LotAllocation("AAPL-long", Decimal(6)),),
    )
    full = evaluate_portfolio(inputs, (full_sale,))
    full_effect = full.lot_effects[0]
    assert full_effect.lot_closed
    assert full_effect.realized_pl_usd == Decimal(5)
    assert full_effect.realized_pl_exact_usd == Fraction(5)

    partial_sale = ConsolidatedLeg(
        "partial-sale",
        "SELL",
        "AAPL",
        Decimal(1),
        Decimal(1),
        selected_lots=(LotAllocation("AAPL-long", Decimal(1)),),
    )
    partial = evaluate_portfolio(inputs, (partial_sale,))
    partial_effect = partial.lot_effects[0]
    assert partial_effect.shares_after == Decimal(5)
    assert partial_effect.realized_pl_usd == Decimal("0.833333333333")
    assert partial_effect.realized_pl_exact_usd == Fraction(5, 6)
    assert partial.realized_lt_exact_usd == Fraction(5, 6)

    terminating_lot = replace(
        authoritative_lot,
        adjusted_unit_basis_usd=Decimal("0.9"),
        broker_total_cost_usd=Decimal(6),
    )
    terminating_inputs = replace(inputs, lots=(inputs.lots[0], terminating_lot))
    terminating_full = evaluate_portfolio(terminating_inputs, (full_sale,)).lot_effects[0]
    terminating_partial = evaluate_portfolio(terminating_inputs, (partial_sale,)).lot_effects[0]
    assert terminating_full.realized_pl_exact_usd == Fraction(0)
    assert terminating_partial.realized_pl_exact_usd == Fraction(0)


def test_terminating_total_overrides_disagreeing_unit_basis_for_gain() -> None:
    inputs = _inputs()
    lot = replace(
        inputs.lots[0],
        broker_lot_id="AAPL-total",
        shares=Decimal(10),
        adjusted_unit_basis_usd=Decimal(120),
        broker_total_cost_usd=Decimal(500),
    )
    inputs = replace(inputs, lots=(lot,))
    sale = ConsolidatedLeg(
        "sell-authoritative-total",
        "SELL",
        "AAPL",
        Decimal(10),
        Decimal(100),
        selected_lots=(LotAllocation("AAPL-total", Decimal(10)),),
    )

    effect = evaluate_portfolio(inputs, (sale,)).lot_effects[0]
    assert effect.realized_pl_usd == Decimal(500)
    assert effect.realized_pl_exact_usd == Fraction(500)


@pytest.mark.parametrize("total", [Decimal(-1), Decimal("NaN"), Decimal("Infinity")])
def test_invalid_authoritative_total_fails_closed_before_gain_calculation(total: Decimal) -> None:
    inputs = _inputs()
    invalid_lot = replace(inputs.lots[0], broker_total_cost_usd=total)
    invalid_inputs = replace(inputs, lots=(invalid_lot, inputs.lots[1]))

    with pytest.raises(BasketValidationError) as error:
        evaluate_portfolio(invalid_inputs, (_sell(),))

    assert error.value.code == "invalid_lot_basis"


def test_zero_authoritative_total_and_omitted_legacy_total_are_valid() -> None:
    inputs = _inputs()
    zero_lot = replace(inputs.lots[0], broker_total_cost_usd=Decimal(0))
    zero_inputs = replace(inputs, lots=(zero_lot, inputs.lots[1]))

    zero = evaluate_portfolio(zero_inputs, (_sell(),))
    legacy = evaluate_portfolio(inputs, (_sell(),))

    zero_effects = {effect.broker_lot_id: effect for effect in zero.lot_effects}
    legacy_effects = {effect.broker_lot_id: effect for effect in legacy.lot_effects}
    assert zero_effects["AAPL-short"].realized_pl_exact_usd == Fraction(220)
    assert legacy_effects["AAPL-short"].realized_pl_exact_usd == Fraction(120)
