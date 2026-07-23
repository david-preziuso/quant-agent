"""Reporting agent and brief API tests."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.reporting.agent import ReportingAgent, build_report_fallback
from app.db.models import Base, HypothesisRecord, ReportRecord, ResearchRun
from app.db.session import get_db
from app.main import create_app
from app.schemas.agents import ReportRequest
from app.schemas.domain import (
    AnomalyType,
    BacktestResult,
    ConditionOperator,
    EntryRules,
    EvaluationResult,
    EvaluationStatus,
    ExitRules,
    FeatureName,
    Hypothesis,
    HypothesisType,
    MarketAnomaly,
    PerformanceMetrics,
    ResearchPlan,
    ResearchRunState,
    ResearchTrigger,
    SignalCondition,
)


def _artifacts():
    hyp_id = uuid4()
    run_id = uuid4()
    anomaly = MarketAnomaly(
        anomaly_id=uuid4(),
        symbol="NVDA",
        anomaly_type=AnomalyType.UNUSUALLY_HIGH_VOLUME,
        severity=0.9,
        description="Volume spike",
    )
    hypothesis = Hypothesis(
        hypothesis_id=hyp_id,
        title="Volume momentum — NVDA",
        hypothesis_statement="High volume + positive momentum → excess return vs SPY",
        rationale="from anomaly",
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
        source_anomalies=[anomaly.anomaly_id],
    )
    plan = ResearchPlan(
        hypothesis_id=hyp_id,
        asset_universe=["NVDA"],
        required_features=[FeatureName.VOLUME_ZSCORE_30D],
        entry_rules=EntryRules(conditions=hypothesis.signal_conditions),
        exit_rules=ExitRules(holding_period_days=10),
        holding_period=10,
        backtest_start=date(2023, 1, 1),
        backtest_end=date(2025, 1, 1),
    )
    metrics = PerformanceMetrics(
        total_return=0.12,
        cagr=0.06,
        sharpe=0.7,
        sortino=0.9,
        max_drawdown=-0.12,
        win_rate=0.52,
        n_trades=30,
        average_trade_return=0.008,
        volatility=0.18,
        benchmark_return=0.08,
        excess_return=0.04,
    )
    result = BacktestResult(
        plan_id=plan.plan_id,
        hypothesis_id=hyp_id,
        config_snapshot={},
        metrics=metrics,
    )
    evaluation = EvaluationResult(
        hypothesis_id=hyp_id,
        validation_score=70,
        status=EvaluationStatus.PROMISING,
        strengths=["Adequate sample"],
        weaknesses=[],
        risk_flags=[],
        recommended_next_steps=["Walk-forward"],
    )
    request = ReportRequest(
        research_run_id=run_id,
        hypothesis=hypothesis,
        anomalies=[anomaly],
        plan=plan,
        result=result,
        evaluation=evaluation,
    )
    return request


def test_build_report_fallback():
    request = _artifacts()
    report = build_report_fallback(request)
    assert report.status == EvaluationStatus.PROMISING
    assert report.hypothesis_id == request.hypothesis.hypothesis_id
    assert "NVDA" in report.triggering_anomaly_summary
    assert "sharpe=" in report.backtest_summary
    assert "PROMISING" in report.final_assessment
    assert "not investment advice" in report.risks_and_limitations.lower() or "research" in report.risks_and_limitations.lower()
    assert report.research_question
    assert report.classification_rationale
    assert report.validation_score == 70
    assert report.metrics is not None
    assert report.plan_snapshot is not None
    assert report.strengths == ["Adequate sample"]
    assert "Walk-forward" in (report.recommended_next_steps or [])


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
async def test_reporting_agent_persists(db_session: AsyncSession):
    request = _artifacts()
    run = ResearchRun(
        id=request.research_run_id,
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.REPORTING.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
    )
    db_session.add(run)
    db_session.add(
        HypothesisRecord(
            id=request.hypothesis.hypothesis_id,
            research_run_id=run.id,
            title=request.hypothesis.title,
            status="GENERATED",
            confidence=request.hypothesis.confidence,
            payload=request.hypothesis.model_dump(mode="json"),
        )
    )
    await db_session.flush()

    agent = ReportingAgent()
    report = await agent.run(db_session, request, persist=True, force_fallback=True)
    assert report.title == request.hypothesis.title

    rows = (
        await db_session.execute(
            select(ReportRecord).where(ReportRecord.hypothesis_id == request.hypothesis.hypothesis_id)
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].id == report.report_id
    assert rows[0].status == EvaluationStatus.PROMISING.value


@pytest.mark.asyncio
async def test_brief_and_report_endpoints(db_session: AsyncSession):
    request = _artifacts()
    run = ResearchRun(
        id=request.research_run_id,
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.COMPLETED.value,
        metadata_={},
        counts={
            "assets_analyzed": 3,
            "anomalies_detected": 1,
            "hypotheses_generated": 1,
            "strategies_backtested": 1,
            "passed_validation": 1,
            "promising": 1,
            "needs_more_research": 0,
            "rejected": 0,
            "duplicates_skipped": 0,
        },
        ranked_finding_ids=[str(request.hypothesis.hypothesis_id)],
    )
    db_session.add(run)
    db_session.add(
        HypothesisRecord(
            id=request.hypothesis.hypothesis_id,
            research_run_id=run.id,
            title=request.hypothesis.title,
            status="PROMISING",
            confidence=request.hypothesis.confidence,
            payload=request.hypothesis.model_dump(mode="json"),
        )
    )
    await db_session.flush()

    agent = ReportingAgent()
    report = await agent.run(db_session, request, persist=True, force_fallback=True)
    await db_session.commit()

    engine = db_session.bind
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def override_get_db():
        async with session_factory() as session:
            yield session

    app = create_app()
    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        brief = await client.get(f"/api/v1/research-runs/{request.research_run_id}/brief")
        assert brief.status_code == 200
        body = brief.json()
        assert body["research_run_id"] == str(request.research_run_id)
        assert body["counts"]["promising"] == 1
        assert len(body["reports"]) == 1
        assert body["promising_hypothesis_ids"] == [str(request.hypothesis.hypothesis_id)]
        assert "executive_summary" in body
        assert "what_the_ai_found" in body
        assert "research_outcomes" in body
        assert "opportunities" in body
        assert body["funnel"]["promising"] == 1

        got = await client.get(f"/api/v1/reports/{report.report_id}")
        assert got.status_code == 200
        assert got.json()["report_id"] == str(report.report_id)
        assert got.json()["status"] == "PROMISING"

        missing = await client.get(f"/api/v1/reports/{uuid4()}")
        assert missing.status_code == 404
