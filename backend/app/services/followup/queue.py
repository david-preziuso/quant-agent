"""Persistent research follow-up queue."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ResearchQueueRecord, ResearchRecommendation
from app.schemas.domain import (
    OpportunityPriority,
    QueueItemStatus,
    RecommendationStatus,
    ResearchQueueItem,
)


def queue_item_from_row(row: ResearchQueueRecord) -> ResearchQueueItem:
    return ResearchQueueItem(
        queue_item_id=row.id,
        recommendation_id=row.recommendation_id,
        source_research_run_id=row.source_research_run_id,
        executing_research_run_id=row.executing_research_run_id,
        source_opportunity_id=row.source_opportunity_id,
        parent_hypothesis_id=row.parent_hypothesis_id,
        root_hypothesis_id=row.root_hypothesis_id,
        research_thread_id=row.research_thread_id,
        research_generation=row.research_generation,
        priority=OpportunityPriority(row.priority),
        status=QueueItemStatus(row.status),
        selection_reason=row.selection_reason or "",
        queued_at=row.queued_at,
        started_at=row.started_at,
        completed_at=row.completed_at,
        child_hypothesis_id=row.child_hypothesis_id,
        error=row.error,
    )


async def count_queued(session: AsyncSession) -> int:
    result = await session.execute(
        select(func.count())
        .select_from(ResearchQueueRecord)
        .where(ResearchQueueRecord.status == QueueItemStatus.QUEUED.value)
    )
    return int(result.scalar_one() or 0)


async def list_queue(
    session: AsyncSession,
    *,
    status: str | None = None,
    limit: int = 100,
) -> list[ResearchQueueItem]:
    stmt = select(ResearchQueueRecord).order_by(
        ResearchQueueRecord.queued_at.desc()
    ).limit(limit)
    if status:
        stmt = select(ResearchQueueRecord).where(
            ResearchQueueRecord.status == status
        ).order_by(ResearchQueueRecord.queued_at.desc()).limit(limit)
    rows = (await session.execute(stmt)).scalars().all()
    return [queue_item_from_row(r) for r in rows]


async def get_queue_item(session: AsyncSession, queue_id: UUID) -> ResearchQueueItem | None:
    row = await session.get(ResearchQueueRecord, queue_id)
    return queue_item_from_row(row) if row else None


_PRIORITY_ORDER = {
    OpportunityPriority.HIGH.value: 0,
    OpportunityPriority.MEDIUM.value: 1,
    OpportunityPriority.LOW.value: 2,
}


async def list_eligible_queued(
    session: AsyncSession,
    *,
    limit: int,
) -> list[ResearchQueueRecord]:
    rows = (
        await session.execute(
            select(ResearchQueueRecord).where(
                ResearchQueueRecord.status == QueueItemStatus.QUEUED.value
            )
        )
    ).scalars().all()
    ranked = sorted(
        rows,
        key=lambda r: (
            _PRIORITY_ORDER.get(r.priority, 9),
            r.queued_at or datetime.min.replace(tzinfo=timezone.utc),
        ),
    )
    return ranked[:limit]


async def enqueue_recommendation(
    session: AsyncSession,
    *,
    recommendation: ResearchRecommendation,
    selection_reason: str,
    parent_hypothesis_id: UUID | None,
    root_hypothesis_id: UUID | None,
    research_generation: int,
    research_thread_id: UUID | None,
    priority: OpportunityPriority,
) -> ResearchQueueRecord:
    row = ResearchQueueRecord(
        id=uuid4(),
        recommendation_id=recommendation.id,
        source_research_run_id=recommendation.research_run_id,
        source_opportunity_id=recommendation.source_opportunity_id,
        parent_hypothesis_id=parent_hypothesis_id,
        root_hypothesis_id=root_hypothesis_id,
        research_thread_id=research_thread_id,
        research_generation=research_generation,
        priority=priority.value,
        status=QueueItemStatus.QUEUED.value,
        selection_reason=selection_reason,
        queued_at=datetime.now(timezone.utc),
        payload={},
    )
    session.add(row)
    recommendation.status = RecommendationStatus.QUEUED.value
    recommendation.selection_decision = "QUEUED"
    recommendation.selection_reason = selection_reason
    recommendation.research_thread_id = research_thread_id
    await session.flush()
    return row


async def cancel_queue_item(session: AsyncSession, queue_id: UUID) -> ResearchQueueItem | None:
    row = await session.get(ResearchQueueRecord, queue_id)
    if row is None:
        return None
    if row.status not in {QueueItemStatus.QUEUED.value, QueueItemStatus.DEFERRED.value}:
        return queue_item_from_row(row)
    row.status = QueueItemStatus.CANCELLED.value
    row.completed_at = datetime.now(timezone.utc)
    rec = await session.get(ResearchRecommendation, row.recommendation_id)
    if rec and rec.status == RecommendationStatus.QUEUED.value:
        rec.status = RecommendationStatus.DISMISSED.value
        rec.selection_decision = "DISMISSED"
        rec.selection_reason = "Cancelled by user from research queue."
    await session.flush()
    return queue_item_from_row(row)


async def mark_running(
    session: AsyncSession,
    row: ResearchQueueRecord,
    *,
    executing_run_id: UUID,
    child_hypothesis_id: UUID,
) -> None:
    row.status = QueueItemStatus.RUNNING.value
    row.started_at = datetime.now(timezone.utc)
    row.executing_research_run_id = executing_run_id
    row.child_hypothesis_id = child_hypothesis_id
    rec = await session.get(ResearchRecommendation, row.recommendation_id)
    if rec:
        rec.child_hypothesis_id = child_hypothesis_id
    await session.flush()


async def mark_completed(session: AsyncSession, row: ResearchQueueRecord) -> None:
    row.status = QueueItemStatus.COMPLETED.value
    row.completed_at = datetime.now(timezone.utc)
    rec = await session.get(ResearchRecommendation, row.recommendation_id)
    if rec:
        rec.status = RecommendationStatus.COMPLETED.value
    await session.flush()


async def mark_failed(session: AsyncSession, row: ResearchQueueRecord, error: str) -> None:
    row.status = QueueItemStatus.FAILED.value
    row.completed_at = datetime.now(timezone.utc)
    row.error = error[:2000]
    await session.flush()
