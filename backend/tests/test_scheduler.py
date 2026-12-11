"""Scheduler dedupe tests."""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Base, ResearchRun
from app.schemas.domain import ResearchRunState, ResearchTrigger
from app.scheduler.jobs import current_session, has_active_or_today_scheduled_run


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


# --- session attribution: a late run belongs to the slot it missed ----------

NY = ZoneInfo("America/New_York")


@pytest.fixture
def weekday_calendar(monkeypatch: pytest.MonkeyPatch):
    """Weekdays are sessions except 2026-11-26 (Thanksgiving); 17:00 ET slot."""
    monkeypatch.setattr(
        "app.scheduler.jobs.is_nyse_trading_day",
        lambda d=None: d.weekday() < 5 and d != date(2026, 11, 26),
    )


def _at(y: int, m: int, d: int, hh: int, mm: int = 0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=NY)


@pytest.mark.parametrize(
    ("now", "session"),
    [
        (_at(2026, 12, 9, 17, 0), date(2026, 12, 9)),  # on the slot
        (_at(2026, 12, 9, 18, 30), date(2026, 12, 9)),  # launchd time
        (_at(2026, 12, 10, 1, 53), date(2026, 12, 9)),  # slept through it
        (_at(2026, 12, 10, 16, 59), date(2026, 12, 9)),  # before today's slot
        (_at(2026, 12, 10, 18, 30), date(2026, 12, 10)),
        (_at(2026, 12, 12, 10, 0), date(2026, 12, 11)),  # Saturday -> Friday
        (_at(2026, 12, 14, 9, 0), date(2026, 12, 11)),  # Monday morning -> Friday
        (_at(2026, 11, 26, 18, 30), date(2026, 11, 25)),  # holiday -> day before
    ],
)
def test_current_session(weekday_calendar, now: datetime, session: date):
    assert current_session(now)[0] == session


def _scheduled_run(started: datetime) -> ResearchRun:
    return ResearchRun(
        trigger=ResearchTrigger.SCHEDULED.value,
        state=ResearchRunState.COMPLETED.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
        started_at=started,
        completed_at=started,
    )


@pytest.mark.asyncio
async def test_late_run_does_not_take_next_sessions_slot(db_session, weekday_calendar):
    # The 2026-12-09 slot was missed and the run started at 01:53 the next day.
    db_session.add(_scheduled_run(_at(2026, 12, 10, 1, 53)))
    await db_session.commit()
    # It covers the 12-09 session: a second firing that morning is a duplicate ...
    assert await has_active_or_today_scheduled_run(now=_at(2026, 12, 10, 9, 0)) is True
    # ... but the 12-10 evening slot still runs.
    assert await has_active_or_today_scheduled_run(now=_at(2026, 12, 10, 18, 30)) is False


@pytest.mark.asyncio
async def test_missed_friday_caught_up_once_over_weekend(db_session, weekday_calendar):
    assert await has_active_or_today_scheduled_run(now=_at(2026, 12, 12, 10, 0)) is False
    db_session.add(_scheduled_run(_at(2026, 12, 12, 10, 0)))
    await db_session.commit()
    assert await has_active_or_today_scheduled_run(now=_at(2026, 12, 14, 9, 0)) is True
    assert await has_active_or_today_scheduled_run(now=_at(2026, 12, 14, 18, 30)) is False
