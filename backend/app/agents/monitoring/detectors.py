"""Deterministic anomaly detectors (no LLM)."""

from __future__ import annotations

from datetime import date

import pandas as pd

from app.schemas.domain import AnomalyType, MarketAnomaly
from app.services.features import enrich_ohlcv


def detect_anomalies_for_symbol(
    symbol: str,
    ohlcv: pd.DataFrame,
    *,
    as_of: date | None = None,
    volume_z_threshold: float = 2.0,
    momentum_threshold: float = 0.05,
    volatility_z_threshold: float = 2.0,
    large_move_threshold: float = 0.04,
) -> list[MarketAnomaly]:
    """Detect MVP anomaly types on the latest available bar (or as_of)."""
    if ohlcv is None or ohlcv.empty or len(ohlcv) < 30:
        return []

    enriched = enrich_ohlcv(ohlcv)
    if as_of is not None:
        eligible = enriched[enriched.index <= as_of]
    else:
        eligible = enriched
    if eligible.empty:
        return []

    row = eligible.iloc[-1]
    as_of_date = eligible.index[-1]
    if hasattr(as_of_date, "date"):
        as_of_date = as_of_date.date()

    anomalies: list[MarketAnomaly] = []

    # 1) Volume anomaly — HIGH vs LOW by sign of z-score
    vz = row.get("volume_zscore_30d")
    if pd.notna(vz) and abs(float(vz)) >= volume_z_threshold:
        severity = min(1.0, abs(float(vz)) / 4.0)
        if float(vz) > 0:
            anomalies.append(
                MarketAnomaly(
                    symbol=symbol,
                    anomaly_type=AnomalyType.UNUSUALLY_HIGH_VOLUME,
                    severity=severity,
                    description=(
                        f"Unusually high trading volume: z-score {float(vz):.2f} vs 30-day mean "
                        f"(threshold +{volume_z_threshold})."
                    ),
                    supporting_metrics={
                        "volume_zscore_30d": float(vz),
                        "volume": float(row["volume"]),
                    },
                    as_of=as_of_date,
                )
            )
        else:
            anomalies.append(
                MarketAnomaly(
                    symbol=symbol,
                    anomaly_type=AnomalyType.UNUSUALLY_LOW_VOLUME,
                    severity=severity,
                    description=(
                        f"Unusually low trading volume: z-score {float(vz):.2f} vs 30-day mean "
                        f"(threshold −{volume_z_threshold})."
                    ),
                    supporting_metrics={
                        "volume_zscore_30d": float(vz),
                        "volume": float(row["volume"]),
                    },
                    as_of=as_of_date,
                )
            )

    # 2) Short-term momentum
    r5 = row.get("return_5d")
    if pd.notna(r5) and abs(float(r5)) >= momentum_threshold:
        severity = min(1.0, abs(float(r5)) / 0.15)
        direction = "positive" if float(r5) > 0 else "negative"
        anomalies.append(
            MarketAnomaly(
                symbol=symbol,
                anomaly_type=AnomalyType.MOMENTUM,
                severity=severity,
                description=f"5-day return is {direction} at {float(r5):.2%} (threshold ±{momentum_threshold:.0%}).",
                supporting_metrics={
                    "return_5d": float(r5),
                    "return_1d": float(row["return_1d"]) if pd.notna(row.get("return_1d")) else 0.0,
                },
                as_of=as_of_date,
            )
        )

    # 3) Volatility spike — compare latest 20d vol to its own history z-score
    vol = enriched["volatility_20d"]
    if vol.notna().sum() >= 20:
        recent = float(row["volatility_20d"]) if pd.notna(row.get("volatility_20d")) else None
        hist = vol.dropna().iloc[:-1]
        if recent is not None and len(hist) >= 20:
            mu, sigma = float(hist.mean()), float(hist.std())
            if sigma > 0:
                vol_z = (recent - mu) / sigma
                if vol_z >= volatility_z_threshold:
                    severity = min(1.0, vol_z / 4.0)
                    anomalies.append(
                        MarketAnomaly(
                            symbol=symbol,
                            anomaly_type=AnomalyType.VOLATILITY_SPIKE,
                            severity=severity,
                            description=(
                                f"20-day realized volatility spiked to {recent:.2%} "
                                f"(z={vol_z:.2f} vs history)."
                            ),
                            supporting_metrics={
                                "volatility_20d": recent,
                                "volatility_zscore": float(vol_z),
                            },
                            as_of=as_of_date,
                        )
                    )

    # 4) Large 1-day price move
    r1 = row.get("return_1d")
    if pd.notna(r1) and abs(float(r1)) >= large_move_threshold:
        severity = min(1.0, abs(float(r1)) / 0.10)
        anomalies.append(
            MarketAnomaly(
                symbol=symbol,
                anomaly_type=AnomalyType.LARGE_PRICE_MOVE,
                severity=severity,
                description=f"1-day price move of {float(r1):.2%} exceeds ±{large_move_threshold:.0%}.",
                supporting_metrics={"return_1d": float(r1), "close": float(row["close"])},
                as_of=as_of_date,
            )
        )

    return anomalies


def rank_anomalies(anomalies: list[MarketAnomaly], limit: int | None = None) -> list[MarketAnomaly]:
    ranked = sorted(anomalies, key=lambda a: a.severity, reverse=True)
    if limit is not None:
        return ranked[:limit]
    return ranked
