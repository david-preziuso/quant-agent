"""Market data ingest tests with injected downloader (no network)."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.monitoring.agent import MarketMonitoringAgent
from app.db.models import AnomalyRecord, Base, ResearchRun
from app.schemas.agents import MonitoringRequest
from app.schemas.domain import ResearchRunState, ResearchTrigger
from app.services.market_data import fetch_ohlcv, ingest_universe


def _synthetic_download(tickers: list[str], start: str, end: str) -> pd.DataFrame:
    start_d = date.fromisoformat(start)
    end_d = date.fromisoformat(end) - timedelta(days=1)
    dates = pd.bdate_range(start=start_d, end=max(end_d, start_d))
    if len(dates) < 40:
        dates = pd.bdate_range(end=end_d, periods=90)
    frames = {}
    rng = np.random.default_rng(7)
    for i, t in enumerate(tickers):
        close = 100 + i * 10 + np.cumsum(rng.normal(0, 1, size=len(dates)))
        volume = rng.integers(1_000_000, 3_000_000, size=len(dates)).astype(float)
        # Spike last bar for first ticker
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
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


def test_fetch_ohlcv_injected():
    data = fetch_ohlcv(["AAA", "BBB"], lookback_days=60, downloader=_synthetic_download)
    assert "AAA" in data and "BBB" in data
    assert {"open", "high", "low", "close", "volume"}.issubset(data["AAA"].columns)


@pytest.mark.asyncio
async def test_ingest_and_monitor(db_session: AsyncSession):
    run = ResearchRun(
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.MONITORING.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
    )
    db_session.add(run)
    await db_session.flush()

    bars = await ingest_universe(
        db_session,
        ["AAA", "BBB"],
        lookback_days=60,
        downloader=_synthetic_download,
    )
    assert len(bars) == 2

    agent = MarketMonitoringAgent(downloader=_synthetic_download)
    result = await agent.run(
        db_session,
        MonitoringRequest(universe=["AAA", "BBB"], lookback_days=60),
        research_run_id=run.id,
        persist=True,
    )
    assert result.assets_analyzed == 2
    assert len(result.anomalies) >= 1
    rows = (await db_session.execute(
        __import__("sqlalchemy").select(AnomalyRecord).where(AnomalyRecord.research_run_id == run.id)
    )).scalars().all()
    assert len(rows) == len(result.anomalies)
