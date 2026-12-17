from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction

import pytest

import app.domain.wash as wash_module
from app.domain.exposure import (
    ExposureSourceFreshness,
    aggregate_lookthrough_exposure,
    exposure_overlap,
)
from app.domain.financial_inputs import (
    ExposureCacheInput,
    ExposureDimensionCoverageInput,
    InputSourceMetadata,
    LookThroughExposureInput,
    LotInput,
    PositionInput,
    QuoteInput,
    TransactionInput,
    financial_inputs_from_provenance,
)
from app.domain.wash import (
    ProposedBuy,
    ProposedLotSale,
    WashAssessmentDeadlineError,
    assess_proposed_buys,
    assess_wash_sales,
)
from tests.wash_exposure_test_support import inputs as _inputs
from tests.wash_exposure_test_support import metadata as _metadata

TRADE_DATE = date(2026, 11, 13)
NOW = datetime(2026, 11, 13, 16, 0, tzinfo=UTC)


def _lot(
    lot_id: str,
    *,
    acquired_date: date,
    shares: str = "10",
    ticker: str = "XYZ",
) -> LotInput:
    return LotInput(
        ticker=ticker,
        broker_lot_id=lot_id,
        acquired_date=acquired_date,
        shares=Decimal(shares),
        adjusted_unit_basis_usd=Decimal(10),
        broker_wash_adjustment_usd=None,
        source="TEST",
        as_of=NOW,
        fractional_cleanup_unsupported=False,
        quality_flags=(),
        sync_generation=1,
    )


def _transaction(
    key: str,
    *,
    trade_date: date,
    lot_id: str | None,
    shares: str = "10",
    ticker: str = "XYZ",
    kind: str = "BUY",
    is_acquisition: bool = True,
    realized_pl_usd: str | None = None,
) -> TransactionInput:
    return TransactionInput(
        broker_transaction_key=key,
        ticker=ticker,
        transaction_kind=kind,
        transaction_time=datetime.combine(trade_date, datetime.min.time(), tzinfo=UTC),
        trade_date=trade_date,
        shares=Decimal(shares),
        amount_usd=Decimal(0),
        realized_pl_usd=Decimal(realized_pl_usd) if realized_pl_usd is not None else None,
        is_acquisition=is_acquisition,
        broker_lot_id=lot_id,
        source="TEST",
    )


def _loss_sale(
    lot_id: str = "loss-lot",
    *,
    shares: str = "1",
    trade_group_id: str = "group-1",
    sale_date: date = TRADE_DATE,
    realized_pl: str = "-5",
    ticker: str = "XYZ",
) -> ProposedLotSale:
    return ProposedLotSale(
        ticker=ticker,
        broker_lot_id=lot_id,
        shares=Decimal(shares),
        realized_pl_usd=Decimal(realized_pl),
        trade_group_id=trade_group_id,
        sale_date=sale_date,
    )


def _position(ticker: str, value: str, *, asset_type: str = "ETF") -> PositionInput:
    return PositionInput(
        ticker=ticker,
        asset_type=asset_type,
        is_completion_etf=ticker in {"VB", "VXF"},
        shares=Decimal(1),
        sync_generation=1,
        as_of=NOW,
        market_value_usd=Decimal(value),
        assignment=None,
    )


def _exposure(
    ticker: str,
    key: str,
    weight: str,
    *,
    provider: str = "vanguard",
    as_of_date: date = TRADE_DATE,
    dimension: str = "security",
) -> LookThroughExposureInput:
    return LookThroughExposureInput(
        ticker=ticker,
        dimension=dimension,
        exposure_key=key,
        weight=Decimal(weight),
        provider=provider,
        as_of_date=as_of_date,
    )


@pytest.mark.parametrize(("days_before", "blocked"), [(30, True), (31, False)])
def test_acquisition_lookback_includes_day_30_but_not_day_31(
    days_before: int, blocked: bool
) -> None:
    acquisition_date = TRADE_DATE - timedelta(days=days_before)
    inputs = _inputs(
        transactions=(
            _transaction(
                "recent-buy", trade_date=acquisition_date, lot_id="recent-lot", kind="DRIP"
            ),
        )
    )

    assessment = assess_wash_sales(inputs, (_loss_sale(),))[0]

    assert ("recent_acquisition_not_fully_disposed" in assessment.reasons) is blocked
    assert assessment.eligible is not blocked
    assert assessment.conflicting_transaction_keys == (("recent-buy",) if blocked else ())


