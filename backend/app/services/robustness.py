"""Robustness diagnostics: rolling-window stability and market-regime breakdown.

All labels use information available at the signal date (no look-ahead):
regimes come from the benchmark's own trailing trend and volatility.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from app.schemas.domain import TradeRecord

# Benchmark above its 200-day average = BULL, below = BEAR.
TREND_WINDOW = 200
# Annualised 20-day realised volatility above this = HIGH_VOL.
HIGH_VOL_THRESHOLD = 0.20
# Minimum independent events for a window/regime to count as "tested".
MIN_EVENTS_PER_WINDOW = 5
MIN_EVENTS_PER_REGIME = 10
# Leave-one-year-out needs at least this many years with events.
MIN_YEARS_FOR_LOYO = 3

REGIMES = ("BULL", "BEAR", "HIGH_VOL", "LOW_VOL")


def label_regimes(benchmark_frame: pd.DataFrame | None) -> dict[date, tuple[str, str]]:
    """Map each benchmark date to (trend, volatility) regime labels."""
    if benchmark_frame is None or benchmark_frame.empty:
        return {}
    bf = benchmark_frame.sort_index()
    close = bf["close"].astype(float)
    sma = close.rolling(TREND_WINDOW, min_periods=TREND_WINDOW).mean()
    vol = close.pct_change().rolling(20, min_periods=15).std() * np.sqrt(252)
    out: dict[date, tuple[str, str]] = {}
    for idx, c, s, v in zip(bf.index, close, sma, vol):
        if pd.isna(s) or pd.isna(v):
            continue
        d = idx if isinstance(idx, date) and not isinstance(idx, pd.Timestamp) else pd.Timestamp(idx).date()
        out[d] = ("BULL" if c > s else "BEAR", "HIGH_VOL" if v > HIGH_VOL_THRESHOLD else "LOW_VOL")
    return out


def _independent(trades: list[TradeRecord]) -> list[TradeRecord]:
    from app.services.event_study import select_non_overlapping_trades

    return select_non_overlapping_trades(trades)


def _summ(trades: list[TradeRecord]) -> dict[str, float]:
    ex = [
        float(t.excess_return_pct)
        for t in trades
        if t.excess_return_pct is not None and np.isfinite(t.excess_return_pct)
    ]
    indep = [
        t
        for t in _independent(trades)
        if t.excess_return_pct is not None and np.isfinite(t.excess_return_pct)
    ]
    return {
        "event_count": float(len(ex)),
        "independent_event_count": float(len(indep)),
        "mean_excess_return": float(np.mean(ex)) if ex else 0.0,
        "independent_mean_excess_return": (
            float(np.mean([t.excess_return_pct for t in indep])) if indep else 0.0
        ),
    }


def rolling_windows(
    trades: list[TradeRecord], start: date, end: date
) -> list[dict[str, Any]]:
    """Per calendar-year results across the executed range."""
    out = []
    for year in range(start.year, end.year + 1):
        ws = max(start, date(year, 1, 1))
        we = min(end, date(year, 12, 31))
        sel = [t for t in trades if ws <= (t.signal_date or t.entry_date) <= we]
        out.append({"start": ws.isoformat(), "end": we.isoformat(), **_summ(sel)})
    return out


def leave_one_year_out(windows: list[dict[str, Any]] | None) -> dict[str, float] | None:
    """Does the mean independent-event excess survive dropping its best year?

    Built from the per-year windows (counts and means add up exactly), so it
    works on stored results too. ``best_year`` is the year whose removal
    lowers the mean the most; ``best_year_share`` is that year's share of the
    total excess (above 1 means the other years net to a loss).
    """
    years = [
        (int(str(w["start"])[:4]), float(w.get("independent_event_count") or 0),
         float(w.get("independent_mean_excess_return") or 0.0))
        for w in windows or []
    ]
    years = [y for y in years if y[1] > 0]
    if len(years) < MIN_YEARS_FOR_LOYO:
        return None
    n_total = sum(n for _y, n, _m in years)
    s_total = sum(n * m for _y, n, m in years)
    without = {y: (s_total - n * m) / (n_total - n) for y, n, m in years}
    best_year = min(without, key=without.get)
    contrib = {y: n * m for y, n, m in years}
    return {
        "years": float(len(years)),
        "mean_excess": s_total / n_total,
        "best_year": float(best_year),
        "mean_without_best_year": float(without[best_year]),
        "best_year_share": float(contrib[best_year] / s_total) if s_total > 0 else 0.0,
        "survives_without_best_year": float(without[best_year] > 0),
    }


def regime_breakdown(
    trades: list[TradeRecord], labels: dict[date, tuple[str, str]]
) -> dict[str, dict[str, float]]:
    buckets: dict[str, list[TradeRecord]] = {r: [] for r in REGIMES}
    for t in trades:
        lab = labels.get(t.signal_date or t.entry_date)
        if lab is None:
            continue
        buckets[lab[0]].append(t)
        buckets[lab[1]].append(t)
    return {r: _summ(ts) for r, ts in buckets.items()}


def sector_breakdown(
    trades: list[TradeRecord], sectors: dict[str, str]
) -> dict[str, dict[str, float]]:
    buckets: dict[str, list[TradeRecord]] = {}
    for t in trades:
        sec = sectors.get(t.symbol.upper())
        if sec:
            buckets.setdefault(sec, []).append(t)
    return {sec: _summ(ts) for sec, ts in sorted(buckets.items())}


def analyze_robustness(
    trades: list[TradeRecord],
    benchmark_frame: pd.DataFrame | None,
    *,
    start: date,
    end: date,
    sectors: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Rolling-window stability and regime breakdown for primary-horizon trades."""
    windows = rolling_windows(trades, start, end)
    tested_windows = [w for w in windows if w["independent_event_count"] >= MIN_EVENTS_PER_WINDOW]
    positive = [w for w in tested_windows if w["mean_excess_return"] > 0]
    regimes = regime_breakdown(trades, label_regimes(benchmark_frame))
    tested_regimes = [
        r for r, m in regimes.items() if m["independent_event_count"] >= MIN_EVENTS_PER_REGIME
    ]
    summary = {
        "windows_tested": float(len(tested_windows)),
        "windows_positive": float(len(positive)),
        "window_positive_fraction": (
            float(len(positive) / len(tested_windows)) if tested_windows else 0.0
        ),
        "worst_window_mean_excess": (
            float(min(w["mean_excess_return"] for w in tested_windows)) if tested_windows else 0.0
        ),
        "regimes_tested": float(len(tested_regimes)),
        "regimes_positive": float(
            sum(1 for r in tested_regimes if regimes[r]["mean_excess_return"] > 0)
        ),
    }
    loyo = leave_one_year_out(windows)
    if loyo is not None:
        summary["mean_without_best_year"] = loyo["mean_without_best_year"]
        summary["best_year"] = loyo["best_year"]
        summary["best_year_share"] = loyo["best_year_share"]
    sector_stats = sector_breakdown(trades, sectors or {})
    tested_sectors = [
        k for k, m in sector_stats.items() if m["independent_event_count"] >= MIN_EVENTS_PER_REGIME
    ]
    summary["sectors_tested"] = float(len(tested_sectors))
    summary["sectors_positive"] = float(
        sum(1 for k in tested_sectors if sector_stats[k]["mean_excess_return"] > 0)
    )
    return {
        "sector_breakdown": sector_stats,
        "rolling_windows": windows,
        "regime_breakdown": regimes,
        "robustness_summary": summary,
        "regimes_tested": tested_regimes,
    }
