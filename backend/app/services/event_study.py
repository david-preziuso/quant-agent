"""Event-study / cross-sectional backtest with event-matched benchmark excess."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from app.agents.backtesting.engine import (
    _as_date,
    rules_mask,
    side_gross_return,
)
from app.services.beta import beta_at_signal, betas_for, hedge_return
from app.services.transaction_costs import (
    COST_MODEL_FLAT,
    COST_MODEL_REALISTIC,
    borrow_cost_frac,
    cost_per_side_frac,
    tradable_mask,
)
from app.schemas.domain import (
    EntryRules,
    ExitRules,
    PerformanceMetrics,
    TradeRecord,
)
from app.services.features import enrich_ohlcv


_SIGNAL_INPUT_KEYS = (
    "return_1d",
    "return_5d",
    "return_10d",
    "return_20d",
    "volume_zscore_30d",
    "volatility_20d",
    "abs_return_1d",
    "dist_52w_high",
    "gap_open",
    "sector_rel_return_20d",
    "momentum_12_1",
)


def _col(frame: pd.DataFrame, name: str) -> np.ndarray:
    if name not in frame.columns:
        return np.full(len(frame), np.nan)
    return pd.to_numeric(frame[name], errors="coerce").to_numpy(dtype=float)


def _px(opens: np.ndarray, closes: np.ndarray, idx: int) -> float | None:
    """Entry price: the open, falling back to the close when the open is missing."""
    o = opens[idx]
    if np.isfinite(o) and o > 0:
        return float(o)
    c = closes[idx]
    if np.isfinite(c) and c > 0:
        return float(c)
    return None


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


class BenchmarkIndex:
    """Array-backed benchmark lookups (one build, many window queries)."""

    def __init__(self, benchmark_frame: pd.DataFrame) -> None:
        bf = _prepare_benchmark(benchmark_frame)
        self.ordinals = np.array([d.toordinal() for d in bf.index.date], dtype=np.int64)
        self.opens = _col(bf, "open")
        self.closes = _col(bf, "close")
        self.close_series = pd.Series(self.closes, index=bf.index)

    def window_return(self, entry_date: date, exit_date: date) -> float | None:
        """Entry-day open to exit-day close (trades enter at the open).

        Falls back to the prior close when the entry-day open is unavailable.
        """
        n = len(self.ordinals)
        entry_pos = int(np.searchsorted(self.ordinals, entry_date.toordinal(), side="left"))
        exit_pos = int(np.searchsorted(self.ordinals, exit_date.toordinal(), side="right")) - 1
        if entry_pos >= n or exit_pos < 0 or exit_pos >= n or exit_pos < entry_pos:
            return None
        o = self.opens[entry_pos]
        if np.isfinite(o) and o > 0:
            entry_px = float(o)
        else:
            entry_px = float(self.closes[max(entry_pos - 1, 0)])
        exit_px = float(self.closes[exit_pos])
        if not (entry_px > 0 and exit_px > 0):
            return None
        return float(exit_px / entry_px - 1.0)


def benchmark_return_over_window(
    benchmark_frame: pd.DataFrame | None,
    entry_date: date,
    exit_date: date,
) -> float | None:
    """Benchmark return over the exact trade window: entry-day open to exit close."""
    if benchmark_frame is None or benchmark_frame.empty:
        return None
    return BenchmarkIndex(benchmark_frame).window_return(entry_date, exit_date)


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
    record_horizons: set[int] | None = None,
    horizon_stats: dict[int, list[float]] | None = None,
    benchmark_index: BenchmarkIndex | None = None,
    cost_model: str = COST_MODEL_FLAT,
) -> list[TradeRecord]:
    """
    Cross-sectional event study: every qualifying signal becomes an event.

    ``cost_model`` REALISTIC charges each trade the modelled spread + impact
    known at its signal day (``transaction_cost_bps`` is then the floor);
    FLAT charges ``transaction_cost_bps`` a side.

    Unlike portfolio mode, overlapping events on the same symbol are allowed
    when allow_overlapping=True (default for sample expansion).

    ``record_horizons`` limits which horizons become TradeRecords; other
    horizons only append their excess return to ``horizon_stats`` (keeps
    memory bounded on large universes).
    """
    if frame is None or frame.empty:
        return []
    enriched = enrich_ohlcv(frame).sort_index()
    dates = [_as_date(d) for d in enriched.index]
    bench = benchmark_index or (
        BenchmarkIndex(benchmark_frame)
        if benchmark_frame is not None and not benchmark_frame.empty
        else None
    )
    opens = _col(enriched, "open")
    closes = _col(enriched, "close")
    inputs = {k: _col(enriched, k) for k in _SIGNAL_INPUT_KEYS if k in enriched.columns}
    trades: list[TradeRecord] = []
    n = len(enriched)
    if cost_model == COST_MODEL_REALISTIC:
        cost_fracs = cost_per_side_frac(enriched, transaction_cost_bps)
        tradable = tradable_mask(enriched)
    else:
        cost_fracs = np.full(n, transaction_cost_bps / 10_000.0)
        tradable = np.ones(n, dtype=bool)
    side = entry_rules.side
    betas = betas_for(enriched, bench.close_series) if bench is not None else None
    last_signal_i = -10**9
    last_exit_date: date | None = None
    signal = rules_mask(enriched, entry_rules.conditions, entry_rules.logic) & tradable

    for i in np.flatnonzero(signal[: max(n - 1, 0)]):
        i = int(i)
        d = dates[i]
        if backtest_start is not None and d < backtest_start:
            continue
        if backtest_end is not None and d > backtest_end:
            break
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
        entry_px = _px(opens, closes, entry_idx)
        if entry_px is None:
            continue
        signal_inputs = {k: float(v[i]) for k, v in inputs.items() if np.isfinite(v[i])}
        cost_frac = float(cost_fracs[i])

        max_exit: date | None = None
        for horizon in horizons:
            exit_idx = entry_idx + max(int(horizon), 1) - 1
            if exit_idx >= n:
                continue
            exit_px = closes[exit_idx]
            if not (np.isfinite(exit_px) and exit_px > 0):
                continue
            exit_px = float(exit_px)
            entry_d, exit_d = dates[entry_idx], dates[exit_idx]
            if backtest_end is not None and exit_d > backtest_end:
                continue
            net = (
                side_gross_return(side, entry_px, exit_px)
                - 2.0 * cost_frac
                - borrow_cost_frac(side, exit_idx - entry_idx + 1)
            )
            bench_ret = bench.window_return(entry_d, exit_d) if bench is not None else None
            # Hedged: long stock / short benchmark, or short stock / long benchmark.
            beta = beta_at_signal(betas, entry_idx)
            excess = hedged_excess(side, net, bench_ret, beta)
            if max_exit is None or exit_d > max_exit:
                max_exit = exit_d
            if horizon_stats is not None and excess is not None:
                horizon_stats.setdefault(int(horizon), []).append(float(excess))
            if record_horizons is not None and horizon not in record_horizons:
                continue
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
                    cost_bps=cost_frac * 2.0 * 10_000.0,
                    signal_date=d,
                    horizon_days=horizon,
                    signal_inputs=signal_inputs,
                    benchmark_return_pct=bench_ret,
                    excess_return_pct=excess,
                    outcome=outcome,  # type: ignore[arg-type]
                    hedge_beta=beta if bench is not None else None,
                )
            )
        last_signal_i = i
        if not allow_overlapping and max_exit is not None:
            last_exit_date = max_exit
    return trades


def _iid_bootstrap_means(values, *, n_boot: int, seed: int) -> np.ndarray | None:
    if len(values) < 2:
        return None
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
    return means


def _block_bootstrap_means(values, block_ids, *, n_boot: int, seed: int) -> np.ndarray | None:
    """Resample whole blocks; mean = sum(block sums) / sum(block sizes).

    Identical to the mean of the concatenated resampled blocks, without
    building lists. Falls back to IID when blocks are unusable.
    """
    if len(values) < 2 or len(values) != len(block_ids):
        return _iid_bootstrap_means(values, n_boot=n_boot, seed=seed)
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for v, b in zip(values, block_ids):
        k = str(b)
        sums[k] = sums.get(k, 0.0) + float(v)
        counts[k] = counts.get(k, 0) + 1
    keys = list(sums.keys())
    if len(keys) < 2:
        return _iid_bootstrap_means(values, n_boot=n_boot, seed=seed)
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
    return means


def _ci(means: np.ndarray | None, alpha: float) -> tuple[float | None, float | None]:
    if means is None or len(means) == 0:
        return None, None
    return (
        float(np.percentile(means, 100 * (alpha / 2))),
        float(np.percentile(means, 100 * (1 - alpha / 2))),
    )


def bootstrap_mean_ci(
    values: list[float],
    *,
    n_boot: int = 1000,
    alpha: float = 0.05,
    seed: int = 42,
) -> tuple[float | None, float | None]:
    """Deterministic bootstrap percentile CI for the mean (IID)."""
    return _ci(_iid_bootstrap_means(values, n_boot=n_boot, seed=seed), alpha)


def block_bootstrap_mean_ci(
    values: list[float],
    block_ids: list[str] | list[date],
    *,
    n_boot: int = 1000,
    alpha: float = 0.05,
    seed: int = 42,
) -> tuple[float | None, float | None]:
    """Deterministic date/block-clustered bootstrap CI (respects same-day dependence)."""
    return _ci(_block_bootstrap_means(values, block_ids, n_boot=n_boot, seed=seed), alpha)


def block_bootstrap_pvalue(
    values: list[float],
    block_ids: list[str] | list[date],
    *,
    n_boot: int = 2000,
    seed: int = 42,
) -> float | None:
    """Two-sided p-value for mean != 0, using the block-bootstrap standard error.

    z = mean / SE(bootstrap means); p = erfc(|z| / sqrt(2)).
    """
    import math

    means = _block_bootstrap_means(values, block_ids, n_boot=n_boot, seed=seed)
    if means is None:
        return None
    se = float(np.std(means, ddof=1))
    mean = float(np.mean(values))
    if se <= 1e-15:
        return 0.0 if abs(mean) > 1e-15 else 1.0
    return float(math.erfc(abs(mean / se) / math.sqrt(2.0)))


def grouped_mean_test(
    values: list[float], groups: list[int], *, alpha: float = 0.05
) -> tuple[float | None, float | None, float | None]:
    """Two-sided p-value and confidence interval for the mean, from group totals.

    Values in one group may move together in any way; only the groups are
    treated as independent. The spread of the group totals is compared with a
    Student t distribution with (groups - 1) degrees of freedom, so few groups
    give a wide interval. Returns (p, low, high), all None with one group.
    """
    x = np.asarray(values, dtype=float)
    labels, index = np.unique(np.asarray(groups), return_inverse=True)
    g = len(labels)
    if g < 2:
        return None, None, None
    mean = float(x.mean())
    totals = np.bincount(index, x - mean)
    se = float(np.sqrt(g / (g - 1) * (totals**2).sum()) / len(x))
    if se <= 1e-15:
        return (0.0 if abs(mean) > 1e-15 else 1.0), mean, mean
    # With t = sqrt(df) * tan(a), P(|T| < t) is the integral of cos(a)^(df-1).
    df = g - 1
    angle = np.linspace(0.0, np.pi / 2, 20_001)
    density = np.cos(angle) ** (df - 1)
    cdf = np.concatenate(([0.0], np.cumsum((density[1:] + density[:-1]) / 2)))
    cdf /= cdf[-1]
    p = 1.0 - float(np.interp(np.arctan(abs(mean) / se / np.sqrt(df)), angle, cdf))
    half = float(np.sqrt(df) * np.tan(np.interp(1.0 - alpha, cdf, angle))) * se
    return p, mean - half, mean + half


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
        indep_pvalue = (
            block_bootstrap_pvalue(indep_excesses, indep_blocks) if indep_excesses else None
        )
    else:
        ci_low = ci_high = indep_ci_lo = indep_ci_hi = None
        indep_pvalue = None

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
            "independent_event_excess_pvalue": indep_pvalue,
        }
    )


def hedged_excess(
    side: str, net: float, bench_ret: float | None, beta: float | None = None
) -> float | None:
    """Return of the trade paired with an opposite benchmark position of ``beta`` units."""
    if bench_ret is None:
        return None
    return net + hedge_return(side, bench_ret, beta)


def attach_event_matched_excess(
    trades: list[TradeRecord],
    benchmark_frame: pd.DataFrame | None,
) -> list[TradeRecord]:
    """Enrich existing portfolio trades with event-matched benchmark excess."""
    bench = (
        BenchmarkIndex(benchmark_frame)
        if benchmark_frame is not None and not benchmark_frame.empty
        else None
    )
    enriched: list[TradeRecord] = []
    for t in trades:
        if t.benchmark_return_pct is not None and t.excess_return_pct is not None:
            enriched.append(t)
            continue
        bench_ret = bench.window_return(t.entry_date, t.exit_date) if bench is not None else None
        excess = hedged_excess(t.side, t.return_pct, bench_ret, t.hedge_beta)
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
                    "benchmark_return_pct": bench_ret,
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
    cost_model: str = COST_MODEL_FLAT,
) -> tuple[list[TradeRecord], PerformanceMetrics]:
    """Run cross-sectional event study across symbols and horizons."""
    hold = max(int(exit_rules.holding_period_days), 1)
    hz = horizons or sorted({1, 3, 5, 10, hold})
    all_trades: list[TradeRecord] = []
    stats: dict[int, list[float]] = {}
    # One benchmark lookup table for the whole universe.
    bench_index = (
        BenchmarkIndex(benchmark_frame)
        if benchmark_frame is not None and not benchmark_frame.empty
        else None
    )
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
                record_horizons={hold},
                horizon_stats=stats,
                benchmark_index=bench_index,
                cost_model=cost_model,
            )
        )
    all_trades.sort(
        key=lambda t: (t.signal_date or t.entry_date, t.symbol, t.horizon_days or 0)
    )
    metrics = aggregate_event_metrics(all_trades).model_copy(
        update={
            "primary_horizon_days": hold,
            "horizon_breakdown": _stats_breakdown(stats),
            **cost_summary(all_trades, transaction_cost_bps, cost_model),
            "excess_path": excess_path(all_trades, bars_by_symbol, bench_index, hold),
        }
    )
    return all_trades, metrics


# The path is computed on at most this many independent events (evenly spaced
# in time) to bound the work on very frequent rules.
MAX_PATH_EVENTS = 5000


def excess_path(
    trades: list[TradeRecord],
    bars_by_symbol: dict[str, pd.DataFrame],
    bench: BenchmarkIndex | None,
    hold: int,
) -> list[dict[str, float]] | None:
    """Mean hedged excess return from entry to each day of the hold.

    Uses the independent (non-overlapping) events, each marked as if closed on
    that day: same entry, costs, borrow and beta hedge as the trade, so the
    last point equals the trade's own excess. The band is mean +/- 1.96
    standard errors across events (approximate: events on the same dates are
    correlated, so the true band is wider).
    """
    if bench is None or hold < 2:
        return None
    indep = [t for t in select_non_overlapping_trades(trades) if t.excess_return_pct is not None]
    if len(indep) < MIN_INDEPENDENT_FOR_INFERENCE:
        return None
    if len(indep) > MAX_PATH_EVENTS:
        step = len(indep) / MAX_PATH_EVENTS
        indep = [indep[int(k * step)] for k in range(MAX_PATH_EVENTS)]
    paths = np.full((len(indep), hold), np.nan)
    cache: dict[str, tuple[dict[date, int], list[date], np.ndarray]] = {}
    for r, t in enumerate(indep):
        if t.symbol not in cache:
            f = bars_by_symbol.get(t.symbol)
            if f is None or f.empty:
                continue
            f = f.sort_index()
            ds = [_as_date(d) for d in f.index]
            cache[t.symbol] = ({d: i for i, d in enumerate(ds)}, ds, _col(f, "close"))
        if t.symbol not in cache:
            continue
        pos, ds, closes = cache[t.symbol]
        start = pos.get(t.entry_date)
        if start is None:
            continue
        per_side = t.cost_bps / 2.0 / 10_000.0
        for k in range(1, hold + 1):
            j = start + k - 1
            if j >= len(ds) or ds[j] > t.exit_date:
                break
            px = closes[j]
            if not (np.isfinite(px) and px > 0):
                continue
            net = (
                side_gross_return(t.side, t.entry_price, float(px))
                - 2.0 * per_side
                - borrow_cost_frac(t.side, k)
            )
            ex = hedged_excess(t.side, net, bench.window_return(t.entry_date, ds[j]), t.hedge_beta)
            if ex is not None:
                paths[r, k - 1] = ex
    out = []
    for k in range(hold):
        col = paths[:, k]
        col = col[np.isfinite(col)]
        if len(col) < MIN_INDEPENDENT_FOR_INFERENCE:
            continue
        mean = float(col.mean())
        se = float(col.std(ddof=1) / np.sqrt(len(col)))
        out.append(
            {"day": k + 1, "mean": mean, "ci_low": mean - 1.96 * se,
             "ci_high": mean + 1.96 * se, "n": float(len(col))}
        )
    return out or None


def cost_summary(
    trades: list[TradeRecord], flat_bps: float, cost_model: str
) -> dict[str, float | str | None]:
    """Average cost paid, and the mean excess had every trade paid the flat cost."""
    priced = [t for t in trades if t.excess_return_pct is not None]
    if not trades:
        return {"cost_model": cost_model}
    mean_cost = float(np.mean([t.cost_bps for t in trades])) / 2.0
    flat_excess = (
        float(
            np.mean([t.excess_return_pct + (t.cost_bps - 2.0 * flat_bps) / 10_000.0 for t in priced])
        )
        if priced
        else None
    )
    return {
        "cost_model": cost_model,
        "mean_cost_bps_per_side": mean_cost,
        "flat_cost_bps_per_side": float(flat_bps),
        "flat_cost_event_mean_excess": flat_excess,
    }


def primary_horizon_trades(trades: list[TradeRecord], hold: int) -> list[TradeRecord]:
    """Trades at the plan's holding period (portfolio trades have no horizon)."""
    return [t for t in trades if t.horizon_days is None or t.horizon_days == hold]


def _stats_breakdown(stats: dict[int, list[float]]) -> dict[str, dict[str, float]]:
    return {
        f"{h}d": {
            "event_count": float(len(v)),
            "mean_excess_return": float(np.mean(v)),
            "positive_excess_rate": float(np.mean([x > 0 for x in v])),
        }
        for h, v in sorted(stats.items())
        if v
    }


def horizon_breakdown(trades: list[TradeRecord]) -> dict[str, dict[str, float]]:
    """Per-horizon descriptive stats; horizons are reported, never pooled."""
    by_h: dict[int, list[float]] = {}
    for t in trades:
        if t.horizon_days is None or t.excess_return_pct is None:
            continue
        if not np.isfinite(t.excess_return_pct):
            continue
        by_h.setdefault(int(t.horizon_days), []).append(float(t.excess_return_pct))
    return {
        f"{h}d": {
            "event_count": float(len(v)),
            "mean_excess_return": float(np.mean(v)),
            "positive_excess_rate": float(np.mean([x > 0 for x in v])),
        }
        for h, v in sorted(by_h.items())
    }