@pytest.mark.parametrize(("days_since_loss", "blocked"), [(0, True), (30, True), (31, False)])
def test_executed_loss_blocks_buy_through_day_30_but_not_day_31(
    days_since_loss: int, blocked: bool
) -> None:
    loss_date = TRADE_DATE - timedelta(days=days_since_loss)
    executed_loss = _transaction(
        "executed-loss",
        trade_date=loss_date,
        lot_id=None,
        kind="SELL",
        is_acquisition=False,
        realized_pl_usd="-5",
    )
    buy = ProposedBuy("XYZ", Decimal(1), "replacement", TRADE_DATE)
    inputs = _inputs(
        transactions=(executed_loss,),
        metadata=_metadata(history_start=TRADE_DATE - timedelta(days=31)),
    )

    assessment = assess_proposed_buys(inputs, (buy,))[0]

    assert assessment.eligible is not blocked
    assert ("executed_loss_restriction" in assessment.reasons) is blocked
    assert assessment.conflicting_transaction_keys == (("executed-loss",) if blocked else ())
    if blocked:
        assert assessment.no_buy_through == loss_date + timedelta(days=30)
        assert assessment.next_eligible_purchase_date == loss_date + timedelta(days=31)
    else:
        assert assessment.no_buy_through is None
        assert assessment.next_eligible_purchase_date is None


def test_executed_loss_buy_check_requires_explicit_attribution() -> None:
    buy = ProposedBuy("XYZ", Decimal(1), "replacement", TRADE_DATE)
    unknown_sale = _transaction(
        "unknown-loss",
        trade_date=TRADE_DATE - timedelta(days=3),
        lot_id=None,
        kind="SELL",
        is_acquisition=False,
    )
    unknown = assess_proposed_buys(_inputs(transactions=(unknown_sale,)), (buy,))[0]
    assert not unknown.eligible
    assert "executed_loss_attribution_unknown" in unknown.reasons
    assert unknown.conflicting_transaction_keys == ("unknown-loss",)

    gain_sale = _transaction(
        "known-gain",
        trade_date=TRADE_DATE - timedelta(days=3),
        lot_id="known-gain-lot",
        kind="SELL",
        is_acquisition=False,
        realized_pl_usd="10",
    )
    known_gain = assess_proposed_buys(_inputs(transactions=(gain_sale,)), (buy,))[0]
    assert known_gain.eligible
    assert not known_gain.reasons


@pytest.mark.parametrize("order_level_pl", ["10", "0"])
def test_unattributed_nonnegative_sell_pl_does_not_clear_buy(
    order_level_pl: str,
) -> None:
    buy = ProposedBuy("XYZ", Decimal(1), "replacement", TRADE_DATE)
    consolidated_sale = _transaction(
        f"consolidated-{order_level_pl}",
        trade_date=TRADE_DATE - timedelta(days=3),
        lot_id=None,
        kind="SELL",
        is_acquisition=False,
        realized_pl_usd=order_level_pl,
    )

    assessment = assess_proposed_buys(_inputs(transactions=(consolidated_sale,)), (buy,))[0]

    assert not assessment.eligible
    assert assessment.reasons == ("executed_loss_attribution_unknown",)
    assert assessment.conflicting_transaction_keys == (consolidated_sale.broker_transaction_key,)


def test_executed_loss_sell_is_checked_even_when_flagged_as_acquisition() -> None:
    buy = ProposedBuy("XYZ", Decimal(1), "replacement", TRADE_DATE)
    contradictory_loss = _transaction(
        "loss-flagged-acquisition",
        trade_date=TRADE_DATE - timedelta(days=3),
        lot_id=None,
        kind="SELL",
        is_acquisition=True,
        realized_pl_usd="-5",
    )

    assessment = assess_proposed_buys(_inputs(transactions=(contradictory_loss,)), (buy,))[0]

    assert not assessment.eligible
    assert assessment.reasons == ("executed_loss_restriction",)
    assert assessment.conflicting_transaction_keys == ("loss-flagged-acquisition",)


