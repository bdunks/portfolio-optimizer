"""Synthetic t-0216 corpus and serial recorder; see docs/optimizer_baseline_corpus.md."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from dataclasses import asdict, replace
from datetime import timedelta
from decimal import Decimal as D
from time import monotonic
from typing import Any

from app.domain.allocation import (
    AllocationSleeve,
    AllowedSecurity,
    SecurityIdentity,
    SleeveAssignment,
)
from app.domain.financial_inputs import FinancialInputs, PolicySettings, SecurityInput
from app.domain.portfolio_accounting import ConsolidatedLeg
from app.optimizer.core import OptimizerRequest, optimize_worker
from app.optimizer.runtime import ProcessSupervisor, WorkerExecutionError, WorkerTimeoutError
from app.optimizer.validation import validate_candidate
from tests.optimizer_benchmark_fixture import build_optimizer_benchmark_inputs
from tests.optimizer_quality_cases import build_small_quality_cases
from tests.optimizer_test_support import inputs as small_inputs
from tests.test_optimizer_candidate_starvation import _frozen_case


def canonical_checksum(inputs: FinancialInputs) -> str:
    payload = replace(inputs, source_checksum=None).to_provenance()
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _policy_case(
    inputs: FinancialInputs, case_id: str, settings: PolicySettings
) -> FinancialInputs:
    return replace(
        inputs,
        source_checksum=None,
        policy=replace(inputs.policy, revision_id=case_id, settings=settings),
    )


def _tiny_case(cleanup: D, *, harvest: bool) -> FinancialInputs:
    # Frozen B/D/R constructions from docs/optimizer_tiny_buys.md.
    x = small_inputs()
    main, cash = x.policy.allocation.sleeves
    allowed = (
        AllowedSecurity("NEWETF", "equity", 0),
        AllowedSecurity("MAINALT", "equity", 1),
        AllowedSecurity("SATETF", "sat", 0),
        AllowedSecurity("SATALT", "sat", 1),
    )
    allocation = replace(
        x.policy.allocation,
        allowed_securities=allowed,
        sleeves=(
            replace(main, drift_band_pp=D(1)),
            AllocationSleeve("sat", target_pct=D(".014"), drift_band_pp=D(".02")),
            replace(cash, target_pct=D("9.986"), drift_band_pp=D(1)),
        ),
    )
    usd = D("9998.60") if harvest else D(10000)
    return replace(
        x,
        account=replace(x.account, cash_usd=usd, settled_buying_power_usd=usd),
        securities=tuple(SecurityInput(SecurityIdentity(a.ticker, "ETF")) for a in allowed),
        quotes=tuple(replace(x.quotes[0], ticker=a.ticker) for a in allowed),
        positions=(
            replace(
                x.positions[0],
                ticker="SATETF",
                asset_type="ETF",
                shares=D(".014"),
                market_value_usd=D("1.4"),
                assignment=SleeveAssignment("sat"),
            ),
        )
        if harvest
        else (),
        lots=(
            replace(
                x.lots[0],
                ticker="SATETF",
                broker_lot_id="sat-loss",
                shares=D(".014"),
                adjusted_unit_basis_usd=D(1000),
            ),
        )
        if harvest
        else (),
        exposures=(),
        policy=replace(
            x.policy,
            allocation=allocation,
            settings=replace(
                x.policy.settings,
                objective_allocation_weight=D(".5") - cleanup,
                objective_tax_weight=D(".5"),
                objective_cleanup_weight=cleanup,
                max_total_orders_per_batch=3 if harvest else 2,
            ),
        ),
    )


def _di_case(loss_basis: int) -> FinancialInputs:
    # t-0212 A/B's per-share gain/loss and holding terms; add an explicit ETF-mix target.
    x = small_inputs()
    lots = tuple(
        replace(
            x.lots[0],
            broker_lot_id=f"synthetic-{term}",
            shares=D(5),
            acquired_date=x.proposed_trade_date - timedelta(days=days),
            adjusted_unit_basis_usd=D(basis),
        )
        for term, days, basis in (("st", 100, 40), ("lt", 500, loss_basis))
    )
    return replace(
        x,
        lots=lots,
        policy=replace(
            x.policy,
            allocation=replace(x.policy.allocation, us_etf_target_pct=D(100)),
            settings=replace(
                x.policy.settings,
                objective_allocation_weight=D(".5"),
                objective_cleanup_weight=D(".25"),
                objective_tax_weight=D(".25"),
                target_retained_net_loss_usd=D(3000),
            ),
        ),
    )


def cases() -> list[tuple[str, str, int | None, FinancialInputs]]:
    rows: list[tuple[str, str, int | None, FinancialInputs]] = [
        ("small", case.case_id, case.seed, case.inputs) for case in build_small_quality_cases()
    ]
    rows.extend(
        (
            "scale21",
            f"seed-{seed}:{scenario}",
            seed,
            build_optimizer_benchmark_inputs(seed, scenario),
        )
        for scenario in ("baseline", "replacement_buy", "recent_loss")
        for seed in range(4602500, 4602507)
    )
    scale = next(row[3] for row in rows if row[1] == "seed-4602500:baseline")
    positions = scale.positions[:40]
    held = {p.ticker for p in positions}
    rows.append(
        (
            "controls",
            "medium-40",
            4602500,
            replace(
                scale,
                source_checksum=None,
                positions=positions,
                lots=tuple(lot for lot in scale.lots if lot.ticker in held),
                transactions=tuple(tx for tx in scale.transactions if tx.ticker in held),
            ),
        )
    )
    exit_allocation = replace(
        scale.policy.allocation,
        sleeves=(
            *scale.policy.allocation.sleeves,
            AllocationSleeve("exit", target_pct=D(0), drift_band_pp=D(0)),
        ),
    )
    rows.append(
        (
            "stress",
            "t-0206-large-with-exit-v1",
            4602500,
            replace(
                scale,
                source_checksum=None,
                policy=replace(
                    scale.policy,
                    revision_id="t-0206-large-with-exit-v1",
                    allocation=exit_allocation,
                ),
                positions=tuple(
                    replace(p, assignment=SleeveAssignment("exit"))
                    if p.ticker in {"VB", "VXF"}
                    else p
                    for p in scale.positions
                ),
            ),
        )
    )
    starve = _frozen_case()
    rows.append(("controls", "t-0205-cross-sleeve-starvation", None, starve))
    settings = starve.policy.settings
    municipal = _policy_case(
        starve,
        "t-0206-municipal-preferred-v1",
        replace(settings, objective_band_weight=D(".65"), objective_cleanup_weight=D(".10")),
    )
    rows.append(("controls", "t-0206-municipal-preferred-v1", None, municipal))
    for case_id, limits in (
        ("tight-tickers", replace(settings, max_sell_tickers_per_batch=1)),
        ("tight-lots", replace(settings, max_sell_lots_per_batch=1)),
        ("tight-orders", replace(settings, max_total_orders_per_batch=1)),
    ):
        rows.append(("caps", case_id, None, _policy_case(starve, case_id, limits)))
    rows.append(
        (
            "controls",
            "starvation-gap-7d",
            None,
            replace(
                starve,
                source_checksum=None,
                source_metadata=replace(
                    starve.source_metadata,
                    transaction_history_end_date=starve.proposed_trade_date - timedelta(days=7),
                ),
            ),
        )
    )
    for key, cleanup, harvest in (
        ("B", D(0), False),
        ("D", D(".000001"), False),
        ("R", D(0), True),
    ):
        rows.append(("tiny", f"t-0210-{key}", None, _tiny_case(cleanup, harvest=harvest)))
    for profile, loss_basis in (("offset", 180), ("cost", 120)):
        di = _di_case(loss_basis)
        for gain in (D(0), D(60), None):
            for tax in (D(0), D(12), None):
                case_id = f"di-{profile}-gain-{gain}-tax-{tax}"
                rows.append(
                    (
                        "di",
                        case_id,
                        None,
                        _policy_case(
                            di,
                            case_id,
                            replace(
                                di.policy.settings,
                                gain_budget_usd=gain,
                                max_incremental_tax_cost_usd=tax,
                            ),
                        ),
                    )
                )
    # Matched qualifying DI/municipal losses, with and without incremental credit headroom.
    for ytd in (D(-5), D(-4000)):
        case_id = f"tlh-ytd-lt-{ytd}"
        rows.append(
            (
                "tlh",
                case_id,
                None,
                _policy_case(
                    starve,
                    case_id,
                    replace(
                        settings, ytd_realized_lt_usd=ytd, target_retained_net_loss_usd=D(4000)
                    ),
                ),
            )
        )
    return rows


def manifest_row(
    group: str, case_id: str, seed: int | None, inputs: FinancialInputs
) -> dict[str, Any]:
    canonical = canonical_checksum(inputs)
    settings = inputs.policy.settings
    return {
        "group": group,
        "id": case_id,
        "seed": seed,
        "date": inputs.proposed_trade_date,
        "policy_id": inputs.policy.revision_id,
        "generation": inputs.source_generation,
        "positions": len(inputs.positions),
        "lots": len(inputs.lots),
        "source_checksum": inputs.source_checksum
        if inputs.source_checksum != "test-checksum"
        else None,
        "canonical_sha256": canonical,
        "caps": [
            settings.max_sell_tickers_per_batch,
            settings.max_sell_lots_per_batch,
            settings.max_total_orders_per_batch,
        ],
        "gain_budget": settings.gain_budget_usd,
        "tax_cost_cap": settings.max_incremental_tax_cost_usd,
    }


async def measure(
    supervisor: ProcessSupervisor, inputs: FinancialInputs, seconds: float, reserve: float
) -> dict[str, Any]:
    started = monotonic()
    try:
        run = await supervisor.run(
            OptimizerRequest(inputs),
            optimize_worker,
            timeout_seconds=seconds,
            validation_reserve_seconds=reserve,
        )
    except (WorkerTimeoutError, WorkerExecutionError) as error:
        return {
            "status": type(error).__name__,
            "wall_seconds": monotonic() - started,
            "error": str(error),
        }
    returned = monotonic()
    candidate = run.value
    owner = validate_candidate(inputs, candidate.legs, deadline=run.overall_deadline)
    ended = monotonic()
    return {
        "status": candidate.status,
        "wall_seconds": ended - started,
        "supervisor_seconds": returned - started,
        "validation_seconds": ended - returned,
        "validated_before_deadline": ended < run.overall_deadline,
        "legs": [asdict(leg) for leg in candidate.legs],
        "metadata": asdict(candidate.metadata),
        "owner": asdict(owner),
        "no_trade_owner": asdict(validate_candidate(inputs, ())),
    }


def _omission_witness(inputs: FinancialInputs) -> dict[str, Any]:
    # Freeze the known D basket independently of what the current worker selects.
    main = ConsolidatedLeg("buy:NEWETF", "BUY", "NEWETF", D(90), D(100), sequence=1)
    tiny = ConsolidatedLeg("buy:SATETF", "BUY", "SATETF", D(".01"), D(100), sequence=1)
    return {
        label: {
            "legs": [asdict(leg) for leg in legs],
            "owner": asdict(validate_candidate(inputs, legs)),
        }
        for label, legs in (
            ("with_satellite", (main, tiny)),
            ("omit_only", (main,)),
            ("omit_and_reinvest", (replace(main, shares=D("90.01")),)),
        )
    }


async def record(args: argparse.Namespace) -> None:
    supervisor = ProcessSupervisor(max_workers=1)
    try:
        for group, case_id, seed, inputs in cases():
            row = manifest_row(group, case_id, seed, inputs)
            if args.case_id is not None and case_id != args.case_id:
                continue
            if args.group is not None and group != args.group:
                continue
            if args.measure:
                # A production run and recheck get the same frozen inputs and provenance ID.
                inputs = replace(
                    inputs, source_checksum=row["source_checksum"] or row["canonical_sha256"]
                )
                seconds, reserve = (args.stress, 0.6) if args.stress is not None else (10.0, 2.0)
                row.update(budget_seconds=seconds, reserve_seconds=reserve)
                row.update(await measure(supervisor, inputs, seconds, reserve))
                if case_id == "t-0210-D":
                    row["fixed_witness"] = _omission_witness(inputs)
            print(json.dumps(row, sort_keys=True, default=str), flush=True)
    finally:
        await supervisor.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--measure",
        action="store_true",
        help="Run one serial production pass; default is input inventory only.",
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--group", choices=("small", "scale21", "controls", "caps", "tiny", "di", "tlh", "stress")
    )
    selection.add_argument("--case-id")
    parser.add_argument("--stress", type=float, choices=(3.8, 2.3))
    options = parser.parse_args()
    if options.stress is not None and (
        not options.measure or options.case_id != "t-0206-large-with-exit-v1"
    ):
        parser.error("stress requires --measure --case-id t-0206-large-with-exit-v1")
    asyncio.run(record(options))
