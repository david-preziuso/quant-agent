"""Opportunity aggregation tests."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

from app.schemas.domain import AnomalyType, MarketAnomaly, OpportunityPriority
from app.services.opportunities import aggregate_opportunities


def _anomaly(
    symbol: str,
    atype: AnomalyType,
    severity: float,
    *,
    as_of: date | None = None,
    metrics: dict | None = None,
) -> MarketAnomaly:
    return MarketAnomaly(
        anomaly_id=uuid4(),
        symbol=symbol,
        anomaly_type=atype,
        severity=severity,
        description=f"{atype.value}",
        supporting_metrics=metrics or {"return_1d": -0.1387},
        as_of=as_of or date(2024, 6, 1),
    )


def test_aggregate_groups_by_symbol_as_of():
    anomalies = [
        _anomaly("AAPL", AnomalyType.UNUSUALLY_HIGH_VOLUME, 0.8, metrics={"volume_zscore_30d": 3.0}),
        _anomaly("AAPL", AnomalyType.LARGE_PRICE_MOVE, 0.7, metrics={"return_1d": -0.1387}),
        _anomaly("MSFT", AnomalyType.MOMENTUM, 0.5, metrics={"return_5d": 0.08}),
    ]
    opps = aggregate_opportunities(anomalies)
    assert len(opps) == 2
    assert opps[0].symbol == "AAPL"
    assert opps[0].opportunity_score >= opps[1].opportunity_score
    assert len(opps[0].anomaly_ids) == 2
    assert any("1-day return" in h for h in opps[0].signal_highlights)


def test_priority_rules():
    high = aggregate_opportunities(
        [
            _anomaly("X", AnomalyType.MOMENTUM, 0.9),
            _anomaly("X", AnomalyType.VOLATILITY_SPIKE, 0.8),
            _anomaly("X", AnomalyType.LARGE_PRICE_MOVE, 0.7),
        ]
    )[0]
    assert high.priority == OpportunityPriority.HIGH
    assert high.opportunity_score >= 75 or len(high.anomaly_ids) >= 3

    medium = aggregate_opportunities(
        [_anomaly("Y", AnomalyType.MOMENTUM, 0.5, metrics={"return_5d": 0.06})]
    )[0]
    assert medium.priority == OpportunityPriority.MEDIUM
    assert 45 <= medium.opportunity_score < 75

    low = aggregate_opportunities(
        [_anomaly("Z", AnomalyType.MOMENTUM, 0.2, metrics={"return_5d": 0.01})]
    )[0]
    assert low.priority == OpportunityPriority.LOW


def test_summary_mentions_symbol_and_signals():
    opps = aggregate_opportunities(
        [
            _anomaly("NVDA", AnomalyType.UNUSUALLY_HIGH_VOLUME, 0.85),
            _anomaly("NVDA", AnomalyType.MOMENTUM, 0.6),
        ]
    )
    assert "NVDA" in opps[0].summary
    assert "Volume" in opps[0].summary or "Momentum" in opps[0].summary
