"""m-020 C2/C3: run the predeclared offline pairs. See docs/optimizer_search_plan.md."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from dataclasses import asdict, replace
from datetime import timedelta
from fractions import Fraction
from time import monotonic
from typing import Any

from app.domain.financial_inputs import FinancialInputs, LotInput, lot_realized_pl_fraction
from app.domain.portfolio_accounting import planning_mark_fraction_from_inputs
from app.optimizer.core import OptimizerRequest, optimize_worker
from app.optimizer.runtime import (
    BoundedValidationExecutor,
    ProcessSupervisor,
    WorkerExecutionError,
    WorkerTimeoutError,
)
from app.optimizer.validation import CandidateValidation, gain_progress_error, sale_blocker
from app.services.optimizer_review import validate_review

type Record = dict[str, Any]


def supports(x: FinancialInputs) -> dict[str, tuple[str, ...]]:
    """Propose lot IDs only. The unchanged worker sizes the basket and determines BUYs."""
    settings = x.policy.settings
    allocation = x.policy.allocation
    positions = {p.ticker: p for p in x.positions}
    identities = {s.identity.ticker: s.identity for s in x.securities}
    stock_sleeve = next((s.key for s in allocation.sleeves if s.direct_index_container), None)
    marks = {key: planning_mark_fraction_from_inputs(x, key) for key in positions}
    stocks: list[LotInput] = []
    gains: list[LotInput] = []
    funds: list[LotInput] = []
    values: dict[str, Fraction] = {}
    for lot in x.lots:
        mark = marks[lot.ticker]
        if mark is None:
            continue
        value = Fraction(lot.shares) * mark
        gain = lot_realized_pl_fraction(lot, lot.shares, mark)
        position = positions[lot.ticker]
        if sale_blocker(position, identities[lot.ticker], gain, value, settings, stock_sleeve):
            continue
        values[lot.broker_lot_id] = value
        if position.asset_type != "EQUITY":
            funds.append(lot)
        elif gain <= 0:
            stocks.append(lot)
        elif settings.gain_budget_usd != 0:
            gains.append(lot)
    for pool in (stocks, gains, funds):
        pool.sort(key=lambda lot: (-values[lot.broker_lot_id], lot.broker_lot_id))

    lots = settings.max_sell_lots_per_batch
    tickers = settings.max_sell_tickers_per_batch
    orders = settings.max_total_orders_per_batch
    assert lots
    assert tickers
    assert orders

    def pack(pool: list[LotInput]) -> tuple[str, ...]:
        names: set[str] = set()
        selected: list[str] = []
        for lot in pool:
            if lot.ticker not in names and len(names) >= min(tickers, orders - 1):
                continue
            names.add(lot.ticker)
            selected.append(lot.broker_lot_id)
            if len(selected) == lots:
                break
        return tuple(selected)

    result: dict[str, tuple[str, ...]] = {}
    first = pack(stocks)
    if first:
        result["stocks"] = first
        swap = pack([lot for lot in stocks if lot.broker_lot_id != first[-1]])
        if len(swap) == len(first):
            result["swap-in"] = swap
        if gains:
            joint = pack([gains[0], *stocks])
            if len(joint) > 1:
                result["joint"] = joint
    if funds:
        trigger = funds[0]
        assignment = positions[trigger.ticker].assignment
        active = any(
            s.target_pct and assignment and s.key == assignment.sleeve_key
            for s in allocation.sleeves
        )
        bundle = tuple(
            lot.broker_lot_id
            for lot in x.lots
            if lot.ticker == trigger.ticker
            and (lot == trigger or lot.acquired_date >= x.proposed_trade_date - timedelta(days=30))
        )
        if orders >= 1 + int(active) and len(bundle) <= lots and set(bundle) <= values.keys():
            result["fund"] = bundle
    return result


def economics(x: FinancialInputs, owner: CandidateValidation) -> Record:
    e, tax = owner.evaluation, owner.tax
    assert owner.accepted
    assert e
    assert tax
    after = e.proposed_exact
    stock = e.transition.stock_exit if e.transition else None
    values = dict(after.sleeve_values_usd)
    funds = {p.ticker for p in x.positions if p.asset_type != "EQUITY"}
    fund_pl = [effect.realized_pl_exact_usd for effect in e.lot_effects if effect.ticker in funds]
    assert all(p is not None and p < 0 for p in fund_pl)
    return {
        "key": owner.outcome_key,
        "cash": after.cash_usd,
        "total": after.portfolio_total_usd,
        "sleeve_pp": {
            s.key: 100 * values.get(s.key, Fraction()) / after.portfolio_total_usd
            - Fraction(s.target_pct or 0)
            for s in x.policy.allocation.sleeves
        },
        "retired": e.retired_usd,
        "exits": stock.exited_tickers if stock else (),
        "remaining": stock.remaining_usd if stock else None,
        "gross": e.gross_gain_usd,
        "fund_gains": sum(p for p in fund_pl if p is not None and p > 0),
        "harvest": owner.harvest_values_usd,
        "st": e.realized_st_exact_usd,
        "lt": e.realized_lt_exact_usd,
        "tax": tax.incremental_tax_cost_exact_usd,
        "benefit": owner.estimated_tax_benefit_usd,
        "fees": owner.estimated_trading_cost_usd,
        "orders": owner.outcome_key[6],
        "lots": e.selected_lots_count,
        "effects": [asdict(row) for row in e.lot_effects],
        "reviews": [asdict(row) for row in owner.wash_history_reviews],
        "ivv": asdict(owner.alignment) if owner.alignment else None,
    }


def best(
    x: FinancialInputs, contenders: dict[str, CandidateValidation]
) -> tuple[str, str | None, dict[str, str]]:
    # Never qualify a gain against the weaker comparator of a restricted support.
    losses = {
        name: c
        for name, c in contenders.items()
        if c.evaluation and not c.evaluation.gross_gain_usd
    }
    baseline = min(losses, key=lambda k: losses[k].outcome_key, default=None)
    rejected = {}
    for name, checked in contenders.items():
        assert checked.accepted
        assert checked.evaluation
        if error := gain_progress_error(
            x, checked.evaluation, losses[baseline] if baseline else None
        ):
            rejected[name] = error
    winner = min(
        (k for k in contenders if k not in rejected), key=lambda k: contenders[k].outcome_key
    )
    return winner, baseline, rejected


async def solve(
    request: OptimizerRequest,
    supervisor: ProcessSupervisor,
    validator: BoundedValidationExecutor,
    job: Record,
    reserve: float,
    deadline: float,
) -> CandidateValidation | None:
    start = monotonic()
    run = await supervisor.run(
        request, optimize_worker, timeout_seconds=job["budget"], validation_reserve_seconds=reserve
    )
    job["supervisor"] = monotonic() - start
    candidate = run.value
    meta = candidate.metadata
    x, selected = request.inputs, request.sell_lot_ids
    assert (meta.source_checksum, meta.input_generation) == (x.source_checksum, x.source_generation)
    job.update(status=candidate.status, candidate=candidate)
    incumbent = candidate.status == "search_incomplete" and candidate.legs and selected is None
    if candidate.status not in {"ready", "no_trade"} and not incumbent:
        return None
    assert (candidate.status == "no_trade") == (not candidate.legs)
    actual = sorted(a.broker_lot_id for leg in candidate.legs for a in leg.selected_lots)
    if selected is not None and actual != sorted(selected):
        job["rejected"] = "selection_not_fulfilled"
        return None
    limit = min(deadline, run.overall_deadline)
    result = await validator.run(
        validate_review,
        x,
        candidate.legs,
        meta.cash_only_legs if selected is None else None,
        meta.loss_first_legs,
        deadline=limit,
    )
    assert isinstance(result, tuple)
    owner, cash = result
    assert isinstance(owner, CandidateValidation)
    if not owner.accepted:
        job["rejected"] = owner.reasons
        return None
    if monotonic() >= limit:
        raise WorkerTimeoutError("late owner result")
    if cash is not None:
        job["cash"] = cash
    return owner


async def trial(request: OptimizerRequest, arm: str, seconds: float) -> Record:
    x = request.inputs
    supervisor = ProcessSupervisor(max_workers=1)
    validator = BoundedValidationExecutor(max_workers=1)
    jobs: list[Record] = []
    checked: dict[str, CandidateValidation] = {}
    winner = baseline = first = None
    excluded: dict[str, str] = {}
    reserve = 0.6 if seconds < 10 else 2.0
    stop = "exhausted"
    start = monotonic()
    deadline = start + seconds
    plans = {"native": request.sell_lot_ids}
    try:
        while len(jobs) < len(plans):
            label, selected = list(plans.items())[len(jobs)]
            now = monotonic()
            budget = min(10.0, deadline - now)
            # Do not risk the incumbent on a job unlikely to fit. Include cleanup margin.
            if jobs:
                budget = min(10.0, deadline - now - 0.25)
                if budget <= max(reserve, jobs[0]["elapsed"]):
                    stop = "time_guard"
                    break
            job: Record = {
                "name": label,
                "selected": selected,
                "start": now - start,
                "budget": budget,
            }
            jobs.append(job)
            try:
                owner = await solve(
                    replace(request, sell_lot_ids=selected),
                    supervisor,
                    validator,
                    job,
                    reserve,
                    deadline,
                )
                if job["status"] == "deadline_exceeded":
                    stop = "worker_deadline"
                    break
                if owner is not None:
                    if first is None:
                        first = monotonic() - start
                    checked[label] = owner
                    if owner.loss_first is not None:
                        checked[label + ":loss"] = owner.loss_first
                    if label == "native":
                        winner = label
                        baseline = "native:loss" if owner.loss_first else None
                    else:
                        winner, baseline, excluded = best(x, checked)
                    job["incumbent"] = winner
                if label == "native" and arm == "B" and request.sell_lot_ids is None:
                    plans.update(supports(x))
            except (WorkerTimeoutError, WorkerExecutionError) as error:
                stop = type(error).__name__
                job["error"] = str(error)
                break
            finally:
                job["elapsed"] = monotonic() - now
                assert not supervisor.active_workers
    finally:
        await supervisor.aclose()
        await validator.aclose()
    wall = monotonic() - start
    if wall >= seconds:
        if winner:
            stop = "late"
        winner = None
    for job in jobs:
        if "candidate" in job:
            job["candidate"] = asdict(job["candidate"])
        if "cash" in job:
            job["cash"] = economics(x, job["cash"])
    return {
        "stop": stop,
        "wall": wall,
        "first": first,
        "winner": winner,
        "baseline": baseline,
        "plans": plans,
        "jobs": jobs,
        "excluded": excluded,
        "owners": {key: economics(x, value) for key, value in checked.items()},
    }


async def record(controls: bool) -> None:
    from tests.optimizer_search_cases import manifest, requests

    assert (
        hashlib.sha256((manifest() + "\n").encode()).hexdigest()
        == "c187d807c522c704c2569debd53968bef664170abf553b0761ea0a38098ab523"
    )
    cases = requests()
    if controls:
        matrix = [(k, 10) for k in cases if not k.startswith("scale-")]
    else:
        matrix = [
            (k, t)
            for k in cases
            if k.startswith("scale-") and k.endswith("-6")
            for t in (10, 60, 300)
        ]
        matrix += [(k, 60) for k in cases if k.endswith("-12")]
        matrix += [("scale-4602500-6", t) for t in (3.8, 2.3)]
    assert len(matrix) == (18 if controls else 10)
    end = monotonic() + (720 if controls else 1080)
    for repetition, arms in enumerate(("AB", "BA"), 1):
        for name, seconds in matrix:
            for arm in arms:
                if monotonic() + min(seconds, 50) + 2 >= end:
                    raise TimeoutError("slot exhausted")
                request = cases[name]
                row = {
                    "case": name,
                    "seconds": seconds,
                    "arm": arm,
                    "repeat": repetition,
                    "sha": request.inputs.source_checksum,
                    "load": os.getloadavg(),
                }
                row.update(await trial(request, arm, seconds))
                print(json.dumps(row, default=str, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("controls", "scale"))
    asyncio.run(record(parser.parse_args().stage == "controls"))