def test_wash_action_dates_must_match_frozen_trade_date_and_proposed_losses_gate_buys() -> None:
    inputs = _inputs()
    with pytest.raises(
        ValueError, match="wash-sale action date must match frozen proposed trade date"
    ):
        assess_wash_sales(inputs, (_loss_sale(sale_date=TRADE_DATE - timedelta(days=1)),))

    wrong_date_buy = ProposedBuy("XYZ", Decimal(1), "replacement", TRADE_DATE + timedelta(days=1))
    with pytest.raises(
        ValueError, match="wash-sale action date must match frozen proposed trade date"
    ):
        assess_proposed_buys(inputs, (wrong_date_buy,))

    buy = ProposedBuy("XYZ", Decimal(1), "replacement", TRADE_DATE)
    inputs_with_gap = _inputs(metadata=_metadata(history_end=TRADE_DATE - timedelta(days=7)))
    sell_assessment = assess_wash_sales(inputs_with_gap, (_loss_sale(),), (buy,))[0]
    assert not sell_assessment.planning_eligible
    assert sell_assessment.blocking_reasons == ("proposed_same_security_buy",)

    assessment = assess_proposed_buys(inputs_with_gap, (buy,), (_loss_sale(),))[0]
    assert not assessment.planning_eligible
    assert assessment.blocking_reasons == ("proposed_loss_sale_restriction",)
    assert assessment.no_buy_through == TRADE_DATE + timedelta(days=30)
    assert assessment.next_eligible_purchase_date == TRADE_DATE + timedelta(days=31)

    rounded_loss = replace(
        _loss_sale(realized_pl="0"),
        realized_pl_exact_usd=Fraction(-1, 6_000_000_000_000),
    )
    rounded_loss_assessment = assess_proposed_buys(inputs, (buy,), (rounded_loss,))[0]
    assert not rounded_loss_assessment.eligible
    assert rounded_loss_assessment.reasons == ("proposed_loss_sale_restriction",)


def test_recent_acquisition_is_excepted_only_by_full_same_group_disposal() -> None:
    recent_lot = _lot("recent-lot", acquired_date=TRADE_DATE - timedelta(days=5), shares="1.5")
    buy = _transaction(
        "buy-recent-lot",
        trade_date=TRADE_DATE - timedelta(days=5),
        lot_id="recent-lot",
        shares="1.5",
    )
    loss_sale = _loss_sale()
    full_disposal = _loss_sale("recent-lot", shares="1.5", realized_pl="0")
    inputs = _inputs(
        lots=(recent_lot,),
        transactions=(buy,),
        metadata=_metadata(history_end=TRADE_DATE - timedelta(days=1)),
    )

    same_group = assess_wash_sales(inputs, (loss_sale, full_disposal))[0]
    partial = assess_wash_sales(
        inputs,
        (
            loss_sale,
            _loss_sale("recent-lot", shares="1.49999999999999999999999999999", realized_pl="0"),
        ),
    )[0]
    different_group = assess_wash_sales(
        inputs,
        (
            loss_sale,
            _loss_sale("recent-lot", shares="1.5", realized_pl="0", trade_group_id="other"),
        ),
    )[0]

    assert same_group.planning_eligible
    assert same_group.history_review is not None
    assert not partial.planning_eligible
    assert partial.blocking_reasons == ("recent_acquisition_not_fully_disposed",)
    assert not different_group.planning_eligible
    assert different_group.blocking_reasons == ("recent_acquisition_not_fully_disposed",)


def test_recent_acquisition_quantity_must_match_current_lot() -> None:
    mismatched = assess_wash_sales(
        _inputs(
            lots=(_lot("recent-lot", acquired_date=TRADE_DATE - timedelta(days=5), shares="1.5"),),
            transactions=(
                _transaction(
                    "buy-recent-1",
                    trade_date=TRADE_DATE - timedelta(days=5),
                    lot_id="recent-lot",
                    shares="0.749999999999999999999999999995",
                ),
                _transaction(
                    "buy-recent-2",
                    trade_date=TRADE_DATE - timedelta(days=5),
                    lot_id="recent-lot",
                    shares="0.749999999999999999999999999995",
                ),
            ),
        ),
        (_loss_sale(), _loss_sale("recent-lot", shares="1.5", realized_pl="0")),
    )[0]

    assert "recent_acquisition_quantity_mismatch" in mismatched.reasons


