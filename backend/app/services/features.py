"""Deterministic feature engineering for monitoring and (later) backtesting."""

from __future__ import annotations

import numpy as np
import pandas as pd


def enrich_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Add returns, rolling vol, SMAs, volume z-score. No look-ahead."""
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
