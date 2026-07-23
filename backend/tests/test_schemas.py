"""Schema validation tests."""

from datetime import date
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.domain import (
    AnomalyType,
    ConditionOperator,
    EntryRules,
    EvaluationResult,
    EvaluationStatus,
    FeatureName,
    Hypothesis,
    HypothesisType,
    MarketAnomaly,
    ResearchPlan,
    ResearchRunState,
    SignalCondition,
)


def test_market_anomaly_valid():
    a = MarketAnomaly(
        symbol="NVDA",
        anomaly_type=AnomalyType.UNUSUALLY_HIGH_VOLUME,
        severity=0.87,
        description="Volume significantly above 30-day average.",
        supporting_metrics={"volume_zscore_30d": 3.1},
    )
    assert a.symbol == "NVDA"
    assert 0 <= a.severity <= 1
    assert a.signal_strength == 87


def test_market_anomaly_signal_strength_clamped():
    a = MarketAnomaly(
        symbol="AAPL",
        anomaly_type=AnomalyType.MOMENTUM,
        severity=0.004,
        description="tiny",
    )
    assert a.signal_strength == 0
    b = MarketAnomaly(
        symbol="AAPL",
        anomaly_type=AnomalyType.MOMENTUM,
        severity=1.0,
        description="max",
    )
    assert b.signal_strength == 100


def test_market_anomaly_severity_bounds():
    with pytest.raises(ValidationError):
        MarketAnomaly(
            symbol="AAPL",
            anomaly_type=AnomalyType.MOMENTUM,
            severity=1.5,
            description="bad",
        )


def test_hypothesis_requires_signal_conditions():
    with pytest.raises(ValidationError):
        Hypothesis(
            title="t",
            hypothesis_statement="s",
            rationale="r",
            hypothesis_type=HypothesisType.MOMENTUM,
            asset_universe=["AAPL"],
            signal_conditions=[],
            expected_behavior="up",
            holding_period=10,
            confidence=0.5,
        )


def test_hypothesis_structured():
    h = Hypothesis(
        title="Volume momentum",
        hypothesis_statement="Volume > 2σ and positive 5d momentum → positive 10d excess return",
        rationale="Anomaly-driven",
        hypothesis_type=HypothesisType.VOLUME_CONFIRMED_MOMENTUM,
        asset_universe=["NVDA", "AMD"],
        signal_conditions=[
            SignalCondition(
                feature=FeatureName.VOLUME_ZSCORE_30D,
                operator=ConditionOperator.GT,
                value=2.0,
            )
        ],
        expected_behavior="Positive excess return",
        holding_period=10,
        confidence=0.7,
        source_anomalies=[uuid4()],
    )
    assert h.holding_period == 10


def test_signal_condition_between_requires_high():
    with pytest.raises(ValidationError):
        SignalCondition(
            feature=FeatureName.RETURN_5D,
            operator=ConditionOperator.BETWEEN,
            value=-0.05,
        )


def test_research_plan_executable():
    hid = uuid4()
    plan = ResearchPlan(
        hypothesis_id=hid,
        asset_universe=["AAPL"],
        required_features=[FeatureName.RETURN_5D],
        entry_rules=EntryRules(
            conditions=[
                SignalCondition(
                    feature=FeatureName.RETURN_5D,
                    operator=ConditionOperator.GT,
                    value=0.0,
                )
            ]
        ),
        exit_rules={"holding_period_days": 10},
        holding_period=10,
        backtest_start=date(2023, 1, 1),
        backtest_end=date(2025, 1, 1),
    )
    assert plan.transaction_cost_bps == 5.0
    assert plan.entry_rules.side == "LONG"


def test_evaluation_status():
    ev = EvaluationResult(
        hypothesis_id=uuid4(),
        validation_score=72,
        status=EvaluationStatus.PROMISING,
        strengths=["ok"],
        weaknesses=["sample"],
        risk_flags=[],
        recommended_next_steps=["oos"],
    )
    assert ev.status == EvaluationStatus.PROMISING
    assert EvaluationStatus.INSUFFICIENT_EVIDENCE.value == "INSUFFICIENT_EVIDENCE"


def test_research_run_states():
    assert ResearchRunState.PENDING.value == "PENDING"
    assert ResearchRunState.COMPLETED.value == "COMPLETED"
    assert ResearchRunState.FAILED.value == "FAILED"


def test_pipeline_outcomes_include_invalid_and_insufficient():
    from app.schemas.domain import HypothesisPipelineOutcome

    assert HypothesisPipelineOutcome.INVALID_HYPOTHESIS.value == "INVALID_HYPOTHESIS"
    assert HypothesisPipelineOutcome.INSUFFICIENT_EVIDENCE.value == "INSUFFICIENT_EVIDENCE"


def test_hypothesis_lineage_defaults():
    h = Hypothesis(
        title="Volume momentum",
        hypothesis_statement="Volume > 2σ and positive 5d momentum → positive 10d excess return",
        rationale="Anomaly-driven",
        hypothesis_type=HypothesisType.VOLUME_CONFIRMED_MOMENTUM,
        asset_universe=["NVDA"],
        signal_conditions=[
            SignalCondition(
                feature=FeatureName.VOLUME_ZSCORE_30D,
                operator=ConditionOperator.GT,
                value=2.0,
            )
        ],
        expected_behavior="Positive excess return",
        holding_period=10,
        confidence=0.7,
    )
    assert h.root_hypothesis_id == h.hypothesis_id
    assert h.research_generation == 0
    assert h.parent_hypothesis_id is None