@pytest.mark.parametrize(
    ("start_offset", "end_offset", "missing_offsets"),
    [
        (-30, 0, ()),
        (-37, -7, ((-6, 0),)),
        (-25, -7, ((-30, -26), (-6, 0))),
        (-70, -40, ((-30, 0),)),
        (2, 12, ((-30, 0),)),
    ],
)
def test_verified_history_dates_distinguish_review_from_blocking(
    start_offset: int, end_offset: int, missing_offsets: tuple[tuple[int, int], ...]
) -> None:
    start = TRADE_DATE + timedelta(days=start_offset)
    end = TRADE_DATE + timedelta(days=end_offset)
    inputs = _inputs(metadata=_metadata(history_start=start, history_end=end))
    buy = ProposedBuy("XYZ", Decimal(1), "replacement", TRADE_DATE)

    loss, breakeven = assess_wash_sales(
        inputs, (_loss_sale(), _loss_sale("breakeven-lot", realized_pl="0"))
    )
    (purchase,) = assess_proposed_buys(inputs, (buy,))

    for assessment, gap_reason in (
        (loss, "incomplete_acquisition_history"),
        (purchase, "incomplete_executed_loss_history"),
    ):
        assert assessment.planning_eligible
        assert not assessment.blocking_reasons
        assert not assessment.conflicting_transaction_keys
        assert assessment.eligible is (not missing_offsets)
        review = assessment.history_review
        if missing_offsets:
            assert assessment.reasons == (gap_reason,)
            assert review is not None
            assert review.reason == gap_reason
            assert review.proposed_trade_date == TRADE_DATE
            assert review.verified_interval == (start, end)
            assert review.missing_intervals == tuple(
                (TRADE_DATE + timedelta(days=first), TRADE_DATE + timedelta(days=last))
                for first, last in missing_offsets
            )
        else:
            assert review is None
            assert not assessment.reasons
    assert purchase.no_buy_through is None
    assert purchase.next_eligible_purchase_date is None
    assert breakeven.eligible
    assert breakeven.history_review is None


@pytest.mark.parametrize(
    "metadata",
    [
        InputSourceMetadata(),
        _metadata(history_complete=False, history_end=TRADE_DATE - timedelta(days=7)),
        _metadata(history_start=None),
        _metadata(history_start=TRADE_DATE, history_end=TRADE_DATE - timedelta(days=7)),
        replace(_metadata(history_end=TRADE_DATE - timedelta(days=7)), sync_complete=False),
    ],
)
def test_unverified_history_fails_closed_without_claiming_a_date_gap(
    metadata: InputSourceMetadata,
) -> None:
    inputs = _inputs(metadata=metadata)
    loss = assess_wash_sales(inputs, (_loss_sale(),))[0]
    buy = ProposedBuy("XYZ", Decimal(1), "replacement", TRADE_DATE)
    purchase = assess_proposed_buys(inputs, (buy,))[0]

    assert loss.blocking_reasons == ("incomplete_acquisition_history",)
    assert purchase.blocking_reasons == ("incomplete_executed_loss_history",)
    for assessment in (loss, purchase):
        assert not assessment.eligible
        assert not assessment.planning_eligible
        assert assessment.history_review is None


@pytest.mark.parametrize("attributed", [True, False])
def test_available_history_blocks_both_actions_despite_a_verified_date_gap(
    attributed: bool,
) -> None:
    event_date = TRADE_DATE - timedelta(days=8)
    acquisition = _transaction(
        "recent-buy", trade_date=event_date, lot_id="recent-lot" if attributed else None
    )
    executed_sale = _transaction(
        "recent-sale",
        trade_date=event_date,
        lot_id="sold-lot" if attributed else None,
        ticker="ABC",
        kind="SELL",
        is_acquisition=False,
        realized_pl_usd="-5" if attributed else None,
    )
    inputs = _inputs(
        transactions=(acquisition, executed_sale),
        metadata=_metadata(history_end=TRADE_DATE - timedelta(days=7)),
    )
    loss = assess_wash_sales(inputs, (_loss_sale(),))[0]
    buy = ProposedBuy("ABC", Decimal(1), "replacement", TRADE_DATE)
    purchase = assess_proposed_buys(inputs, (buy,))[0]

    assert loss.blocking_reasons == (
        "recent_acquisition_not_fully_disposed"
        if attributed
        else "unattributed_recent_acquisition",
    )
    assert purchase.blocking_reasons == (
        "executed_loss_restriction" if attributed else "executed_loss_attribution_unknown",
    )
    assert loss.conflicting_transaction_keys == ("recent-buy",)
    assert purchase.conflicting_transaction_keys == ("recent-sale",)
    assert purchase.no_buy_through == event_date + timedelta(days=30)
    assert purchase.next_eligible_purchase_date == event_date + timedelta(days=31)
    for assessment in (loss, purchase):
        assert not assessment.planning_eligible
        assert not assessment.eligible
        assert assessment.history_review is not None


