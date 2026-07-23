"""Hypotheses API."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import HypothesisRecord, ResearchRun
from app.db.session import get_db
from app.schemas.agents import HumanReviewRequest, HumanReviewResponse
from app.schemas.domain import EvaluationStatus, Hypothesis, HumanReviewAction

router = APIRouter(prefix="/hypotheses", tags=["hypotheses"])


@router.get("", response_model=list[Hypothesis])
async def list_hypotheses(
    run_id: UUID = Query(..., alias="runId"),
    db: AsyncSession = Depends(get_db),
) -> list[Hypothesis]:
    run = await db.get(ResearchRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Research run not found")
    rows = (
        await db.execute(
            select(HypothesisRecord)
            .where(HypothesisRecord.research_run_id == run_id)
            .order_by(HypothesisRecord.confidence.desc())
        )
    ).scalars().all()
    return [Hypothesis.model_validate(r.payload) for r in rows if r.payload]


@router.get("/{hypothesis_id}", response_model=Hypothesis)
async def get_hypothesis(
    hypothesis_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> Hypothesis:
    row = await db.get(HypothesisRecord, hypothesis_id)
    if row is None or not row.payload:
        raise HTTPException(status_code=404, detail="Hypothesis not found")
    return Hypothesis.model_validate(row.payload)


@router.post("/{hypothesis_id}/review", response_model=HumanReviewResponse)
async def review_hypothesis(
    hypothesis_id: UUID,
    request: HumanReviewRequest,
    db: AsyncSession = Depends(get_db),
) -> HumanReviewResponse:
    row = await db.get(HypothesisRecord, hypothesis_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Hypothesis not found")
    row.human_review = request.action.value
    row.human_review_notes = request.notes
    status_map = {
        HumanReviewAction.APPROVE: EvaluationStatus.PROMISING,
        HumanReviewAction.DISMISS: EvaluationStatus.REJECTED,
        HumanReviewAction.REQUEST_MORE_RESEARCH: EvaluationStatus.NEEDS_MORE_RESEARCH,
    }
    mapped = status_map[request.action]
    row.status = mapped.value
    await db.flush()
    return HumanReviewResponse(
        hypothesis_id=hypothesis_id,
        action=request.action,
        status=mapped,
        message=f"Human review recorded: {request.action.value}",
    )
