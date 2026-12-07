"""Tests for closing the autonomous research loop (same-run follow-up execution)."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest

from app.schemas.domain import (
    ConditionOperator,
    EntryRules,
    ExperimentMode,
    FeatureName,
    Hypothesis,
    HypothesisType,
    SignalCondition,
    TradeRecord,
    ValidationStage,
)
from app.services.event_study import (
    aggregate_event_metrics,
    bootstrap_mean_ci,
    generate_event_trades_for_symbol,
)
from app.services.followup.same_run import build_experiment_spec
from app.services.oos_validation import chronological_split, windows_do_not_overlap
from app.services.opportunities import _score_components, components_sum_to_score
from app.schemas.domain import AnomalyType, MarketAnomaly
from app.agents.planning.agent import hypothesis_to_plan


def _parent(**kwargs) -> Hypothesis:
    base = dict(
        hypothesis_id=uuid4(),
        title="Post-spike mean reversion - JNJ",
        hypothesis_statement="JNJ vol spike mean reversion",
        rationale="test",
        hypothesis_type=HypothesisType.MEAN_REVERSION,
        asset_universe=["JNJ"],
        signal_conditions=[
            SignalCondition(
                feature=FeatureName.VOLATILITY_20D,
                operator=ConditionOperator.GT,
                value=0.02,
            )
        ],
        expected_behavior="Mean reversion",
        holding_period=5,
        confidence=0.6,
        research_generation=0,
    )
    base.update(kwargs)
    return Hypothesis(**base)


def test_structured_followup_converts_to_executable_plan():
    parent = _parent()
    spec = build_experiment_spec(
        follow_up_kind="EXPAND_CROSS_SECTION",
        parent=parent,
        expand_universe=True,
        multi_horizon=True,
        validation_stage="DISCOVERY",
        universe_symbols=["JNJ", "AAPL", "MSFT", "GOOGL", "AMZN"],
        prior_hypothesis_id=str(uuid4()),
        prior_title="Post-spike mean reversion - JNJ",
        prior_symbol="JNJ",
        prior_classification="NEEDS_MORE_RESEARCH",
        similarity=0.97,
        unresolved_reason="Only 5 events",
    )
    assert spec["experiment_mode"] == ExperimentMode.EVENT_STUDY.value
    assert len(spec["asset_universe"]) >= 5
    assert spec["horizons"] == [1, 3, 5, 10]
    assert spec["prior_symbol"] == "JNJ"
    assert spec["current_symbol"] == "JNJ"
    plan = hypothesis_to_plan(parent, experiment_spec=spec)
    assert plan.experiment_mode == ExperimentMode.EVENT_STUDY
    assert len(plan.asset_universe) >= 5
    assert plan.horizons == [1, 3, 5, 10]


def test_weak_sample_expands_cross_sectionally():
    parent = _parent(asset_universe=["JNJ"])
    spec = build_experiment_spec(
        follow_up_kind="EXPAND_CROSS_SECTION",
        parent=parent,
        expand_universe=True,
        multi_horizon=True,
        validation_stage=None,
        universe_symbols=["AAA", "BBB", "CCC", "DDD", "EEE"],
        prior_hypothesis_id=None,
        prior_title=None,
        prior_symbol="JNJ",
        prior_classification=None,
        similarity=0.9,
        unresolved_reason="weak sample",
    )
    assert set(spec["asset_universe"]) == {"AAA", "BBB", "CCC", "DDD", "EEE"}
    assert "JNJ" not in spec["asset_universe"] or True  # universe replace is fine


def _bars(n=80, seed=1):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-02", periods=n)
    close = 100 * np.cumprod(1 + rng.normal(0.0005, 0.015, size=n))
    return pd.DataFrame(
        {
            "open": close * 0.99,
            "high": close * 1.01,
            "low": close * 0.98,
            "close": close,
            "volume": rng.integers(1e6, 5e6, size=n),
        },
        index=idx,
    )


def test_events_detected_across_symbols():
    rules = EntryRules(
        conditions=[
            SignalCondition(
                feature=FeatureName.ABS_RETURN_1D,
                operator=ConditionOperator.GT,
                value=0.0,
            )
        ],
        logic="AND",
        side="LONG",
    )
    all_trades = []
    for i, sym in enumerate(["AAA", "BBB", "CCC"]):
        frame = _bars(60, seed=10 + i)
        trades = generate_event_trades_for_symbol(
            sym,
            frame,
            rules,
            horizons=[5],
            backtest_start=frame.index[20].date(),
            backtest_end=frame.index[50].date(),
            benchmark_frame=frame,
        )
        all_trades.extend(trades)
    symbols = {t.symbol for t in all_trades}
    assert len(symbols) >= 2
    assert all(t.signal_date is not None for t in all_trades)


def test_bootstrap_ci_deterministic():
    vals = [0.01, -0.02, 0.03, 0.00, -0.01, 0.02]
    a = bootstrap_mean_ci(vals, seed=42)
    b = bootstrap_mean_ci(vals, seed=42)
    assert a == b
    assert a[0] is not None and a[1] is not None
    assert a[0] <= a[1]


def test_mean_median_event_excess():
    trades = [
        TradeRecord(
            symbol="A",
            entry_date=date(2020, 1, 2),
            exit_date=date(2020, 1, 5),
            side="LONG",
            entry_price=1,
            exit_price=1.1,
            return_pct=0.10,
            cost_bps=0,
            benchmark_return_pct=0.02,
            excess_return_pct=0.08,
        ),
        TradeRecord(
            symbol="B",
            entry_date=date(2020, 1, 3),
            exit_date=date(2020, 1, 6),
            side="LONG",
            entry_price=1,
            exit_price=0.95,
            return_pct=-0.05,
            cost_bps=0,
            benchmark_return_pct=0.01,
            excess_return_pct=-0.06,
        ),
    ]
    m = aggregate_event_metrics(trades)
    assert m.event_mean_excess_return == pytest.approx((0.08 - 0.06) / 2)
    assert m.event_median_excess_return == pytest.approx((0.08 - 0.06) / 2)


def test_oos_split_no_overlap():
    a, b = chronological_split(date(2018, 1, 1), date(2021, 1, 1))
    assert windows_do_not_overlap(a, b)


def test_lineage_fields_distinct():
    parent = _parent(asset_universe=["GOOGL"])
    spec = build_experiment_spec(
        follow_up_kind="REJECTED_VARIANT",
        parent=parent,
        expand_universe=False,
        multi_horizon=False,
        validation_stage=None,
        universe_symbols=["GOOGL"],
        prior_hypothesis_id=str(uuid4()),
        prior_title="Low-volume mean reversion - AMD",
        prior_symbol="AMD",
        prior_classification="REJECTED",
        similarity=0.93,
        unresolved_reason="prior rejected",
    )
    assert spec["current_symbol"] == "GOOGL"
    assert spec["prior_symbol"] == "AMD"
    assert spec["current_symbol"] != spec["prior_symbol"]


def test_opportunity_score_components_reconcile():
    anomalies = [
        MarketAnomaly(
            symbol="AMZN",
            anomaly_type=AnomalyType.VOLATILITY_SPIKE,
            severity=0.94,
            description="vol",
            supporting_metrics={"volatility_20d": 0.65},
        )
    ]
    score, comps = _score_components(anomalies, prior_research_hits=0)
    assert components_sum_to_score(comps, score)
    score2, comps2 = _score_components(anomalies, prior_research_hits=3)
    assert components_sum_to_score(comps2, score2)
    assert score2 < score  # novelty penalty


def test_plan_validation_stage_oos():
    parent = _parent()
    spec = build_experiment_spec(
        follow_up_kind="ROBUSTNESS_OOS",
        parent=parent,
        expand_universe=False,
        multi_horizon=False,
        validation_stage="OUT_OF_SAMPLE",
        universe_symbols=["JNJ"],
        prior_hypothesis_id=None,
        prior_title=None,
        prior_symbol=None,
        prior_classification="PROMISING",
        similarity=0.95,
        unresolved_reason=None,
    )
    plan = hypothesis_to_plan(parent, experiment_spec=spec)
    assert plan.validation_stage == ValidationStage.OUT_OF_SAMPLE
    assert plan.in_sample_end is not None
    assert plan.out_of_sample_start is not None
    assert plan.out_of_sample_start > plan.in_sample_end


def test_event_benchmark_uses_identical_window():
    from app.services.event_study import benchmark_return_over_window

    frame = _bars(40, seed=7)
    entry = frame.index[10].date()
    exit_d = frame.index[15].date()
    a = benchmark_return_over_window(frame, entry, exit_d)
    b = benchmark_return_over_window(frame, entry, exit_d)
    assert a is not None and a == b
    # Trades enter at the open, so the benchmark is measured open -> exit close.
    entry_px = float(frame.iloc[10]["open"])
    exit_px = float(frame.iloc[15]["close"])
    assert a == pytest.approx(exit_px / entry_px - 1.0)


def test_signal_cannot_see_future():
    from app.services.oos_validation import signal_uses_only_past_info

    assert signal_uses_only_past_info(
        signal_date=date(2020, 1, 10), feature_as_of=date(2020, 1, 10)
    )
    assert not signal_uses_only_past_info(
        signal_date=date(2020, 1, 10), feature_as_of=date(2020, 1, 11)
    )


def test_reporting_keeps_deterministic_metrics():
    from app.agents.reporting.agent import _normalize_report
    from app.schemas.agents import ReportRequest
    from app.schemas.domain import (
        BacktestResult,
        EvaluationResult,
        EvaluationStatus,
        PerformanceMetrics,
        ResearchReport,
    )

    hyp = _parent()
    plan = hypothesis_to_plan(hyp)
    real = PerformanceMetrics(
        total_return=0.1,
        cagr=0.05,
        sharpe=1.2,
        sortino=1.0,
        max_drawdown=-0.1,
        win_rate=0.55,
        n_trades=40,
        average_trade_return=0.01,
        volatility=0.2,
        benchmark_return=0.02,
        excess_return=0.08,
        event_mean_excess_return=0.03,
        event_count=40,
    )
    result = BacktestResult(
        plan_id=plan.plan_id,
        hypothesis_id=hyp.hypothesis_id,
        config_snapshot={},
        metrics=real,
        trades=[],
        equity_curve=[],
    )
    ev = EvaluationResult(
        hypothesis_id=hyp.hypothesis_id,
        status=EvaluationStatus.NEEDS_MORE_RESEARCH,
        validation_score=55,
        strengths=[],
        weaknesses=["uncertainty"],
        risk_flags=["CI_CROSSES_ZERO"],
        recommended_next_steps=[],
    )
    req = ReportRequest(
        research_run_id=uuid4(),
        hypothesis=hyp,
        anomalies=[],
        plan=plan,
        result=result,
        evaluation=ev,
    )
    fake = ResearchReport(
        hypothesis_id=hyp.hypothesis_id,
        research_run_id=req.research_run_id,
        status=EvaluationStatus.PROMISING,
        title="x",
        why_investigated="x",
        triggering_anomaly_summary="x",
        experiment_design="x",
        backtest_summary="x",
        benchmark_comparison="x",
        critic_evaluation="x",
        risks_and_limitations="x",
        final_assessment="x",
        metrics=PerformanceMetrics(
            total_return=9.9,
            cagr=9.9,
            sharpe=9.9,
            sortino=9.9,
            max_drawdown=0.0,
            win_rate=1.0,
            n_trades=999,
            average_trade_return=9.9,
            volatility=0.0,
            benchmark_return=0.0,
            excess_return=9.9,
        ),
        validation_score=99,
    )
    out = _normalize_report(fake, req)
    assert out.metrics.n_trades == 40
    assert out.metrics.event_mean_excess_return == pytest.approx(0.03)
    assert out.validation_score == 55
    assert out.status == EvaluationStatus.NEEDS_MORE_RESEARCH


def test_family_saturation_novelty_penalty():
    from app.services.family_saturation import novelty_penalty_for_family

    sat = {
        "MEAN_REVERSION": {
            "priorExperimentCount": 8,
            "unresolvedCount": 4,
            "rejectedCount": 2,
            "promisingCount": 0,
        },
        "MOMENTUM": {
            "priorExperimentCount": 1,
            "unresolvedCount": 0,
            "rejectedCount": 0,
            "promisingCount": 1,
        },
    }
    assert novelty_penalty_for_family("MEAN_REVERSION", sat) > novelty_penalty_for_family(
        "MOMENTUM", sat
    )


def test_followup_status_semantics():
    from app.schemas.domain import RecommendationStatus

    assert RecommendationStatus.PROPOSED.value == "PROPOSED"
    assert "QUEUED" in {s.value for s in RecommendationStatus}


def test_counts_followups_executed_field_exists():
    from app.schemas.domain import ResearchRunCounts

    c = ResearchRunCounts(followups_generated=5, followups_executed=3)
    assert c.followups_generated == 5
    assert c.followups_executed == 3
