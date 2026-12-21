"""Research run service — create and execute orchestration cycles."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.agents.orchestration.graph import run_research_cycle
from app.db.models import AgentActivity, ResearchRun
from app.logging_config import get_logger
from app.schemas.agents import CreateResearchRunRequest
from app.schemas.domain import (
    AgentActivityEvent,
    AgentActivityStatus,
    ResearchRunCounts,
    ResearchRunState,
    ResearchRunSummary,
    ResearchTrigger,
)
from app.services.universe import get_universe_symbols, load_universe

logger = get_logger(__name__)


async def create_research_run(
    session: AsyncSession,
    request: CreateResearchRunRequest,
) -> ResearchRun:
    universe_cfg = load_universe()
    symbols = request.universe or list(universe_cfg["symbols"])
    lookback = request.lookback_days or int(universe_cfg.get("lookback_days", 252))
    process_followups = request.process_followups
    if process_followups is None:
        # MANUAL initiates a research run; it does not disable autonomous follow-up
        # execution. Drain prior-queue intake whenever autonomous mode is on.
        from app.config import get_settings

        process_followups = (
            True
            if get_settings().autonomous_followups_enabled
            else request.trigger == ResearchTrigger.SCHEDULED
        )

    run = ResearchRun(
        trigger=request.trigger.value,
        state=ResearchRunState.PENDING.value,
        metadata_={
            "universe": symbols,
            "lookback_days": lookback,
            "max_hypotheses": request.max_hypotheses,
            "benchmark": universe_cfg.get("benchmark", "SPY"),
            "process_followups": bool(process_followups),
        },
        counts=ResearchRunCounts().model_dump(),
        ranked_finding_ids=[],
        started_at=datetime.now(timezone.utc),
    )
    session.add(run)
    await session.flush()
    logger.info(
        "research_run_created",
        research_run_id=str(run.id),
        trigger=run.trigger,
        process_followups=bool(process_followups),
    )
    return run


async def execute_research_run(
    session: AsyncSession, run_id: UUID, *, checkpoint: bool = False
) -> ResearchRun:
    """Run the research graph for ``run_id``.

    With ``checkpoint`` each graph step is committed when it finishes, so a
    later failure (a dropped database connection, say) keeps earlier work.
    """
    run = await session.get(ResearchRun, run_id)
    if run is None:
        raise ValueError(f"Research run {run_id} not found")

    from app.services.followup.queue import release_orphaned_running_items

    # Follow-ups left RUNNING by a failed or abandoned run would otherwise
    # block similar follow-ups forever.
    released = await release_orphaned_running_items(session)
    if released:
        logger.info(
            "orphaned_followups_released",
            count=len(released),
            queue_item_ids=[str(r.id) for r in released],
        )

    meta = run.metadata_ or {}
    universe = meta.get("universe") or get_universe_symbols()
    lookback_days = int(meta.get("lookback_days", 252))
    max_hypotheses = int(meta.get("max_hypotheses", 5))
    process_followups = bool(meta.get("process_followups", False))

    final = await run_research_cycle(
        session,
        research_run_id=run.id,
        trigger=run.trigger,
        universe=universe,
        lookback_days=lookback_days,
        max_hypotheses=max_hypotheses,
        process_followups=process_followups,
        checkpoint=checkpoint,
    )

    # Refresh after graph updates
    await session.refresh(run)
    if final.get("counts"):
        run.counts = final["counts"]
    if final.get("ranked_finding_ids") is not None:
        run.ranked_finding_ids = final["ranked_finding_ids"]
    # Persist follow-up stats for brief reconstruction
    meta = dict(run.metadata_ or {})
    if final.get("followup_stats"):
        meta["followup_stats"] = final["followup_stats"]
    run.metadata_ = meta
    await session.flush()
    return run


async def list_research_runs(session: AsyncSession, limit: int = 50) -> list[ResearchRun]:
    result = await session.execute(
        select(ResearchRun).order_by(ResearchRun.started_at.desc()).limit(limit)
    )
    return list(result.scalars().all())


async def get_research_run(session: AsyncSession, run_id: UUID) -> ResearchRun | None:
    return await session.get(ResearchRun, run_id)


async def get_run_activities(session: AsyncSession, run_id: UUID) -> list[AgentActivity]:
    result = await session.execute(
        select(AgentActivity)
        .where(AgentActivity.research_run_id == run_id)
        .order_by(AgentActivity.started_at.asc())
    )
    return list(result.scalars().all())


def run_to_summary(run: ResearchRun) -> ResearchRunSummary:
    counts_raw = run.counts or {}
    counts_data: dict = {}
    for name, field in ResearchRunCounts.model_fields.items():
        if name in counts_raw:
            counts_data[name] = counts_raw[name]
        elif field.annotation is dict or (
            getattr(field.annotation, "__origin__", None) is dict
        ):
            counts_data[name] = {}
        else:
            # Optional dict[str, int] etc.
            ann = str(field.annotation)
            if "dict" in ann.lower():
                counts_data[name] = {}
            else:
                counts_data[name] = 0
    return ResearchRunSummary(
        research_run_id=run.id,
        trigger=ResearchTrigger(run.trigger),
        state=ResearchRunState(run.state),
        counts=ResearchRunCounts(**counts_data),
        ranked_finding_ids=[UUID(x) if isinstance(x, str) else x for x in (run.ranked_finding_ids or [])],
        started_at=run.started_at,
        completed_at=run.completed_at,
        error=run.error,
    )


def activity_to_event(activity: AgentActivity) -> AgentActivityEvent:
    return AgentActivityEvent(
        activity_id=activity.id,
        research_run_id=activity.research_run_id,
        agent_name=activity.agent_name,
        status=AgentActivityStatus(activity.status),
        started_at=activity.started_at,
        completed_at=activity.completed_at,
        input_summary=activity.input_summary or {},
        output_summary=activity.output_summary or {},
        error=activity.error,
        retry_count=activity.retry_count,
        decision=activity.decision,
    )
