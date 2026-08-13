"""Deterministic transaction-cost scenarios from trade activity."""

from __future__ import annotations

from app.schemas.domain import PerformanceMetrics, TradeRecord


DEFAULT_BPS_SCENARIOS = (1.0, 5.0, 10.0)


def estimate_round_trip_cost_frac(n_trades: int, bps_per_side: float) -> float:
    """
    Simplified model: each trade pays bps on entry and exit vs unit notional.

    Cost fraction ≈ n_trades * 2 * (bps/10000).
    Assumption: unit notional per trade, no leverage.
    """
    if n_trades <= 0 or bps_per_side <= 0:
        return 0.0
    return float(n_trades) * 2.0 * (bps_per_side / 10_000.0)


def apply_transaction_cost_scenarios(
    metrics: PerformanceMetrics,
    trades: list[TradeRecord],
    *,
    scenarios_bps: tuple[float, ...] = DEFAULT_BPS_SCENARIOS,
) -> PerformanceMetrics:
    n = len(trades) if trades else int(metrics.n_trades or 0)
    updates: dict[str, float | None] = {
        "gross_return": float(metrics.total_return),
        "gross_excess_return": float(metrics.excess_return),
        "gross_sharpe": float(metrics.sharpe),
    }
    if n <= 0:
        updates["estimated_transaction_cost_5bps"] = 0.0
        for bps in scenarios_bps:
            tag = f"{int(bps)}bps"
            updates[f"net_return_{tag}"] = float(metrics.total_return)
            updates[f"net_excess_return_{tag}"] = float(metrics.excess_return)
            updates[f"net_sharpe_{tag}"] = float(metrics.sharpe)
        return metrics.model_copy(update=updates)

    for bps in scenarios_bps:
        tag = f"{int(bps)}bps"
        cost = estimate_round_trip_cost_frac(n, bps)
        net_ret = float(metrics.total_return) - cost
        net_ex = float(metrics.excess_return) - cost
        if metrics.total_return > 1e-12:
            scale = max(0.0, net_ret / metrics.total_return)
            net_sharpe = float(metrics.sharpe) * scale
        else:
            net_sharpe = float(metrics.sharpe)
        updates[f"net_return_{tag}"] = net_ret
        updates[f"net_excess_return_{tag}"] = net_ex
        updates[f"net_sharpe_{tag}"] = net_sharpe
        if int(bps) == 5:
            updates["estimated_transaction_cost_5bps"] = cost

    return metrics.model_copy(update=updates)


def classify_cost_survival(metrics: PerformanceMetrics) -> str | None:
    net = metrics.net_excess_return_5bps
    gross = metrics.gross_excess_return
    if net is None or gross is None:
        return None
    if gross <= 0 and net <= 0:
        return None
    if net > 0:
        return "EDGE_SURVIVES_COSTS"
    if gross > 0 >= net:
        return "EDGE_DISAPPEARS_AFTER_COSTS"
    return "EDGE_WEAKENS_AFTER_COSTS"
