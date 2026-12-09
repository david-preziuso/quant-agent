"""Deterministic feature engineering for monitoring and (later) backtesting."""

from __future__ import annotations

import numpy as np
import pandas as pd


FEATURE_COLUMNS = (
    "return_1d",
    "return_5d",
    "return_10d",
    "return_20d",
    "abs_return_1d",
    "volatility_20d",
    "sma_20",
    "sma_50",
    "price_vs_sma_20",
    "volume_zscore_30d",
    "dist_52w_high",
    "gap_open",
    "momentum_12_1",
)

# Trading days in the 52-week window; min periods keep the feature defined
# within the backtest's ~227-trading-day warm-up.
WINDOW_52W = 252
MIN_PERIODS_52W = 200
SECTOR_REL_COLUMN = "sector_rel_return_20d"
MIN_SECTOR_PEERS = 5


def enrich_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Add returns, rolling vol, SMAs, volume z-score. No look-ahead.

    Idempotent: a frame that already carries every feature column is returned
    as a copy without recomputing, so callers can enrich once up front.
    """
    if all(c in df.columns for c in FEATURE_COLUMNS):
        return df.copy()
    out = df.copy()
    close = out["close"].astype(float)
    volume = out["volume"].astype(float)

    out["return_1d"] = close.pct_change(1)
    out["return_5d"] = close.pct_change(5)
    out["return_10d"] = close.pct_change(10)
    out["return_20d"] = close.pct_change(20)
    out["abs_return_1d"] = out["return_1d"].abs()

    out["volatility_20d"] = out["return_1d"].rolling(20, min_periods=10).std() * np.sqrt(252)
    out["sma_20"] = close.rolling(20, min_periods=10).mean()
    out["sma_50"] = close.rolling(50, min_periods=20).mean()
    out["price_vs_sma_20"] = close / out["sma_20"] - 1.0

    vol_mean = volume.rolling(30, min_periods=15).mean()
    vol_std = volume.rolling(30, min_periods=15).std()
    out["volume_zscore_30d"] = (volume - vol_mean) / vol_std.replace(0, np.nan)

    high_52w = close.rolling(WINDOW_52W, min_periods=MIN_PERIODS_52W).max()
    out["dist_52w_high"] = close / high_52w - 1.0
    if "open" in out.columns:
        out["gap_open"] = out["open"].astype(float) / close.shift(1) - 1.0
    else:
        out["gap_open"] = np.nan

    # 12-1 momentum: undefined until a full year of history exists.
    out["momentum_12_1"] = close.shift(21) / close.shift(252) - 1.0

    return out


def add_sector_relative_returns(
    frames: dict[str, pd.DataFrame],
    sectors: dict[str, str],
    *,
    member_column: str | None = "index_member",
) -> dict[str, pd.DataFrame]:
    """Add ``sector_rel_return_20d``: each stock's 20-day return minus the median
    20-day return of its sector peers on the same date.

    Cross-sectional, so it needs the enriched frames of the whole universe.
    Peers are restricted to index members on that date when the frames carry
    a membership column (point-in-time). Dates with fewer than
    ``MIN_SECTOR_PEERS`` peers, and stocks without a known sector, get NaN.
    Only same-day values are used: no look-ahead.
    """
    by_sector: dict[str, list[str]] = {}
    for sym in frames:
        sec = sectors.get(sym.upper())
        if sec:
            by_sector.setdefault(sec, []).append(sym)
    out = dict(frames)
    for sec, syms in by_sector.items():
        cols = {}
        for sym in syms:
            f = frames[sym]
            r = pd.to_numeric(f["return_20d"], errors="coerce")
            if member_column and member_column in f.columns:
                r = r.where(f[member_column].fillna(False).astype(bool))
            cols[sym] = r
        panel = pd.DataFrame(cols)
        enough = panel.notna().sum(axis=1) >= MIN_SECTOR_PEERS
        median = panel.median(axis=1).where(enough)
        for sym in syms:
            f = frames[sym]
            med = median.reindex(f.index)
            out[sym] = f.assign(**{SECTOR_REL_COLUMN: f["return_20d"] - med})
    for sym, f in out.items():
        if SECTOR_REL_COLUMN not in f.columns:
            out[sym] = f.assign(**{SECTOR_REL_COLUMN: np.nan})
    return out
