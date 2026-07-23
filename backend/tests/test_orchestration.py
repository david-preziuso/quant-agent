"""Orchestration state machine tests (SQLite)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from datetime import date

import numpy as np
import pandas as pd
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.orchestration.graph import build_research_graph, run_research_cycle
from app.agents.orchestration.state import initial_graph_state
from app.db.models import Base, ResearchRun
from app.schemas.agents import CreateResearchRunRequest
from app.schemas.domain import ResearchRunState, ResearchTrigger
from app.services import research_runs as svc


def _synthetic_download(tickers: list[str], start: str, end: str) -> pd.DataFrame:
    start_d = date.fromisoformat(start)
    dates = pd.bdate_range(start=start_d, periods=90)
    frames = {}
    rng = np.random.default_rng(7)
    for i, t in enumerate(tickers):
        close = 100 + i * 10 + np.cumsum(rng.normal(0, 1, size=len(dates)))
        volume = rng.integers(1_000_000, 3_000_000, size=len(dates)).astype(float)
        if i == 0:
            volume[-1] = volume[-30:-1].mean() * 6
            close[-1] = close[-2] * 1.07
        frames[t] = pd.DataFrame(
            {
                "Open": close * 0.99,
                "High": close * 1.01,
                "Low": close * 0.98,
                "Close": close,
                "Adj Close": close,
                "Volume": volume,
            },
            index=dates,
        )
    if len(tickers) == 1:
        return frames[tickers[0]]
    return pd.concat(frames, axis=1)


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_initial_graph_state():
    rid = uuid.uuid4()
    state = initial_graph_state(
        research_run_id=rid,
        trigger="MANUAL",
        universe=["AAPL", "MSFT"],
        lookback_days=60,
        max_hypotheses=3,
    )
    assert state["state"] == "PENDING"
    assert state["research_run_id"] == str(rid)
    assert state["counts"]["anomalies_detected"] == 0


@pytest.mark.asyncio
async def test_full_cycle_with_monitoring(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("app.services.market_data._default_download", _synthetic_download)
    monkeypatch.setattr(
        "app.services.research_runs.load_universe",
        lambda path=None: {
            "name": "test",
            "benchmark": "SPY",
            "lookback_days": 60,
            "symbols": ["AAPL", "MSFT", "NVDA", "GOOGL"],
        },
    )
    monkeypatch.setattr(
        "app.services.universe.get_universe_symbols",
        lambda path=None: ["AAPL", "MSFT", "NVDA", "GOOGL"],
    )

    request = CreateResearchRunRequest(
        trigger=ResearchTrigger.MANUAL,
        universe=["AAPL", "MSFT", "NVDA"],
        lookback_days=60,
        max_hypotheses=3,
    )
    run = await svc.create_research_run(db_session, request)
    await db_session.commit()

    await svc.execute_research_run(db_session, run.id)
    await db_session.commit()

    await db_session.refresh(run)
    assert run.state == ResearchRunState.COMPLETED.value
    assert run.completed_at is not None
    assert run.counts.get("assets_analyzed") == 3
    assert run.counts.get("anomalies_detected", 0) >= 1
    assert run.counts.get("hypotheses_generated", 0) >= 1
    assert run.counts.get("strategies_backtested", 0) >= 1

    activities = await svc.get_run_activities(db_session, run.id)
    agent_names = [a.agent_name for a in activities]
    assert "MarketMonitoringAgent" in agent_names
    assert "HypothesisGenerationAgent" in agent_names
    assert any(a.status == "SUCCEEDED" for a in activities)


@pytest.mark.asyncio
async def test_empty_universe_completes_early(db_session: AsyncSession):
    run = ResearchRun(
        id=uuid.uuid4(),
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.PENDING.value,
        metadata_={"universe": [], "lookback_days": 60, "max_hypotheses": 5},
        counts={},
        ranked_finding_ids=[],
    )
    db_session.add(run)
    await db_session.commit()

    final = await run_research_cycle(
        db_session,
        research_run_id=run.id,
        trigger="MANUAL",
        universe=[],
        lookback_days=60,
        max_hypotheses=5,
    )
    await db_session.commit()
    await db_session.refresh(run)

    assert final["state"] == ResearchRunState.COMPLETED.value
    assert run.state == ResearchRunState.COMPLETED.value
    assert run.counts.get("anomalies_detected", 0) == 0


@pytest.mark.asyncio
async def test_graph_compiles(db_session: AsyncSession):
    compiled = build_research_graph(db_session)
    assert compiled is not None
