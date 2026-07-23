"""Research runs API."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    EvaluationRecord,
    HypothesisRecord,
    ReportRecord,
    ResearchExport,
    ResearchOpportunityRecord,
)
from app.db.session import AsyncSessionLocal, get_db
from app.logging_config import get_logger
from app.schemas.agents import (
    ActivityListResponse,
    CreateResearchRunRequest,
    CreateResearchRunResponse,
    ResearchBrief,
    ResearchRunDetail,
)
from app.schemas.domain import (
    EvaluationStatus,
    HypothesisPipelineOutcome,
    ResearchOpportunity,
    ResearchReport,
    ResearchRunState,
)
from app.services import research_runs as svc
from app.services.exports.csv_exporter import export_research_run_csv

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


@router.get("/{run_id}/export")
async def download_research_run_export(
    run_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> FileResponse:
    run = await svc.get_research_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Research run not found")

    export = (
        await db.execute(
            select(ResearchExport)
            .where(
                ResearchExport.research_run_id == run_id,
                ResearchExport.export_type == "CSV",
                ResearchExport.status == "SUCCEEDED",
            )
            .order_by(ResearchExport.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if export is None:
        raise HTTPException(status_code=404, detail="No CSV export found for this research run")

    path = Path(export.file_path)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Export file missing on disk")

    return FileResponse(
        path=path,
        filename=export.file_name,
        media_type="text/csv",
    )


@router.post("/{run_id}/export")
async def regenerate_research_run_export(
    run_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict:
    run = await svc.get_research_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Research run not found")

    export = await export_research_run_csv(db, run_id)
    await db.commit()
    return {
        "export_id": str(export.id),
        "research_run_id": str(run_id),
        "file_name": export.file_name,
        "file_path": export.file_path,
        "status": export.status,
        "error": export.error,
    }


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
        f"{counts.needs_more_research} need more research, {counts.rejected} rejected, "
        f"{counts.insufficient_evidence} insufficient evidence"
    )

    opp_rows = (
        await db.execute(
            select(ResearchOpportunityRecord)
            .where(ResearchOpportunityRecord.research_run_id == run_id)
            .order_by(ResearchOpportunityRecord.opportunity_score.desc())
        )
    ).scalars().all()
    opportunities = [
        ResearchOpportunity.model_validate(r.payload) for r in opp_rows if r.payload
    ]

    what_found = [o.summary for o in opportunities[:5]]
    if not what_found and reports:
        what_found = [r.triggering_anomaly_summary for r in reports[:3]]

    hyp_rows = (
        await db.execute(
            select(HypothesisRecord).where(HypothesisRecord.research_run_id == run_id)
        )
    ).scalars().all()

    outcomes: dict[str, list] = {
        "promising": [],
        "needs_more": [],
        "rejected": [],
        "insufficient_evidence": [],
        "invalid_hypotheses": [],
        "stopped_before_backtest": [],
    }
    stopped = {
        HypothesisPipelineOutcome.SKIPPED_DUPLICATE.value,
        HypothesisPipelineOutcome.REJECTED_BEFORE_BACKTESTING.value,
        HypothesisPipelineOutcome.RESEARCH_PLANNING_FAILED.value,
        HypothesisPipelineOutcome.INSUFFICIENT_DATA.value,
        HypothesisPipelineOutcome.BACKTEST_FAILED.value,
    }
    for h in hyp_rows:
        entry = {
            "hypothesis_id": str(h.id),
            "title": h.title,
            "pipeline_outcome": h.pipeline_outcome,
            "pipeline_reason": h.pipeline_reason,
        }
        outcome = h.pipeline_outcome or h.status
        if outcome == HypothesisPipelineOutcome.PROMISING.value:
            outcomes["promising"].append(entry)
        elif outcome == HypothesisPipelineOutcome.NEEDS_MORE_RESEARCH.value:
            outcomes["needs_more"].append(entry)
        elif outcome == HypothesisPipelineOutcome.REJECTED.value:
            outcomes["rejected"].append(entry)
        elif outcome == HypothesisPipelineOutcome.INSUFFICIENT_EVIDENCE.value:
            outcomes["insufficient_evidence"].append(entry)
        elif outcome == HypothesisPipelineOutcome.INVALID_HYPOTHESIS.value:
            outcomes["invalid_hypotheses"].append(entry)
        elif outcome in stopped:
            outcomes["stopped_before_backtest"].append(entry)

    next_steps: list[str] = []
    seen_steps: set[str] = set()
    for report in reports:
        for step in report.recommended_next_steps or []:
            if step not in seen_steps:
                seen_steps.add(step)
                next_steps.append(step)
    if not next_steps and hyp_rows:
        eval_rows = (
            await db.execute(
                select(EvaluationRecord).where(
                    EvaluationRecord.hypothesis_id.in_([h.id for h in hyp_rows])
                )
            )
        ).scalars().all()
        for ev in eval_rows:
            payload = ev.payload or {}
            for step in payload.get("recommended_next_steps") or []:
                if step not in seen_steps:
                    seen_steps.add(step)
                    next_steps.append(step)

    investigated = [h.title for h in hyp_rows[:8]]
    stopped_why = [
        f"{e['title']}: {e.get('pipeline_reason') or e.get('pipeline_outcome')}"
        for key in (
            "invalid_hypotheses",
            "stopped_before_backtest",
            "rejected",
            "insufficient_evidence",
        )
        for e in outcomes.get(key, [])[:3]
    ]

    executive = (
        f"TODAY'S MARKET OBSERVATIONS: Analyzed {counts.assets_analyzed} assets; "
        f"detected {counts.anomalies_detected} anomalies forming "
        f"{counts.opportunities_identified} opportunities. "
        f"TOP RESEARCH OPPORTUNITIES: generated {counts.hypotheses_generated} hypotheses, "
        f"advanced {counts.hypotheses_advanced_to_backtesting} to backtesting. "
        f"RESEARCH OUTCOMES: {counts.promising} promising, "
        f"{counts.needs_more_research} need more research, {counts.rejected} rejected, "
        f"{counts.insufficient_evidence} insufficient evidence, "
        f"{counts.invalid_hypotheses} invalid, {counts.duplicates_skipped} duplicates skipped. "
        f"Investigated: {'; '.join(investigated) if investigated else 'none'}. "
        f"Stopped because: {'; '.join(stopped_why[:4]) if stopped_why else 'n/a'}."
    )

    return ResearchBrief(
        research_run_id=run_id,
        state=summary.state,
        headline=headline,
        counts=counts,
        promising_hypothesis_ids=promising_ids,
        reports=reports,
        executive_summary=executive,
        what_the_ai_found=what_found,
        research_outcomes=outcomes,
        recommended_next_research=next_steps,
        opportunities=opportunities,
        funnel=counts,
    )
