"""t-0243: frozen-price, same-day synthetic comparison. No app, persistence or broker entry point."""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import json
import multiprocessing as mp
import os
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction as F
from pathlib import Path
from time import monotonic

from app.domain.allocation import resolve_holding
from app.domain.decimal_math import fraction_to_decimal
from app.domain.financial_inputs import (
    FinancialInputs,
    LotInput,
    PositionInput,
    TransactionInput,
    lot_realized_pl_fraction,
)
from app.domain.tax import TaxProfile, evaluate_tax
from tests.optimizer_baseline_corpus import canonical_checksum
from tests.optimizer_order_sweep import extended, matrix, measure_witness
from tests.optimizer_search_trial import Record

ARCHIVE = Path(__file__).resolve().parents[2] / "docs/evidence/optimizer-order-sweep.jsonl.gz"
SEEDS = (4602500, 4602503)


def opening(cases: dict[str, FinancialInputs]) -> dict[tuple[str, str], Record]:
    assert (
        hashlib.sha256(ARCHIVE.read_bytes()).hexdigest()
        == "bfcd06485dcb16d2bdc81058d04cbfd566fc1b90f8fae00dd12b6e22518bc9d8"
    )
    with gzip.open(ARCHIVE, "rt") as src:
        rows = [json.loads(line) for line in src]
    saved = {}
    for row in rows:
        name = row["case"]
        assert row["sha"] == cases[name].source_checksum
        if not row["seconds"]:
            assert row["owner"]
            saved[name, "loss"] = row
        elif row["winner"]:
            if row["repeat"] == 1:
                saved[name, "solver"] = row
            else:
                previous = saved[name, "solver"]
                assert previous["owners"] == row["owners"]
                assert (
                    previous["jobs"][0]["candidate"]["legs"] == row["jobs"][0]["candidate"]["legs"]
                )
    return saved


def choose(
    x: FinancialInputs, loss: Record, solver: Record | None
) -> tuple[str, Record, Sequence[Record]]:
    """Use only already-validated results for this exact state; key order is lower first."""
    options = {"loss": (loss["owner"], loss["legs"])}
    assert not F(loss["owner"]["gross"])
    if solver and solver["winner"]:
        job = solver["jobs"][0]
        c = job["candidate"]
        assert c["metadata"]["source_checksum"] == x.source_checksum
        options["native"] = (solver["owners"]["native"], c["legs"])
        if "native:loss" in solver["owners"]:
            options["native:loss"] = (
                solver["owners"]["native:loss"],
                c["metadata"]["loss_first_legs"],
            )
        if "cash" in job:
            options["cash"] = (job["cash"], c["metadata"]["cash_only_legs"])

    def key(k: str) -> tuple[F, ...]:
        return tuple(F(value) for value in options[k][0]["key"])

    best = min((k for k, (o, _) in options.items() if not F(o["gross"])), key=key)
    if "native" in options:
        o = options["native"][0]
        more = F(o["retired"]) - F(options[best][0]["retired"])
        if (
            more > 0
            and (more >= x.policy.stock_exit_limits.extra_retirement_usd or not F(o["remaining"]))
            and key("native") < key(best)
        ):
            best = "native"
    owner, legs = options[best]
    return best, owner, legs


def dec(value: F) -> Decimal:
    amount = fraction_to_decimal(value)
    assert F(amount) == value
    return amount


