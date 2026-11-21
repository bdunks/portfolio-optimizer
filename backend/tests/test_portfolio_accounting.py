from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal, localcontext

import pytest

from app.domain.allocation import (
    AllocationPolicy,
    AllocationSleeve,
    AllowedSecurity,
    SecurityIdentity,
    SecurityOverride,
    SleeveAssignment,
)
from app.domain.decimal_math import exact_sum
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

_NOW = datetime(2026, 11, 5, 12, tzinfo=UTC)


def _inputs(*, transition_destination: bool = True) -> FinancialInputs:
    policy = AllocationPolicy(
        sleeves=(
            AllocationSleeve(
                "us",
                None,
                True,
                direct_index_container=True,
                target_pct=Decimal(60),
                drift_band_pp=Decimal(5),
            ),
            AllocationSleeve(
                "legacy",
                "us",
                True,
                direct_index_sleeve=True,
                target_pct=Decimal(50),
                drift_band_pp=Decimal(5),
            ),
            AllocationSleeve(
                "destination",
                "us",
                True,
                transition_destination=transition_destination,
                target_pct=Decimal(25),
                drift_band_pp=Decimal(5),
            ),
            AllocationSleeve(
                "destination_nested",
                "destination",
                True,
                target_pct=Decimal(100),
                drift_band_pp=Decimal(5),
            ),
            AllocationSleeve(
                "other_us", "us", True, target_pct=Decimal(25), drift_band_pp=Decimal(5)
            ),
            AllocationSleeve(
                "international", None, True, target_pct=Decimal(30), drift_band_pp=Decimal(5)
            ),
            AllocationSleeve(
                "cash",
                None,
                True,
                cash_sleeve=True,
                target_pct=Decimal(10),
                drift_band_pp=Decimal(2),
            ),
        ),
        allowed_securities=(
            AllowedSecurity("NEWBUY", "us", "destination", 0, True),
            AllowedSecurity("NEWETF", "us", "destination", 0, True),
            AllowedSecurity("BROAD", "us", "other_us", 0, True),
            AllowedSecurity("INTL", "international", None, 0, True),
        ),
        overrides=(SecurityOverride("NEST", "destination", "destination_nested"),),
    )
    policy_input = PolicyInput(
        "policy",
        policy,
        PolicySettings.from_mapping({}),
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
            SleeveAssignment("us", "legacy"),
        ),
        PositionInput(
            "NEWETF",
            "ETF",
            False,
            Decimal(3),
            1,
            _NOW,
            Decimal(300),
            SleeveAssignment("us", "destination"),
        ),
        PositionInput(
            "BROAD",
            "ETF",
            False,
            Decimal(2),
            1,
            _NOW,
            Decimal(200),
            SleeveAssignment("us", "other_us"),
        ),
        PositionInput(
            "NEST",
            "EQUITY",
            False,
            Decimal(1),
            1,
            _NOW,
            Decimal(40),
            SleeveAssignment("destination", "destination_nested"),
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


def test_empty_basket_is_current_state_and_nested_destination_progress_uses_all_assigned_assets() -> (
    None
):
    result = evaluate_portfolio(_inputs())

    assert result.current == result.proposed
    assert result.current.portfolio_total_usd == Decimal(1940)
    current_values = dict(result.current.sleeve_values_usd)
    assert current_values["us"] == Decimal(1540)
    assert current_values["destination"] == Decimal(340)
    assert current_values["destination_nested"] == Decimal(40)
    assert current_values["cash"] == Decimal(100)
    assert result.transition is not None
    assert result.transition.destination_sleeve_key == "destination"
    assert result.transition.current.etf_progress_pct == Decimal("22.08")
    targets = {row.sleeve_key: row for row in result.allocation.target.sleeves}
    assert targets["us"].target_whole_portfolio_pct == Decimal(60)
    assert targets["destination"].target_whole_portfolio_pct == Decimal(15)
    assert targets["destination_nested"].target_whole_portfolio_pct == Decimal(15)


def test_nested_cash_rollup_preserves_parent_holdings_and_trade_cash_delta() -> None:
    base = _inputs()
    cash_parent = AllocationSleeve(
        "cash_parent", None, True, target_pct=Decimal(10), drift_band_pp=Decimal(2)
    )
    cash_leaf = AllocationSleeve(
        "cash",
        "cash_parent",
        True,
        cash_sleeve=True,
        target_pct=Decimal(100),
        drift_band_pp=Decimal(2),
    )
    allocation = replace(
        base.policy.allocation,
        sleeves=(
            *(sleeve for sleeve in base.policy.allocation.sleeves if sleeve.key != "cash"),
            cash_parent,
            cash_leaf,
        ),
    )
    inputs = replace(
        base,
        policy=replace(base.policy, allocation=allocation),
        positions=tuple(
            replace(position, assignment=SleeveAssignment("cash_parent", "cash"))
            if position.ticker == "NEST"
            else position
            for position in base.positions
        ),
    )

    current = evaluate_portfolio(inputs)
    current_values = dict(current.current.sleeve_values_usd)
    assert current_values["cash_parent"] == Decimal(140)
    assert current_values["cash"] == Decimal(140)

    result = evaluate_portfolio(inputs, (_sell(),))
    proposed_values = dict(result.proposed.sleeve_values_usd)
    assert result.proposed.cash_usd == Decimal(430)
    assert proposed_values["cash_parent"] == Decimal(470)
    assert proposed_values["cash"] == Decimal(470)
    proposed_positions = {position.ticker: position for position in result.proposed.positions}
    assert proposed_positions["NEST"].market_value_usd == Decimal(40)
    assert proposed_positions["NEST"].assignment == SleeveAssignment("cash_parent", "cash")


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
    assert proposed_positions["NEWBUY"].assignment == SleeveAssignment("us", "destination")
    proposed_values = dict(result.proposed.sleeve_values_usd)
    assert proposed_values["us"] == Decimal(1440)
    assert proposed_values["destination"] == Decimal(540)
    assert result.transition is not None
    assert result.transition.current.etf_progress_pct == Decimal("22.08")
    assert result.transition.proposed_basket.etf_progress_pct == Decimal("37.50")
    assert result.realized_st_usd == Decimal(120)
    assert result.realized_lt_usd == Decimal(30)
    assert result.position_count_before == 5
    assert result.position_count_after == 6
    assert result.lot_count_before == result.lot_count_after == 2
    assert result.selected_lots_count == 2
    assert {row.broker_lot_id: row.shares for row in result.proposed.lots}["AAPL-short"] == Decimal(
        2
    )


def test_high_precision_partial_sale_cash_and_nested_rollup_match_independent_expected_values() -> (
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
                assignment=SleeveAssignment("destination", "destination_nested"),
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
    assert current_values["destination"] == Decimal("1340.000000000000000000000000007")
    assert current_values["destination_nested"] == Decimal("1040.000000000000000000000000007")
    assert proposed_values["us"] == Decimal("1515.000000000000000000000000016125")
    assert proposed_values["destination"] == Decimal("1315.000000000000000000000000016125")
    assert proposed_values["destination_nested"] == Decimal("915.000000000000000000000000006125")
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


def test_unconfigured_destination_stays_unavailable_even_with_etfs_in_us_siblings() -> None:
    result = evaluate_portfolio(_inputs(transition_destination=False))

    assert result.transition is not None
    assert result.transition.destination_sleeve_key is None
    assert result.transition.current.etf_progress_pct is None
    assert result.transition.proposed_basket.etf_progress_pct is None


def test_unassigned_current_state_is_explicitly_display_only() -> None:
    inputs = _inputs()
    no_policy = PolicyInput(
        "no-policy", AllocationPolicy((), (), ()), PolicySettings.from_mapping({})
    )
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


def test_sell_fee_cannot_make_cash_negative_and_ignores_configured_cash_reserve() -> None:
    base = _inputs()
    inputs = replace(
        base,
        policy=replace(
            base.policy,
            settings=PolicySettings.from_mapping({"cash_reserve_usd": Decimal(500)}),
        ),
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
