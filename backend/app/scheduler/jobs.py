"""Scheduled autonomous research cycles (trading days, America/New_York)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import and_, select

from app.agents.orchestration.activity import update_run_state
from app.config import get_settings
from app.db.models import ResearchRun
from app.db.session import AsyncSessionLocal
from app.logging_config import get_logger
from app.schemas.agents import CreateResearchRunRequest
from app.schemas.domain import ResearchRunState, ResearchTrigger
from app.services import research_runs as svc

logger = get_logger(__name__)

_scheduler: AsyncIOScheduler | None = None

_LAST_EXECUTION: dict[str, Any] = {
    "last_run_id": None,
    "last_run_status": None,
    "last_run_time": None,
    "last_skip_reason": None,
}

ACTIVE_RUN_STALE_AFTER = timedelta(hours=6)

_ACTIVE_STATES = {
    ResearchRunState.PENDING.value,
    ResearchRunState.MONITORING.value,
    ResearchRunState.OPPORTUNITIES_DETECTED.value,
    ResearchRunState.HYPOTHESES_GENERATED.value,
    ResearchRunState.RESEARCH_PLANNED.value,
    ResearchRunState.BACKTESTING.value,
    ResearchRunState.EVALUATING.value,
    ResearchRunState.REPORTING.value,
}


def _schedule_tz() -> ZoneInfo:
    settings = get_settings()
    return ZoneInfo(settings.research_schedule_timezone)


def local_today() -> date:
    return datetime.now(_schedule_tz()).date()


def is_nyse_trading_day(d: date | None = None) -> bool:
    """True if `d` (default: today in schedule TZ) is an NYSE (XNYS) trading session."""
    target = d or local_today()
    try:
        import pandas_market_calendars as mcal

        cal = mcal.get_calendar("XNYS")
        sessions = cal.valid_days(start_date=target, end_date=target)
        return len(sessions) > 0
    except Exception as exc:  # noqa: BLE001 — fail open to weekday heuristic
        logger.warning("nyse_calendar_lookup_failed", error=str(exc))
        return target.weekday() < 5


async def has_active_or_today_scheduled_run(*, include_today: bool = True) -> bool:
    """Prevent duplicate scheduled cycles on the same local trading day / concurrent runs."""
    tz = _schedule_tz()
    today = datetime.now(tz).date()
    today_start = datetime(today.year, today.month, today.day, tzinfo=tz)
    async with AsyncSessionLocal() as session:
        # A run still "active" after this long was abandoned (crash, killed
        # process); it must not block every future cycle.
        fresh_after = datetime.now(timezone.utc) - ACTIVE_RUN_STALE_AFTER
        active = await session.scalar(
            select(ResearchRun.id)
            .where(
                ResearchRun.state.in_(_ACTIVE_STATES),
                ResearchRun.started_at >= fresh_after,
            )
            .limit(1)
        )
        if active is not None:
            return True
        if not include_today:
            return False
        scheduled_today = await session.scalar(
            select(ResearchRun.id)
            .where(
                and_(
                    ResearchRun.trigger == ResearchTrigger.SCHEDULED.value,
                    ResearchRun.started_at >= today_start,
                )
            )
            .limit(1)
        )
        return scheduled_today is not None


@dataclass
class CycleOutcome:
    """Result of one scheduled cycle: a run id, or why none ran / why it failed."""

    run_id: UUID | None = None
    skip_reason: str | None = None
    error: str | None = None


def record_skip(reason: str) -> CycleOutcome:
    _LAST_EXECUTION["last_skip_reason"] = reason
    logger.info("scheduled_cycle_skipped", reason=reason)
    return CycleOutcome(skip_reason=reason)


async def run_scheduled_research_cycle(*, force: bool = False) -> CycleOutcome:
    """Run one scheduled research cycle.

    ``force`` skips the trading-day and once-a-day guards (never the
    concurrent-run guard). A crashed run is recorded as FAILED (so the
    autopilot circuit breaker sees it) and reported in the outcome.
    """
    today = local_today()
    if not force and not is_nyse_trading_day(today):
        return record_skip(f"not_a_trading_day:{today.isoformat()}")
    if await has_active_or_today_scheduled_run(include_today=not force):
        return record_skip("active_or_already_ran_today")

    _LAST_EXECUTION["last_skip_reason"] = None
    run_id: UUID | None = None
    async with AsyncSessionLocal() as session:
        try:
            request = CreateResearchRunRequest(trigger=ResearchTrigger.SCHEDULED)
            run = await svc.create_research_run(session, request)
            await session.commit()
            run_id = run.id
            _record_run(run_id, run.state)
            logger.info("scheduled_cycle_started", research_run_id=str(run_id))
            await svc.execute_research_run(session, run_id)
            await session.commit()
            await session.refresh(run)
            _record_run(run_id, run.state)
            logger.info("scheduled_cycle_completed", research_run_id=str(run_id))
            return CycleOutcome(run_id=run_id)
        except Exception as exc:  # noqa: BLE001 — recorded and reported to the caller
            await session.rollback()
            error = f"{type(exc).__name__}: {exc}"
            if run_id is not None:
                await session.refresh(run)
                if run.state != ResearchRunState.COMPLETED.value:
                    await update_run_state(
                        session, run_id, ResearchRunState.FAILED, error=error, completed=True
                    )
                    await session.commit()
            _record_run(run_id, "FAILED")
            logger.exception("scheduled_cycle_failed")
            return CycleOutcome(run_id=run_id, error=error)


def _record_run(run_id: UUID | None, status: str) -> None:
    if run_id is not None:
        _LAST_EXECUTION["last_run_id"] = str(run_id)
    _LAST_EXECUTION["last_run_status"] = status
    _LAST_EXECUTION["last_run_time"] = datetime.now(_schedule_tz()).isoformat()


def get_scheduler_status() -> dict[str, Any]:
    settings = get_settings()
    tz_name = settings.research_schedule_timezone
    tz = ZoneInfo(tz_name)
    today = datetime.now(tz).date()
    next_run = None
    if _scheduler is not None:
        job = _scheduler.get_job("daily_research_cycle")
        if job is not None and job.next_run_time is not None:
            next_run = job.next_run_time.astimezone(tz).isoformat()

    return {
        "enabled": settings.research_scheduler_enabled,
        "timezone": tz_name,
        "configured_run_time": (
            f"{settings.research_schedule_hour:02d}:{settings.research_schedule_minute:02d}"
        ),
        "next_run": next_run,
        "last_run_id": _LAST_EXECUTION.get("last_run_id"),
        "last_run_status": _LAST_EXECUTION.get("last_run_status"),
        "last_run_time": _LAST_EXECUTION.get("last_run_time"),
        "last_skip_reason": _LAST_EXECUTION.get("last_skip_reason"),
        "is_trading_day_today": is_nyse_trading_day(today),
        "autopilot_enabled": settings.autopilot_enabled,
        "autopilot_retests_per_night": settings.autopilot_retests_per_night,
        "local_date_today": today.isoformat(),
    }


def start_scheduler() -> AsyncIOScheduler | None:
    global _scheduler
    settings = get_settings()
    if not settings.research_scheduler_enabled:
        logger.info("scheduler_disabled")
        return None
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    tz = ZoneInfo(settings.research_schedule_timezone)
    scheduler = AsyncIOScheduler(timezone=tz)
    from app.services.autopilot import run_autopilot_cycle

    scheduler.add_job(
        run_autopilot_cycle,
        trigger=CronTrigger(
            hour=settings.research_schedule_hour,
            minute=settings.research_schedule_minute,
            timezone=tz,
        ),
        id="daily_research_cycle",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    _scheduler = scheduler
    logger.info(
        "scheduler_started",
        hour=settings.research_schedule_hour,
        minute=settings.research_schedule_minute,
        timezone=settings.research_schedule_timezone,
    )
    return scheduler


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        logger.info("scheduler_stopped")
