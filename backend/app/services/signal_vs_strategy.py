"""Signal-quality vs strategy-quality diagnostics."""

from __future__ import annotations

from app.schemas.domain import PerformanceMetrics


def signal_vs_strategy_assessment(metrics: PerformanceMetrics) -> dict[str, str | float | None]:
    """
    Distinguish event-level signal edge from portfolio implementation quality.

    These are not contradictory when event excess > 0 and portfolio excess < 0.
    """
    event_ex = metrics.event_mean_excess_return
    port_ex = metrics.excess_return
    flag = None
    interpretation = None
    causes: list[str] = []

    if event_ex is not None and event_ex > 0 and port_ex < 0:
        flag = "SIGNAL_POSITIVE_STRATEGY_WEAK"
        interpretation = (
            "The event-level effect does not currently translate into "
            "benchmark-beating portfolio performance."
        )
        # Only surface causes supported by metrics
        if metrics.n_trades >= 50 and metrics.idea_sharpe < 0.3:
            causes.append("high turnover / weak compounding (elevated trade count, poor Sharpe)")
        if metrics.idea_max_drawdown < -0.2:
            causes.append("large drawdown")
        if (metrics.estimated_transaction_cost_5bps or 0) > abs(event_ex):
            causes.append("transaction costs dominate event edge")
        indep = metrics.independent_event_count
        raw = metrics.event_count or metrics.n_trades
        if indep is not None and raw and indep < 0.6 * raw:
            causes.append("heavy same-symbol event overlap")
    elif event_ex is not None and event_ex <= 0 and port_ex <= 0:
        flag = "SIGNAL_AND_STRATEGY_WEAK"
        interpretation = "Neither event-level nor portfolio-level excess is supportive."
    elif event_ex is not None and event_ex > 0 and port_ex >= 0:
        flag = "SIGNAL_AND_STRATEGY_ALIGNED"
        interpretation = "Event-level excess and portfolio excess are directionally aligned."
    else:
        flag = None
        interpretation = "Insufficient metrics to compare signal vs strategy."

    return {
        "flag": flag,
        "interpretation": interpretation,
        "event_mean_excess_return": event_ex,
        "portfolio_excess_return": port_ex,
        "supported_causes": "; ".join(causes) if causes else None,
    }
