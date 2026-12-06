"""Event-study / cross-sectional backtest with event-matched benchmark excess."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from app.agents.backtesting.engine import (
    _as_date,
    _entry_price,
    evaluate_rules,
    side_gross_return,
)
from app.schemas.domain import (
    EntryRules,
    ExitRules,
    PerformanceMetrics,
    TradeRecord,
)
from app.services.features import enrich_ohlcv


def _signal_inputs(row: pd.Series) -> dict[str, float]:
    out: dict[str, float] = {}
    for key in (
        "return_1d",
        "return_5d",
        "return_10d",
        "return_20d",
        "volume_zscore_30d",
        "volatility_20d",
        "abs_return_1d",
    ):
        if key in row.index:
            val = row[key]
            try:
                f = float(val)
            except (TypeError, ValueError):
                continue
            if np.isfinite(f):
                out[key] = f
    return out


def _forward_return(
    enriched: pd.DataFrame,
    dates: list[date],
    entry_idx: int,
    horizon: int,
    side: str,
    cost_frac: float,
) -> tuple[date, date, float, float, float] | None:
    """Return (entry_date, exit_date, entry_px, exit_px, net_return) or None."""
    n = len(enriched)
    if entry_idx >= n:
        return None
    exit_idx = entry_idx + max(horizon, 1) - 1
    if exit_idx >= n:
        return None
    entry_px = _entry_price(enriched, entry_idx)
    if entry_px is None or entry_px <= 0:
        return None
    exit_px = float(enriched.iloc[exit_idx]["close"])
    if exit_px <= 0 or np.isnan(exit_px):
        return None
    net = side_gross_return(side, float(entry_px), exit_px) - 2.0 * cost_frac
    return dates[entry_idx], dates[exit_idx], float(entry_px), float(exit_px), float(net)


def _prepare_benchmark(benchmark_frame: pd.DataFrame) -> pd.DataFrame:
    """Sorted, DatetimeIndex'd copy; no-op if already prepared."""
    if (
        isinstance(benchmark_frame.index, pd.DatetimeIndex)
        and benchmark_frame.index.is_monotonic_increasing
    ):
        return benchmark_frame
    bf = benchmark_frame.sort_index().copy()
    bf.index = pd.DatetimeIndex(pd.to_datetime(bf.index))
    return bf


def benchmark_return_over_window(
    benchmark_frame: pd.DataFrame | None,
    entry_date: date,
    exit_date: date,
) -> float | None:
    """SPY (or bench) close-to-close return over the exact trade window."""
    if benchmark_frame is None or benchmark_frame.empty:
        return None
    bf = _prepare_benchmark(benchmark_frame)
    idx = bf.index
    entry_ts = pd.Timestamp(entry_date)
    exit_ts = pd.Timestamp(exit_date)
    entry_pos = idx.searchsorted(entry_ts, side="left")
    exit_pos = idx.searchsorted(exit_ts, side="right") - 1
    if entry_pos >= len(idx) or exit_pos < 0 or exit_pos >= len(idx):
        return None
    if exit_pos < entry_pos:
        return None
    entry_px = float(bf.iloc[entry_pos]["close"])
    exit_px = float(bf.iloc[exit_pos]["close"])
    if entry_px <= 0 or exit_px <= 0:
        return None
    return float(exit_px / entry_px - 1.0)


