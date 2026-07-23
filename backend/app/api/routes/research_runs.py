"""Research runs API."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ReportRecord
from app.db.session import AsyncSessionLocal, get_db
from app.logging_config import get_logger
from app.schemas.agents import (
    ActivityListResponse,
    CreateResearchRunRequest,
    CreateResearchRunResponse,
    ResearchBrief,
    ResearchRunDetail,
)
from app.schemas.domain import EvaluationStatus, ResearchReport, ResearchRunState
from app.services import research_runs as svc

logger = get_logger(__name__)
router = APIRouter(prefix="/research-runs", tags=["research-runs"])


async def _execute_in_background(run_id: UUID) -> None:
    async with AsyncSessionLocal() as session:
        try:
            await svc.execute_research_run(session, run_id)
            await session.commit()
        except Exception:
            await session.rollback()
            logger.exception("background_research_run_failed", research_run_id=str(run_id))
            raise


@router.post("", response_model=CreateResearchRunResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_research_run(
    request: CreateResearchRunRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> CreateResearchRunResponse:
    run = await svc.create_research_run(db, request)
    await db.commit()
    background_tasks.add_task(_execute_in_background, run.id)
    return CreateResearchRunResponse(
        research_run_id=run.id,
        state=ResearchRunState(run.state),
        message="Research run accepted and queued",
    )


@router.get("", response_model=list[ResearchRunDetail])
async def list_research_runs(
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
) -> list[ResearchRunDetail]:
    runs = await svc.list_research_runs(db, limit=min(limit, 200))
    return [
        ResearchRunDetail(
            **svc.run_to_summary(run).model_dump(),
            metadata=run.metadata_ or {},
        )
        for run in runs
    ]


@router.get("/{run_id}", response_model=ResearchRunDetail)
async def get_research_run(
    run_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> ResearchRunDetail:
    run = await svc.get_research_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Research run not found")
    return ResearchRunDetail(
        **svc.run_to_summary(run).model_dump(),
        metadata=run.metadata_ or {},
    )


@router.get("/{run_id}/activity", response_model=ActivityListResponse)
async def get_research_run_activity(
    run_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> ActivityListResponse:
    run = await svc.get_research_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Research run not found")
    activities = await svc.get_run_activities(db, run_id)
    return ActivityListResponse(
        research_run_id=run_id,
        activities=[svc.activity_to_event(a) for a in activities],
    )


@router.get("/{run_id}/brief", response_model=ResearchBrief)
async def get_research_run_brief(
    run_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> ResearchBrief:
    run = await svc.get_research_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Research run not found")

    rows = (
        await db.execute(
            select(ReportRecord)
            .where(ReportRecord.research_run_id == run_id)
            .order_by(ReportRecord.created_at.desc())
        )
    ).scalars().all()
    reports = [ResearchReport.model_validate(r.payload) for r in rows if r.payload]
    promising_ids = [
        r.hypothesis_id for r in reports if r.status == EvaluationStatus.PROMISING
    ]
    summary = svc.run_to_summary(run)
    counts = summary.counts
    headline = (
        f"Research run {str(run_id)[:8]}… — {counts.promising} promising, "
        f"{counts.needs_more_research} need more research, {counts.rejected} rejected"
    )
    return ResearchBrief(
        research_run_id=run_id,
        state=summary.state,
        headline=headline,
        counts=counts,
        promising_hypothesis_ids=promising_ids,
        reports=reports,
    )
