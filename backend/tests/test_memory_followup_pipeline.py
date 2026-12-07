"""Tests for research-memory follow-ups, event-matched excess, OOS, and report consistency."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest

from app.schemas.domain import (
    ConditionOperator,
    EntryRules,
    EvaluationStatus,
    FeatureName,
    Hypothesis,
    HypothesisPipelineOutcome,
    HypothesisType,
    LearningKind,
    MemoryAction,
    PerformanceMetrics,
    SignalCondition,
)
from app.services.brief.learnings import synthesize_learnings
from app.services.event_study import (
    aggregate_event_metrics,
    benchmark_return_over_window,
    generate_event_trades_for_symbol,
)
from app.services.exports.pdf_exporter import _pick_featured, _safe
from app.services.exports.report_data import ExperimentSection
from app.services.features import enrich_ohlcv
from app.services.memory_followup import (
    PriorExperimentEvidence,
    decide_near_duplicate_action,
)
from app.services.oos_validation import chronological_split, windows_do_not_overlap
from app.schemas.domain import TradeRecord


def _hyp(**kwargs) -> Hypothesis:
    base = dict(
        hypothesis_id=uuid4(),
        title="Post-spike mean reversion - JNJ",
        hypothesis_statement="JNJ volatility spike then mean reversion over 5 days",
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


def test_near_duplicate_needs_more_research_generates_follow_up():
    prior = PriorExperimentEvidence(
        hypothesis_id=uuid4(),
        title="Prior JNJ mean reversion",
        classification=EvaluationStatus.NEEDS_MORE_RESEARCH.value,
        n_trades=5,
        metrics={"n_trades": 5.0, "excess_return": -0.02, "total_return": 0.01},
        risk_flags=["WEAK_SAMPLE_SIZE", "NEGATIVE_EXCESS_RETURN"],
        weaknesses=["Only 5 qualifying events were observed."],
        asset_universe=["JNJ"],
        hypothesis_type="MEAN_REVERSION",
        holding_period=5,
    )
    decision = decide_near_duplicate_action(
        candidate=_hyp(),
        prior=prior,
        similarity=0.94,
    )
    assert decision.action == MemoryAction.FOLLOW_UP
    assert decision.disposition == "FOLLOW_UP_CREATED"
    assert decision.follow_up_kind in {
        "EXPAND_CROSS_SECTION",
        "EVENT_MATCHED_BENCHMARK",
        "PARAMETER_SENSITIVITY",
    }


def test_near_duplicate_rejected_does_not_blindly_rerun():
    prior = PriorExperimentEvidence(
        hypothesis_id=uuid4(),
        title="Rejected identical",
        classification=EvaluationStatus.REJECTED.value,
        n_trades=40,
        metrics={"sharpe": -0.5, "excess_return": -0.1},
        asset_universe=["JNJ"],
        hypothesis_type="MEAN_REVERSION",
        holding_period=5,
    )
    decision = decide_near_duplicate_action(
        candidate=_hyp(),
        prior=prior,
        similarity=0.96,
    )
    assert decision.action == MemoryAction.DUPLICATE_REJECT
    assert decision.disposition == "DUPLICATE_REJECTED"


def test_weak_sample_generates_expanded_cross_section():
    prior = PriorExperimentEvidence(
        hypothesis_id=uuid4(),
        title="Weak sample",
        classification=EvaluationStatus.INSUFFICIENT_EVIDENCE.value,
        n_trades=5,
        metrics={"n_trades": 5.0},
        risk_flags=["WEAK_SAMPLE_SIZE", "INSUFFICIENT_EVIDENCE"],
        weaknesses=["Only 5 qualifying events were observed."],
        asset_universe=["JNJ"],
        hypothesis_type="MEAN_REVERSION",
        holding_period=5,
    )
    decision = decide_near_duplicate_action(
        candidate=_hyp(),
        prior=prior,
        similarity=0.93,
    )
    assert decision.action == MemoryAction.FOLLOW_UP
    assert decision.expand_universe is True
    assert "cross-sectional" in (decision.proposed_change or "").lower() or decision.multi_horizon


def test_follow_up_generation_cannot_recurse_indefinitely():
    prior = PriorExperimentEvidence(
        hypothesis_id=uuid4(),
        title="Deep prior",
        classification=EvaluationStatus.NEEDS_MORE_RESEARCH.value,
        n_trades=5,
        risk_flags=["WEAK_SAMPLE_SIZE"],
        asset_universe=["JNJ"],
        hypothesis_type="MEAN_REVERSION",
        holding_period=5,
    )
    deep = _hyp(research_generation=99)
    decision = decide_near_duplicate_action(candidate=deep, prior=prior, similarity=0.95)
    assert decision.action == MemoryAction.DUPLICATE_REJECT
    assert "depth" in decision.reason.lower()


def _synth_bars(n: int = 80, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-02", periods=n)
    close = 100 * np.cumprod(1 + rng.normal(0.0005, 0.01, size=n))
    high = close * 1.01
    low = close * 0.99
    open_ = close * (1 + rng.normal(0, 0.002, size=n))
    volume = rng.integers(1_000_000, 5_000_000, size=n)
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": volume},
        index=idx,
    )


def test_event_level_spy_uses_exact_holding_period():
    asset = _synth_bars(90, seed=2)
    spy = _synth_bars(90, seed=3)
    entry = asset.index[20].date()
    exit_ = asset.index[24].date()
    # Both legs measured from the entry-day open (trades enter at the open).
    a_entry = float(asset.loc[asset.index[20], "open"])
    a_exit = float(asset.loc[asset.index[24], "close"])
    s_entry = float(spy.loc[spy.index[20], "open"])
    s_exit = float(spy.loc[spy.index[24], "close"])
    expected_asset = a_exit / a_entry - 1.0
    expected_spy = s_exit / s_entry - 1.0
    bench = benchmark_return_over_window(spy, entry, exit_)
    assert bench == pytest.approx(expected_spy, rel=1e-9)
    excess = expected_asset - expected_spy
    assert (expected_asset - bench) == pytest.approx(excess, rel=1e-9)


def test_excess_return_calculation_correct():
    trades = []
    for i, (ret, bench) in enumerate([(0.10, 0.02), (-0.05, 0.01), (0.03, 0.03)]):
        trades.append(
            TradeRecord(
                symbol="AAA",
                entry_date=date(2020, 1, 2) + timedelta(days=i),
                exit_date=date(2020, 1, 5) + timedelta(days=i),
                side="LONG",
                entry_price=100,
                exit_price=100 * (1 + ret),
                return_pct=ret,
                cost_bps=0,
                benchmark_return_pct=bench,
                excess_return_pct=ret - bench,
            )
        )
    metrics = aggregate_event_metrics(trades)
    assert metrics.event_count == 3
    assert metrics.event_mean_excess_return == pytest.approx(
        ((0.10 - 0.02) + (-0.05 - 0.01) + (0.03 - 0.03)) / 3
    )


def test_chronological_train_test_no_overlap():
    start, end = date(2018, 1, 1), date(2021, 1, 1)
    in_end, oos_start = chronological_split(start, end, train_fraction=0.7)
    assert windows_do_not_overlap(in_end, oos_start)
    assert in_end < oos_start
    assert start <= in_end < end
    assert start < oos_start <= end


def test_no_future_data_in_signal_generation():
    """Signal on day T enters at T+1; features come from row T only."""
    frame = _synth_bars(60, seed=4)
    enriched = enrich_ohlcv(frame)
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
    trades = generate_event_trades_for_symbol(
        "TEST",
        frame,
        rules,
        horizons=[5],
        backtest_start=enriched.index[25].date(),
        backtest_end=enriched.index[50].date(),
        benchmark_frame=frame,
    )
    assert trades
    for t in trades:
        assert t.signal_date is not None
        assert t.entry_date > t.signal_date


def test_current_symbol_cannot_leak_into_reused_memory_experiment():
    prior = ExperimentSection(
        hypothesis_id=uuid4(),
        title="Post-spike mean reversion - JNJ",
        symbol="JNJ",
        hypothesis_statement="JNJ volatility spike mean reversion",
        pipeline_outcome="FOLLOW_UP_CREATED",
        skipped_duplicate=True,
        equity_from_memory=True,
        memory_source_title="Post-spike mean reversion - JNJ",
        previous_classification="NEEDS_MORE_RESEARCH",
        duplicate_similarity=0.94,
        unresolved_reason="Only 5 qualifying events were observed.",
        memory_follow_up_title="Cross-sectional expansion",
        metrics=PerformanceMetrics(
            total_return=0.02,
            cagr=0.01,
            sharpe=0.2,
            sortino=0.2,
            max_drawdown=-0.1,
            win_rate=0.4,
            n_trades=5,
            average_trade_return=0.004,
            volatility=0.2,
            benchmark_return=0.05,
            excess_return=-0.03,
        ),
        equity_curve=[
            {"date": "2020-01-02", "equity": 1.0, "benchmark_equity": 1.0},
            {"date": "2020-06-01", "equity": 1.02, "benchmark_equity": 1.05},
        ],
    )
    leaked = ExperimentSection(
        hypothesis_id=uuid4(),
        title="Something about MSFT",
        symbol="MSFT",
        hypothesis_statement="MSFT momentum continuation",
        pipeline_outcome="FOLLOW_UP_CREATED",
        skipped_duplicate=True,
        equity_from_memory=False,
    )
    featured = _pick_featured([leaked, prior])
    assert featured is not None
    assert featured.symbol == "JNJ"
    assert "JNJ" in featured.title
    assert "MSFT" not in (featured.hypothesis_statement or "")


def test_pdf_canonical_experiment_fields_aligned():
    e = ExperimentSection(
        hypothesis_id=uuid4(),
        title="Post-spike mean reversion - JNJ",
        symbol="JNJ",
        hypothesis_statement="JNJ volatility spike mean reversion",
        pipeline_outcome="NEEDS_MORE_RESEARCH",
        classification="NEEDS_MORE_RESEARCH",
        metrics=PerformanceMetrics(
            total_return=0.02,
            cagr=0.01,
            sharpe=0.2,
            sortino=0.2,
            max_drawdown=-0.15,
            win_rate=0.4,
            n_trades=5,
            average_trade_return=0.004,
            volatility=0.2,
            benchmark_return=0.05,
            excess_return=-0.03,
            event_mean_excess_return=-0.01,
        ),
        equity_curve=[
            {"date": "2020-01-02", "equity": 1.0, "benchmark_equity": 1.0},
            {"date": "2020-02-01", "equity": 0.9, "benchmark_equity": 1.02},
        ],
        reached_backtest=True,
    )
    featured = _pick_featured([e])
    assert featured is not None
    assert featured.title == e.title
    assert featured.symbol == e.symbol
    assert featured.hypothesis_statement == e.hypothesis_statement
    assert featured.metrics is not None
    assert featured.metrics.max_drawdown == e.metrics.max_drawdown
    assert featured.equity_curve == e.equity_curve


def test_every_generated_hypothesis_disposition_from_memory_decision():
    prior = PriorExperimentEvidence(
        hypothesis_id=uuid4(),
        title="x",
        classification=EvaluationStatus.PROMISING.value,
        n_trades=40,
        metrics={"sharpe": 1.2},
        asset_universe=["JNJ"],
        hypothesis_type="MEAN_REVERSION",
        holding_period=5,
    )
    d = decide_near_duplicate_action(candidate=_hyp(), prior=prior, similarity=0.95)
    assert d.disposition in {"FOLLOW_UP_CREATED", "DUPLICATE_REJECTED", "MEMORY_REUSED"}


def test_research_memory_activity_produces_learning_without_backtest():
    hyps = [_hyp(), _hyp(title="Other", hypothesis_statement="other statement")]
    outcomes = {
        str(hyps[0].hypothesis_id): HypothesisPipelineOutcome.FOLLOW_UP_CREATED.value,
        str(hyps[1].hypothesis_id): HypothesisPipelineOutcome.FOLLOW_UP_CREATED.value,
    }
    mem = {
        str(hyps[0].hypothesis_id): {"previous_n_trades": 5},
        str(hyps[1].hypothesis_id): {"previous_n_trades": 4},
    }
    learnings = synthesize_learnings(
        hypotheses=hyps,
        reports_by_hid={},
        hyp_outcomes=outcomes,
        memory_meta_by_hid=mem,
    )
    assert learnings
    assert any(L.learning_kind == LearningKind.RESEARCH_MEMORY for L in learnings)


def test_safe_replaces_ge_and_need_question():
    assert ">=" in _safe("need ≥ 20") or "at least" in _safe("need ≥ 20")
    assert "need at least" in _safe("need ? 20")