def generate_event_trades_for_symbol(
    symbol: str,
    frame: pd.DataFrame,
    entry_rules: EntryRules,
    *,
    horizons: list[int],
    transaction_cost_bps: float = 5.0,
    backtest_start: date | None = None,
    backtest_end: date | None = None,
    benchmark_frame: pd.DataFrame | None = None,
    allow_overlapping: bool = True,
) -> list[TradeRecord]:
    """
    Cross-sectional event study: every qualifying signal becomes an event.

    Unlike portfolio mode, overlapping events on the same symbol are allowed
    when allow_overlapping=True (default for sample expansion).
    """
    if frame is None or frame.empty:
        return []
    enriched = enrich_ohlcv(frame).sort_index()
    dates = [_as_date(d) for d in enriched.index]
    if benchmark_frame is not None and not benchmark_frame.empty:
        benchmark_frame = _prepare_benchmark(benchmark_frame)
    trades: list[TradeRecord] = []
    cost_frac = transaction_cost_bps / 10_000.0
    side = entry_rules.side
    n = len(enriched)
    last_signal_i = -10**9
    last_exit_date: date | None = None

    for i in range(n - 1):
        d = dates[i]
        if backtest_start is not None and d < backtest_start:
            continue
        if backtest_end is not None and d > backtest_end:
            break
        row = enriched.iloc[i]
        if not evaluate_rules(row, entry_rules.conditions, entry_rules.logic):
            continue
        if not allow_overlapping and i <= last_signal_i:
            continue

        entry_idx = i + 1
        if entry_idx >= n:
            break
        if backtest_end is not None and dates[entry_idx] > backtest_end:
            break
        # Horizon-aware non-overlap: skip if entry is still inside prior holding window
        if not allow_overlapping and last_exit_date is not None and dates[entry_idx] <= last_exit_date:
            continue

        max_exit: date | None = None
        for horizon in horizons:
            fwd = _forward_return(
                enriched, dates, entry_idx, horizon, side, cost_frac
            )
            if fwd is None:
                continue
            entry_d, exit_d, entry_px, exit_px, net = fwd
            if backtest_end is not None and exit_d > backtest_end:
                continue
            bench = benchmark_return_over_window(benchmark_frame, entry_d, exit_d)
            excess = (net - bench) if bench is not None else None
            if net > 1e-12:
                outcome = "WIN"
            elif net < -1e-12:
                outcome = "LOSS"
            else:
                outcome = "FLAT"
            trades.append(
                TradeRecord(
                    symbol=symbol.upper(),
                    entry_date=entry_d,
                    exit_date=exit_d,
                    side=side,
                    entry_price=entry_px,
                    exit_price=exit_px,
                    return_pct=net,
                    cost_bps=transaction_cost_bps * 2.0,
                    signal_date=d,
                    horizon_days=horizon,
                    signal_inputs=_signal_inputs(row),
                    benchmark_return_pct=bench,
                    excess_return_pct=excess,
                    outcome=outcome,  # type: ignore[arg-type]
                )
            )
            if max_exit is None or exit_d > max_exit:
                max_exit = exit_d
        last_signal_i = i
        if not allow_overlapping and max_exit is not None:
            last_exit_date = max_exit
    return trades


