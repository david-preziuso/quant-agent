"""Research queue and recommendations oversight APIs."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.schemas.domain import ResearchQueueItem, ResearchThread
from app.services.followup import (
    dismiss_recommendation,
    manually_queue_recommendation,
)
from app.services.followup import queue as queue_svc
from app.services.followup import threads as thread_svc

router = APIRouter(tags=["research-queue"])


@router.get("/research-queue", response_model=list[ResearchQueueItem])
async def list_research_queue(
    status: str | None = None,
    limit: int = 100,
    db: AsyncSession = Depends(get_db),
) -> list[ResearchQueueItem]:
    return await queue_svc.list_queue(db, status=status, limit=min(limit, 200))


@router.get("/research-queue/{queue_id}", response_model=ResearchQueueItem)
async def get_research_queue_item(
    queue_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> ResearchQueueItem:
    item = await queue_svc.get_queue_item(db, queue_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Queue item not found")
    return item


@router.post("/research-queue/{queue_id}/cancel", response_model=ResearchQueueItem)
async def cancel_research_queue_item(
    queue_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> ResearchQueueItem:
    item = await queue_svc.cancel_queue_item(db, queue_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Queue item not found")
    await db.commit()
    return item


@router.post("/recommendations/{recommendation_id}/queue")
async def queue_recommendation(
    recommendation_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict:
    try:
        result = await manually_queue_recommendation(db, recommendation_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    return result


@router.post("/recommendations/{recommendation_id}/dismiss")
async def dismiss_recommendation_endpoint(
    recommendation_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict:
    try:
        result = await dismiss_recommendation(db, recommendation_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    return result


@router.get("/research-threads", response_model=list[ResearchThread])
async def list_research_threads(
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
) -> list[ResearchThread]:
    return await thread_svc.list_threads(db, limit=min(limit, 100))


@router.get("/research-threads/{thread_id}", response_model=ResearchThread)
async def get_research_thread(
    thread_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> ResearchThread:
    thread = await thread_svc.get_thread(db, thread_id)
    if thread is None:
        raise HTTPException(status_code=404, detail="Research thread not found")
    return thread