def test_assess_wash_sales_without_deadline_keeps_legacy_results() -> None:
    inputs = _inputs()
    sales = (_loss_sale(),)

    assert assess_wash_sales(inputs, sales) == assess_wash_sales(inputs, sales, deadline=None)


def test_assess_wash_sales_checks_deadline_during_transaction_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inputs = _inputs(
        transactions=tuple(
            _transaction(
                f"recent-buy-{index}",
                trade_date=TRADE_DATE,
                lot_id=f"recent-lot-{index}",
            )
            for index in range(65)
        )
    )
    clock_reads = 0

    def expire_during_scan() -> float:
        nonlocal clock_reads
        clock_reads += 1
        return 1.0 if clock_reads >= 5 else 0.0

    monkeypatch.setattr(wash_module.time, "monotonic", expire_during_scan)
    with pytest.raises(WashAssessmentDeadlineError, match="wash-sale assessment deadline exceeded"):
        assess_wash_sales(inputs, (_loss_sale(),), deadline=1.0)

    assert clock_reads == 5


def test_lookthrough_aggregates_duplicate_and_direct_overlapping_holdings() -> None:
    left = _inputs(
        positions=(_position("FUND-L", "100"), _position("AAA", "50", asset_type="EQUITY")),
        exposures=(
            _exposure("FUND-L", "AAA", "0.6"),
            _exposure("FUND-L", "AAA", "0.6", provider="ishares"),
            _exposure("FUND-L", "BBB", "0.4"),
        ),
    )
    right = _inputs(
        positions=(_position("FUND-R", "100"),),
        exposures=(_exposure("FUND-R", "AAA", "0.25"), _exposure("FUND-R", "CCC", "0.75")),
    )

    left_aggregate = aggregate_lookthrough_exposure(left)
    right_aggregate = aggregate_lookthrough_exposure(right)
    left_values = {
        (row.dimension, row.exposure_key): row.value_usd for row in left_aggregate.values
    }
    overlap = exposure_overlap(left_aggregate, right_aggregate)

    assert left_aggregate.coverage.complete is True
    assert left_aggregate.coverage.duplicate_rows_removed == 1
    assert left_values[("security", "AAA")] == Decimal("110.0")
    assert left_values[("security", "BBB")] == Decimal("40.0")
    assert overlap.overlap_pct == Decimal("25.00")
    assert overlap.reason is None


def test_vb_and_vxf_cached_lookthrough_rows_are_included() -> None:
    inputs = _inputs(
        positions=(_position("VB", "100"), _position("VXF", "200")),
        exposures=(_exposure("VB", "AAA", "0.2"), _exposure("VXF", "BBB", "0.75")),
    )

    aggregate = aggregate_lookthrough_exposure(inputs)
    values = {(row.dimension, row.exposure_key): row.value_usd for row in aggregate.values}

    assert aggregate.coverage.complete is True
    assert values[("security", "AAA")] == Decimal("20.0")
    assert values[("security", "BBB")] == Decimal("150.00")


def test_lookthrough_uses_one_latest_snapshot_and_does_not_resurrect_removed_constituents() -> None:
    inputs = _inputs(
        positions=(_position("FUND", "100"),),
        exposures=(
            _exposure("FUND", "AAA", "0.6", as_of_date=TRADE_DATE - timedelta(days=1)),
            _exposure("FUND", "BBB", "0.4", as_of_date=TRADE_DATE - timedelta(days=1)),
            _exposure("FUND", "AAA", "1.0", as_of_date=TRADE_DATE),
        ),
    )

    aggregate = aggregate_lookthrough_exposure(inputs)
    values = {row.exposure_key: row.value_usd for row in aggregate.values}

    assert aggregate.coverage.complete is True
    assert values == {"AAA": Decimal("100.0")}
    assert aggregate.coverage.duplicate_rows_removed == 2


