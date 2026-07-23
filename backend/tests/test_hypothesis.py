"""Hypothesis generation agent tests (deterministic fallback)."""

from __future__ import annotations

from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.hypothesis.agent import HypothesisGenerationAgent, _fallback_hypothesis
from app.db.models import Base, HypothesisRecord, ResearchRun
from app.schemas.agents import HypothesisRequest
from app.schemas.domain import (
    AnomalyType,
    HypothesisType,
    MarketAnomaly,
    ResearchRunState,
    ResearchTrigger,
)


def test_fallback_volume_anomaly():
    a = MarketAnomaly(
        symbol="NVDA",
        anomaly_type=AnomalyType.UNUSUALLY_HIGH_VOLUME,
        severity=0.9,
        description="High volume",
        supporting_metrics={"volume_zscore_30d": 3.0},
    )
    h = _fallback_hypothesis(a)
    assert h.hypothesis_type == HypothesisType.VOLUME_CONFIRMED_MOMENTUM
    assert "NVDA" in h.asset_universe
    assert len(h.signal_conditions) >= 1
    assert h.source_anomalies == [a.anomaly_id]


def test_fallback_abnormal_volume_compat():
    a = MarketAnomaly(
        symbol="AMD",
        anomaly_type=AnomalyType.ABNORMAL_VOLUME,
        severity=0.9,
        description="Legacy volume",
    )
    h = _fallback_hypothesis(a)
    assert h.hypothesis_type == HypothesisType.VOLUME_CONFIRMED_MOMENTUM


def test_fallback_low_volume_mean_reversion():
    from app.agents.hypothesis.agent import _fallback_from_opportunity
    from app.schemas.domain import OpportunityPriority, ResearchOpportunity

    opp = ResearchOpportunity(
        symbol="META",
        opportunity_score=60,
        priority=OpportunityPriority.MEDIUM,
        anomaly_ids=[uuid4()],
        summary="META low volume",
        source_anomaly_types=[AnomalyType.UNUSUALLY_LOW_VOLUME],
    )
    h = _fallback_from_opportunity(opp)
    assert h.hypothesis_type == HypothesisType.MEAN_REVERSION
    assert h.source_opportunity_id == opp.opportunity_id
    assert h.research_question


def test_fallback_volatility_mean_reversion():
    a = MarketAnomaly(
        symbol="TSLA",
        anomaly_type=AnomalyType.VOLATILITY_SPIKE,
        severity=0.8,
        description="Vol spike",
    )
    h = _fallback_hypothesis(a)
    assert h.hypothesis_type == HypothesisType.MEAN_REVERSION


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
async def test_agent_fallback_persists(db_session: AsyncSession):
    run = ResearchRun(
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.HYPOTHESES_GENERATED.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
    )
    db_session.add(run)
    await db_session.flush()

    anomalies = [
        MarketAnomaly(
            anomaly_id=uuid4(),
            symbol="AAPL",
            anomaly_type=AnomalyType.MOMENTUM,
            severity=0.7,
            description="Momentum",
        ),
        MarketAnomaly(
            anomaly_id=uuid4(),
            symbol="MSFT",
            anomaly_type=AnomalyType.UNUSUALLY_HIGH_VOLUME,
            severity=0.85,
            description="Volume",
        ),
    ]
    agent = HypothesisGenerationAgent()
    batch = await agent.run(
        db_session,
        HypothesisRequest(anomalies=anomalies, max_hypotheses=2),
        research_run_id=run.id,
        persist=True,
        force_fallback=True,
    )
    assert len(batch.hypotheses) == 2
    rows = (
        await db_session.execute(
            __import__("sqlalchemy").select(HypothesisRecord).where(
                HypothesisRecord.research_run_id == run.id
            )
        )
    ).scalars().all()
    assert len(rows) == 2
