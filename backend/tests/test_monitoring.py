"""Tests for feature engineering and anomaly detectors."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from app.agents.monitoring.detectors import detect_anomalies_for_symbol, rank_anomalies
from app.schemas.domain import AnomalyType
from app.services.features import enrich_ohlcv


def _make_ohlcv(n: int = 80, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    start = date(2024, 1, 2)
    dates = [start + timedelta(days=i) for i in range(n)]
    # Skip weekends roughly by just using sequential business-like series
    close = 100 * np.cumprod(1 + rng.normal(0, 0.01, size=n))
    volume = rng.integers(1_000_000, 2_000_000, size=n).astype(float)
    df = pd.DataFrame(
        {
            "open": close * 0.99,
            "high": close * 1.01,
            "low": close * 0.98,
            "close": close,
            "volume": volume,
            "adj_close": close,
        },
        index=dates,
    )
    df.index.name = "trade_date"
    return df


def test_enrich_ohlcv_adds_features():
    df = _make_ohlcv()
    enriched = enrich_ohlcv(df)
    assert "return_1d" in enriched.columns
    assert "volume_zscore_30d" in enriched.columns
    assert "volatility_20d" in enriched.columns
    # First return is NaN (no look-ahead fill)
    assert pd.isna(enriched["return_1d"].iloc[0])


def test_detect_high_volume():
    df = _make_ohlcv()
    # Spike last volume
    df.iloc[-1, df.columns.get_loc("volume")] = df["volume"].iloc[-30:-1].mean() * 5
    anomalies = detect_anomalies_for_symbol("TEST", df)
    types = {a.anomaly_type for a in anomalies}
    assert AnomalyType.UNUSUALLY_HIGH_VOLUME in types
    assert AnomalyType.ABNORMAL_VOLUME not in types


def test_detect_low_volume():
    df = _make_ohlcv()
    df.iloc[-1, df.columns.get_loc("volume")] = max(1.0, df["volume"].iloc[-30:-1].mean() * 0.05)
    anomalies = detect_anomalies_for_symbol("TEST", df)
    types = {a.anomaly_type for a in anomalies}
    assert AnomalyType.UNUSUALLY_LOW_VOLUME in types
    high = next(a for a in anomalies if a.anomaly_type == AnomalyType.UNUSUALLY_LOW_VOLUME)
    assert high.supporting_metrics["volume_zscore_30d"] < 0
    assert 0 <= high.signal_strength <= 100


def test_detect_abnormal_volume():
    # Backward-compat alias retained on enum; detectors emit HIGH/LOW
    assert AnomalyType.ABNORMAL_VOLUME.value == "ABNORMAL_VOLUME"


def test_detect_large_price_move():
    df = _make_ohlcv()
    df.iloc[-1, df.columns.get_loc("close")] = df["close"].iloc[-2] * 1.08
    anomalies = detect_anomalies_for_symbol("TEST", df, large_move_threshold=0.04)
    assert any(a.anomaly_type == AnomalyType.LARGE_PRICE_MOVE for a in anomalies)


def test_detect_momentum():
    df = _make_ohlcv()
    # Force strong 5d momentum
    base = df["close"].iloc[-6]
    for i, mult in enumerate([1.0, 1.02, 1.04, 1.06, 1.08, 1.10]):
        df.iloc[-6 + i, df.columns.get_loc("close")] = base * mult
    anomalies = detect_anomalies_for_symbol("TEST", df, momentum_threshold=0.05)
    assert any(a.anomaly_type == AnomalyType.MOMENTUM for a in anomalies)


def test_rank_anomalies():
    df = _make_ohlcv()
    df.iloc[-1, df.columns.get_loc("volume")] = df["volume"].iloc[-30:-1].mean() * 5
    df.iloc[-1, df.columns.get_loc("close")] = df["close"].iloc[-2] * 1.08
    anomalies = detect_anomalies_for_symbol("TEST", df)
    ranked = rank_anomalies(anomalies)
    assert ranked == sorted(anomalies, key=lambda a: a.severity, reverse=True)


def test_short_history_returns_empty():
    df = _make_ohlcv(n=10)
    assert detect_anomalies_for_symbol("TEST", df) == []