def test_lookthrough_falls_back_to_a_current_provider_snapshot() -> None:
    inputs = _inputs(
        positions=(_position("FUND", "100"),),
        exposures=(
            _exposure("FUND", "AAA", "1.0", as_of_date=TRADE_DATE - timedelta(days=96)),
            _exposure(
                "FUND", "AAA", "0.5", provider="ishares", as_of_date=TRADE_DATE - timedelta(days=2)
            ),
        ),
    )

    aggregate = aggregate_lookthrough_exposure(inputs)

    assert aggregate.coverage.complete is True
    assert aggregate.values[0].value_usd == Decimal("50.0")
    assert aggregate.coverage.sources == (
        ExposureSourceFreshness("ishares", TRADE_DATE - timedelta(days=2)),
    )


def test_requested_dimension_requires_coverage_for_every_selected_holding() -> None:
    inputs = _inputs(
        positions=(_position("FUND-A", "100"), _position("FUND-B", "50")),
        exposures=(
            _exposure("FUND-A", "AAA", "1", dimension="security"),
            _exposure("FUND-B", "BBB", "1", dimension="security"),
            _exposure("FUND-A", "US", "1", dimension="region"),
        ),
    )

    security = aggregate_lookthrough_exposure(inputs)
    region = aggregate_lookthrough_exposure(inputs, dimension="region")
    selected_region = aggregate_lookthrough_exposure(
        inputs, tickers=("FUND-A",), dimension="region"
    )

    assert security.coverage.complete is True
    assert region.coverage.complete is False
    assert region.coverage.missing_tickers == ("FUND-B",)
    assert exposure_overlap(region, region, dimension="region").overlap_pct is None
    assert selected_region.coverage.complete is True
    assert (
        exposure_overlap(security, security, dimension="region").reason
        == "requested_dimension_not_aggregated"
    )


def test_direct_equity_requires_explicit_non_security_exposure_coverage() -> None:
    direct_equity = _position("AAA", "100", asset_type="EQUITY")
    missing = aggregate_lookthrough_exposure(
        _inputs(positions=(direct_equity,)), dimension="region"
    )
    covered = aggregate_lookthrough_exposure(
        _inputs(
            positions=(direct_equity,),
            exposures=(_exposure("AAA", "US", "1", dimension="region"),),
        ),
        dimension="region",
    )

    assert missing.coverage.complete is False
    assert missing.coverage.missing_tickers == ("AAA",)
    assert covered.coverage.complete is True
    assert covered.values[0].value_usd == Decimal(100)


@pytest.mark.parametrize("failure", ["missing", "stale", "conflicting"])
def test_missing_stale_and_conflicting_lookthrough_coverage_fail_closed(failure: str) -> None:
    rows: tuple[LookThroughExposureInput, ...]
    if failure == "missing":
        rows = ()
    elif failure == "stale":
        rows = (_exposure("FUND", "AAA", "1", as_of_date=TRADE_DATE - timedelta(days=96)),)
    else:
        rows = (
            _exposure("FUND", "AAA", "0.7"),
            _exposure("FUND", "AAA", "0.6", provider="vanguard"),
        )
    aggregate = aggregate_lookthrough_exposure(
        _inputs(positions=(_position("FUND", "100"),), exposures=rows)
    )
    overlap = exposure_overlap(aggregate, aggregate)

    assert aggregate.coverage.complete is False
    assert overlap.overlap_pct is None
    if failure == "missing":
        assert aggregate.coverage.missing_tickers == ("FUND",)
    elif failure == "stale":
        assert aggregate.coverage.stale_tickers == ("FUND",)
    else:
        assert aggregate.coverage.conflicting_tickers == ("FUND",)


def test_direct_equity_exposure_does_not_require_lookthrough_metadata() -> None:
    inputs = _inputs(
        positions=(_position("AAA", "100", asset_type="EQUITY"),),
        metadata=InputSourceMetadata(lookthrough_complete=False),
    )

    aggregate = aggregate_lookthrough_exposure(inputs)

    assert aggregate.coverage.complete is True
    assert aggregate.values[0].exposure_key == "AAA"
    assert aggregate.values[0].value_usd == Decimal(100)


