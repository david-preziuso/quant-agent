"""Scheduled autonomous research cycles (trading days, America/New_York)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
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
from app.schemas.domain import (
    ACTIVE_RUN_STALE_AFTER,
    ACTIVE_RUN_STATES,
    ResearchRunState,
    ResearchTrigger,
)
from app.services import research_runs as svc

logger = get_logger(__name__)

_scheduler: AsyncIOScheduler | None = None

_LAST_EXECUTION: dict[str, Any] = {
    "last_run_id": None,
    "last_run_status": None,
    "last_run_time": None,
    "last_skip_reason": None,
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


def _slot_start(d: date) -> datetime:
    """The scheduled start time on trading day `d`, in the schedule timezone."""
    settings = get_settings()
    slot = time(settings.research_schedule_hour, settings.research_schedule_minute)
    return datetime.combine(d, slot, tzinfo=_schedule_tz())


def current_session(now: datetime | None = None) -> tuple[date, datetime]:
    """The trading session whose daily slot a run starting at `now` belongs to.

    That is the latest NYSE trading day whose slot time has already passed.
    A run that starts late (the Mac slept through the slot and the job fired
    after midnight, say) still belongs to the missed day: it neither counts as
    the next day's run nor is skipped as a non-trading day. Returns the session
    date and the slot start, which opens that session's dedupe window.
    """
    now = (now or datetime.now(timezone.utc)).astimezone(_schedule_tz())
    d = now.date()
    for _ in range(15):  # longest NYSE closure is well under two weeks
        if is_nyse_trading_day(d) and _slot_start(d) <= now:
            return d, _slot_start(d)
        d -= timedelta(days=1)
    raise RuntimeError(f"no NYSE trading session found in the 15 days before {now.date()}")


async def has_active_or_today_scheduled_run(
    *, include_today: bool = True, now: datetime | None = None
) -> bool:
    """Prevent concurrent runs and a second scheduled cycle for the same session.

    "Today" is the current trading session (see `current_session`), so a
    scheduled run counts from its session's slot time, not from midnight.
    """
    _, today_start = current_session(now)
    async with AsyncSessionLocal() as session:
        # A run still "active" after this long was abandoned (crash, killed
        # process); it must not block every future cycle.
        fresh_after = datetime.now(timezone.utc) - ACTIVE_RUN_STALE_AFTER
        active = await session.scalar(
            select(ResearchRun.id)
            .where(
                ResearchRun.state.in_(ACTIVE_RUN_STATES),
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

    A run belongs to the latest trading session whose slot has passed, so a
    late start catches up the missed session instead of taking the next one's
    place, and a weekend or holiday firing only runs if the last session was
    missed. ``force`` skips the once-per-session guard (never the
    concurrent-run guard). A crashed run is recorded as FAILED (so the
    autopilot circuit breaker sees it) and reported in the outcome.
    """
    session_date, _ = current_session()
    if await has_active_or_today_scheduled_run(include_today=not force):
        return record_skip(f"active_or_already_ran_for_session:{session_date.isoformat()}")
    if session_date != local_today():
        logger.info("scheduled_cycle_catching_up", session_date=session_date.isoformat())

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
            # Each step is committed as it finishes, so a failure late in the
            # night keeps the work of the steps before it.
            await svc.execute_research_run(session, run_id, checkpoint=True)
            await session.commit()
            await session.refresh(run)
            _record_run(run_id, run.state)
            if run.state == ResearchRunState.FAILED.value:
                logger.error("scheduled_cycle_failed", research_run_id=str(run_id), error=run.error)
                return CycleOutcome(run_id=run_id, error=run.error or "research run failed")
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
        "current_session_date": current_session()[0].isoformat(),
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
