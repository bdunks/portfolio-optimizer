"""t-0243 supplemental synthetic order-size measurement. Never imported by the app."""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import multiprocessing as mp
import os
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, replace
from decimal import Decimal as D
from fractions import Fraction as F
from pathlib import Path
from time import monotonic

from app.domain.decimal_math import (
    BUY_SHARE_INCREMENT,
    exact_sum,
    fraction_to_decimal_preserving_sign,
    share_quantity_floor,
)
from app.domain.financial_inputs import FinancialInputs, lot_realized_pl_fraction
from app.domain.portfolio_accounting import (
    ConsolidatedLeg,
    LotAllocation,
    planning_mark_fraction_from_inputs,
)
from app.optimizer.core import OptimizerRequest, optimize_worker
from app.optimizer.runtime import BoundedValidationExecutor, WorkerExecutionError
from app.optimizer.validation import CandidateValidation, validate_candidate
from app.services.optimizer_review import validate_review
from tests.optimizer_baseline_corpus import canonical_checksum, manifest_row
from tests.optimizer_search_cases import requests
from tests.optimizer_search_trial import Record, economics, trial


def matrix() -> dict[str, FinancialInputs]:
    original = requests()
    rows = {}
    for seed in (4602500, 4602503):
        x = original[f"scale-{seed}-12"].inputs
        rows[f"{seed}-current"] = x
        for orders in (12, 20, 50, 100, 462):
            settings = replace(
                x.policy.settings,
                max_sell_tickers_per_batch=len(x.positions),
                max_sell_lots_per_batch=len(x.lots),
                max_total_orders_per_batch=orders,
            )
            y = replace(x, policy=replace(x.policy, settings=settings), source_checksum=None)
            rows[f"{seed}-{orders}"] = replace(y, source_checksum=canonical_checksum(y))
    return rows


def witness(x: FinancialInputs) -> tuple[ConsolidatedLeg, ...]:
    """Construct one loss-only basket for these books, not a solver or a general planner."""
    settings = x.policy.settings
    cap = settings.max_total_orders_per_batch
    lots_left = settings.max_sell_lots_per_batch
    tickers = settings.max_sell_tickers_per_batch
    assert cap
    assert lots_left
    assert tickers
    stocks = {p.ticker for p in x.positions if p.asset_type == "EQUITY"}
    prices: dict[str, F] = {}
    for quote in x.quotes:
        mark = planning_mark_fraction_from_inputs(x, quote.ticker)
        assert mark
        prices[quote.ticker] = mark
    by_name: defaultdict[str, list[LotAllocation]] = defaultdict(list)
    for lot in x.lots:
        if (
            lot.ticker in stocks
            and lot_realized_pl_fraction(lot, lot.shares, prices[lot.ticker]) <= 0
        ):
            by_name[lot.ticker].append(LotAllocation(lot.broker_lot_id, lot.shares))
    notionals = {k: prices[k] * sum(F(lot.shares) for lot in group) for k, group in by_name.items()}
    sells: list[ConsolidatedLeg] = []
    for key in sorted(by_name, key=lambda k: (-notionals[k], k)):
        if len(sells) == min(tickers, cap) or not lots_left:
            break
        selected = tuple(
            sorted(by_name[key], key=lambda a: (-a.shares, a.broker_lot_id))[:lots_left]
        )
        qty = exact_sum(a.shares for a in selected)
        sells.append(
            ConsolidatedLeg(
                f"sell:{key}",
                "SELL",
                key,
                qty,
                fraction_to_decimal_preserving_sign(prices[key]),
                selected,
                group_ids=(f"sale:{key}",),
            )
        )
        lots_left -= len(selected)

    # After an earlier batch there may also be international ETF holdings.
    opening = {"us": F(0), "intl": F(0)}
    for p in x.positions:
        assert p.assignment
        opening[p.assignment.sleeve_key] += F(p.shares) * prices[p.ticker]
    total = sum(opening.values(), F(x.account.cash_usd))
    targets = {s.key: total * F(s.target_pct or 0) / 100 for s in x.policy.allocation.sleeves}
    floor = {
        s.key: targets[s.key] - total * F(s.drift_band_pp or 0) / 100
        for s in x.policy.allocation.sleeves
    }
    ranked = {s.sleeve_key: s.ticker for s in x.policy.allocation.allowed_securities}
    for reserve in range(len(ranked) + 1):
        legs = sells[: cap - reserve]
        proceeds = sum(F(l.shares) * prices[l.ticker] for l in legs)
        cash = F(x.account.cash_usd) + proceeds
        settled = F(x.account.settled_buying_power_usd) + proceeds
        held = {**opening, "us": opening["us"] - proceeds}
        quantities: defaultdict[str, D] = defaultdict(D)
        for goal in (floor, targets):
            for sleeve in ("us", "intl"):
                ticker = ranked[sleeve]
                price = prices[ticker]
                spend = min(settled, cash - goal["cash"], goal[sleeve] - held[sleeve])
                if spend <= 0:
                    continue
                shares = share_quantity_floor(spend, price, BUY_SHARE_INCREMENT)
                if shares:
                    quantities[ticker] += shares
                    amount = F(shares) * price
                    held[sleeve] += amount
                    cash -= amount
                    settled -= amount
        if len(legs) + len(quantities) <= cap:
            return (
                *legs,
                *(
                    ConsolidatedLeg(
                        f"buy:{ticker}",
                        "BUY",
                        ticker,
                        shares,
                        fraction_to_decimal_preserving_sign(prices[ticker]),
                        depends_on_leg_ids=tuple(l.leg_id for l in legs),
                        sequence=1,
                        group_ids=tuple(l.group_ids[0] for l in legs),
                    )
                    for ticker, shares in quantities.items()
                ),
            )
    raise AssertionError("no room for funding")