def advance(
    origin: FinancialInputs, x: FinancialInputs, owner: Record, legs: Sequence[Record]
) -> FinancialInputs:
    """Apply a validated synthetic basket once, keeping exact basis on partial lots."""
    assert x.account.source == "FAKE"
    assert x.account.cash_usd == x.account.settled_buying_power_usd
    assert len(legs) == owner["orders"]
    assert not F(owner["fees"])
    gen = x.source_generation + 1
    marks = {q.ticker: F(q.last_usd) for q in x.quotes if q.last_usd is not None}
    sold = {a["broker_lot_id"]: F(a["shares"]) for l in legs for a in l["selected_lots"]}
    effects = {e["broker_lot_id"]: e for e in owner["effects"]}
    assert sold.keys() == effects.keys()
    assert len(sold) == owner["lots"]
    lots: list[LotInput] = []
    tx = list(x.transactions)
    cash = F(x.account.cash_usd)
    gains = F(0)
    now = x.account.as_of
    day = x.proposed_trade_date
    for lot in x.lots:
        lid = lot.broker_lot_id
        qty = F(lot.shares)
        if lid in sold:
            assert lot.broker_total_cost_usd is None  # Frozen fixture uses unit basis.
            amount = sold.pop(lid)
            assert 0 < amount <= qty
            price = marks[lot.ticker]
            realized = lot_realized_pl_fraction(lot, dec(amount), price)
            assert realized == F(effects[lid]["realized_pl_exact_usd"])
            gains += max(realized, F(0))
            qty -= amount
            assert qty == F(effects[lid]["shares_after"])
            cash += price * amount
            tx.append(
                TransactionInput(
                    f"sale-{gen}-{lid}",
                    lot.ticker,
                    "SELL",
                    now,
                    day,
                    dec(amount),
                    dec(price * amount),
                    False,
                    lid,
                    "FAKE",
                    dec(realized),
                )
            )
        if qty:
            lots.append(replace(lot, shares=dec(qty), sync_generation=gen))
    assert not sold
    assert gains == F(owner["gross"])
    for leg in legs:
        if leg["side"] == "SELL":
            continue
        ticker = leg["ticker"]
        assert ticker in ("VXUS", "VTI")
        price = marks[ticker]
        qty = F(leg["shares"])
        assert (qty * 100).denominator == 1
        cash -= qty * price
        assert cash >= 0
        lid = f"sim-{gen}-{ticker}"
        lots.append(
            LotInput(ticker, lid, day, dec(qty), dec(price), None, "FAKE", now, False, (), gen)
        )
        tx.append(
            TransactionInput(
                f"buy-{lid}",
                ticker,
                "BUY",
                now,
                day,
                dec(qty),
                dec(-qty * price),
                True,
                lid,
                "FAKE",
            )
        )
    assert cash == F(owner["cash"])

    holdings: defaultdict[str, F] = defaultdict(F)
    for lot in lots:
        holdings[lot.ticker] += F(lot.shares)
    positions = []
    for ticker, qty in holdings.items():
        security = x.security_for(ticker)
        assert security
        identity = security.identity
        assignment = resolve_holding(x.policy.allocation, identity).assignment
        assert assignment
        positions.append(
            PositionInput(
                ticker,
                identity.asset_type,
                identity.is_completion_etf,
                dec(qty),
                gen,
                now,
                dec(qty * marks[ticker]),
                assignment,
            )
        )
    assert sum((F(p.market_value_usd) for p in positions), cash) == F(owner["total"])
    assert sum(F(p.market_value_usd) for p in positions if p.asset_type == "EQUITY") == F(
        owner["remaining"]
    )

    initial = origin.policy.settings
    current = x.policy.settings
    assert current.gain_budget_usd is not None
    assert initial.max_incremental_tax_cost_usd is not None
    st = F(current.ytd_realized_st_usd) + F(owner["st"])
    lt = F(current.ytd_realized_lt_usd) + F(owner["lt"])
    profile = TaxProfile.from_policy_settings(initial)
    prior_st = F(current.ytd_realized_st_usd) - F(initial.ytd_realized_st_usd)
    prior_lt = F(current.ytd_realized_lt_usd) - F(initial.ytd_realized_lt_usd)
    prior = evaluate_tax(profile, prior_st, prior_lt).incremental_tax_cost_exact_usd
    total = evaluate_tax(
        profile, st - F(initial.ytd_realized_st_usd), lt - F(initial.ytd_realized_lt_usd)
    ).incremental_tax_cost_exact_usd
    assert prior is not None
    assert total is not None
    assert total - prior == F(owner["tax"])
    cap = F(initial.max_incremental_tax_cost_usd)
    remaining = F(current.gain_budget_usd) - gains
    assert total <= cap
    assert remaining >= 0
    policy = replace(
        current,
        ytd_realized_st_usd=dec(st),
        ytd_realized_lt_usd=dec(lt),
        gain_budget_usd=dec(remaining),
        max_incremental_tax_cost_usd=dec(min(cap, cap - total)),
    )
    after = replace(
        x,
        account=replace(x.account, cash_usd=dec(cash), settled_buying_power_usd=dec(cash)),
        policy=replace(x.policy, settings=policy),
        source_generation=gen,
        lots=tuple(lots),
        positions=tuple(positions),
        transactions=tuple(tx),
        quotes=tuple(replace(q, sync_generation=gen) for q in x.quotes),
    )
    return replace(after, source_checksum=canonical_checksum(after))


