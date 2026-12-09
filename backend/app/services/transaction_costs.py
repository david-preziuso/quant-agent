"""Deterministic transaction-cost scenarios from trade activity."""

from __future__ import annotations

import numpy as np
import pandas as pd

from app.schemas.domain import PerformanceMetrics, TradeRecord


DEFAULT_BPS_SCENARIOS = (1.0, 5.0, 10.0)

# Annual fee to borrow shares for a short sale. Liquid S&P 500 names are
# usually "general collateral" at roughly 0.25-0.5% a year; 0.5% is the
# conservative end. Charged per trading day held, on SHORT positions only.
SHORT_BORROW_BPS_PER_YEAR = 50.0
TRADING_DAYS_PER_YEAR = 252


def daily_borrow_frac(side: str) -> float:
    """Borrow cost per trading day held, as a fraction of notional."""
    if side != "SHORT":
        return 0.0
    return SHORT_BORROW_BPS_PER_YEAR / 10_000.0 / TRADING_DAYS_PER_YEAR


def borrow_cost_frac(side: str, holding_days: int) -> float:
    """Total borrow cost of a position held ``holding_days`` trading days."""
    return daily_borrow_frac(side) * max(int(holding_days), 1)


# --- Realistic per-trade costs (methodology v7) ------------------------------
#
# Daily bars carry no quotes, and range-based spread estimators (Corwin-Schultz,
# Abdi-Ranaldo) are mostly noise for S&P 500 names (half the estimates are 0,
# the rest 30-50 bps, unrelated to liquidity). So the half-spread is modelled
# from volatility and dollar volume, in the spirit of Kyle & Obizhaeva's
# invariance (spread ~ (sigma^2 / dollar volume)^(1/3)), with the coefficient
# set so typical S&P 500 names get 1.5-3.5 bps, close to their quoted spreads.
# Market impact is the square-root law for a fixed trade size. Both use only
# the 20 trading days up to the signal day.
COST_MODEL_FLAT = "FLAT"
COST_MODEL_REALISTIC = "REALISTIC"
ASSUMED_TRADE_NOTIONAL_USD = 1_000_000.0
SPREAD_COEF = 2.2
IMPACT_COEF = 0.5
COST_WINDOW = 20
# Below this average daily dollar volume a $1M position is over 20% of a day's
# trading: not something a real strategy would do (and, in S&P data, a sign of
# a bad or reused ticker). Realistic-cost tests skip such trades.
MIN_TRADABLE_DOLLAR_VOLUME = 5_000_000.0


def tradable_mask(frame: pd.DataFrame) -> np.ndarray:
    """True where the trailing 20-day dollar volume is known and at least the minimum."""
    close = pd.to_numeric(frame["close"], errors="coerce").astype(float)
    volume = pd.to_numeric(frame["volume"], errors="coerce").astype(float)
    dv = (close * volume).rolling(COST_WINDOW, min_periods=10).mean().to_numpy(dtype=float)
    return np.isfinite(dv) & (dv >= MIN_TRADABLE_DOLLAR_VOLUME)


def cost_per_side_frac(frame: pd.DataFrame, floor_bps: float) -> np.ndarray:
    """Modelled cost of one side of a trade entered after each row's close.

    half-spread + impact, never below ``floor_bps``; the floor alone where
    volume or volatility is unknown.
    """
    close = pd.to_numeric(frame["close"], errors="coerce").astype(float)
    volume = pd.to_numeric(frame["volume"], errors="coerce").astype(float)
    sigma = close.pct_change().rolling(COST_WINDOW, min_periods=10).std()
    dollar_volume = (close * volume).rolling(COST_WINDOW, min_periods=10).mean()
    dollar_volume = dollar_volume.where(dollar_volume > 0)
    half_spread = SPREAD_COEF * (sigma**2 / dollar_volume) ** (1.0 / 3.0)
    impact = IMPACT_COEF * sigma * np.sqrt(ASSUMED_TRADE_NOTIONAL_USD / dollar_volume)
    modelled = (half_spread + impact).to_numpy(dtype=float)
    floor = floor_bps / 10_000.0
    return np.where(np.isfinite(modelled), np.maximum(modelled, floor), floor)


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
    scenario_metrics: dict[float, PerformanceMetrics] | None = None,
    applied_bps_per_side: float = 0.0,
) -> PerformanceMetrics:
    """Attach gross and per-scenario net return / excess / Sharpe.

    ``metrics`` is already net of ``applied_bps_per_side`` (the plan's cost).

    Preferred path: ``scenario_metrics`` maps bps-per-side (including ``0.0``
    for gross) to metrics from re-marking the same equity curve at that cost,
    which respects position weights and gives exact Sharpe.

    Fallback (no curve): add back the applied cost, then subtract each
    scenario's cost with the unit-notional approximation.
    """
    if scenario_metrics and 0.0 in scenario_metrics and all(
        b in scenario_metrics for b in scenarios_bps
    ):
        gross_m = scenario_metrics[0.0]
        updates: dict[str, float | None] = {
            "gross_return": float(gross_m.total_return),
            "gross_excess_return": float(gross_m.excess_return),
            "gross_sharpe": float(gross_m.sharpe),
        }
        for bps in scenarios_bps:
            tag = f"{int(bps)}bps"
            m = scenario_metrics[bps]
            updates[f"net_return_{tag}"] = float(m.total_return)
            updates[f"net_excess_return_{tag}"] = float(m.excess_return)
            updates[f"net_sharpe_{tag}"] = float(m.sharpe)
            if int(bps) == 5:
                updates["estimated_transaction_cost_5bps"] = float(
                    gross_m.total_return - m.total_return
                )
        return metrics.model_copy(update=updates)

    n = len(trades) if trades else int(metrics.n_trades or 0)
    applied = estimate_round_trip_cost_frac(n, applied_bps_per_side)
    gross_ret = float(metrics.total_return) + applied
    gross_ex = float(metrics.excess_return) + applied
    updates = {
        "gross_return": gross_ret,
        "gross_excess_return": gross_ex,
        "gross_sharpe": float(metrics.sharpe),
    }
    if n <= 0:
        updates["estimated_transaction_cost_5bps"] = 0.0
        for bps in scenarios_bps:
            tag = f"{int(bps)}bps"
            updates[f"net_return_{tag}"] = gross_ret
            updates[f"net_excess_return_{tag}"] = gross_ex
            updates[f"net_sharpe_{tag}"] = float(metrics.sharpe)
        return metrics.model_copy(update=updates)

    for bps in scenarios_bps:
        tag = f"{int(bps)}bps"
        cost = estimate_round_trip_cost_frac(n, bps)
        updates[f"net_return_{tag}"] = gross_ret - cost
        updates[f"net_excess_return_{tag}"] = gross_ex - cost
        # Sharpe cannot be re-derived without the curve; leave unscaled.
        updates[f"net_sharpe_{tag}"] = None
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
