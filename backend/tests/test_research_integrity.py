"""Research-integrity hardening tests."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest

from app.schemas.domain import (
    ConditionOperator,
    EvaluationStatus,
    FeatureName,
    Hypothesis,
    HypothesisType,
    PerformanceMetrics,
    SignalCondition,
    TradeRecord,
)
from app.services.event_study import (
    block_bootstrap_mean_ci,
    bootstrap_mean_ci,
    overlapping_same_symbol,
    select_non_overlapping_trades,
)
from app.services.evidence_gates import GateState, evaluate_evidence_gates
from app.services.experiment_equivalence import (
    experiment_fingerprint,
    is_pending_memory_state,
)
from app.services.experiment_lineage import (
    assert_lineage_symbols_distinct,
    build_lineage_fields,
    cross_sectional_title,
)
from app.services.family_saturation import novelty_adjusted_score, rank_hypotheses_by_novelty
from app.services.memory_followup import PriorExperimentEvidence, decide_near_duplicate_action
from app.services.oos_validation import (
    discovery_precedes_validation,
    mark_period_observed,
    period_already_observed,
    signal_uses_only_past_info,
    three_period_split,
    validation_precedes_holdout,
    windows_do_not_overlap,
)
from app.services.signal_vs_strategy import signal_vs_strategy_assessment
from app.services.transaction_costs import (
    apply_transaction_cost_scenarios,
    estimate_round_trip_cost_frac,
)


def _hyp(**kwargs) -> Hypothesis:
    base = dict(
        hypothesis_id=uuid4(),
        title="t",
        hypothesis_statement="s",
        rationale="r",
        hypothesis_type=HypothesisType.MEAN_REVERSION,
        asset_universe=["GOOGL"],
        signal_conditions=[
            SignalCondition(
                feature=FeatureName.VOLATILITY_20D,
                operator=ConditionOperator.GT,
                value=0.02,
            )
        ],
        expected_behavior="mr",
        holding_period=5,
        confidence=0.5,
    )
    base.update(kwargs)
    return Hypothesis(**base)


def test_follow_up_created_does_not_spawn_another_followup():
    prior = PriorExperimentEvidence(
        hypothesis_id=uuid4(),
        title="Pending follow-up",
        classification="FOLLOW_UP_CREATED",
        n_trades=0,
    )
    d = decide_near_duplicate_action(
        candidate=_hyp(),
        prior=prior,
        similarity=0.97,
    )
    assert d.action.value == "DUPLICATE_REJECT"
    assert d.disposition in {"DUPLICATE", "DUPLICATE_REJECTED"}


def test_fingerprint_idempotent():
    a = experiment_fingerprint(
        follow_up_kind="EXPAND_CROSS_SECTION",
        hypothesis_family="MEAN_REVERSION",
        signal_conditions=[{"feature": "VOLATILITY_20D", "operator": "GT", "value": 0.02}],
        holding_period=5,
        horizons=[1, 3, 5, 10],
        expand_universe=True,
        validation_stage="DISCOVERY",
        prior_hypothesis_id="abc",
    )
    b = experiment_fingerprint(
        follow_up_kind="EXPAND_CROSS_SECTION",
        hypothesis_family="MEAN_REVERSION",
        signal_conditions=[{"feature": "VOLATILITY_20D", "operator": "GT", "value": 0.02}],
        holding_period=5,
        horizons=[10, 5, 3, 1],
        expand_universe=True,
        validation_stage="DISCOVERY",
        prior_hypothesis_id="abc",
    )
    assert a == b


def test_pending_memory_state():
    assert is_pending_memory_state("FOLLOW_UP_CREATED")
    assert not is_pending_memory_state("PROMISING")


def test_cross_sectional_title_no_arbitrary_symbol():
    title = cross_sectional_title(hyp_type="MEAN_REVERSION", origin_symbol="GOOGL")
    assert "GOOGL-derived" in title
    assert "on AAPL" not in title


def test_lineage_fields_distinct():
    h = _hyp(asset_universe=["GOOGL"])
    lineage = build_lineage_fields(
        origin_hypothesis=h,
        matched_prior_id=uuid4(),
        matched_prior_symbol="AMD",
        experiment_universe=["AAPL", "MSFT", "GOOGL"],
        experiment_mode="EVENT_STUDY",
    )
    assert assert_lineage_symbols_distinct(lineage)
    assert lineage["origin_hypothesis_symbol"] == "GOOGL"
    assert lineage["matched_prior_symbol"] == "AMD"
    assert lineage["representative_asset"] is None
    assert "AAPL" in lineage["experiment_universe"]


def test_three_period_chronology():
    periods = three_period_split(date(2018, 1, 1), date(2024, 1, 1))
    assert periods is not None
    assert discovery_precedes_validation(periods)
    assert validation_precedes_holdout(periods)
    assert windows_do_not_overlap(periods["discoveryEnd"], periods["validationStart"])


def test_observed_period_cannot_be_fresh_oos():
    exp = mark_period_observed({}, "validation")
    assert period_already_observed(exp, "validation")
    assert not period_already_observed(exp, "final_holdout")


def test_no_lookahead():
    assert signal_uses_only_past_info(
        signal_date=date(2020, 1, 10), feature_as_of=date(2020, 1, 10)
    )
    assert not signal_uses_only_past_info(
        signal_date=date(2020, 1, 10), feature_as_of=date(2020, 1, 11)
    )


def test_overlapping_detection_and_independent_count():
    trades = [
        TradeRecord(
            symbol="AAPL",
            entry_date=date(2020, 1, 2),
            exit_date=date(2020, 1, 8),
            side="LONG",
            entry_price=1,
            exit_price=1.01,
            return_pct=0.01,
            cost_bps=0,
            signal_date=date(2020, 1, 1),
            excess_return_pct=0.005,
        ),
        TradeRecord(
            symbol="AAPL",
            entry_date=date(2020, 1, 3),
            exit_date=date(2020, 1, 9),
            side="LONG",
            entry_price=1,
            exit_price=1.02,
            return_pct=0.02,
            cost_bps=0,
            signal_date=date(2020, 1, 2),
            excess_return_pct=0.01,
        ),
        TradeRecord(
            symbol="MSFT",
            entry_date=date(2020, 1, 2),
            exit_date=date(2020, 1, 8),
            side="LONG",
            entry_price=1,
            exit_price=1.01,
            return_pct=0.01,
            cost_bps=0,
            signal_date=date(2020, 1, 1),
            excess_return_pct=0.004,
        ),
    ]
    assert overlapping_same_symbol(trades)
    indep = select_non_overlapping_trades(trades)
    assert len(indep) < len(trades)
    assert len(indep) == 2  # one AAPL + one MSFT


def test_block_bootstrap_deterministic():
    vals = [0.01, -0.02, 0.03, 0.0, -0.01]
    blocks = ["2020-01-01", "2020-01-01", "2020-01-02", "2020-01-03", "2020-01-03"]
    a = block_bootstrap_mean_ci(vals, blocks, seed=7)
    b = block_bootstrap_mean_ci(vals, blocks, seed=7)
    assert a == b
    c = bootstrap_mean_ci(vals, seed=7)
    assert c[0] is not None


def test_signal_positive_strategy_weak():
    m = PerformanceMetrics(
        total_return=-0.05,
        cagr=-0.02,
        sharpe=0.1,
        sortino=0.1,
        max_drawdown=-0.3,
        win_rate=0.5,
        n_trades=80,
        average_trade_return=0.001,
        volatility=0.2,
        benchmark_return=0.05,
        excess_return=-0.10,
        event_mean_excess_return=0.003,
        event_count=100,
        independent_event_count=40,
    )
    out = signal_vs_strategy_assessment(m)
    assert out["flag"] == "SIGNAL_POSITIVE_STRATEGY_WEAK"


def test_transaction_costs_scale_with_trades():
    assert estimate_round_trip_cost_frac(0, 5) == 0.0
    c10 = estimate_round_trip_cost_frac(10, 5)
    c20 = estimate_round_trip_cost_frac(20, 5)
    assert c20 == pytest.approx(2 * c10)
    base = PerformanceMetrics(
        total_return=0.10,
        cagr=0.05,
        sharpe=1.0,
        sortino=1.0,
        max_drawdown=-0.1,
        win_rate=0.5,
        n_trades=10,
        average_trade_return=0.01,
        volatility=0.2,
        benchmark_return=0.02,
        excess_return=0.08,
    )
    trades = [
        TradeRecord(
            symbol="X",
            entry_date=date(2020, 1, 1),
            exit_date=date(2020, 1, 5),
            side="LONG",
            entry_price=1,
            exit_price=1.01,
            return_pct=0.01,
            cost_bps=0,
        )
        for _ in range(10)
    ]
    m = apply_transaction_cost_scenarios(base, trades)
    assert m.net_excess_return_5bps is not None
    assert m.net_excess_return_5bps < m.gross_excess_return
    zero = apply_transaction_cost_scenarios(base.model_copy(update={"n_trades": 0}), [])
    assert zero.estimated_transaction_cost_5bps == 0.0


def test_saturation_breaks_near_ties_without_ban():
    sat = {
        "MEAN_REVERSION": {"priorExperimentCount": 14, "unresolvedCount": 8},
        "MOMENTUM": {"priorExperimentCount": 2, "unresolvedCount": 0},
    }
    mr = novelty_adjusted_score(90, "MEAN_REVERSION", sat, peer_scores=[90, 88])
    mom = novelty_adjusted_score(88, "MOMENTUM", sat, peer_scores=[90, 88])
    # After adjustment, momentum should rank ahead despite slightly lower raw score
    ranked = rank_hypotheses_by_novelty(
        [("MEAN_REVERSION", 90), ("MOMENTUM", 88)],
        sat,
    )
    assert ranked[0][0] == "MOMENTUM"
    assert mr < 90  # demoted but not banned
    assert mom == 88


def test_evidence_gates_map_metrics():
    m = PerformanceMetrics(
        total_return=-0.05,
        cagr=-0.02,
        sharpe=0.2,
        sortino=0.2,
        max_drawdown=-0.15,
        win_rate=0.52,
        n_trades=100,
        average_trade_return=0.001,
        volatility=0.2,
        benchmark_return=0.05,
        excess_return=-0.10,
        event_count=2702,
        independent_event_count=1183,
        event_mean_excess_return=0.001,
        event_excess_ci_low=-0.001,
        event_excess_ci_high=0.003,
        in_sample_metrics={"event_mean_excess_return": 0.0},
        out_of_sample_metrics={
            "event_mean_excess_return": 0.003,
            "event_excess_ci_low": 0.001,
            "event_excess_ci_high": 0.006,
        },
        net_excess_return_5bps=-0.02,
    )
    result = evaluate_evidence_gates(m)
    by = {g.name: g for g in result.gates}
    assert by["SAMPLE_QUALITY"].state == GateState.PASS
    assert by["STATISTICAL_EVIDENCE"].state == GateState.PARTIAL
    assert by["PORTFOLIO_VIABILITY"].state == GateState.FAIL
    assert "SIGNAL_POSITIVE_STRATEGY_WEAK" in result.risk_flags
    assert result.classification == EvaluationStatus.NEEDS_MORE_RESEARCH
    assert result.evidence_gate_target is not None
    assert result.unresolved_question


def test_zero_events_gate():
    m = PerformanceMetrics(
        total_return=0.0,
        cagr=0.0,
        sharpe=0.0,
        sortino=0.0,
        max_drawdown=0.0,
        win_rate=0.0,
        n_trades=0,
        average_trade_return=0.0,
        volatility=0.0,
        benchmark_return=0.0,
        excess_return=0.0,
        event_count=0,
    )
    result = evaluate_evidence_gates(m)
    assert result.classification == EvaluationStatus.INSUFFICIENT_EVIDENCE
    assert "ZERO_EVENTS_AFTER_EXECUTION" in result.risk_flags


def test_insufficient_independent_events_suppresses_ci():
    from app.services.event_study import aggregate_event_metrics, MIN_INDEPENDENT_FOR_INFERENCE

    trades = [
        TradeRecord(
            symbol="AAPL",
            entry_date=date(2020, 1, 2 + i),
            exit_date=date(2020, 1, 8 + i),
            side="LONG",
            entry_price=1,
            exit_price=1.01,
            return_pct=0.01,
            cost_bps=0,
            signal_date=date(2020, 1, 1 + i),
            excess_return_pct=0.005,
        )
        for i in range(4)
    ]
    m = aggregate_event_metrics(trades)
    assert m.independent_event_count is not None
    assert m.independent_event_count < MIN_INDEPENDENT_FOR_INFERENCE
    assert m.statistical_inference_available is False
    assert m.event_excess_ci_low is None and m.event_excess_ci_high is None
    assert m.event_mean_excess_return is not None  # descriptive retained


def test_hierarchical_gates_when_sample_fails():
    m = PerformanceMetrics(
        total_return=-0.02,
        cagr=-0.01,
        sharpe=0.1,
        sortino=0.1,
        max_drawdown=-0.05,
        win_rate=0.5,
        n_trades=4,
        average_trade_return=0.001,
        volatility=0.2,
        benchmark_return=0.01,
        excess_return=-0.03,
        event_count=4,
        independent_event_count=4,
        event_mean_excess_return=0.002,
        event_excess_ci_low=None,
        event_excess_ci_high=None,
        statistical_inference_available=False,
        in_sample_metrics={"event_count": 0, "n_trades": 0},
        out_of_sample_metrics={
            "event_count": 4,
            "event_mean_excess_return": 0.01,
            "event_excess_ci_low": 0.001,
            "event_excess_ci_high": 0.02,
        },
    )
    result = evaluate_evidence_gates(m)
    by = {g.name: g for g in result.gates}
    assert by["SAMPLE_QUALITY"].state == GateState.FAIL
    assert by["STATISTICAL_EVIDENCE"].state == GateState.NOT_TESTED
    assert by["VALIDATION"].state == GateState.NOT_TESTED
    assert by["ROBUSTNESS"].state == GateState.NOT_TESTED
    assert "STATISTICAL_INFERENCE_UNAVAILABLE" in result.risk_flags
    assert result.classification == EvaluationStatus.INSUFFICIENT_EVIDENCE


def test_invalid_oos_when_discovery_has_zero_events():
    m = PerformanceMetrics(
        total_return=0.01,
        cagr=0.0,
        sharpe=0.5,
        sortino=0.5,
        max_drawdown=-0.05,
        win_rate=0.55,
        n_trades=40,
        average_trade_return=0.001,
        volatility=0.2,
        benchmark_return=0.0,
        excess_return=0.01,
        event_count=40,
        independent_event_count=30,
        event_mean_excess_return=0.002,
        event_excess_ci_low=0.0005,
        event_excess_ci_high=0.004,
        statistical_inference_available=True,
        in_sample_metrics={"event_count": 0, "n_trades": 0},
        out_of_sample_metrics={
            "event_count": 40,
            "event_mean_excess_return": 0.003,
            "event_excess_ci_low": 0.001,
            "event_excess_ci_high": 0.005,
        },
    )
    result = evaluate_evidence_gates(m)
    by = {g.name: g for g in result.gates}
    assert by["SAMPLE_QUALITY"].state == GateState.PASS
    assert by["VALIDATION"].state == GateState.NOT_TESTED
    assert "INVALID_OOS_WITHOUT_IS" in result.risk_flags
    assert "meaningful" in by["VALIDATION"].detail.lower() or "not" in by["VALIDATION"].detail.lower()


def test_lineage_presentation_cross_symbol_explicit():
    from app.services.experiment_lineage import (
        experiment_subject_phrase,
        format_lineage_presentation,
        cross_sectional_title,
    )

    lineage = {
        "origin_hypothesis_symbol": "AAPL",
        "matched_prior_symbol": "GOOGL",
        "experiment_universe": ["AAPL", "MSFT", "GOOGL"] + [f"S{i}" for i in range(27)],
        "experiment_mode": "EVENT_STUDY",
        "hypothesis_family": "MEAN_REVERSION",
    }
    text = format_lineage_presentation(lineage)
    assert "Origin hypothesis: AAPL" in text
    assert "GOOGL" in text
    assert "AAPL" in text
    assert "mixed" not in text.lower()
    subject = experiment_subject_phrase(lineage, fallback_title="x")
    assert "AAPL-derived" in subject
    assert "GOOGL-derived" in subject
    assert "experiment on AAPL" not in subject
    title = cross_sectional_title(
        hyp_type="MEAN_REVERSION",
        origin_symbol="AAPL",
        matched_prior_symbol="GOOGL",
    )
    assert "AAPL-derived" in title and "GOOGL-derived" in title


def test_canonical_run_summary_distinguishes_followups_and_recommendations():
    from app.schemas.domain import OpportunityPriority, RecommendedResearch, RecommendationStatus
    from app.services.run_summary import build_canonical_run_summary
    from app.schemas.domain import ResearchRunCounts

    counts = ResearchRunCounts(
        assets_analyzed=30,
        opportunities_identified=10,
        hypotheses_generated=6,
        novel_hypotheses=1,
        memory_matches=5,
        follow_ups_created=0,
        followups_generated=0,
        followups_queued=0,
        followups_executed=0,
        experiments_completed=1,
        duplicate_rejected=5,
        dispositions={"FOLLOW_UP_CREATED": 0, "DUPLICATE_REJECTED": 5},
    )
    recs = [
        RecommendedResearch(
            research_run_id=uuid4(),
            title="Deferred rec",
            research_question="q",
            rationale="r",
            proposed_change="p",
            priority=OpportunityPriority.HIGH,
            status=RecommendationStatus.DEFERRED,
        )
    ]
    summary = build_canonical_run_summary(
        counts, recommendations=recs, observations_count=5, completed_experiments=1
    )
    assert summary.followups_created == 0
    assert summary.recommendations_generated == 1
    assert summary.recommendations_deferred == 1
    assert summary.recommendations_proposed == 0
    assert "follow-up proposed" not in summary.headline.lower()
    assert "0 follow-ups created" in summary.headline
    assert "1 recommendation" in summary.headline
    assert "deferred" in summary.headline
    auto = summary.to_autonomous(
        assets=30, opportunities=10, new_hypotheses=5, new_experiments_completed=1
    )
    assert auto.followups_completed == 0  # not conflated with deferred rec
    assert auto.recommendations_deferred == 1
    assert auto.followups_created == 0


def test_executed_zero_events_distinct_from_pending():
    from app.services.experiment_equivalence import is_executed_zero_events

    assert is_executed_zero_events(
        classification="COMPLETED_ZERO_EVENTS", n_trades=0, has_backtest=True
    )
    assert not is_executed_zero_events(
        classification="FOLLOW_UP_CREATED", n_trades=0, has_backtest=False
    )


def test_oos_divergence_recommends_regime_attribution():
    from app.services.brief.recommendations import build_recommendation_from_experiment

    rec = build_recommendation_from_experiment(
        research_run_id=uuid4(),
        hypothesis=_hyp(),
        report=None,
        evaluation_id=None,
        critic_steps=[],
        risk_flags=["OOS_WEAKENED"],
        classification=EvaluationStatus.NEEDS_MORE_RESEARCH,
        metrics={"n_trades": 50.0, "excess_return": -0.01, "sharpe": 0.1, "max_drawdown": -0.1, "total_return": 0.0},
        unresolved_question="Why does the effect appear in validation but not discovery?",
        evidence_gate_target="VALIDATION",
    )
    assert "regime" in rec.title.lower() or "Regime" in rec.title
    assert "regime" in rec.proposed_change.lower() or "volatility" in rec.proposed_change.lower()
    assert rec.experiment_spec.get("evidence_gate_target") == "VALIDATION"


def test_excessive_turnover_targets_costs_or_portfolio():
    from app.services.brief.recommendations import build_recommendation_from_experiment

    rec = build_recommendation_from_experiment(
        research_run_id=uuid4(),
        hypothesis=_hyp(hypothesis_type=HypothesisType.MOMENTUM),
        report=None,
        evaluation_id=None,
        critic_steps=[],
        risk_flags=["SIGNAL_POSITIVE_STRATEGY_WEAK", "EDGE_DISAPPEARS_AFTER_COSTS"],
        classification=EvaluationStatus.NEEDS_MORE_RESEARCH,
        metrics={"n_trades": 200.0, "excess_return": -0.1, "sharpe": 0.05, "max_drawdown": -0.2, "total_return": -0.05},
        evidence_gate_target="PORTFOLIO_VIABILITY",
    )
    assert "attribution" in rec.title.lower() or "cost" in rec.title.lower()
    assert rec.experiment_spec.get("unresolved_question")


def test_run_counters_schema_fields_present():
    from app.schemas.domain import ResearchRunCounts

    c = ResearchRunCounts(
        followups_generated=3,
        followups_executed=1,
        followups_queued=1,
        strategies_backtested=2,
        experiments_completed=2,
        zero_event_experiments=0,
        failed_experiments=0,
    )
    assert c.followups_executed == 1
    assert c.strategies_backtested == 2
    assert c.experiments_completed == 2
    dumped = c.model_dump()
    assert "followups_queued" in dumped
    assert "zero_event_experiments" in dumped


def test_gate_targeted_followup_idempotent_fingerprint():
    fp1 = experiment_fingerprint(
        follow_up_kind="STRATEGY_ATTRIBUTION",
        hypothesis_family="MOMENTUM",
        signal_conditions=[{"feature": "RETURN_20D", "operator": "GT", "value": 0.05}],
        holding_period=5,
        horizons=[5],
        expand_universe=False,
        validation_stage="DISCOVERY",
        prior_hypothesis_id="same-prior",
    )
    fp2 = experiment_fingerprint(
        follow_up_kind="STRATEGY_ATTRIBUTION",
        hypothesis_family="MOMENTUM",
        signal_conditions=[{"feature": "RETURN_20D", "operator": "GT", "value": 0.05}],
        holding_period=5,
        horizons=[5],
        expand_universe=False,
        validation_stage="DISCOVERY",
        prior_hypothesis_id="same-prior",
    )
    assert fp1 == fp2
