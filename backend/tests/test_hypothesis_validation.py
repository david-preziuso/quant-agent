"""Hypothesis consistency validation tests."""

from __future__ import annotations

from uuid import uuid4

from app.schemas.domain import (
    AnomalyType,
    ConditionOperator,
    FeatureName,
    Hypothesis,
    HypothesisType,
    MarketAnomaly,
    OpportunityPriority,
    ResearchOpportunity,
    SignalCondition,
)
from app.services.hypothesis_validation import validate_hypothesis_consistency


def _hyp(**overrides) -> Hypothesis:
    base = dict(
        title="t",
        hypothesis_statement="s",
        rationale="r",
        hypothesis_type=HypothesisType.MOMENTUM,
        asset_universe=["GOOGL"],
        signal_conditions=[
            SignalCondition(
                feature=FeatureName.RETURN_5D,
                operator=ConditionOperator.GT,
                value=0.05,
            )
        ],
        expected_behavior="up",
        holding_period=10,
        confidence=0.5,
    )
    base.update(overrides)
    return Hypothesis(**base)


def test_rejects_positive_return_5d_when_source_negative():
    opp = ResearchOpportunity(
        symbol="GOOGL",
        opportunity_score=80,
        priority=OpportunityPriority.HIGH,
        summary="down",
        supporting_metrics={"return_5d": -0.0991},
        source_anomaly_types=[AnomalyType.MOMENTUM],
    )
    ok, failures = validate_hypothesis_consistency(_hyp(), opportunity=opp)
    assert ok is False
    assert any("RETURN_5D" in f for f in failures)


def test_accepts_consistent_momentum():
    opp = ResearchOpportunity(
        symbol="NVDA",
        opportunity_score=80,
        priority=OpportunityPriority.HIGH,
        summary="up",
        supporting_metrics={"return_5d": 0.08},
        source_anomaly_types=[AnomalyType.MOMENTUM],
    )
    h = _hyp(asset_universe=["NVDA"])
    ok, failures = validate_hypothesis_consistency(h, opportunity=opp)
    assert ok is True
    assert failures == []


def test_rejects_high_volume_condition_on_low_volume_anomaly():
    a = MarketAnomaly(
        symbol="META",
        anomaly_type=AnomalyType.UNUSUALLY_LOW_VOLUME,
        severity=0.7,
        description="low vol",
        supporting_metrics={"volume_zscore_30d": -2.5},
    )
    h = _hyp(
        asset_universe=["META"],
        signal_conditions=[
            SignalCondition(
                feature=FeatureName.VOLUME_ZSCORE_30D,
                operator=ConditionOperator.GT,
                value=2.0,
            )
        ],
    )
    ok, failures = validate_hypothesis_consistency(h, anomalies=[a])
    assert ok is False
    assert any("UNUSUALLY_LOW_VOLUME" in f for f in failures)


def test_rejects_low_volume_condition_on_high_volume_anomaly():
    a = MarketAnomaly(
        symbol="AMD",
        anomaly_type=AnomalyType.UNUSUALLY_HIGH_VOLUME,
        severity=0.8,
        description="high vol",
        supporting_metrics={"volume_zscore_30d": 3.0},
    )
    h = _hyp(
        asset_universe=["AMD"],
        signal_conditions=[
            SignalCondition(
                feature=FeatureName.VOLUME_ZSCORE_30D,
                operator=ConditionOperator.LT,
                value=-2.0,
            )
        ],
    )
    ok, failures = validate_hypothesis_consistency(h, anomalies=[a])
    assert ok is False
    assert any("UNUSUALLY_HIGH_VOLUME" in f for f in failures)


def test_rejects_positive_return_1d_after_negative_large_move():
    a = MarketAnomaly(
        symbol="TSLA",
        anomaly_type=AnomalyType.LARGE_PRICE_MOVE,
        severity=0.9,
        description="crash",
        supporting_metrics={"return_1d": -0.08},
    )
    h = _hyp(
        asset_universe=["TSLA"],
        signal_conditions=[
            SignalCondition(
                feature=FeatureName.RETURN_1D,
                operator=ConditionOperator.GT,
                value=0.03,
            )
        ],
    )
    ok, failures = validate_hypothesis_consistency(h, anomalies=[a])
    assert ok is False
    assert any("RETURN_1D" in f for f in failures)


def test_rejects_universe_not_intersecting_source():
    opp = ResearchOpportunity(
        symbol="AAPL",
        opportunity_score=50,
        priority=OpportunityPriority.MEDIUM,
        summary="aapl",
        supporting_metrics={"return_5d": 0.02},
    )
    ok, failures = validate_hypothesis_consistency(
        _hyp(asset_universe=["MSFT"]),
        opportunity=opp,
    )
    assert ok is False
    assert any("asset_universe" in f for f in failures)


def test_rejects_holding_period_outside_mvp():
    ok, failures = validate_hypothesis_consistency(_hyp(holding_period=90))
    assert ok is False
    assert any("holding_period" in f for f in failures)


def test_lineage_defaults_on_hypothesis():
    h = _hyp()
    assert h.root_hypothesis_id == h.hypothesis_id
    assert h.research_generation == 0
    assert h.parent_hypothesis_id is None
    assert h.hypothesis_id != uuid4()  # sanity
