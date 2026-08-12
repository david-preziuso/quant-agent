"""Tests for Research Brief learning-loop synthesis."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

from app.schemas.domain import (
    AnomalyType,
    EvaluationStatus,
    Hypothesis,
    HypothesisPipelineOutcome,
    HypothesisType,
    OpportunityPriority,
    PerformanceMetrics,
    RecommendationStatus,
    ResearchOpportunity,
    ResearchReport,
    SignalCondition,
    ConditionOperator,
    FeatureName,
)
from app.services.brief.learnings import (
    assert_no_raw_ids,
    duplicate_note,
    synthesize_learnings,
)
from app.services.brief.observations import synthesize_market_observations
from app.services.brief.opportunity_status import opportunity_research_status
from app.services.brief.recommendations import build_recommendation_from_experiment


def _hypothesis(**kwargs) -> Hypothesis:
    defaults = dict(
        title="TSLA post-shock mean reversion",
        hypothesis_statement="After large negative shocks, TSLA mean-reverts.",
        rationale="Shock clustering",
        hypothesis_type=HypothesisType.MEAN_REVERSION,
        asset_universe=["TSLA"],
        signal_conditions=[
            SignalCondition(
                feature=FeatureName.RETURN_1D,
                operator=ConditionOperator.LT,
                value=-0.05,
            )
        ],
        expected_behavior="price recovers over 5 days",
        holding_period=5,
        confidence=0.8,
    )
    defaults.update(kwargs)
    return Hypothesis(**defaults)


def _metrics(**kwargs) -> PerformanceMetrics:
    defaults = dict(
        total_return=-0.2,
        cagr=-0.1,
        sharpe=0.02,
        sortino=0.01,
        max_drawdown=-0.622,
        win_rate=0.4,
        n_trades=40,
        average_trade_return=-0.01,
        volatility=0.3,
        benchmark_return=0.1,
        excess_return=-0.3,
    )
    defaults.update(kwargs)
    return PerformanceMetrics(**defaults)


def _report(hypothesis_id, status=EvaluationStatus.REJECTED, metrics=None) -> ResearchReport:
    return ResearchReport(
        report_id=uuid4(),
        hypothesis_id=hypothesis_id,
        research_run_id=uuid4(),
        status=status,
        title="Report",
        why_investigated="x",
        triggering_anomaly_summary="y",
        experiment_design="z",
        backtest_summary="b",
        benchmark_comparison="c",
        critic_evaluation="d",
        risks_and_limitations="e",
        final_assessment="f",
        metrics=metrics or _metrics(),
        recommended_next_steps=["Investigate regime filters"],
        risk_flags=["POOR_SHARPE", "LARGE_MAX_DRAWDOWN"],
    )


def test_learnings_exclude_uuids_and_duplicates():
    h = _hypothesis()
    dup_id = uuid4()
    dup = _hypothesis(
        hypothesis_id=dup_id,
        title="Duplicate of prior TSLA idea",
    )
    report = _report(h.hypothesis_id)
    learnings = synthesize_learnings(
        hypotheses=[h, dup],
        reports_by_hid={str(h.hypothesis_id): report},
        hyp_outcomes={
            str(h.hypothesis_id): HypothesisPipelineOutcome.REJECTED.value,
            str(dup.hypothesis_id): HypothesisPipelineOutcome.SKIPPED_DUPLICATE.value,
        },
        metrics_by_hid={str(h.hypothesis_id): _metrics()},
    )
    empirical = [L for L in learnings if L.learning_kind.value == "EMPIRICAL"]
    memory = [L for L in learnings if L.learning_kind.value == "RESEARCH_MEMORY"]
    assert len(empirical) == 1
    assert memory  # memory activity also produces learnings
    assert empirical[0].classification == EvaluationStatus.REJECTED
    assert assert_no_raw_ids(empirical[0].statement)
    assert str(h.hypothesis_id) not in empirical[0].statement
    assert "0.02" in empirical[0].statement or "Sharpe" in empirical[0].statement
    assert abs(empirical[0].grounded_metrics["sharpe"] - 0.02) < 1e-9
    assert abs(empirical[0].grounded_metrics["max_drawdown"] - (-0.622)) < 1e-9

    note = duplicate_note(3)
    assert note is not None
    assert "3 proposed" in note
    assert assert_no_raw_ids(note)
    assert "UUID" not in note.upper()


def test_learnings_only_reference_completed_experiments():
    h_ok = _hypothesis(title="Completed")
    h_plan_fail = _hypothesis(title="Planning failed")
    learnings = synthesize_learnings(
        hypotheses=[h_ok, h_plan_fail],
        reports_by_hid={
            str(h_ok.hypothesis_id): _report(h_ok.hypothesis_id),
        },
        hyp_outcomes={
            str(h_ok.hypothesis_id): HypothesisPipelineOutcome.REJECTED.value,
            str(h_plan_fail.hypothesis_id): HypothesisPipelineOutcome.RESEARCH_PLANNING_FAILED.value,
        },
    )
    assert len(learnings) == 1
    assert learnings[0].hypothesis_title == "Completed"


def test_rejected_generates_follow_up_recommendation():
    h = _hypothesis()
    report = _report(h.hypothesis_id)
    rec = build_recommendation_from_experiment(
        research_run_id=uuid4(),
        hypothesis=h,
        report=report,
        evaluation_id=uuid4(),
        critic_steps=["Test momentum continuation after high-volume shocks"],
        risk_flags=["POOR_SHARPE"],
        classification=EvaluationStatus.REJECTED,
        metrics={"sharpe": 0.02, "max_drawdown": -0.622, "excess_return": -0.3},
        opportunity_score=100,
    )
    assert rec.status == RecommendationStatus.PROPOSED
    assert rec.source_hypothesis_id == h.hypothesis_id
    assert "momentum continuation" in rec.research_question.lower() or "mean reversion" in rec.research_question.lower()
    assert rec.grounded_metrics["sharpe"] == 0.02
    assert "probability" not in rec.rationale.lower()
    assert "expected return" not in rec.title.lower()


def test_insufficient_evidence_generates_data_expansion_recommendation():
    h = _hypothesis(title="AMD low-volume bounce")
    rec = build_recommendation_from_experiment(
        research_run_id=uuid4(),
        hypothesis=h,
        report=None,
        evaluation_id=None,
        critic_steps=["Extend window"],
        risk_flags=["ZERO_TRADES", "INSUFFICIENT_EVIDENCE"],
        classification=EvaluationStatus.INSUFFICIENT_EVIDENCE,
        metrics={"n_trades": 0},
        opportunity_score=80,
    )
    assert rec.status == RecommendationStatus.PROPOSED
    assert (
        "expand" in rec.proposed_change.lower()
        or "universe" in rec.proposed_change.lower()
        or "extend" in rec.proposed_change.lower()
    )
    assert "insufficient" in rec.rationale.lower()
    assert rec.source_hypothesis_id == h.hypothesis_id


def test_recommendation_preserves_lineage_and_stays_proposed():
    opp_id = uuid4()
    h = _hypothesis(source_opportunity_id=opp_id)
    rec = build_recommendation_from_experiment(
        research_run_id=uuid4(),
        hypothesis=h,
        report=_report(h.hypothesis_id, status=EvaluationStatus.NEEDS_MORE_RESEARCH),
        evaluation_id=uuid4(),
        critic_steps=["Split by volatility regime"],
        risk_flags=[],
        classification=EvaluationStatus.NEEDS_MORE_RESEARCH,
        metrics={"sharpe": 0.4},
    )
    assert rec.source_opportunity_id == opp_id
    assert rec.source_hypothesis_id == h.hypothesis_id
    assert rec.evaluation_id is not None
    assert rec.status == RecommendationStatus.PROPOSED
    # Never auto-queued
    assert rec.status != RecommendationStatus.QUEUED


def test_opportunity_score_copy_is_not_probability():
    opp = ResearchOpportunity(
        symbol="TSLA",
        as_of=date(2026, 7, 22),
        opportunity_score=100,
        priority=OpportunityPriority.HIGH,
        signal_highlights=["1-day return: -13.87%"],
        supporting_metrics={
            "return_1d": -0.1387,
            "return_5d": -0.2,
            "volatility_20d": 0.55,
            "volume_zscore_30d": 2.4,
        },
        summary="TSLA multi-signal",
        source_anomaly_types=[
            AnomalyType.LARGE_PRICE_MOVE,
            AnomalyType.VOLATILITY_SPIKE,
            AnomalyType.UNUSUALLY_HIGH_VOLUME,
        ],
    )
    obs = synthesize_market_observations([opp])[0]
    text = obs.statement.lower()
    assert "tsla" in text
    assert "13.87%" in obs.statement or "0.1387" not in obs.statement  # formatted pct
    assert "probability" not in text
    assert "expected return" not in text
    assert "confidence" not in text
    assert obs.research_opportunity_score == 100
    assert abs(obs.supporting_metrics["return_1d"] - (-0.1387)) < 1e-9


def test_opportunity_research_status_multiple_results():
    status = opportunity_research_status(
        [
            HypothesisPipelineOutcome.REJECTED.value,
            HypothesisPipelineOutcome.PROMISING.value,
        ]
    )
    assert status.value == "MULTIPLE_RESULTS"


def test_cross_experiment_rejection_pattern_is_cautious():
    h1 = _hypothesis(title="MR A")
    h2 = _hypothesis(title="MR B", asset_universe=["GOOGL"])
    learnings = synthesize_learnings(
        hypotheses=[h1, h2],
        reports_by_hid={
            str(h1.hypothesis_id): _report(h1.hypothesis_id),
            str(h2.hypothesis_id): _report(h2.hypothesis_id),
        },
        hyp_outcomes={
            str(h1.hypothesis_id): HypothesisPipelineOutcome.REJECTED.value,
            str(h2.hypothesis_id): HypothesisPipelineOutcome.REJECTED.value,
        },
    )
    assert len(learnings) >= 3  # two experiments + pattern
    pattern = [L for L in learnings if L.hypothesis_title == "Cross-experiment pattern"]
    assert pattern
    assert "not robust" in pattern[0].statement.lower()
    assert "does not work" not in pattern[0].statement.lower()
    assert assert_no_raw_ids(pattern[0].statement)
