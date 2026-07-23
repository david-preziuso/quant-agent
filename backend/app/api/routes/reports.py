"""Reports API."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ReportRecord
from app.db.session import get_db
from app.schemas.domain import ResearchReport

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("/{report_id}", response_model=ResearchReport)
async def get_report(
    report_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> ResearchReport:
    row = await db.get(ReportRecord, report_id)
    if row is None or not row.payload:
        raise HTTPException(status_code=404, detail="Report not found")
    return ResearchReport.model_validate(row.payload)