def bootstrap_mean_ci(
    values: list[float],
    *,
    n_boot: int = 1000,
    alpha: float = 0.05,
    seed: int = 42,
) -> tuple[float | None, float | None]:
    """Deterministic bootstrap percentile CI for the mean (IID)."""
    if len(values) < 2:
        return None, None
    rng = np.random.default_rng(seed)
    arr = np.asarray(values, dtype=float)
    n = len(arr)
    means = np.empty(n_boot)
    # Chunk to bound memory for large samples.
    chunk = max(1, min(n_boot, 2_000_000 // max(n, 1)))
    for s in range(0, n_boot, chunk):
        k = min(chunk, n_boot - s)
        idx = rng.integers(0, n, size=(k, n))
        means[s : s + k] = arr[idx].mean(axis=1)
    low = float(np.percentile(means, 100 * (alpha / 2)))
    high = float(np.percentile(means, 100 * (1 - alpha / 2)))
    return low, high


def block_bootstrap_mean_ci(
    values: list[float],
    block_ids: list[str] | list[date],
    *,
    n_boot: int = 1000,
    alpha: float = 0.05,
    seed: int = 42,
) -> tuple[float | None, float | None]:
    """
    Deterministic date/block-clustered bootstrap CI.

    Resamples entire blocks (e.g. signal dates) to respect temporal dependence.
    The resampled mean is sum(block sums) / sum(block sizes), identical to the
    mean of the concatenated resampled blocks, computed without building lists.
    """
    if len(values) < 2 or len(values) != len(block_ids):
        return bootstrap_mean_ci(values, n_boot=n_boot, alpha=alpha, seed=seed)
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for v, b in zip(values, block_ids):
        k = str(b)
        sums[k] = sums.get(k, 0.0) + float(v)
        counts[k] = counts.get(k, 0) + 1
    keys = list(sums.keys())
    if len(keys) < 2:
        return bootstrap_mean_ci(values, n_boot=n_boot, alpha=alpha, seed=seed)
    block_sum = np.array([sums[k] for k in keys])
    block_n = np.array([counts[k] for k in keys], dtype=float)
    m = len(keys)
    rng = np.random.default_rng(seed)
    means = np.empty(n_boot)
    chunk = max(1, min(n_boot, 2_000_000 // m))
    for s in range(0, n_boot, chunk):
        k = min(chunk, n_boot - s)
        idx = rng.integers(0, m, size=(k, m))
        means[s : s + k] = block_sum[idx].sum(axis=1) / block_n[idx].sum(axis=1)
    low = float(np.percentile(means, 100 * (alpha / 2)))
    high = float(np.percentile(means, 100 * (1 - alpha / 2)))
    return low, high


def select_non_overlapping_trades(
    trades: list[TradeRecord],
) -> list[TradeRecord]:
    """
    Per-symbol, keep events whose holding windows do not overlap.

    Prefer earlier signal_date; within a day prefer shorter horizon.
    """
    by_sym: dict[str, list[TradeRecord]] = {}
    for t in trades:
        by_sym.setdefault(t.symbol.upper(), []).append(t)
    kept: list[TradeRecord] = []
    for _sym, group in by_sym.items():
        group = sorted(
            group,
            key=lambda t: (
                t.signal_date or t.entry_date,
                t.horizon_days or 0,
                t.entry_date,
            ),
        )
        last_exit: date | None = None
        for t in group:
            if last_exit is not None and t.entry_date <= last_exit:
                continue
            kept.append(t)
            last_exit = t.exit_date
    kept.sort(key=lambda t: (t.signal_date or t.entry_date, t.symbol, t.horizon_days or 0))
    return kept


def overlapping_same_symbol(trades: list[TradeRecord]) -> bool:
    """True if any same-symbol pair has overlapping holding windows."""
    by_sym: dict[str, list[TradeRecord]] = {}
    for t in trades:
        by_sym.setdefault(t.symbol.upper(), []).append(t)
    for group in by_sym.values():
        group = sorted(group, key=lambda t: t.entry_date)
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                if b.entry_date <= a.exit_date:
                    return True
                break
    return False


# Soft floor: below this, bootstrap/inferential CIs are suppressed.
MIN_INDEPENDENT_FOR_INFERENCE = 10


def inference_available(independent_event_count: int) -> bool:
    return int(independent_event_count) >= MIN_INDEPENDENT_FOR_INFERENCE


def aggregate_event_metrics(
    trades: list[TradeRecord],
    *,
    equity_curve_metrics: PerformanceMetrics | None = None,
    use_block_bootstrap: bool = True,
) -> PerformanceMetrics:
    """
    Aggregate event-level results.

    Distinguishes:
    - portfolio excess_return (from equity curve vs continuous BH) when provided
    - event_mean_excess_return (event-matched SPY windows)
    - independent_event_* from non-overlapping same-symbol subset

    Confidence intervals are omitted when independent events are below
    MIN_INDEPENDENT_FOR_INFERENCE; descriptive means are still reported.
    """
    base = equity_curve_metrics or PerformanceMetrics(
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

    rets = [t.return_pct for t in trades]
    excesses = [
        float(t.excess_return_pct)
        for t in trades
        if t.excess_return_pct is not None and np.isfinite(t.excess_return_pct)
    ]
    block_ids = [
        (t.signal_date or t.entry_date)
        for t in trades
        if t.excess_return_pct is not None and np.isfinite(t.excess_return_pct)
    ]
    assets = {t.symbol.upper() for t in trades}
    n = len(trades)
    wins = sum(1 for r in rets if r > 0)
    win_rate = (wins / n) if n else 0.0
    mean_ret = float(np.mean(rets)) if rets else 0.0
    median_ret = float(np.median(rets)) if rets else 0.0
    std_ret = float(np.std(rets, ddof=0)) if len(rets) > 1 else 0.0
    mean_ex = float(np.mean(excesses)) if excesses else None
    median_ex = float(np.median(excesses)) if excesses else None

    indep = select_non_overlapping_trades(trades)
    indep_excesses = [
        float(t.excess_return_pct)
        for t in indep
        if t.excess_return_pct is not None and np.isfinite(t.excess_return_pct)
    ]
    indep_blocks = [
        (t.signal_date or t.entry_date)
        for t in indep
        if t.excess_return_pct is not None and np.isfinite(t.excess_return_pct)
    ]
    indep_mean = float(np.mean(indep_excesses)) if indep_excesses else None
    can_infer = inference_available(len(indep))

    if can_infer:
        if use_block_bootstrap and excesses and block_ids:
            ci_low, ci_high = block_bootstrap_mean_ci(excesses, block_ids)
        else:
            ci_low, ci_high = bootstrap_mean_ci(excesses) if excesses else (None, None)
        if use_block_bootstrap and indep_excesses and indep_blocks:
            indep_ci_lo, indep_ci_hi = block_bootstrap_mean_ci(indep_excesses, indep_blocks)
        else:
            indep_ci_lo, indep_ci_hi = (
                bootstrap_mean_ci(indep_excesses) if indep_excesses else (None, None)
            )
    else:
        ci_low = ci_high = indep_ci_lo = indep_ci_hi = None

    event_sharpe = 0.0
    if excesses and len(excesses) > 1:
        ex_std = float(np.std(excesses, ddof=0))
        if ex_std > 1e-12:
            event_sharpe = float(np.mean(excesses) / ex_std)

    return base.model_copy(
        update={
            "n_trades": n,
            "win_rate": win_rate,
            "average_trade_return": mean_ret,
            "sharpe": event_sharpe if equity_curve_metrics is None else base.sharpe,
            "event_count": n,
            "unique_assets": len(assets),
            "event_mean_return": mean_ret,
            "event_median_return": median_ret,
            "event_mean_excess_return": mean_ex,
            "event_median_excess_return": median_ex,
            "event_return_std": std_ret,
            "event_excess_ci_low": ci_low,
            "event_excess_ci_high": ci_high,
            "independent_event_count": len(indep),
            "independent_event_mean_excess": indep_mean,
            "independent_event_excess_ci_low": indep_ci_lo,
            "independent_event_excess_ci_high": indep_ci_hi,
            "statistical_inference_available": can_infer,
        }
    )


def attach_event_matched_excess(
    trades: list[TradeRecord],
    benchmark_frame: pd.DataFrame | None,
) -> list[TradeRecord]:
    """Enrich existing portfolio trades with event-matched benchmark excess."""
    if benchmark_frame is not None and not benchmark_frame.empty:
        benchmark_frame = _prepare_benchmark(benchmark_frame)
    enriched: list[TradeRecord] = []
    for t in trades:
        if t.benchmark_return_pct is not None and t.excess_return_pct is not None:
            enriched.append(t)
            continue
        bench = benchmark_return_over_window(benchmark_frame, t.entry_date, t.exit_date)
        excess = (t.return_pct - bench) if bench is not None else None
        outcome = t.outcome
        if outcome is None:
            if t.return_pct > 1e-12:
                outcome = "WIN"
            elif t.return_pct < -1e-12:
                outcome = "LOSS"
            else:
                outcome = "FLAT"
        enriched.append(
            t.model_copy(
                update={
                    "benchmark_return_pct": bench,
                    "excess_return_pct": excess,
                    "outcome": outcome,
                    "horizon_days": t.horizon_days
                    or max((t.exit_date - t.entry_date).days, 1),
                    "signal_date": t.signal_date,
                }
            )
        )
    return enriched


def run_event_study(
    *,
    asset_universe: list[str],
    bars_by_symbol: dict[str, pd.DataFrame],
    entry_rules: EntryRules,
    exit_rules: ExitRules,
    horizons: list[int] | None = None,
    transaction_cost_bps: float = 5.0,
    backtest_start: date | None = None,
    backtest_end: date | None = None,
    benchmark_frame: pd.DataFrame | None = None,
) -> tuple[list[TradeRecord], PerformanceMetrics]:
    """Run cross-sectional event study across symbols and horizons."""
    hold = max(int(exit_rules.holding_period_days), 1)
    hz = horizons or sorted({1, 3, 5, 10, hold})
    all_trades: list[TradeRecord] = []
    for symbol in asset_universe:
        key = symbol.upper()
        frame = bars_by_symbol.get(key)
        if frame is None or frame.empty:
            continue
        f = frame.sort_index().copy()
        if backtest_end is not None:
            f = f[pd.to_datetime(f.index).date <= backtest_end]
        all_trades.extend(
            generate_event_trades_for_symbol(
                key,
                f,
                entry_rules,
                horizons=hz,
                transaction_cost_bps=transaction_cost_bps,
                backtest_start=backtest_start,
                backtest_end=backtest_end,
                benchmark_frame=benchmark_frame,
            )
        )
    all_trades.sort(
        key=lambda t: (t.signal_date or t.entry_date, t.symbol, t.horizon_days or 0)
    )
    metrics = aggregate_event_metrics(all_trades)
    return all_trades, metrics