async def extended(x: FinancialInputs, seconds: int = 60) -> Record:
    """One longer offline call. Leave the 10 s production supervisor untouched."""
    assert seconds in (60, 300)
    validator = BoundedValidationExecutor(max_workers=1)
    row: Record = {"winner": None, "first": None, "owners": {}, "jobs": []}
    job: Record = {"name": "native"}
    row["jobs"].append(job)
    start = monotonic()
    try:
        with ProcessPoolExecutor(max_workers=1, mp_context=mp.get_context("spawn")) as pool:
            cutoff = start + seconds - 2
            work = pool.submit(optimize_worker, OptimizerRequest(x), cutoff)
            try:
                candidate = work.result(timeout=max(0, cutoff - monotonic()))
            except TimeoutError:
                pool.kill_workers()
                for process in mp.active_children():
                    process.join()
                raise
        job["supervisor"] = monotonic() - start
        job["status"] = candidate.status
        job["candidate"] = candidate
        meta = candidate.metadata
        assert meta.source_checksum == x.source_checksum
        assert meta.input_generation == x.source_generation
        row["stop"] = candidate.status
        if job["supervisor"] >= seconds - 2:
            row["stop"] = "late_worker"
        elif candidate.status in ("ready", "no_trade") or (
            candidate.status == "search_incomplete" and candidate.legs
        ):
            assert (candidate.status == "no_trade") == (not candidate.legs)
            result = await validator.run(
                validate_review,
                x,
                candidate.legs,
                meta.cash_only_legs,
                meta.loss_first_legs,
                deadline=start + seconds,
            )
            assert isinstance(result, tuple)
            owner, cash = result
            assert isinstance(owner, CandidateValidation)
            assert cash is None or isinstance(cash, CandidateValidation)
            first = monotonic() - start
            if owner.accepted and first < seconds:
                row["first"] = first
                row["winner"] = "native"
                row["owners"]["native"] = owner
                if owner.loss_first:
                    row["owners"]["native:loss"] = owner.loss_first
                if cash:
                    job["cash"] = cash
            else:
                job["rejected"] = owner.reasons
    except (TimeoutError, WorkerExecutionError) as err:
        row.update(stop=type(err).__name__, error=str(err))
    finally:
        await validator.aclose()
    row["wall"] = monotonic() - start
    if row["wall"] >= seconds and row["winner"]:
        row.update(winner=None, stop="late")
    if "candidate" in job:
        job["candidate"] = asdict(job["candidate"])
    if "cash" in job:
        job["cash"] = economics(x, job["cash"])
    row["owners"] = {k: economics(x, v) for k, v in row["owners"].items()}
    return row


async def measure_witness(x: FinancialInputs) -> Record:
    legs = witness(x)
    executor = BoundedValidationExecutor(max_workers=1)
    row: Record = {"legs": [asdict(leg) for leg in legs], "owner": None}
    start = monotonic()
    try:
        owner = await executor.run(validate_candidate, x, legs, deadline=start + 10)
        assert isinstance(owner, CandidateValidation)
        row["reasons"] = owner.reasons
        if owner.accepted and monotonic() < start + 10:
            assert owner.evaluation
            assert not owner.evaluation.gross_gain_usd
            row["owner"] = economics(x, owner)
    except (TimeoutError, WorkerExecutionError) as err:
        row["error"] = type(err).__name__
    finally:
        await executor.aclose()
    return row


async def run(cases: dict[str, FinancialInputs], dest: Path) -> None:
    assert len(cases) == 12
    dest.mkdir()
    start = monotonic()
    end = start + 1500
    cutoff = set()
    for seconds in (0, 10, 60):
        names = [k for k in cases if seconds != 60 or k in cutoff]
        for repeat in range(1, 2 if not seconds else 3):
            for name in names if repeat == 1 else reversed(names):
                if monotonic() + (seconds or 10) + 3 >= end:
                    print("slot exhausted", flush=True)
                    return
                x = cases[name]
                key = f"{seconds}-{repeat}-{name}"
                offset = monotonic() - start
                print("start", key, offset, flush=True)
                load = os.getloadavg()
                if not seconds:
                    row = await measure_witness(x)
                elif seconds == 10:
                    row = await trial(OptimizerRequest(x), "A", 10)
                    if (
                        row["stop"] in ("WorkerTimeoutError", "worker_deadline", "late")
                        or row["jobs"][0].get("status") == "search_incomplete"
                    ):
                        cutoff.add(name)
                else:
                    row = await extended(x)
                row.update(
                    case=name,
                    sha=x.source_checksum,
                    seconds=seconds,
                    repeat=repeat,
                    load=load,
                    offset=offset,
                    elapsed=monotonic() - start - offset,
                )
                with gzip.open(dest / f"{key}.json.gz", "xt") as out:
                    json.dump(row, out, default=str, separators=(",", ":"))
                    out.write("\n")
                print(
                    "finish", key, row.get("stop", row.get("reasons")), row.get("wall"), flush=True
                )
                assert not mp.active_children()
                if seconds and "rejected" in row["jobs"][0]:
                    raise AssertionError("owner rejection of worker result")
    print("finished in", monotonic() - start, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=Path)
    args = parser.parse_args()
    rows = matrix()
    if args.record:
        asyncio.run(run(rows, args.record))
    else:
        for name, x in rows.items():
            print(
                json.dumps(
                    manifest_row("order-sweep", name, int(name[:7]), x), default=str, sort_keys=True
                )
            )
