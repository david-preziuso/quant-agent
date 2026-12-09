"""Tests for autonomous follow-up selection, queue, lineage, and guardrails."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.config import get_settings
from app.schemas.domain import (
    ConditionOperator,
    EvaluationStatus,
    FeatureName,
    FollowUpDecision,
    Hypothesis,
    HypothesisType,
    OpportunityPriority,
    RecommendationStatus,
    RecommendedResearch,
    SignalCondition,
)
from app.services.followup.child_hypothesis import (
    build_child_hypothesis_from_recommendation,
    next_generation,
)
from app.services.followup.selection import select_followup
from app.services.hypothesis_validation import validate_hypothesis_consistency


def _parent(**kwargs) -> Hypothesis:
    base = dict(
        title="Post-shock mean reversion — TSLA",
        hypothesis_statement="After large negative shocks, TSLA mean-reverts.",
        rationale="shock",
        hypothesis_type=HypothesisType.MEAN_REVERSION,
        asset_universe=["TSLA"],
        signal_conditions=[
            SignalCondition(
                feature=FeatureName.RETURN_1D,
                operator=ConditionOperator.LT,
                value=-0.05,
            )
        ],
        expected_behavior="reversion",
        holding_period=5,
        confidence=0.7,
        research_generation=0,
    )
    base.update(kwargs)
    return Hypothesis(**base)


def _rec(**kwargs) -> RecommendedResearch:
    base = dict(
        research_run_id=uuid4(),
        source_hypothesis_id=uuid4(),
        source_opportunity_id=uuid4(),
        title="Test momentum continuation",
        research_question=(
            "Do TSLA-like conditions exhibit short-term momentum continuation "
            "rather than mean reversion?"
        ),
        rationale="Prior mean reversion rejected",
        proposed_change="Invert expected behavior toward momentum continuation",
        priority=OpportunityPriority.HIGH,
        status=RecommendationStatus.PROPOSED,
        source_classification=EvaluationStatus.REJECTED,
        grounded_metrics={"sharpe": 0.02},
    )
    base.update(kwargs)
    return RecommendedResearch(**base)


def test_select_queues_rejected_high_opportunity():
    result = select_followup(
        _rec(),
        opportunity_score=100,
        parent_generation=0,
        validation_score=20,
        queue_size=0,
        similar_to_existing=False,
    )
    assert result.decision == FollowUpDecision.QUEUED
    assert "alternative" in result.reason.lower() or "high" in result.reason.lower()


def test_select_defers_at_max_depth(monkeypatch):
    monkeypatch.setenv("MAX_RESEARCH_GENERATION_DEPTH", "1")
    get_settings.cache_clear()
    try:
        result = select_followup(
            _rec(),
            opportunity_score=100,
            parent_generation=1,  # next gen would be 2 > 1
            validation_score=20,
            queue_size=0,
            similar_to_existing=False,
        )
        assert result.decision == FollowUpDecision.DEFERRED
        assert "MAX_RESEARCH_DEPTH" in result.reason
    finally:
        monkeypatch.delenv("MAX_RESEARCH_GENERATION_DEPTH", raising=False)
        get_settings.cache_clear()


def test_select_defers_when_queue_full(monkeypatch):
    monkeypatch.setenv("MAX_QUEUED_RESEARCH_ITEMS", "2")
    get_settings.cache_clear()
    try:
        result = select_followup(
            _rec(),
            opportunity_score=100,
            parent_generation=0,
            validation_score=20,
            queue_size=2,
            similar_to_existing=False,
        )
        assert result.decision == FollowUpDecision.DEFERRED
        assert "MAX_QUEUED" in result.reason
    finally:
        monkeypatch.delenv("MAX_QUEUED_RESEARCH_ITEMS", raising=False)
        get_settings.cache_clear()


def test_select_dismisses_duplicates():
    result = select_followup(
        _rec(),
        opportunity_score=100,
        parent_generation=0,
        validation_score=20,
        queue_size=0,
        similar_to_existing=True,
        similar_reason="DUPLICATE_FOLLOWUP_SKIPPED: similar",
    )
    assert result.decision == FollowUpDecision.DISMISSED


def test_select_respects_disabled_autonomy(monkeypatch):
    monkeypatch.setenv("AUTONOMOUS_FOLLOWUPS_ENABLED", "false")
    get_settings.cache_clear()
    try:
        result = select_followup(
            _rec(),
            opportunity_score=100,
            parent_generation=0,
            validation_score=20,
            queue_size=0,
            similar_to_existing=False,
        )
        assert result.decision == FollowUpDecision.DEFERRED
        assert "disabled" in result.reason.lower()
    finally:
        monkeypatch.delenv("AUTONOMOUS_FOLLOWUPS_ENABLED", raising=False)
        get_settings.cache_clear()


def test_child_hypothesis_lineage_and_generation():
    parent = _parent()
    rec = _rec(source_hypothesis_id=parent.hypothesis_id)
    child = build_child_hypothesis_from_recommendation(recommendation=rec, parent=parent)
    assert child.parent_hypothesis_id == parent.hypothesis_id
    assert child.root_hypothesis_id == (parent.root_hypothesis_id or parent.hypothesis_id)
    assert child.research_generation == next_generation(parent.research_generation)
    assert child.research_generation == 1
    assert child.hypothesis_type == HypothesisType.MOMENTUM
    assert "TSLA" in child.asset_universe


def test_child_hypothesis_passes_consistency_with_negative_shock():
    from app.schemas.domain import AnomalyType, OpportunityPriority, ResearchOpportunity

    parent = _parent()
    rec = _rec(source_hypothesis_id=parent.hypothesis_id)
    child = build_child_hypothesis_from_recommendation(recommendation=rec, parent=parent)
    opp = ResearchOpportunity(
        opportunity_id=uuid4(),
        symbol="TSLA",
        opportunity_score=100,
        priority=OpportunityPriority.HIGH,
        summary="shock",
        supporting_metrics={"return_1d": -0.1387, "volume_zscore_30d": 2.3},
        source_anomaly_types=[AnomalyType.LARGE_PRICE_MOVE, AnomalyType.UNUSUALLY_HIGH_VOLUME],
    )
    ok, failures = validate_hypothesis_consistency(child, opportunity=opp)
    assert ok, failures


def test_insufficient_evidence_queues_expansion():
    result = select_followup(
        _rec(
            source_classification=EvaluationStatus.INSUFFICIENT_EVIDENCE,
            priority=OpportunityPriority.MEDIUM,
            proposed_change="Broaden the asset universe and extend the backtest window.",
        ),
        opportunity_score=60,
        parent_generation=0,
        validation_score=10,
        queue_size=0,
        similar_to_existing=False,
    )
    assert result.decision == FollowUpDecision.QUEUED


def test_low_priority_deferred_by_min_threshold(monkeypatch):
    monkeypatch.setenv("MIN_FOLLOWUP_PRIORITY", "HIGH")
    get_settings.cache_clear()
    try:
        result = select_followup(
            _rec(priority=OpportunityPriority.LOW, source_classification=EvaluationStatus.REJECTED),
            opportunity_score=50,
            parent_generation=0,
            validation_score=10,
            queue_size=0,
            similar_to_existing=False,
        )
        assert result.decision == FollowUpDecision.DEFERRED
        assert "MIN_FOLLOWUP_PRIORITY" in result.reason
    finally:
        monkeypatch.delenv("MIN_FOLLOWUP_PRIORITY", raising=False)
        get_settings.cache_clear()


def test_csv_columns_include_lineage_fields():
    from app.services.exports.csv_exporter import CSV_COLUMNS

    for col in (
        "research_thread_id",
        "research_type",
        "recommendation_id",
        "queue_item_id",
        "selection_reason",
        "parent_hypothesis_id",
        "root_hypothesis_id",
        "research_generation",
    ):
        assert col in CSV_COLUMNS


_SECTORS = {
    "TSLA": "Consumer Discretionary",
    **{f"CD{i}": "Consumer Discretionary" for i in range(6)},
    "ODD": "Utilities",  # sector too small to test across
}


def test_single_stock_follow_up_is_tested_across_its_sector(monkeypatch):
    from app.services import universe

    monkeypatch.setattr(universe, "get_sector_map", lambda path=None: dict(_SECTORS))
    child = build_child_hypothesis_from_recommendation(recommendation=_rec(), parent=_parent())
    assert child.asset_universe[0] == "TSLA"
    assert sorted(child.asset_universe[1:]) == [f"CD{i}" for i in range(6)]
    assert child.title.endswith("— Consumer Discretionary sector (7 stocks)")

    # No usable sector: the stock stays on its own.
    lone = build_child_hypothesis_from_recommendation(
        recommendation=_rec(), parent=_parent(asset_universe=["ODD"])
    )
    assert lone.asset_universe == ["ODD"]


def test_stored_single_stock_spec_is_widened(monkeypatch):
    from app.services import universe
    from app.services.followup.same_run import widen_single_stock_spec

    monkeypatch.setattr(universe, "get_sector_map", lambda path=None: dict(_SECTORS))
    spec = {
        "asset_universe": ["TSLA"],
        "experiment_universe": ["TSLA"],
        "experiment_mode": "PORTFOLIO",
        "representative_asset": "TSLA",
        "experiment_fingerprint": "fp",
    }
    out = widen_single_stock_spec(spec)
    assert out["asset_universe"][0] == "TSLA" and len(out["asset_universe"]) == 7
    assert out["experiment_universe"] == out["asset_universe"]
    assert out["experiment_mode"] == "EVENT_STUDY"
    assert out["representative_asset"] is None
    assert out["experiment_fingerprint"] == "fp"  # duplicate detection unchanged
    assert widen_single_stock_spec({"asset_universe": ["ODD"]}) == {"asset_universe": ["ODD"]}
