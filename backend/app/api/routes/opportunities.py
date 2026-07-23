"""Research opportunities API."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ResearchOpportunityRecord, ResearchRun
from app.db.session import get_db
from app.schemas.agents import OpportunityListResponse
from app.schemas.domain import ResearchOpportunity

router = APIRouter(prefix="/opportunities", tags=["opportunities"])


@router.get("", response_model=OpportunityListResponse)
async def list_opportunities(
    run_id: UUID = Query(..., alias="runId"),
    db: AsyncSession = Depends(get_db),
) -> OpportunityListResponse:
    run = await db.get(ResearchRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Research run not found")
    rows = (
        await db.execute(
            select(ResearchOpportunityRecord)
            .where(ResearchOpportunityRecord.research_run_id == run_id)
            .order_by(ResearchOpportunityRecord.opportunity_score.desc())
        )
    ).scalars().all()
    opportunities = [
        ResearchOpportunity.model_validate(r.payload) for r in rows if r.payload
    ]
    return OpportunityListResponse(research_run_id=run_id, opportunities=opportunities)
