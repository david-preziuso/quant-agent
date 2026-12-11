"""Drain the research queue into child hypotheses for the current run."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import (
    AgentActivity,
    HypothesisRecord,
    ResearchOpportunityRecord,
    ResearchRecommendation,
)
from app.logging_config import get_logger
from app.schemas.domain import AgentActivityStatus, Hypothesis, ResearchType
from app.services.brief.recommendations import recommendation_from_row
from app.services.followup import queue as queue_svc
from app.services.followup.child_hypothesis import (
    NO_CHANGE_FROM_PARENT,
    build_child_hypothesis_from_recommendation,
    replays_parent,
)
from app.services.followup.threads import refresh_thread_stats
from app.services.hypothesis_validation import validate_hypothesis_consistency

logger = get_logger(__name__)


async def _log(
    session: AsyncSession,
    run_id: UUID,
    *,
    event: str,
    decision: str | None,
    input_summary: dict,
    output_summary: dict,
    status: str = AgentActivityStatus.SUCCEEDED.value,
) -> None:
    now = datetime.now(timezone.utc)
    session.add(
        AgentActivity(
            id=uuid4(),
            research_run_id=run_id,
            agent_name="FollowUpIntakeAgent",
            status=status,
            input_summary={"event": event, **input_summary},
            output_summary=output_summary,
            decision=decision,
            started_at=now,
            completed_at=now,
        )
    )


async def intake_followups_for_run(
    session: AsyncSession,
    *,
    research_run_id: UUID,
    process_followups: bool,
) -> dict[str, Any]:
    """
    Convert eligible QUEUED items into child hypotheses for this run.

    Returns hypotheses dumps and queue bookkeeping for graph state.
    Failed items are isolated (marked FAILED) and do not abort the run.
    """
    settings = get_settings()
    if not process_followups or not settings.autonomous_followups_enabled:
        return {
            "followup_hypotheses": [],
            "followup_queue_ids": [],
            "followups_started": 0,
            "followups_failed": 0,
            "followups_considered": 0,
        }

    limit = settings.max_followups_per_daily_run
    eligible = await queue_svc.list_eligible_queued(session, limit=limit)
    started = failed = 0
    hypotheses: list[dict[str, Any]] = []
    queue_ids: list[str] = []

    for row in eligible:
        try:
            rec = await session.get(ResearchRecommendation, row.recommendation_id)
            if rec is None or row.parent_hypothesis_id is None:
                await queue_svc.mark_failed(session, row, "Missing recommendation or parent")
                failed += 1
                continue
            parent_row = await session.get(HypothesisRecord, row.parent_hypothesis_id)
            if parent_row is None or not parent_row.payload:
                await queue_svc.mark_failed(session, row, "Parent hypothesis missing")
                failed += 1
                continue
            parent = Hypothesis.model_validate(parent_row.payload)
            if int(parent.research_generation or 0) + 1 > settings.max_research_generation_depth:
                row.status = "DEFERRED"
                rec.status = "DEFERRED"
                rec.deferred_reason = "MAX_RESEARCH_DEPTH_REACHED"
                rec.selection_reason = "MAX_RESEARCH_DEPTH_REACHED"
                await session.flush()
                await _log(
                    session,
                    research_run_id,
                    event="MAX_DEPTH_REACHED",
                    decision="DEFERRED",
                    input_summary={"queue_item_id": str(row.id)},
                    output_summary={"reason": "MAX_RESEARCH_DEPTH_REACHED"},
                )
                continue

            domain_rec = recommendation_from_row(rec)
            from app.services.universe import get_universe_symbols

            child = build_child_hypothesis_from_recommendation(
                recommendation=domain_rec,
                parent=parent,
                universe_symbols=get_universe_symbols(),
            )

            if replays_parent(child, parent):
                row.status = "DEFERRED"
                rec.status = "DEFERRED"
                rec.deferred_reason = NO_CHANGE_FROM_PARENT
                await session.flush()
                await _log(
                    session,
                    research_run_id,
                    event="FOLLOWUP_SKIPPED",
                    decision="DEFERRED",
                    input_summary={"queue_item_id": str(row.id)},
                    output_summary={"reason": NO_CHANGE_FROM_PARENT, "title": child.title},
                )
                logger.info(
                    "followup_skipped_replays_parent",
                    queue_item_id=str(row.id),
                    parent_hypothesis_id=str(parent.hypothesis_id),
                    title=child.title,
                )
                continue

            opportunity = None
            if child.source_opportunity_id:
                opp_row = await session.get(
                    ResearchOpportunityRecord, child.source_opportunity_id
                )
                if opp_row and opp_row.payload:
                    from app.schemas.domain import ResearchOpportunity

                    opportunity = ResearchOpportunity.model_validate(opp_row.payload)

            ok, failures = validate_hypothesis_consistency(child, opportunity=opportunity)
            if not ok:
                await queue_svc.mark_failed(
                    session,
                    row,
                    "Consistency validation failed: " + "; ".join(failures[:5]),
                )
                await _log(
                    session,
                    research_run_id,
                    event="FOLLOWUP_FAILED",
                    decision="FAILED",
                    input_summary={"queue_item_id": str(row.id)},
                    output_summary={"failures": failures[:5]},
                    status=AgentActivityStatus.FAILED.value,
                )
                failed += 1
                continue

            # Persist child hypothesis into this run
            payload = child.model_dump(mode="json")
            payload["research_type"] = ResearchType.FOLLOW_UP.value
            payload["queue_item_id"] = str(row.id)
            payload["recommendation_id"] = str(rec.id)
            payload["selection_reason"] = row.selection_reason or ""
            if row.research_thread_id:
                payload["research_thread_id"] = str(row.research_thread_id)

            session.add(
                HypothesisRecord(
                    id=child.hypothesis_id,
                    research_run_id=research_run_id,
                    title=child.title,
                    status="GENERATED",
                    confidence=child.confidence,
                    payload=payload,
                    pipeline_outcome="GENERATED",
                    opportunity_id=child.source_opportunity_id,
                    parent_hypothesis_id=child.parent_hypothesis_id,
                    root_hypothesis_id=child.root_hypothesis_id,
                    research_generation=child.research_generation,
                )
            )
            await queue_svc.mark_running(
                session,
                row,
                executing_run_id=research_run_id,
                child_hypothesis_id=child.hypothesis_id,
            )
            if row.research_thread_id:
                await refresh_thread_stats(session, row.research_thread_id)

            hypotheses.append(payload)
            queue_ids.append(str(row.id))
            started += 1
            await _log(
                session,
                research_run_id,
                event="FOLLOWUP_STARTED",
                decision="RUNNING",
                input_summary={
                    "queue_item_id": str(row.id),
                    "recommendation_id": str(rec.id),
                    "selection_reason": row.selection_reason,
                },
                output_summary={
                    "child_hypothesis_id": str(child.hypothesis_id),
                    "research_generation": child.research_generation,
                    "title": child.title,
                },
            )
            logger.info(
                "followup_started",
                queue_item_id=str(row.id),
                child_hypothesis_id=str(child.hypothesis_id),
                generation=child.research_generation,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("followup_intake_item_failed", queue_item_id=str(row.id))
            try:
                await queue_svc.mark_failed(session, row, str(exc))
            except Exception:  # noqa: BLE001
                pass
            failed += 1

    await session.flush()
    return {
        "followup_hypotheses": hypotheses,
        "followup_queue_ids": queue_ids,
        "followups_started": started,
        "followups_failed": failed,
        "followups_considered": len(eligible),
    }
