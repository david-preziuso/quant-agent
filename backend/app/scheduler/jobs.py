"""Scheduled autonomous research cycles (trading days, America/New_York)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import and_, select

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


async def run_scheduled_research_cycle(*, force: bool = False) -> UUID | None:
    """Run one scheduled research cycle; returns its run id (None if skipped).

    ``force`` skips the trading-day and once-a-day guards (never the
    concurrent-run guard).
    """
    today = local_today()

    if not force and not is_nyse_trading_day(today):
        _LAST_EXECUTION["last_skip_reason"] = f"not_a_trading_day:{today.isoformat()}"
        logger.info("scheduled_cycle_skipped", reason="not_a_trading_day", date=today.isoformat())
        return None

    if await has_active_or_today_scheduled_run(include_today=not force):
        _LAST_EXECUTION["last_skip_reason"] = "active_or_already_ran_today"
        logger.info("scheduled_cycle_skipped", reason="active_or_already_ran_today")
        return None

    _LAST_EXECUTION["last_skip_reason"] = None
    async with AsyncSessionLocal() as session:
        try:
            request = CreateResearchRunRequest(trigger=ResearchTrigger.SCHEDULED)
            run = await svc.create_research_run(session, request)
            await session.commit()
            _LAST_EXECUTION["last_run_id"] = str(run.id)
            _LAST_EXECUTION["last_run_status"] = run.state
            _LAST_EXECUTION["last_run_time"] = datetime.now(_schedule_tz()).isoformat()
            logger.info("scheduled_cycle_started", research_run_id=str(run.id))
            await svc.execute_research_run(session, run.id)
            await session.commit()
            await session.refresh(run)
            _LAST_EXECUTION["last_run_status"] = run.state
            _LAST_EXECUTION["last_run_time"] = datetime.now(_schedule_tz()).isoformat()
            logger.info("scheduled_cycle_completed", research_run_id=str(run.id))
            return run.id
        except Exception:
            await session.rollback()
            await _mark_failed(_LAST_EXECUTION.get("last_run_id"))
            _LAST_EXECUTION["last_run_status"] = "FAILED"
            _LAST_EXECUTION["last_run_time"] = datetime.now(_schedule_tz()).isoformat()
            logger.exception("scheduled_cycle_failed")
            raise


async def _mark_failed(run_id: str | None) -> None:
    """Record a crashed run as FAILED so the autopilot circuit breaker sees it."""
    if not run_id:
        return
    async with AsyncSessionLocal() as session:
        run = await session.get(ResearchRun, UUID(run_id))
        if run is not None and run.state != ResearchRunState.COMPLETED.value:
            run.state = ResearchRunState.FAILED.value
            run.completed_at = datetime.now(timezone.utc)
            await session.commit()


async def run_autopilot_job() -> None:
    from app.services.autopilot import run_autopilot_cycle

    await run_autopilot_cycle()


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
    scheduler.add_job(
        run_autopilot_job,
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