def check(cases: dict[str, FinancialInputs], saved: dict[tuple[str, str], Record]) -> None:
    for seed in SEEDS:
        for cap in (20, 100):
            name = f"{seed}-{cap}"
            x = cases[name]
            for method in ("loss", "best"):
                pick, o, legs = choose(
                    x, saved[name, "loss"], saved[name, "solver"] if method == "best" else None
                )
                after = advance(x, x, o, legs)
                print(name, method, pick, after.source_checksum, flush=True)


async def run(
    dest: Path, cases: dict[str, FinancialInputs], saved: dict[tuple[str, str], Record]
) -> None:
    dest.mkdir()
    start = monotonic()

    def ready(key: str, limit: int) -> None:
        if monotonic() - start + limit + 4 >= 2100:
            raise TimeoutError("combined measurement slot exhausted")
        print("start", key, monotonic() - start, flush=True)

    def store(key: str, row: Record) -> None:
        assert not mp.active_children()
        row.update(id=key, end=monotonic() - start)
        with gzip.open(dest / f"{key}.json.gz", "xt") as f:
            json.dump(row, f, default=str, separators=(",", ":"))
            f.write("\n")
        print("finish", key, row.get("stop"), row.get("pick"), row["end"], flush=True)

    for repeat, seeds in enumerate((SEEDS, SEEDS[::-1]), 1):
        for seed in seeds:
            key = f"wide-{repeat}-{seed}"
            ready(key, 300)
            x = cases[f"{seed}-462"]
            row = await extended(x, 300)
            row.update(sha=x.source_checksum, seconds=300, load=os.getloadavg())
            store(key, row)
            assert "rejected" not in row["jobs"][0]

    for seed in SEEDS:
        name = f"{seed}-20"
        origin = cases[name]
        states = {"best": origin, "loss": origin}
        for step in range(1, 6):
            cache: dict[str, Record] = {}
            for method in ("best", "loss"):
                if method not in states:
                    continue
                x = states[method]
                key = f"{seed}-{step}-{method}"
                ready(key, 70 if method == "best" else 10)
                sha = x.source_checksum
                assert sha
                record: Record = {
                    "sha": sha,
                    "step": step,
                    "method": method,
                    "load": os.getloadavg(),
                }
                solver = None
                if step == 1:
                    loss = saved[name, "loss"]
                    if method == "best":
                        solver = saved[name, "solver"]
                    record["opening"] = name
                else:
                    if sha not in cache:
                        print("witness", key, flush=True)
                        cache[sha] = await measure_witness(x)
                        record["witness"] = cache[sha]
                    else:
                        record["same_witness"] = f"{seed}-{step}-best"
                    loss = cache[sha]
                    if not loss["owner"]:
                        record["stop"] = "no_valid_witness"
                        store(key, record)
                        del states[method]
                        continue
                    if method == "best":
                        print("solver", key, flush=True)
                        solver = await extended(x)
                        record["solver"] = solver
                        if "rejected" in solver["jobs"][0]:
                            store(key, record)
                            raise AssertionError("owner rejected worker result")
                pick, o, legs = choose(x, loss, solver)
                record.update(pick=pick, stop=solver["stop"] if solver else "loss_only")
                if legs:
                    states[method] = advance(origin, x, o, legs)
                    record["after"] = states[method].source_checksum
                else:
                    del states[method]
                store(key, record)
    print("elapsed", monotonic() - start, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--record", type=Path)
    args = cli.parse_args()
    cases = matrix()
    saved = opening(cases)
    if args.record:
        asyncio.run(run(args.record, cases, saved))
    else:
        check(cases, saved)
