"""Scheduled autonomous research cycles."""

from __future__ import annotations

from datetime import datetime, timezone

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


async def has_active_or_today_scheduled_run() -> bool:
    """Prevent duplicate scheduled cycles on the same UTC day / concurrent runs."""
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    async with AsyncSessionLocal() as session:
        active = await session.scalar(
            select(ResearchRun.id).where(ResearchRun.state.in_(_ACTIVE_STATES)).limit(1)
        )
        if active is not None:
            return True
        scheduled_today = await session.scalar(
            select(ResearchRun.id).where(
                and_(
                    ResearchRun.trigger == ResearchTrigger.SCHEDULED.value,
                    ResearchRun.started_at >= today_start,
                )
            ).limit(1)
        )
        return scheduled_today is not None


async def run_scheduled_research_cycle() -> None:
    settings = get_settings()
    if await has_active_or_today_scheduled_run():
        logger.info("scheduled_cycle_skipped", reason="active_or_already_ran_today")
        return

    async with AsyncSessionLocal() as session:
        try:
            request = CreateResearchRunRequest(trigger=ResearchTrigger.SCHEDULED)
            run = await svc.create_research_run(session, request)
            await session.commit()
            logger.info("scheduled_cycle_started", research_run_id=str(run.id))
            await svc.execute_research_run(session, run.id)
            await session.commit()
            logger.info("scheduled_cycle_completed", research_run_id=str(run.id))
        except Exception:
            await session.rollback()
            logger.exception("scheduled_cycle_failed")
            raise


def start_scheduler() -> AsyncIOScheduler | None:
    global _scheduler
    settings = get_settings()
    if not settings.scheduler_enabled:
        logger.info("scheduler_disabled")
        return None
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        run_scheduled_research_cycle,
        trigger=CronTrigger(
            hour=settings.daily_research_cron_hour,
            minute=settings.daily_research_cron_minute,
            timezone="UTC",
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
        hour=settings.daily_research_cron_hour,
        minute=settings.daily_research_cron_minute,
    )
    return scheduler


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        logger.info("scheduler_stopped")