def test_lookthrough_uses_accepted_etrade_quotes_not_broker_position_value() -> None:
    base = _inputs(positions=(_position("AAA", "100", asset_type="EQUITY"),))
    quote = QuoteInput("AAA", None, None, Decimal("12.34"), "ETRADE", NOW, "good", 1)
    inputs = replace(
        base, account=replace(base.account, source="ETRADE"), pricing_mode="etrade_market_quotes_v1"
    )
    priced = aggregate_lookthrough_exposure(replace(inputs, quotes=(quote,)))
    assert priced.values[0].value_usd == Decimal("12.34")

    missing = aggregate_lookthrough_exposure(inputs)
    assert not missing.values
    assert missing.coverage.missing_tickers == ("AAA",)


def test_cache_managed_equity_uses_cached_lookthrough_instead_of_direct_shortcut() -> None:
    inputs = _inputs(
        positions=(_position("ITOT", "100", asset_type="EQUITY"),),
        exposure_cache=(
            ExposureCacheInput(
                "ITOT",
                "ishares",
                TRADE_DATE,
                (ExposureDimensionCoverageInput("security", False),),
            ),
        ),
    )

    aggregate = aggregate_lookthrough_exposure(inputs)

    assert aggregate.coverage.complete is False
    assert aggregate.coverage.invalid_tickers == ("ITOT",)
    assert all(row.exposure_key != "ITOT" for row in aggregate.values)


def test_sector_coverage_requires_exact_unit_weight_per_ticker() -> None:
    holdings = (_position("A", "50"), _position("B", "50"), _position("C", "50"))
    exposures = (
        _exposure("A", "Technology", "0.4", dimension="sector"),
        _exposure("A", "Health", "0.4", dimension="sector"),
        _exposure("B", "Technology", "0.6", dimension="sector"),
        _exposure("B", "Health", "0.6", dimension="sector"),
        _exposure("C", "Technology", "0.3", dimension="sector"),
        _exposure("C", "Health", "0.7", dimension="sector"),
    )
    inputs = _inputs(positions=holdings, exposures=exposures)

    portfolio = aggregate_lookthrough_exposure(inputs, dimension="sector")
    traded = aggregate_lookthrough_exposure(inputs, tickers=("C",), dimension="sector")

    assert portfolio.coverage.complete is False
    assert portfolio.coverage.invalid_tickers == ("A", "B")
    assert traded.coverage.complete is True


def test_sector_coverage_accepts_exact_decimal_unit_weight_without_normalizing() -> None:
    inputs = _inputs(
        positions=(_position("FUND", "100"),),
        exposures=(
            _exposure("FUND", "Technology", "0.1", dimension="sector"),
            _exposure("FUND", "Health", "0.2", dimension="sector"),
            _exposure("FUND", "Utilities", "0.7", dimension="sector"),
        ),
    )

    aggregate = aggregate_lookthrough_exposure(inputs, dimension="sector")

    assert aggregate.coverage.complete is True
    assert aggregate.coverage.invalid_tickers == ()
    assert sum(row.value_usd for row in aggregate.values) == Decimal("100.0")


@pytest.mark.parametrize(
    ("first_weight", "second_weight"),
    [("0.4", "0.4"), ("0.6", "0.6")],
)
def test_sector_coverage_rejects_under_and_overallocated_ticker(
    first_weight: str, second_weight: str
) -> None:
    inputs = _inputs(
        positions=(_position("FUND", "100"),),
        exposures=(
            _exposure("FUND", "Technology", first_weight, dimension="sector"),
            _exposure("FUND", "Health", second_weight, dimension="sector"),
        ),
    )

    aggregate = aggregate_lookthrough_exposure(inputs, dimension="sector")

    assert aggregate.coverage.complete is False
    assert aggregate.coverage.invalid_tickers == ("FUND",)


@pytest.mark.parametrize("dimension", ["security", "region"])
def test_non_sector_coverage_does_not_gain_unit_sum_assumption(dimension: str) -> None:
    inputs = _inputs(
        positions=(_position("FUND", "100"),),
        exposures=(_exposure("FUND", "A", "0.6", dimension=dimension),),
    )

    aggregate = aggregate_lookthrough_exposure(inputs, dimension=dimension)

    assert aggregate.coverage.complete is True


