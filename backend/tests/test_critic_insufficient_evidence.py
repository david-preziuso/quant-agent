"""Critic insufficient-evidence classification tests."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

from app.agents.critic.agent import apply_rule_checks, status_from_score
from app.schemas.domain import (
    BacktestResult,
    ConditionOperator,
    EntryRules,
    EquityPoint,
    EvaluationStatus,
    ExitRules,
    FeatureName,
    Hypothesis,
    HypothesisType,
    PerformanceMetrics,
    ResearchPlan,
    SignalCondition,
)


def _metrics(**overrides) -> PerformanceMetrics:
    base = dict(
        total_return=0.15,
        cagr=0.08,
        sharpe=0.8,
        sortino=1.0,
        max_drawdown=-0.10,
        win_rate=0.55,
        n_trades=40,
        average_trade_return=0.01,
        volatility=0.15,
        benchmark_return=0.10,
        excess_return=0.05,
    )
    base.update(overrides)
    return PerformanceMetrics(**base)


def _hypothesis() -> Hypothesis:
    return Hypothesis(
        hypothesis_id=uuid4(),
        title="Test hyp",
        hypothesis_statement="Assets with volume zscore > 2 may outperform SPY",
        rationale="test",
        hypothesis_type=HypothesisType.MOMENTUM,
        asset_universe=["AAPL"],
        signal_conditions=[
            SignalCondition(
                feature=FeatureName.RETURN_5D,
                operator=ConditionOperator.GT,
                value=0.05,
            )
        ],
        expected_behavior="Positive excess return",
        holding_period=10,
        confidence=0.6,
    )


def _plan(hypothesis: Hypothesis) -> ResearchPlan:
    return ResearchPlan(
        hypothesis_id=hypothesis.hypothesis_id,
        asset_universe=hypothesis.asset_universe,
        required_features=[FeatureName.RETURN_5D],
        entry_rules=EntryRules(
            conditions=hypothesis.signal_conditions,
            logic="AND",
            side="LONG",
        ),
        exit_rules=ExitRules(holding_period_days=10),
        holding_period=10,
        backtest_start=date(2023, 1, 1),
        backtest_end=date(2025, 1, 1),
    )


def _result(hypothesis: Hypothesis, plan: ResearchPlan, metrics: PerformanceMetrics) -> BacktestResult:
    equity: list[EquityPoint] = []
    d0 = date(2023, 1, 3)
    for i in range(252):
        equity.append(
            EquityPoint(
                date=d0 + timedelta(days=i),
                equity=1.0 + i * 0.0005,
                benchmark_equity=1.0 + i * 0.0003,
            )
        )
    return BacktestResult(
        plan_id=plan.plan_id,
        hypothesis_id=hypothesis.hypothesis_id,
        config_snapshot={},
        metrics=metrics,
        trades=[],
        equity_curve=equity,
    )


def test_zero_trades_is_insufficient_evidence():
    h = _hypothesis()
    plan = _plan(h)
    result = _result(h, plan, _metrics(n_trades=0, excess_return=-0.1, sharpe=-0.5))
    score, flags, _, _, _ = apply_rule_checks(result.metrics, result, min_backtest_trades=20)
    status = status_from_score(score, risk_flags=flags, n_trades=0, min_backtest_trades=20)
    assert "ZERO_TRADES" in flags
    assert "INSUFFICIENT_EVIDENCE" in flags
    assert status == EvaluationStatus.INSUFFICIENT_EVIDENCE
    assert status != EvaluationStatus.REJECTED


def test_below_min_trades_is_insufficient_evidence():
    h = _hypothesis()
    plan = _plan(h)
    result = _result(h, plan, _metrics(n_trades=5, sharpe=0.1, excess_return=-0.05))
    score, flags, _, _, _ = apply_rule_checks(result.metrics, result, min_backtest_trades=20)
    status = status_from_score(score, risk_flags=flags, n_trades=5, min_backtest_trades=20)
    assert "WEAK_SAMPLE_SIZE" in flags
    assert "INSUFFICIENT_EVIDENCE" in flags
    assert status == EvaluationStatus.INSUFFICIENT_EVIDENCE


def test_enough_trades_can_still_reject():
    h = _hypothesis()
    plan = _plan(h)
    result = _result(
        h,
        plan,
        _metrics(n_trades=50, max_drawdown=-0.40, excess_return=-0.05, sharpe=0.1),
    )
    score, flags, _, _, _ = apply_rule_checks(result.metrics, result, min_backtest_trades=20)
    status = status_from_score(score, risk_flags=flags, n_trades=50, min_backtest_trades=20)
    assert "INSUFFICIENT_EVIDENCE" not in flags
    assert status == EvaluationStatus.REJECTED
