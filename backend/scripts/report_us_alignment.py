"""Owner-only local calibration check. No broker, network, migrations, or named holdings."""

from __future__ import annotations

import argparse
import json
import sqlite3
from fractions import Fraction
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import Account, Policy, SyncState
from app.domain.decimal_math import fraction_to_decimal
from app.domain.financial_inputs import FinancialInputs
from app.domain.portfolio_accounting import BasketValidationError, evaluate_portfolio
from app.domain.trade_dates import current_eastern_trade_date
from app.domain.us_exposure import compare_stock_exposure
from app.services.financial_input_loader import load_financial_inputs


def alignment_report(inputs: FinancialInputs) -> dict[str, object]:
    report: dict[str, object] = {
        "evaluation_date": inputs.proposed_trade_date.isoformat(),
        "benchmark": inputs.policy.stock_exit_limits.benchmark,
        "alignment": None,
    }
    try:
        evaluation = evaluate_portfolio(inputs)
    except BasketValidationError as error:
        return {**report, "blocker": error.code}
    if not evaluation.transition or not evaluation.transition.stock_exit:
        return {**report, "blocker": "unresolved_us_allocation"}
    report["direct_equities"] = evaluation.transition.direct_equity_count
    if evaluation.transition.stock_exit.already_exited:
        return {**report, "already_exited": True}
    alignment = compare_stock_exposure(inputs, evaluation)
    if not alignment:
        return {**report, "guidance": "IVV comparison unavailable. Refresh ETF look-through."}
    opening = alignment.opening

    def percent(value: Fraction) -> str:
        return str(fraction_to_decimal(abs(value) * 100))

    sector = opening.largest_sector
    report["ivv_as_of_date"] = alignment.as_of_date.isoformat()
    report["warnings"] = alignment.warnings
    report["alignment"] = {
        "max_absolute_ticker_gap_pp": percent(opening.tickers[opening.largest_ticker]),
        "max_absolute_sector_gap_pp": percent(opening.sectors[sector]) if sector else None,
        "unknown_sector_pct": percent(opening.unclassified_usd / opening.total_usd),
    }
    return report


def read_report(path: Path) -> dict[str, object]:
    # Do not use the app's normal engine: it sets WAL and adjusts filesystem permissions.
    uri = path.resolve().as_uri() + "?mode=ro"
    engine = create_engine(
        "sqlite://", creator=lambda: sqlite3.connect(uri, uri=True, autocommit=False)
    )
    try:
        with Session(engine) as session:
            account = session.get(Account, 1)
            state = session.get(SyncState, 1)
            policy = session.get(Policy, 1)
            if not account or not state or not state.complete or not policy:
                return {"alignment": None, "blocker": "need_synced_portfolio_and_saved_policy"}
            inputs = load_financial_inputs(
                session,
                account,
                state,
                policy,
                current_eastern_trade_date(),
                include_tax_lots=False,
                include_transactions=False,
                require_resolved_assignments=False,
            )
            return alignment_report(inputs)
    finally:
        engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Existing current-schema SQLite file")
    try:
        print(json.dumps(read_report(parser.parse_args().database), indent=2))
    except SQLAlchemyError, ValueError, OSError:
        parser.error(
            "Cannot read the current portfolio schema. Check the database path and version."
        )
