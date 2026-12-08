"""Performance metrics for backtest equity curves and trades."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from app.schemas.domain import EquityPoint, PerformanceMetrics, TradeRecord


def _safe_div(num: float, den: float, default: float = 0.0) -> float:
    if den == 0 or not np.isfinite(den) or not np.isfinite(num):
        return default
    return float(num / den)


def _vol_sharpe(equity: pd.Series, periods_per_year: int) -> tuple[pd.Series, float, float, float]:
    """(daily returns, annualised volatility, mean daily return, Sharpe) of a curve."""
    daily_ret = equity.pct_change().dropna()
    if not len(daily_ret):
        return daily_ret, 0.0, 0.0, 0.0
    vol = float(daily_ret.std(ddof=0) * math.sqrt(periods_per_year))
    mean_ret = float(daily_ret.mean())
    sharpe = _safe_div(mean_ret * periods_per_year, vol) if vol else 0.0
    return daily_ret, vol, mean_ret, sharpe


def max_drawdown(equity: pd.Series) -> float:
    if equity.empty:
        return 0.0
    peak = equity.cummax()
    dd = equity / peak.replace(0, np.nan) - 1.0
    val = float(dd.min()) if len(dd) else 0.0
    return val if np.isfinite(val) else 0.0


def compute_performance_metrics(
    equity_curve: list[EquityPoint],
    trades: list[TradeRecord],
    *,
    periods_per_year: int = 252,
) -> PerformanceMetrics:
    """Compute standard research metrics from equity curve + trade list."""
    if not equity_curve:
        return PerformanceMetrics(
            total_return=0.0,
            cagr=0.0,
            sharpe=0.0,
            sortino=0.0,
            max_drawdown=0.0,
            win_rate=0.0,
            n_trades=len(trades),
            average_trade_return=0.0,
            volatility=0.0,
            benchmark_return=0.0,
            excess_return=0.0,
        )

    eq = pd.Series(
        [p.equity for p in equity_curve],
        index=pd.to_datetime([p.date for p in equity_curve]),
        dtype=float,
    )
    bench = pd.Series(
        [p.benchmark_equity for p in equity_curve],
        index=eq.index,
        dtype=float,
    )

    total_return = float(eq.iloc[-1] / eq.iloc[0] - 1.0) if eq.iloc[0] else 0.0
    benchmark_return = (
        float(bench.iloc[-1] / bench.iloc[0] - 1.0) if bench.iloc[0] else 0.0
    )

    n_days = max(len(eq) - 1, 1)
    years = n_days / periods_per_year
    if years > 0 and eq.iloc[0] > 0 and eq.iloc[-1] > 0:
        cagr = float((eq.iloc[-1] / eq.iloc[0]) ** (1.0 / years) - 1.0)
    else:
        cagr = 0.0

    daily_ret, vol, mean_ret, sharpe = _vol_sharpe(eq, periods_per_year)

    # Downside deviation vs a 0% target, averaged over ALL periods
    # (not the std of losing days around their own mean).
    if len(daily_ret):
        downside_dev = float(np.sqrt(np.mean(np.minimum(daily_ret.to_numpy(), 0.0) ** 2)))
    else:
        downside_dev = 0.0
    downside_std = downside_dev * math.sqrt(periods_per_year)
    sortino = _safe_div(mean_ret * periods_per_year, downside_std) if downside_std else 0.0

    excess_return = total_return - benchmark_return
    hedged_fields: dict[str, float | str | None] = {"excess_basis": "total_minus_benchmark"}
    hedged_vals = [p.hedged_equity for p in equity_curve]
    if all(v is not None for v in hedged_vals):
        h = pd.Series(hedged_vals, index=eq.index, dtype=float)
        _, h_vol, _, h_sharpe = _vol_sharpe(h, periods_per_year)
        excess_return = float(h.iloc[-1] / h.iloc[0] - 1.0) if h.iloc[0] else 0.0
        hedged_fields = {
            "excess_basis": "hedged",
            "hedged_sharpe": h_sharpe if np.isfinite(h_sharpe) else 0.0,
            "hedged_max_drawdown": max_drawdown(h),
            "hedged_volatility": h_vol if np.isfinite(h_vol) else 0.0,
        }

    trade_returns = [t.return_pct for t in trades]
    n_trades = len(trades)
    wins = sum(1 for r in trade_returns if r > 0)
    win_rate = _safe_div(wins, n_trades) if n_trades else 0.0
    average_trade_return = float(np.mean(trade_returns)) if trade_returns else 0.0

    return PerformanceMetrics(
        total_return=total_return if np.isfinite(total_return) else 0.0,
        cagr=cagr if np.isfinite(cagr) else 0.0,
        sharpe=sharpe if np.isfinite(sharpe) else 0.0,
        sortino=sortino if np.isfinite(sortino) else 0.0,
        max_drawdown=max_drawdown(eq),
        win_rate=win_rate,
        n_trades=n_trades,
        average_trade_return=average_trade_return if np.isfinite(average_trade_return) else 0.0,
        volatility=vol if np.isfinite(vol) else 0.0,
        benchmark_return=benchmark_return if np.isfinite(benchmark_return) else 0.0,
        excess_return=excess_return if np.isfinite(excess_return) else 0.0,
        **hedged_fields,
    )