def test_exposure_and_known_source_metadata_round_trip() -> None:
    inputs = _inputs(
        exposures=(_exposure("VTI", "AAA", "0.4", as_of_date=TRADE_DATE - timedelta(days=1)),),
        metadata=_metadata(
            history_start=TRADE_DATE - timedelta(days=60),
            lookthrough_complete=True,
        ),
    )
    bundle = inputs.to_provenance()
    restored = financial_inputs_from_provenance(bundle)

    assert restored == inputs


@pytest.mark.parametrize(
    ("coverage_complete", "expected_failure"), [(False, "invalid"), (None, "missing")]
)
def test_cache_managed_dimensions_cannot_be_promoted_by_global_coverage(
    coverage_complete: bool | None, expected_failure: str
) -> None:
    source_date = TRADE_DATE - timedelta(days=95)
    dimension_coverage = (
        (ExposureDimensionCoverageInput("security", coverage_complete),)
        if coverage_complete is not None
        else ()
    )
    cache = ExposureCacheInput("CACHE-ETF", "vanguard", source_date, dimension_coverage)
    inputs = _inputs(
        positions=(_position("CACHE-ETF", "100"),),
        exposures=(_exposure("CACHE-ETF", "AAA", "0.6", as_of_date=source_date),),
        metadata=_metadata(lookthrough_complete=True),
        exposure_cache=(cache,),
    )

    security = aggregate_lookthrough_exposure(inputs)
    unavailable_dimension = aggregate_lookthrough_exposure(inputs, dimension="sector")
    day_96 = aggregate_lookthrough_exposure(
        replace(inputs, proposed_trade_date=TRADE_DATE + timedelta(days=1))
    )

    assert security.coverage.complete is (coverage_complete is True)
    assert unavailable_dimension.coverage.complete is False
    assert unavailable_dimension.coverage.missing_tickers == ("CACHE-ETF",)
    assert day_96.coverage.complete is False
    assert day_96.coverage.stale_tickers == ("CACHE-ETF",)
    if expected_failure == "invalid":
        assert security.coverage.invalid_tickers == ("CACHE-ETF",)


def test_cache_metadata_must_match_winning_rows_and_legacy_coverage_stays_independent() -> None:
    managed_date = TRADE_DATE - timedelta(days=10)
    cache = ExposureCacheInput(
        "CACHE-ETF",
        "vanguard",
        managed_date,
        (ExposureDimensionCoverageInput("security", True),),
    )
    managed = _position("CACHE-ETF", "100")
    legacy = _position("LEGACY-ETF", "50")
    rows = (
        _exposure("CACHE-ETF", "AAA", "0.6", as_of_date=managed_date),
        _exposure("LEGACY-ETF", "BBB", "0.4"),
    )
    mixed = _inputs(
        positions=(managed, legacy),
        exposures=rows,
        metadata=_metadata(lookthrough_complete=False),
        exposure_cache=(cache,),
    )
    assert aggregate_lookthrough_exposure(mixed).coverage.complete is False
    complete_legacy = replace(mixed, source_metadata=_metadata(lookthrough_complete=True))
    assert aggregate_lookthrough_exposure(complete_legacy).coverage.complete is True

    mismatched = replace(
        complete_legacy,
        exposures=(
            _exposure("CACHE-ETF", "AAA", "0.6", provider="ishares", as_of_date=managed_date),
            rows[1],
        ),
    )
    mismatch_coverage = aggregate_lookthrough_exposure(mismatched).coverage
    assert mismatch_coverage.complete is False
    assert mismatch_coverage.conflicting_tickers == ("CACHE-ETF",)


def test_cache_evidence_does_not_change_wash_sale_assessments() -> None:
    inputs = _inputs(
        transactions=(
            _transaction(
                "recent-buy",
                trade_date=TRADE_DATE - timedelta(days=5),
                lot_id="recent-lot",
            ),
        )
    )
    cached_inputs = replace(
        inputs,
        exposure_cache=(
            ExposureCacheInput(
                "ITOT",
                "ishares",
                TRADE_DATE,
                (ExposureDimensionCoverageInput("security", False),),
            ),
        ),
    )
    sale = _loss_sale()
    buy = ProposedBuy("ITOT", Decimal(1), "replacement", TRADE_DATE)

    assert assess_wash_sales(cached_inputs, (sale,)) == assess_wash_sales(inputs, (sale,))
    assert assess_proposed_buys(cached_inputs, (buy,)) == assess_proposed_buys(inputs, (buy,))
