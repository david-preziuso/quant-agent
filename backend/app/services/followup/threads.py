"""Research thread lifecycle helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import HypothesisRecord, ResearchQueueRecord, ResearchThreadRecord
from app.schemas.domain import (
    EvaluationStatus,
    ResearchThread,
    ResearchThreadStatus,
)


def thread_from_row(row: ResearchThreadRecord) -> ResearchThread:
    classification = None
    if row.latest_classification:
        try:
            classification = EvaluationStatus(row.latest_classification)
        except ValueError:
            classification = None
    return ResearchThread(
        research_thread_id=row.id,
        root_hypothesis_id=row.root_hypothesis_id,
        source_opportunity_id=row.source_opportunity_id,
        source_research_run_id=row.source_research_run_id,
        symbol=row.symbol,
        title=row.title,
        research_opportunity_score=row.research_opportunity_score,
        status=ResearchThreadStatus(row.status),
        current_generation=row.current_generation,
        experiment_count=row.experiment_count,
        latest_classification=classification,
        latest_learning=row.latest_learning,
        next_queued_title=row.next_queued_title,
        created_at=row.created_at,
        latest_activity_at=row.latest_activity_at,
    )


async def get_or_create_thread(
    session: AsyncSession,
    *,
    root_hypothesis_id: UUID,
    source_opportunity_id: UUID | None,
    source_research_run_id: UUID | None,
    symbol: str | None,
    title: str,
    research_opportunity_score: int | None,
) -> ResearchThreadRecord:
    existing = (
        await session.execute(
            select(ResearchThreadRecord).where(
                ResearchThreadRecord.root_hypothesis_id == root_hypothesis_id
            )
        )
    ).scalar_one_or_none()
    if existing:
        return existing
    row = ResearchThreadRecord(
        id=uuid4(),
        root_hypothesis_id=root_hypothesis_id,
        source_opportunity_id=source_opportunity_id,
        source_research_run_id=source_research_run_id,
        symbol=symbol,
        title=title or f"{symbol or 'Research'} thread",
        research_opportunity_score=research_opportunity_score,
        status=ResearchThreadStatus.ACTIVE.value,
        current_generation=0,
        experiment_count=1,
        latest_activity_at=datetime.now(timezone.utc),
    )
    session.add(row)
    await session.flush()
    return row


async def refresh_thread_stats(session: AsyncSession, thread_id: UUID) -> ResearchThreadRecord | None:
    row = await session.get(ResearchThreadRecord, thread_id)
    if row is None:
        return None
    hyps = (
        await session.execute(
            select(HypothesisRecord).where(
                HypothesisRecord.root_hypothesis_id == row.root_hypothesis_id
            )
        )
    ).scalars().all()
    row.experiment_count = max(1, len(hyps))
    if hyps:
        row.current_generation = max(int(h.research_generation or 0) for h in hyps)
        # Latest by generation then created_at
        latest = sorted(
            hyps,
            key=lambda h: (int(h.research_generation or 0), h.created_at or datetime.min.replace(tzinfo=timezone.utc)),
        )[-1]
        outcome = latest.pipeline_outcome or latest.status
        row.latest_classification = outcome

    queued = (
        await session.execute(
            select(ResearchQueueRecord)
            .where(
                ResearchQueueRecord.research_thread_id == thread_id,
                ResearchQueueRecord.status == "QUEUED",
            )
            .order_by(ResearchQueueRecord.queued_at.asc())
        )
    ).scalars().first()
    row.next_queued_title = None
    if queued:
        from app.db.models import ResearchRecommendation

        rec = await session.get(ResearchRecommendation, queued.recommendation_id)
        row.next_queued_title = rec.title if rec else "Queued follow-up"

    settings = get_settings()
    max_depth = settings.max_research_generation_depth
    if row.current_generation >= max_depth and queued is None:
        if row.latest_classification == EvaluationStatus.PROMISING.value:
            row.status = ResearchThreadStatus.PROMISING.value
        else:
            row.status = ResearchThreadStatus.EXHAUSTED.value
    elif row.latest_classification == EvaluationStatus.PROMISING.value:
        row.status = ResearchThreadStatus.PROMISING.value
    else:
        row.status = ResearchThreadStatus.ACTIVE.value

    row.latest_activity_at = datetime.now(timezone.utc)
    await session.flush()
    return row


async def list_threads(session: AsyncSession, *, limit: int = 50) -> list[ResearchThread]:
    rows = (
        await session.execute(
            select(ResearchThreadRecord)
            .order_by(ResearchThreadRecord.latest_activity_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    return [thread_from_row(r) for r in rows]


async def get_thread(session: AsyncSession, thread_id: UUID) -> ResearchThread | None:
    row = await session.get(ResearchThreadRecord, thread_id)
    return thread_from_row(row) if row else None
