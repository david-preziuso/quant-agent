"""Evaluation / Critic agent tests (deterministic rules)."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.critic.agent import EvaluationCriticAgent, apply_rule_checks, status_from_score
from app.db.models import Base, EvaluationRecord, HypothesisRecord, ResearchRun
from app.schemas.agents import CriticRequest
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
    ResearchRunState,
    ResearchTrigger,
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
    # ~252 trading days for turnover proxy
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


def test_status_from_score():
    assert status_from_score(39) == EvaluationStatus.REJECTED
    assert status_from_score(40) == EvaluationStatus.NEEDS_MORE_RESEARCH
    assert status_from_score(64) == EvaluationStatus.NEEDS_MORE_RESEARCH
    assert status_from_score(65) == EvaluationStatus.PROMISING
    assert (
        status_from_score(10, risk_flags=["INSUFFICIENT_EVIDENCE"])
        == EvaluationStatus.INSUFFICIENT_EVIDENCE
    )


def test_rules_promising_clean_metrics():
    h = _hypothesis()
    plan = _plan(h)
    result = _result(h, plan, _metrics())
    score, flags, strengths, weaknesses, _ = apply_rule_checks(result.metrics, result)
    assert flags == []
    assert score == 100
    assert status_from_score(score, risk_flags=flags, n_trades=result.metrics.n_trades) == (
        EvaluationStatus.PROMISING
    )
    assert strengths
    assert not weaknesses


def test_rules_weak_sample_and_poor_sharpe():
    h = _hypothesis()
    plan = _plan(h)
    result = _result(h, plan, _metrics(n_trades=5, sharpe=0.1, excess_return=0.02))
    score, flags, _, weaknesses, next_steps = apply_rule_checks(
        result.metrics, result, min_backtest_trades=20
    )
    assert "WEAK_SAMPLE_SIZE" in flags
    assert "INSUFFICIENT_EVIDENCE" in flags
    assert "POOR_SHARPE" in flags
    assert any(
        "uncertainty" in w.lower() or "qualifying events" in w.lower() for w in weaknesses
    )
    assert not any("need >=" in w.lower() or "need at least" in w.lower() for w in weaknesses)
    assert next_steps
    assert (
        status_from_score(score, risk_flags=flags, n_trades=5, min_backtest_trades=20)
        == EvaluationStatus.INSUFFICIENT_EVIDENCE
    )


def test_rules_large_drawdown_negative_excess_high_turnover():
    h = _hypothesis()
    plan = _plan(h)
    # 200 trades over 252 days => ~200 trades/year → HIGH_TURNOVER
    result = _result(
        h,
        plan,
        _metrics(
            n_trades=200,
            max_drawdown=-0.40,
            excess_return=-0.05,
            sharpe=0.1,
        ),
    )
    score, flags, _, _, _ = apply_rule_checks(result.metrics, result)
    assert "LARGE_MAX_DRAWDOWN" in flags
    assert "NEGATIVE_EXCESS_RETURN" in flags
    assert "HIGH_TURNOVER" in flags
    assert "POOR_SHARPE" in flags
    assert score < 40
    assert status_from_score(score, risk_flags=flags, n_trades=200) == EvaluationStatus.REJECTED


@pytest_asyncio.fixture
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_critic_agent_fallback_persists(db_session: AsyncSession):
    run = ResearchRun(
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.EVALUATING.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
    )
    db_session.add(run)
    await db_session.flush()

    h = _hypothesis()
    db_session.add(
        HypothesisRecord(
            id=h.hypothesis_id,
            research_run_id=run.id,
            title=h.title,
            status="GENERATED",
            confidence=h.confidence,
            payload=h.model_dump(mode="json"),
        )
    )
    await db_session.flush()

    plan = _plan(h)
    result = _result(h, plan, _metrics(n_trades=10, sharpe=0.2))
    agent = EvaluationCriticAgent()
    evaluation = await agent.run(
        db_session,
        CriticRequest(hypothesis=h, plan=plan, result=result),
        research_run_id=run.id,
        persist=True,
        force_fallback=True,
    )

    assert evaluation.validation_score < 65
    assert "WEAK_SAMPLE_SIZE" in evaluation.risk_flags
    assert "INSUFFICIENT_EVIDENCE" in evaluation.risk_flags
    assert evaluation.status == EvaluationStatus.INSUFFICIENT_EVIDENCE

    rows = (
        await db_session.execute(
            select(EvaluationRecord).where(EvaluationRecord.hypothesis_id == h.hypothesis_id)
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].validation_score == evaluation.validation_score
    assert rows[0].status == evaluation.status.value
