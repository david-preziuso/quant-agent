"""Deterministic hypothesis consistency validation against source opportunities/anomalies."""

from __future__ import annotations

from statistics import mean

from app.schemas.domain import (
    AnomalyType,
    ConditionOperator,
    FeatureName,
    Hypothesis,
    MarketAnomaly,
    ResearchOpportunity,
    SignalCondition,
)

_MVP_HOLDING_MIN = 1
_MVP_HOLDING_MAX = 60

_VOLUME_HIGH = {
    AnomalyType.UNUSUALLY_HIGH_VOLUME,
    AnomalyType.ABNORMAL_VOLUME,
}
_VOLUME_LOW = {AnomalyType.UNUSUALLY_LOW_VOLUME}

_POSITIVE_OPS = {ConditionOperator.GT, ConditionOperator.GTE}
_NEGATIVE_OPS = {ConditionOperator.LT, ConditionOperator.LTE}


def _collect_metrics(
    opportunity: ResearchOpportunity | None,
    anomalies: list[MarketAnomaly] | None,
) -> dict[str, float]:
    metrics: dict[str, float] = {}
    if opportunity is not None:
        for k, v in (opportunity.supporting_metrics or {}).items():
            metrics[str(k)] = float(v)
    for a in anomalies or []:
        for k, v in (a.supporting_metrics or {}).items():
            metrics.setdefault(str(k), float(v))
    return metrics


def _source_anomaly_types(
    opportunity: ResearchOpportunity | None,
    anomalies: list[MarketAnomaly] | None,
) -> set[AnomalyType]:
    types: set[AnomalyType] = set()
    if opportunity is not None:
        types.update(opportunity.source_anomaly_types or [])
    for a in anomalies or []:
        types.add(a.anomaly_type)
    return types


def _source_symbols(
    opportunity: ResearchOpportunity | None,
    anomalies: list[MarketAnomaly] | None,
) -> set[str]:
    symbols: set[str] = set()
    if opportunity is not None and opportunity.symbol:
        symbols.add(opportunity.symbol.upper())
    for a in anomalies or []:
        if a.symbol:
            symbols.add(a.symbol.upper())
    return symbols


def _metric_values(
    metrics: dict[str, float],
    anomalies: list[MarketAnomaly] | None,
    key: str,
) -> list[float]:
    values: list[float] = []
    if key in metrics:
        values.append(metrics[key])
    for a in anomalies or []:
        if key in (a.supporting_metrics or {}):
            values.append(float(a.supporting_metrics[key]))
    return values


def _mean_or_none(values: list[float]) -> float | None:
    if not values:
        return None
    return float(mean(values))


def _contradicts_positive_return(cond: SignalCondition, source_value: float) -> bool:
    """True when source return is negative but condition requires GT/GTE a positive threshold."""
    if source_value >= 0:
        return False
    if cond.operator not in _POSITIVE_OPS:
        return False
    return cond.value > 0 or (cond.value == 0 and cond.operator == ConditionOperator.GT)


def validate_hypothesis_consistency(
    hypothesis: Hypothesis,
    opportunity: ResearchOpportunity | None = None,
    anomalies: list[MarketAnomaly] | None = None,
) -> tuple[bool, list[str]]:
    """
    Deterministic consistency checks between a hypothesis and its source signals.

    Returns (ok, failure_reasons). Empty failure list means valid.
    """
    failures: list[str] = []

    if not hypothesis.signal_conditions:
        failures.append("signal_conditions must be non-empty")

    if not (_MVP_HOLDING_MIN <= hypothesis.holding_period <= _MVP_HOLDING_MAX):
        failures.append(
            f"holding_period={hypothesis.holding_period} outside MVP range "
            f"{_MVP_HOLDING_MIN}–{_MVP_HOLDING_MAX}"
        )

    source_symbols = _source_symbols(opportunity, anomalies)
    if source_symbols:
        universe = {s.upper() for s in hypothesis.asset_universe}
        if not universe.intersection(source_symbols):
            failures.append(
                f"asset_universe {sorted(universe)} does not intersect source "
                f"symbol(s) {sorted(source_symbols)}"
            )

    metrics = _collect_metrics(opportunity, anomalies)
    types = _source_anomaly_types(opportunity, anomalies)

    return_5d = _mean_or_none(_metric_values(metrics, anomalies, "return_5d"))
    return_1d = _mean_or_none(_metric_values(metrics, anomalies, "return_1d"))

    for cond in hypothesis.signal_conditions:
        if cond.feature == FeatureName.RETURN_5D and return_5d is not None:
            if _contradicts_positive_return(cond, return_5d):
                failures.append(
                    f"RETURN_5D {cond.operator.value} {cond.value} contradicts "
                    f"source return_5d={return_5d:.4f} (< 0)"
                )

        if cond.feature == FeatureName.RETURN_1D and return_1d is not None:
            if _contradicts_positive_return(cond, return_1d):
                failures.append(
                    f"RETURN_1D {cond.operator.value} {cond.value} contradicts "
                    f"source return_1d={return_1d:.4f} (< 0)"
                )

        if cond.feature == FeatureName.VOLUME_ZSCORE_30D:
            if types & _VOLUME_LOW:
                if cond.operator in _POSITIVE_OPS and cond.value > 0:
                    failures.append(
                        "VOLUME_ZSCORE_30D requires high volume but source has "
                        "UNUSUALLY_LOW_VOLUME"
                    )
            if types & _VOLUME_HIGH:
                if cond.operator in _NEGATIVE_OPS and cond.value < 0:
                    failures.append(
                        "VOLUME_ZSCORE_30D requires low volume but source has "
                        "UNUSUALLY_HIGH_VOLUME"
                    )

    # Large negative 1d move vs momentum-style RETURN_1D GT positive
    if AnomalyType.LARGE_PRICE_MOVE in types and return_1d is not None and return_1d < 0:
        for cond in hypothesis.signal_conditions:
            if cond.feature == FeatureName.RETURN_1D and _contradicts_positive_return(
                cond, return_1d
            ):
                msg = (
                    f"LARGE_PRICE_MOVE with negative return_1d={return_1d:.4f} "
                    f"rejects RETURN_1D {cond.operator.value} {cond.value}"
                )
                if msg not in failures:
                    failures.append(msg)

    return (len(failures) == 0, failures)
