"""Orchestrate follow-up selection after recommendations are persisted."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import (
    AgentActivity,
    EvaluationRecord,
    HypothesisRecord,
    ResearchOpportunityRecord,
    ResearchRecommendation,
)
from app.logging_config import get_logger
from app.schemas.domain import (
    AgentActivityStatus,
    EvaluationStatus,
    FollowUpDecision,
    OpportunityPriority,
    RecommendationStatus,
    RecommendedResearch,
)
from app.services.brief.recommendations import recommendation_from_row
from app.services.followup import queue as queue_svc
from app.services.followup.selection import select_followup
from app.services.followup.threads import get_or_create_thread, refresh_thread_stats

logger = get_logger(__name__)


async def _log_activity(
    session: AsyncSession,
    run_id: UUID,
    *,
    event: str,
    decision: str | None,
    input_summary: dict,
    output_summary: dict,
) -> None:
    now = datetime.now(timezone.utc)
    session.add(
        AgentActivity(
            id=uuid4(),
            research_run_id=run_id,
            agent_name="FollowUpSelectionAgent",
            status=AgentActivityStatus.SUCCEEDED.value,
            input_summary={"event": event, **input_summary},
            output_summary=output_summary,
            decision=decision,
            started_at=now,
            completed_at=now,
        )
    )


async def _is_duplicate_followup(
    session: AsyncSession,
    recommendation: ResearchRecommendation,
) -> tuple[bool, str | None]:
    text = f"{recommendation.title} {recommendation.research_question}".lower()
    others = (
        await session.execute(
            select(ResearchRecommendation).where(
                ResearchRecommendation.id != recommendation.id,
                ResearchRecommendation.status.in_(
                    [
                        RecommendationStatus.QUEUED.value,
                        RecommendationStatus.COMPLETED.value,
                        RecommendationStatus.PROPOSED.value,
                    ]
                ),
            )
        )
    ).scalars().all()
    tokens = {t for t in text.split() if len(t) > 3}
    if not tokens:
        return False, None
    for other in others:
        other_text = f"{other.title} {other.research_question}".lower()
        other_tokens = {t for t in other_text.split() if len(t) > 3}
        if not other_tokens:
            continue
        overlap = len(tokens & other_tokens) / max(1, len(tokens | other_tokens))
        if overlap >= 0.72 and other.source_hypothesis_id == recommendation.source_hypothesis_id:
            return True, (
                "DUPLICATE_FOLLOWUP_SKIPPED: similar to an existing recommendation "
                f"for the same parent hypothesis (overlap={overlap:.2f})."
            )
        if overlap >= 0.85 and other.status == RecommendationStatus.QUEUED.value:
            return True, (
                "DUPLICATE_FOLLOWUP_SKIPPED: already queued a substantially similar experiment."
            )
    return False, None


async def select_and_queue_followups(
    session: AsyncSession,
    research_run_id: UUID,
) -> dict:
    """Evaluate PROPOSED recommendations and queue/defer/dismiss for a future cycle."""
    settings = get_settings()
    rows = (
        await session.execute(
            select(ResearchRecommendation).where(
                ResearchRecommendation.research_run_id == research_run_id,
                ResearchRecommendation.status == RecommendationStatus.PROPOSED.value,
            )
        )
    ).scalars().all()

    queued = deferred = dismissed = 0
    queue_size = await queue_svc.count_queued(session)

    for rec in rows:
        parent_gen = 0
        parent_root = None
        parent_id = rec.source_hypothesis_id
        symbol = None
        opp_score = None
        validation_score = None

        if parent_id:
            parent = await session.get(HypothesisRecord, parent_id)
            if parent:
                parent_gen = int(parent.research_generation or 0)
                parent_root = parent.root_hypothesis_id or parent.id
                payload = parent.payload or {}
                universe = payload.get("asset_universe") or []
                symbol = universe[0] if universe else None
            ev = (
                await session.execute(
                    select(EvaluationRecord).where(EvaluationRecord.hypothesis_id == parent_id)
                )
            ).scalar_one_or_none()
            if ev:
                validation_score = ev.validation_score

        if rec.source_opportunity_id:
            opp = await session.get(ResearchOpportunityRecord, rec.source_opportunity_id)
            if opp:
                opp_score = opp.opportunity_score
                symbol = symbol or opp.symbol

        similar, similar_reason = await _is_duplicate_followup(session, rec)
        domain_rec: RecommendedResearch = recommendation_from_row(rec)
        result = select_followup(
            domain_rec,
            opportunity_score=opp_score,
            parent_generation=parent_gen,
            validation_score=validation_score,
            queue_size=queue_size,
            similar_to_existing=similar,
            similar_reason=similar_reason,
        )

        await _log_activity(
            session,
            research_run_id,
            event="FOLLOWUP_SELECTED",
            decision=result.decision.value,
            input_summary={
                "recommendation_id": str(rec.id),
                "title": rec.title,
                "priority": rec.priority,
                "opportunity_score": opp_score,
                "parent_generation": parent_gen,
            },
            output_summary={
                "decision": result.decision.value,
                "reason": result.reason,
                "priority": result.priority.value,
            },
        )

        if result.decision == FollowUpDecision.DISMISSED:
            rec.status = RecommendationStatus.DISMISSED.value
            rec.selection_decision = FollowUpDecision.DISMISSED.value
            rec.selection_reason = result.reason
            dismissed += 1
            if similar:
                await _log_activity(
                    session,
                    research_run_id,
                    event="DUPLICATE_FOLLOWUP_SKIPPED",
                    decision="DISMISSED",
                    input_summary={"recommendation_id": str(rec.id)},
                    output_summary={"reason": result.reason},
                )
            continue

        if result.decision == FollowUpDecision.DEFERRED:
            rec.status = RecommendationStatus.DEFERRED.value
            rec.selection_decision = FollowUpDecision.DEFERRED.value
            rec.selection_reason = result.reason
            rec.deferred_reason = (
                "MAX_RESEARCH_DEPTH_REACHED"
                if "MAX_RESEARCH_DEPTH" in result.reason
                else result.reason[:128]
            )
            deferred += 1
            event = (
                "MAX_DEPTH_REACHED"
                if "MAX_RESEARCH_DEPTH" in result.reason
                else "FOLLOWUP_DEFERRED"
            )
            await _log_activity(
                session,
                research_run_id,
                event=event,
                decision="DEFERRED",
                input_summary={"recommendation_id": str(rec.id)},
                output_summary={"reason": result.reason},
            )
            continue

        root_id = parent_root or parent_id
        thread = None
        if root_id:
            thread = await get_or_create_thread(
                session,
                root_hypothesis_id=root_id,
                source_opportunity_id=rec.source_opportunity_id,
                source_research_run_id=research_run_id,
                symbol=symbol,
                title=f"{symbol or 'Research'} — {rec.title[:80]}",
                research_opportunity_score=opp_score,
            )
            await refresh_thread_stats(session, thread.id)

        await queue_svc.enqueue_recommendation(
            session,
            recommendation=rec,
            selection_reason=result.reason,
            parent_hypothesis_id=parent_id,
            root_hypothesis_id=root_id,
            research_generation=parent_gen + 1,
            research_thread_id=thread.id if thread else None,
            priority=result.priority,
        )
        queue_size += 1
        queued += 1
        await _log_activity(
            session,
            research_run_id,
            event="FOLLOWUP_QUEUED",
            decision="QUEUED",
            input_summary={"recommendation_id": str(rec.id)},
            output_summary={"reason": result.reason, "priority": result.priority.value},
        )
        logger.info("followup_queued", recommendation_id=str(rec.id), reason=result.reason)

    await session.flush()
    return {
        "queued": queued,
        "deferred": deferred,
        "dismissed": dismissed,
        "considered": len(rows),
    }


async def manually_queue_recommendation(
    session: AsyncSession,
    recommendation_id: UUID,
) -> dict:
    """Human-approved queue of a PROPOSED/DEFERRED recommendation."""
    rec = await session.get(ResearchRecommendation, recommendation_id)
    if rec is None:
        raise ValueError("Recommendation not found")
    if rec.status == RecommendationStatus.QUEUED.value:
        return {"status": "already_queued", "recommendation_id": str(rec.id)}
    if rec.status in {RecommendationStatus.COMPLETED.value, RecommendationStatus.DISMISSED.value}:
        raise ValueError(f"Cannot queue recommendation in status {rec.status}")

    parent_gen = 0
    parent_root = None
    symbol = None
    opp_score = None
    if rec.source_hypothesis_id:
        parent = await session.get(HypothesisRecord, rec.source_hypothesis_id)
        if parent:
            parent_gen = int(parent.research_generation or 0)
            parent_root = parent.root_hypothesis_id or parent.id
            universe = (parent.payload or {}).get("asset_universe") or []
            symbol = universe[0] if universe else None
    if rec.source_opportunity_id:
        opp = await session.get(ResearchOpportunityRecord, rec.source_opportunity_id)
        if opp:
            opp_score = opp.opportunity_score
            symbol = symbol or opp.symbol

    root_id = parent_root or rec.source_hypothesis_id
    thread = None
    if root_id:
        thread = await get_or_create_thread(
            session,
            root_hypothesis_id=root_id,
            source_opportunity_id=rec.source_opportunity_id,
            source_research_run_id=rec.research_run_id,
            symbol=symbol,
            title=f"{symbol or 'Research'} — {rec.title[:80]}",
            research_opportunity_score=opp_score,
        )

    reason = "Manually queued by human operator."
    await queue_svc.enqueue_recommendation(
        session,
        recommendation=rec,
        selection_reason=reason,
        parent_hypothesis_id=rec.source_hypothesis_id,
        root_hypothesis_id=root_id,
        research_generation=parent_gen + 1,
        research_thread_id=thread.id if thread else None,
        priority=OpportunityPriority(rec.priority),
    )
    await _log_activity(
        session,
        rec.research_run_id,
        event="FOLLOWUP_QUEUED",
        decision="QUEUED",
        input_summary={"recommendation_id": str(rec.id), "manual": True},
        output_summary={"reason": reason},
    )
    return {"status": "queued", "recommendation_id": str(rec.id)}


async def dismiss_recommendation(session: AsyncSession, recommendation_id: UUID) -> dict:
    rec = await session.get(ResearchRecommendation, recommendation_id)
    if rec is None:
        raise ValueError("Recommendation not found")
    rec.status = RecommendationStatus.DISMISSED.value
    rec.selection_decision = FollowUpDecision.DISMISSED.value
    rec.selection_reason = "Dismissed by human operator."
    await session.flush()
    return {"status": "dismissed", "recommendation_id": str(rec.id)}
