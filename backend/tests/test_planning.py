"""Research planning agent tests (deterministic fallback)."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.planning.agent import ResearchPlanningAgent, hypothesis_to_plan
from app.db.models import Base, HypothesisRecord, ResearchPlanRecord, ResearchRun
from app.schemas.agents import PlanningRequest
from app.schemas.domain import (
    ConditionOperator,
    FeatureName,
    Hypothesis,
    HypothesisType,
    ResearchRunState,
    ResearchTrigger,
    SignalCondition,
)


def _sample_hypothesis() -> Hypothesis:
    return Hypothesis(
        hypothesis_id=uuid4(),
        title="Volume momentum",
        hypothesis_statement="Volume > 2σ and positive 5d return → excess return",
        rationale="Test",
        hypothesis_type=HypothesisType.VOLUME_CONFIRMED_MOMENTUM,
        asset_universe=["NVDA", "AMD"],
        signal_conditions=[
            SignalCondition(
                feature=FeatureName.VOLUME_ZSCORE_30D,
                operator=ConditionOperator.GT,
                value=2.0,
            ),
            SignalCondition(
                feature=FeatureName.RETURN_5D,
                operator=ConditionOperator.GT,
                value=0.0,
            ),
        ],
        expected_behavior="Positive excess return",
        holding_period=10,
        benchmark="SPY",
        confidence=0.7,
        source_anomalies=[uuid4()],
    )


def test_hypothesis_to_plan_structure():
    h = _sample_hypothesis()
    as_of = date(2026, 7, 23)
    plan = hypothesis_to_plan(h, default_lookback_years=3, as_of=as_of)

    assert plan.hypothesis_id == h.hypothesis_id
    assert plan.asset_universe == ["NVDA", "AMD"]
    assert plan.required_features == [
        FeatureName.VOLUME_ZSCORE_30D,
        FeatureName.RETURN_5D,
    ]
    assert plan.entry_rules.logic == "AND"
    assert plan.entry_rules.side == "LONG"
    assert plan.entry_rules.conditions == h.signal_conditions
    assert plan.exit_rules.holding_period_days == 10
    assert plan.exit_rules.conditions == []
    assert plan.holding_period == 10
    assert plan.backtest_end == as_of
    assert plan.backtest_start == as_of - timedelta(days=365 * 3)
    assert plan.benchmark == "SPY"
    assert plan.transaction_cost_bps == 5.0
    assert plan.walk_forward.enabled is False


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
async def test_planning_agent_fallback_persists(db_session: AsyncSession):
    run = ResearchRun(
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.RESEARCH_PLANNED.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
    )
    db_session.add(run)
    await db_session.flush()

    h = _sample_hypothesis()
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

    agent = ResearchPlanningAgent()
    plan = await agent.run(
        db_session,
        PlanningRequest(hypothesis=h, default_lookback_years=3),
        research_run_id=run.id,
        persist=True,
        force_fallback=True,
    )

    assert plan.entry_rules.side == "LONG"
    assert FeatureName.VOLUME_ZSCORE_30D in plan.required_features

    rows = (
        await db_session.execute(
            select(ResearchPlanRecord).where(ResearchPlanRecord.hypothesis_id == h.hypothesis_id)
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].id == plan.plan_id
    assert rows[0].payload["holding_period"] == 10
