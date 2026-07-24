"""Research runs API."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ResearchExport
from app.db.session import AsyncSessionLocal, get_db
from app.logging_config import get_logger
from app.schemas.agents import (
    ActivityListResponse,
    CreateResearchRunRequest,
    CreateResearchRunResponse,
    ResearchBrief,
    ResearchRunDetail,
)
from app.schemas.domain import ResearchRunState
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
@router.get("/{run_id}/export/csv")
async def download_research_run_csv_export(
    run_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> FileResponse:
    return await _download_export(db, run_id, export_type="CSV", media_type="text/csv")


@router.get("/{run_id}/export/pdf")
async def download_research_run_pdf_export(
    run_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> FileResponse:
    return await _download_export(
        db, run_id, export_type="PDF", media_type="application/pdf"
    )


async def _download_export(
    db: AsyncSession,
    run_id: UUID,
    *,
    export_type: str,
    media_type: str,
) -> FileResponse:
    run = await svc.get_research_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Research run not found")

    export = (
        await db.execute(
            select(ResearchExport)
            .where(
                ResearchExport.research_run_id == run_id,
                ResearchExport.export_type == export_type,
                ResearchExport.status == "SUCCEEDED",
            )
            .order_by(ResearchExport.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if export is None:
        raise HTTPException(
            status_code=404,
            detail=f"No {export_type} export found for this research run",
        )

    path = Path(export.file_path)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Export file missing on disk")

    return FileResponse(
        path=path,
        filename=export.file_name,
        media_type=media_type,
    )


@router.post("/{run_id}/export")
@router.post("/{run_id}/export/csv")
async def regenerate_research_run_csv_export(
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
        "export_type": export.export_type,
        "file_name": export.file_name,
        "file_path": export.file_path,
        "status": export.status,
        "error": export.error,
    }


@router.post("/{run_id}/export/pdf")
async def regenerate_research_run_pdf_export(
    run_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict:
    from app.services.exports.pdf_exporter import export_research_run_pdf

    run = await svc.get_research_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Research run not found")

    export = await export_research_run_pdf(db, run_id)
    await db.commit()
    return {
        "export_id": str(export.id),
        "research_run_id": str(run_id),
        "export_type": export.export_type,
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

    from app.services.brief import assemble_research_brief

    try:
        brief = await assemble_research_brief(db, run_id, persist_recommendations=True)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await db.commit()
    return brief
