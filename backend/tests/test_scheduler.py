"""Scheduler dedupe tests."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Base, ResearchRun
from app.schemas.domain import ResearchRunState, ResearchTrigger
from app.scheduler.jobs import has_active_or_today_scheduled_run


@pytest_asyncio.fixture
async def db_session(monkeypatch: pytest.MonkeyPatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("app.scheduler.jobs.AsyncSessionLocal", factory)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_no_active_run_allows_schedule(db_session: AsyncSession):
    assert await has_active_or_today_scheduled_run() is False


@pytest.mark.asyncio
async def test_active_run_blocks_schedule(db_session: AsyncSession):
    db_session.add(
        ResearchRun(
            trigger=ResearchTrigger.MANUAL.value,
            state=ResearchRunState.BACKTESTING.value,
            metadata_={},
            counts={},
            ranked_finding_ids=[],
            started_at=datetime.now(timezone.utc),
        )
    )
    await db_session.commit()
    assert await has_active_or_today_scheduled_run() is True


@pytest.mark.asyncio
async def test_scheduled_today_blocks_duplicate(db_session: AsyncSession):
    db_session.add(
        ResearchRun(
            trigger=ResearchTrigger.SCHEDULED.value,
            state=ResearchRunState.COMPLETED.value,
            metadata_={},
            counts={},
            ranked_finding_ids=[],
            started_at=datetime.now(timezone.utc),
            completed_at=datetime.now(timezone.utc),
        )
    )
    await db_session.commit()
    assert await has_active_or_today_scheduled_run() is True
