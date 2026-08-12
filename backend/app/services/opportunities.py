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

_ANOMALY_COMPONENT_LABELS = {
    AnomalyType.VOLATILITY_SPIKE: "volatility anomaly",
    AnomalyType.LARGE_PRICE_MOVE: "return extremity",
    AnomalyType.MOMENTUM: "momentum anomaly",
    AnomalyType.UNUSUALLY_HIGH_VOLUME: "volume anomaly",
    AnomalyType.UNUSUALLY_LOW_VOLUME: "volume anomaly",
    AnomalyType.ABNORMAL_VOLUME: "volume anomaly",
}

# Weighted contributions that sum to the final score (within rounding).
_W_SEVERITY = 70.0
_W_MULTI = 15.0
_W_NOVELTY = 15.0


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


def _score_components(
    anomalies: list[MarketAnomaly],
    *,
    prior_research_hits: int = 0,
) -> tuple[int, dict[str, float]]:
    """
    Research Opportunity Score = research priority, not expected return.

    Displayed components are weighted contributions that sum to the final score
    (within integer rounding).
    """
    if not anomalies:
        return 0, {}

    max_sev = max(a.severity for a in anomalies)
    top = max(anomalies, key=lambda a: a.severity)
    primary_label = _ANOMALY_COMPONENT_LABELS.get(top.anomaly_type, "signal severity")

    severity_contrib = round(max_sev * _W_SEVERITY, 2)
    multi_frac = min(1.0, max(0, len(anomalies) - 1) / 3.0)
    multi_contrib = round(multi_frac * _W_MULTI, 2)
    novelty_frac = max(0.0, 1.0 - min(1.0, max(0, prior_research_hits) / 3.0))
    novelty_contrib = round(novelty_frac * _W_NOVELTY, 2)

    components = {
        primary_label: severity_contrib,
        "cross-sectional rarity": multi_contrib,
        "research novelty": novelty_contrib,
    }
    raw = severity_contrib + multi_contrib + novelty_contrib
    score = max(0, min(100, int(round(raw))))
    return score, components


def components_sum_to_score(components: dict[str, float], score: int, *, tol: float = 1.0) -> bool:
    """Test helper: displayed contributions reconcile with the final score."""
    return abs(sum(components.values()) - float(score)) <= tol


def _opportunity_score(anomalies: list[MarketAnomaly], *, prior_research_hits: int = 0) -> int:
    score, _ = _score_components(anomalies, prior_research_hits=prior_research_hits)
    return score


def _priority(score: int, n_signals: int) -> OpportunityPriority:
    if score >= 75 or n_signals >= 3:
        return OpportunityPriority.HIGH
    if score >= 45:
        return OpportunityPriority.MEDIUM
    return OpportunityPriority.LOW


def _summary(symbol: str, types: list[AnomalyType], score: int, components: dict[str, float]) -> str:
    type_labels = [t.value.replace("_", " ").title() for t in types]
    if len(type_labels) == 1:
        signals = type_labels[0]
    elif len(type_labels) == 2:
        signals = f"{type_labels[0]} and {type_labels[1]}"
    else:
        signals = ", ".join(type_labels[:-1]) + f", and {type_labels[-1]}"
    parts = [f"{k} {v:.0f}" for k, v in components.items()]
    comps = "; ".join(parts) if parts else "severity"
    total = sum(components.values())
    return (
        f"{symbol} shows combined signals ({signals}) with Research Opportunity Score "
        f"{score}/100 (research priority — not expected return). "
        f"Weighted contributions (sum {total:.0f}): {comps}."
    )


def aggregate_opportunities(
    anomalies: list[MarketAnomaly],
    *,
    prior_research_hits_by_symbol: dict[str, int] | None = None,
) -> list[ResearchOpportunity]:
    """Group anomalies by (symbol, as_of) into ranked ResearchOpportunity objects."""
    hits = prior_research_hits_by_symbol or {}
    groups: dict[tuple[str, date | None], list[MarketAnomaly]] = defaultdict(list)
    for a in anomalies:
        groups[(a.symbol.upper(), a.as_of)].append(a)

    opportunities: list[ResearchOpportunity] = []
    for (symbol, as_of), group in groups.items():
        score, components = _score_components(
            group, prior_research_hits=int(hits.get(symbol, 0))
        )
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
                summary=_summary(symbol, types, score, components),
                source_anomaly_types=types,
                score_components=components,
            )
        )

    return sorted(opportunities, key=lambda o: o.opportunity_score, reverse=True)
