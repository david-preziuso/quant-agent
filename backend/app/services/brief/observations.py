"""Deterministic market observation synthesis from opportunity metrics."""

from __future__ import annotations

from app.schemas.domain import AnomalyType, MarketObservation, ResearchOpportunity

_PERCENT_KEYS = {
    "return_1d",
    "return_5d",
    "return_10d",
    "return_20d",
    "volatility_20d",
    "abs_return_1d",
}

_BEHAVIOR_PHRASES: dict[AnomalyType, str] = {
    AnomalyType.LARGE_PRICE_MOVE: "an unusually large daily price move",
    AnomalyType.MOMENTUM: "notable short-term momentum",
    AnomalyType.VOLATILITY_SPIKE: "elevated realized volatility",
    AnomalyType.UNUSUALLY_HIGH_VOLUME: "unusually high trading volume",
    AnomalyType.UNUSUALLY_LOW_VOLUME: "unusually low trading volume",
    AnomalyType.ABNORMAL_VOLUME: "abnormal trading volume",
}


def _fmt_metric(key: str, value: float) -> str:
    if key in _PERCENT_KEYS:
        return f"{value:.2%}"
    if abs(value) >= 1000:
        return f"{value:,.0f}"
    return f"{value:.2f}"


def _metric_clause(metrics: dict[str, float]) -> list[str]:
    clauses: list[str] = []
    if "return_1d" in metrics:
        r = metrics["return_1d"]
        direction = "decline" if r < 0 else "gain"
        clauses.append(f"a {_fmt_metric('return_1d', abs(r))} one-day {direction}")
    if "return_5d" in metrics:
        r = metrics["return_5d"]
        if r < 0:
            clauses.append(f"negative five-day momentum ({_fmt_metric('return_5d', r)})")
        else:
            clauses.append(f"positive five-day momentum ({_fmt_metric('return_5d', r)})")
    if "volatility_20d" in metrics:
        clauses.append(
            f"elevated realized volatility ({_fmt_metric('volatility_20d', metrics['volatility_20d'])})"
        )
    elif "volatility_zscore" in metrics and metrics["volatility_zscore"] >= 1.5:
        clauses.append(
            f"a volatility z-score of {_fmt_metric('volatility_zscore', metrics['volatility_zscore'])}"
        )
    if "volume_zscore_30d" in metrics:
        z = metrics["volume_zscore_30d"]
        if z >= 1.5:
            clauses.append(f"unusually high volume (z={_fmt_metric('volume_zscore_30d', z)})")
        elif z <= -1.5:
            clauses.append(f"unusually low volume (z={_fmt_metric('volume_zscore_30d', z)})")
    return clauses


def synthesize_observation(opportunity: ResearchOpportunity) -> MarketObservation:
    """Build a grounded observation statement from persisted opportunity data only."""
    symbol = opportunity.symbol
    score = opportunity.opportunity_score
    metrics = dict(opportunity.supporting_metrics)
    clauses = _metric_clause(metrics)

    type_phrases = [
        _BEHAVIOR_PHRASES[t]
        for t in opportunity.source_anomaly_types
        if t in _BEHAVIOR_PHRASES
    ]

    if len(clauses) >= 2:
        combo = ", ".join(clauses[:-1]) + f", and {clauses[-1]}"
        statement = (
            f"{symbol} exhibited a cluster of unusual behavior, combining {combo}."
        )
    elif clauses:
        statement = f"{symbol} exhibited {clauses[0]}."
    elif len(type_phrases) >= 2:
        combo = ", ".join(type_phrases[:-1]) + f", and {type_phrases[-1]}"
        statement = f"{symbol} showed {combo}."
    elif type_phrases:
        statement = f"{symbol} showed {type_phrases[0]}."
    else:
        statement = opportunity.summary

    if score >= 75 and "strongest" not in statement.lower():
        statement = statement.rstrip(".") + (
            f", ranking among the most information-rich conditions "
            f"observed (Research Opportunity Score {score}/100)."
        )

    return MarketObservation(
        opportunity_id=opportunity.opportunity_id,
        symbol=symbol,
        statement=statement,
        research_opportunity_score=score,
        supporting_metrics=metrics,
        signal_highlights=list(opportunity.signal_highlights),
    )


def synthesize_market_observations(
    opportunities: list[ResearchOpportunity],
    *,
    limit: int = 5,
) -> list[MarketObservation]:
    ranked = sorted(opportunities, key=lambda o: o.opportunity_score, reverse=True)
    return [synthesize_observation(o) for o in ranked[:limit]]
