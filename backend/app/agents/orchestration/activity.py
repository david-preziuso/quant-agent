"""Activity logging helpers for agent observability."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AgentActivity, ResearchRun
from app.schemas.domain import AgentActivityStatus, ResearchRunState


async def update_run_state(
    session: AsyncSession,
    research_run_id: UUID,
    state: ResearchRunState,
    *,
    counts: dict[str, Any] | None = None,
    ranked_finding_ids: list[str] | None = None,
    error: str | None = None,
    completed: bool = False,
) -> None:
    run = await session.get(ResearchRun, research_run_id)
    if run is None:
        return
    run.state = state.value
    if counts is not None:
        run.counts = counts
    if ranked_finding_ids is not None:
        run.ranked_finding_ids = ranked_finding_ids
    if error is not None:
        run.error = error
    if completed:
        run.completed_at = datetime.now(timezone.utc)
    await session.flush()


async def start_activity(
    session: AsyncSession,
    research_run_id: UUID,
    agent_name: str,
    input_summary: dict[str, Any] | None = None,
    retry_count: int = 0,
) -> AgentActivity:
    activity = AgentActivity(
        research_run_id=research_run_id,
        agent_name=agent_name,
        status=AgentActivityStatus.STARTED.value,
        input_summary=input_summary or {},
        output_summary={},
        retry_count=retry_count,
        started_at=datetime.now(timezone.utc),
    )
    session.add(activity)
    await session.flush()
    return activity


async def complete_activity(
    session: AsyncSession,
    activity: AgentActivity,
    *,
    status: AgentActivityStatus,
    output_summary: dict[str, Any] | None = None,
    error: str | None = None,
    decision: str | None = None,
) -> None:
    activity.status = status.value
    activity.output_summary = output_summary or {}
    activity.error = error
    activity.decision = decision
    activity.completed_at = datetime.now(timezone.utc)
    await session.flush()
