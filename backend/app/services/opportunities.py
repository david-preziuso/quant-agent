"""Aggregate market anomalies into research opportunities."""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from app.schemas.domain import (
    AnomalyType,
    MarketAnomaly,
    OpportunityPriority,
    ResearchOpportunity,
)

# Multi-signal bonus: +8 points per extra anomaly beyond the first, capped.
_MULTI_SIGNAL_BONUS = 8
_MULTI_SIGNAL_CAP = 24

_METRIC_LABELS: dict[str, tuple[str, str]] = {
    "return_1d": ("1-day return", "%"),
    "return_5d": ("5-day return", "%"),
    "return_10d": ("10-day return", "%"),
    "return_20d": ("20-day return", "%"),
    "volume_zscore_30d": ("Volume z-score (30d)", ""),
    "volatility_20d": ("20-day volatility", "%"),
    "volatility_zscore": ("Volatility z-score", ""),
    "volume": ("Volume", ""),
    "close": ("Close", ""),
    "abs_return_1d": ("Abs 1-day return", "%"),
}

_PERCENT_KEYS = {
    "return_1d",
    "return_5d",
    "return_10d",
    "return_20d",
    "volatility_20d",
    "abs_return_1d",
}


def _format_highlight(key: str, value: float) -> str:
    label, _ = _METRIC_LABELS.get(key, (key.replace("_", " ").title(), ""))
    if key in _PERCENT_KEYS:
        return f"{label}: {value:.2%}"
    if abs(value) >= 1000:
        return f"{label}: {value:,.0f}"
    return f"{label}: {value:.2f}"


def _signal_highlights(anomalies: list[MarketAnomaly]) -> list[str]:
    highlights: list[str] = []
    seen: set[str] = set()
    for a in sorted(anomalies, key=lambda x: x.severity, reverse=True):
        for key, value in a.supporting_metrics.items():
            if key in seen or key == "close":
                continue
            seen.add(key)
            highlights.append(_format_highlight(key, float(value)))
            if len(highlights) >= 6:
                return highlights
    return highlights


def _merged_metrics(anomalies: list[MarketAnomaly]) -> dict[str, float]:
    merged: dict[str, float] = {}
    for a in anomalies:
        for k, v in a.supporting_metrics.items():
            merged[k] = float(v)
    return merged


def _opportunity_score(anomalies: list[MarketAnomaly]) -> int:
    if not anomalies:
        return 0
    max_sev = max(a.severity for a in anomalies)
    base = round(max_sev * 100)
    bonus = min(_MULTI_SIGNAL_CAP, _MULTI_SIGNAL_BONUS * max(0, len(anomalies) - 1))
    return max(0, min(100, base + bonus))


def _priority(score: int, n_signals: int) -> OpportunityPriority:
    if score >= 75 or n_signals >= 3:
        return OpportunityPriority.HIGH
    if score >= 45:
        return OpportunityPriority.MEDIUM
    return OpportunityPriority.LOW


def _summary(symbol: str, types: list[AnomalyType], score: int) -> str:
    type_labels = [t.value.replace("_", " ").title() for t in types]
    if len(type_labels) == 1:
        signals = type_labels[0]
    elif len(type_labels) == 2:
        signals = f"{type_labels[0]} and {type_labels[1]}"
    else:
        signals = ", ".join(type_labels[:-1]) + f", and {type_labels[-1]}"
    return (
        f"{symbol} shows combined signals ({signals}) with Research Opportunity Score "
        f"{score}/100 (unusualness / information richness — not expected return)."
    )


def aggregate_opportunities(anomalies: list[MarketAnomaly]) -> list[ResearchOpportunity]:
    """Group anomalies by (symbol, as_of) into ranked ResearchOpportunity objects."""
    groups: dict[tuple[str, date | None], list[MarketAnomaly]] = defaultdict(list)
    for a in anomalies:
        groups[(a.symbol.upper(), a.as_of)].append(a)

    opportunities: list[ResearchOpportunity] = []
    for (symbol, as_of), group in groups.items():
        score = _opportunity_score(group)
        types = list(dict.fromkeys(a.anomaly_type for a in group))
        opportunities.append(
            ResearchOpportunity(
                symbol=symbol,
                as_of=as_of,
                opportunity_score=score,
                priority=_priority(score, len(group)),
                anomaly_ids=[a.anomaly_id for a in group],
                signal_highlights=_signal_highlights(group),
                supporting_metrics=_merged_metrics(group),
                summary=_summary(symbol, types, score),
                source_anomaly_types=types,
            )
        )

    return sorted(opportunities, key=lambda o: o.opportunity_score, reverse=True)
