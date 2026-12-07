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
)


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

    return out
