"""Adapt shared account evaluations to portfolio response shapes."""

from __future__ import annotations

from app.domain.allocation import AllocationPolicy
from app.domain.decimal_math import fraction_to_decimal_preserving_sign
from app.domain.portfolio_accounting import PortfolioEvaluation, StockExit, TransitionSnapshot


def _snapshot_view(evaluation: PortfolioEvaluation, *, proposed: bool = False) -> dict[str, object]:
    state = evaluation.proposed if proposed else evaluation.current
    return {
        "total_portfolio_usd": str(state.portfolio_total_usd),
        "sleeve_weights_pct": {key: str(value) for key, value in state.sleeve_weights_pct},
    }


def _transition_snapshot_view(state: TransitionSnapshot) -> dict[str, object]:
    return {
        "us_sleeve_value_usd": str(state.us_sleeve_value_usd),
        "us_sleeve_whole_portfolio_pct": str(state.us_sleeve_whole_portfolio_pct),
        "etf_value_usd": str(state.etf_value_usd),
        "etf_pct": str(state.etf_pct) if state.etf_pct is not None else None,
        "direct_index_value_usd": str(state.direct_index_value_usd),
        "direct_index_pct": str(state.direct_index_pct)
        if state.direct_index_pct is not None
        else None,
        "completion_etf_value_usd": str(
            fraction_to_decimal_preserving_sign(state.completion_etf_value_usd)
        ),
    }


def _stock_exit_view(progress: StockExit) -> dict[str, object]:
    fraction = progress.retired_fraction
    return {
        "opening_usd": str(fraction_to_decimal_preserving_sign(progress.opening_usd)),
        "remaining_usd": str(fraction_to_decimal_preserving_sign(progress.remaining_usd)),
        "retired_usd": str(fraction_to_decimal_preserving_sign(progress.retired_usd)),
        "retired_pct": str(fraction_to_decimal_preserving_sign(100 * fraction))
        if fraction is not None
        else None,
        "already_exited": progress.already_exited,
        "exited_tickers": list(progress.exited_tickers),
    }


def present_portfolio_evaluation(
    evaluation: PortfolioEvaluation, *, policy: AllocationPolicy
) -> dict[str, object]:
    """Serialize allocation and transition values without redoing financial calculations."""
    target_weights = {
        key: str(value) for key, value in evaluation.allocation.target.top_level_sleeve_weights_pct
    }
    allocation: dict[str, object] = {
        "current": _snapshot_view(evaluation),
        "proposed": _snapshot_view(evaluation, proposed=True),
        "target": {"sleeve_weights_pct": target_weights},
    }
    transition = evaluation.transition
    transition_view = None
    if transition is not None:
        sleeve = next(
            (sleeve for sleeve in policy.sleeves if sleeve.key == transition.sleeve_key),
            None,
        )
        transition_label = (
            sleeve.display_name
            if sleeve is not None and sleeve.display_name
            else transition.sleeve_key
        )
        transition_view = {
            "sleeve_key": transition.sleeve_key,
            "label": transition_label,
            "current": _transition_snapshot_view(transition.current),
            "proposed_basket": _transition_snapshot_view(transition.proposed_basket)
            if transition.proposed_basket is not None
            else None,
            "target": {
                "us_sleeve_whole_portfolio_pct": str(
                    transition.target.us_sleeve_whole_portfolio_pct
                ),
                "etf_pct": str(transition.target.etf_pct),
                "direct_index_pct": str(transition.target.direct_index_pct),
            },
            "direct_equity_count": transition.direct_equity_count,
            "completion_etf_tickers": list(transition.completion_etf_tickers),
            "stock_exit": _stock_exit_view(transition.stock_exit)
            if transition.stock_exit
            else None,
            "net_out_of_us_usd": str(
                fraction_to_decimal_preserving_sign(transition.net_out_of_us_usd)
            ),
        }
    return {"allocation": allocation, "us_transition": transition_view}
