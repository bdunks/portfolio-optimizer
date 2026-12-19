"""m-020 C1: deterministic synthetic requests. Printing the manifest runs no optimizer."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

from app.domain.financial_inputs import (
    ExposureCacheInput,
    ExposureDimensionCoverageInput,
    FinancialInputs,
    LookThroughExposureInput,
)
from app.optimizer.core import OptimizerRequest
from tests.optimizer_baseline_corpus import _di_case, _tiny_case, canonical_checksum, manifest_row
from tests.optimizer_benchmark_fixture import build_optimizer_benchmark_inputs
from tests.optimizer_test_support import fund_inputs, wash_clearance_inputs
from tests.test_optimizer_candidate_starvation import _frozen_case
from tests.test_optimizer_core import _harvest_inputs
from tests.test_stock_exit import _full_exit


def _scale(seed: int) -> FinancialInputs:
    x = build_optimizer_benchmark_inputs(seed)
    # Reconcile to actual lots; the legacy generator deliberately pads position balances.
    shares: defaultdict[str, D] = defaultdict(D)
    concentrated = {f"EQ{i:03}" for i in range(12)} if seed == 4602503 else set()
    lots = []
    for lot in x.lots:
        qty = lot.shares.quantize(D(".001"))
        if lot.ticker in concentrated:
            qty *= 5
        shares[lot.ticker] += qty
        lots.append(replace(lot, shares=qty))
    prices = {quote.ticker: quote.last_usd for quote in x.quotes}
    positions = []
    for position in x.positions:
        price = prices[position.ticker]
        assert price is not None
        qty = shares[position.ticker]
        positions.append(replace(position, shares=qty, market_value_usd=qty * price))
    sectors = tuple((f"EQ{i:03}", "Tech" if i < 125 else "Other") for i in range(500))
    date = x.proposed_trade_date
    cache = ExposureCacheInput(
        "IVV",
        "ishares",
        date,
        (ExposureDimensionCoverageInput("security", True, D(1), 500, 500),),
        1,
        sectors,
    )
    exposures = tuple(
        LookThroughExposureInput("IVV", "security", key, D(".002"), "ishares", date)
        for key, _ in sectors
    ) + tuple(
        LookThroughExposureInput("IVV", "sector", key, weight, "ishares", date)
        for key, weight in (("Tech", D(".25")), ("Other", D(".75")))
    )
    return replace(
        x,
        positions=tuple(positions),
        lots=tuple(lots),
        exposures=exposures,
        exposure_cache=(cache,),
        source_checksum=None,
    )


def requests() -> dict[str, OptimizerRequest]:
    cases: dict[str, OptimizerRequest] = {}

    def add(
        name: str,
        x: FinancialInputs,
        *,
        selected: tuple[str, ...] | None = None,
        full: bool = False,
        orders: int | None = None,
        saturated: bool = False,
    ) -> None:
        settings = x.policy.settings
        if full:
            settings = replace(settings, stock_exit="full")
        if orders is not None:
            settings = replace(settings, max_total_orders_per_batch=orders)
        if saturated:
            settings = replace(
                settings, ytd_realized_lt_usd=D(-4000), target_retained_net_loss_usd=D(4000)
            )
        x = replace(x, policy=replace(x.policy, settings=settings), source_checksum=None)
        cases[name] = OptimizerRequest(replace(x, source_checksum=canonical_checksum(x)), selected)

    tilt = _full_exit(("VB", 900), ("ITOT", 50), ("ALT", 50), cash_pct=100)
    vb, gain, flat = tilt.lots
    add(
        "protected-tilt",
        replace(
            tilt,
            lots=(
                replace(vb, adjusted_unit_basis_usd=D(2)),
                replace(gain, adjusted_unit_basis_usd=D(".5")),
                flat,
            ),
        ),
    )
    cash = _harvest_inputs((("FUND", "alpha", 150), ("B", "beta", 90)), (("NEW", "FUND"), ("B",)))
    alpha, beta, reserve = cash.policy.allocation.sleeves
    allocation = replace(
        cash.policy.allocation,
        sleeves=(
            replace(alpha, target_pct=D(35), drift_band_pp=D(5)),
            replace(beta, target_pct=D(55), drift_band_pp=D(5)),
            replace(reserve, target_pct=D(10), drift_band_pp=D(10)),
        ),
    )
    cash = replace(
        cash,
        account=replace(cash.account, cash_usd=D(100), settled_buying_power_usd=D(50)),
        policy=replace(cash.policy, allocation=allocation),
        exposures=(),
    )
    add("cash", cash, orders=2)
    add("fixed", cash, orders=2, selected=("FUND",))
    add("empty", cash, orders=2, selected=())
    add("swap", fund_inputs())
    add("neutral", fund_inputs(), saturated=True)
    add("one-slot", fund_inputs(), orders=1)
    add("clearance", wash_clearance_inputs())
    starve = _frozen_case()
    add("starvation", starve, full=True)
    add(
        "wash-gap",
        replace(
            starve,
            source_metadata=replace(
                starve.source_metadata,
                transaction_history_end_date=starve.proposed_trade_date - timedelta(days=7),
            ),
        ),
        full=True,
    )
    add("displaced", _full_exit(("A", 500), ("C", 1700), ("D", 2500)), orders=2)
    # Ten times the old lot quantities: at $100, $1,000 additional progress is now possible.
    di = _di_case(120)
    di = replace(
        di,
        lots=tuple(replace(lot, shares=D(50)) for lot in di.lots),
        positions=(replace(di.positions[0], shares=D(100), market_value_usd=D(10000)),),
    )
    add(
        "zero-tax",
        replace(
            di,
            policy=replace(di.policy, settings=replace(di.policy.settings, gain_budget_usd=None)),
        ),
        full=True,
    )
    add("zero-gains", di, full=True)
    overflow = _harvest_inputs(
        tuple((k, k, 120) for k in "XYZ"), tuple((k, k + "ALT") for k in "XYZ")
    )
    overflow = replace(
        overflow,
        account=replace(overflow.account, cash_usd=D(60), settled_buying_power_usd=D(60)),
        exposures=(),
    )
    add("overflow", overflow)
    add("no-harvest", overflow, saturated=True)
    for key in "BDR":
        add("tiny-" + key, _tiny_case(D(".000001") if key == "D" else D(0), harvest=key == "R"))
    for seed in (4602500, 4602503):
        scale = _scale(seed)
        for orders in (6, 12):
            add(f"scale-{seed}-{orders}", scale, full=True, orders=orders)
    return cases


def manifest() -> str:
    rows = []
    for name, request in requests().items():
        scale = name.startswith("scale-")
        seed = int(name.split("-")[1]) if scale else None
        row = manifest_row("scale" if scale else "control", name, seed, request.inputs)
        row["selected"] = request.sell_lot_ids
        rows.append(json.dumps(row, sort_keys=True, default=str))
    return "\n".join(rows)


if __name__ == "__main__":
    print(manifest())
