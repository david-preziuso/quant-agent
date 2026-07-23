"""Hypotheses API."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import (
    AgentActivity,
    AnomalyRecord,
    HypothesisRecord,
    ResearchOpportunityRecord,
    ResearchRun,
)
from app.db.session import get_db
from app.schemas.agents import (
    HypothesisArtifactListResponse,
    HumanReviewRequest,
    HumanReviewResponse,
)
from app.schemas.domain import (
    BacktestResult,
    EvaluationResult,
    EvaluationStatus,
    Hypothesis,
    HypothesisArtifact,
    HumanReviewAction,
    MarketAnomaly,
    PipelineStageEvent,
    ResearchOpportunity,
    ResearchPlan,
)

router = APIRouter(prefix="/hypotheses", tags=["hypotheses"])


def _rebuild_pipeline_stages(
    activities: list[AgentActivity],
    outcome: str | None,
    reason: str | None,
) -> list[PipelineStageEvent]:
    """Rebuild pipeline timeline from agent activities + final outcome."""
    stages: list[PipelineStageEvent] = []
    for act in activities:
        stages.append(
            PipelineStageEvent(
                stage=act.agent_name,
                status=act.status,
                agent_name=act.agent_name,
                timestamp=act.completed_at or act.started_at,
                summary=act.decision or "",
                reason=act.error,
            )
        )
    if outcome:
        stages.append(
            PipelineStageEvent(
                stage="pipeline_outcome",
                status=outcome,
                agent_name="Orchestrator",
                timestamp=datetime.now(timezone.utc),
                summary=outcome,
                reason=reason,
            )
        )
    return stages


async def _build_artifact(
    db: AsyncSession,
    row: HypothesisRecord,
    *,
    activities: list[AgentActivity] | None = None,
) -> HypothesisArtifact:
    hypothesis = Hypothesis.model_validate(row.payload) if row.payload else None
    if hypothesis is None:
        raise HTTPException(status_code=404, detail="Hypothesis payload missing")

    opportunity: ResearchOpportunity | None = None
    if row.opportunity_id:
        opp_row = await db.get(ResearchOpportunityRecord, row.opportunity_id)
        if opp_row and opp_row.payload:
            opportunity = ResearchOpportunity.model_validate(opp_row.payload)
    elif hypothesis.source_opportunity_id:
        opp_row = await db.get(ResearchOpportunityRecord, hypothesis.source_opportunity_id)
        if opp_row and opp_row.payload:
            opportunity = ResearchOpportunity.model_validate(opp_row.payload)

    anomalies: list[MarketAnomaly] = []
    source_ids = {str(x) for x in hypothesis.source_anomalies}
    if source_ids:
        anomaly_rows = (
            await db.execute(
                select(AnomalyRecord).where(
                    AnomalyRecord.research_run_id == row.research_run_id
                )
            )
        ).scalars().all()
        for a in anomaly_rows:
            if str(a.id) in source_ids and a.payload:
                anomalies.append(MarketAnomaly.model_validate(a.payload))

    plan = None
    if row.plan and row.plan.payload:
        plan = ResearchPlan.model_validate(row.plan.payload)

    backtest_result = None
    if row.backtest_result:
        bt = row.backtest_result
        backtest_result = BacktestResult.model_validate(
            {
                "result_id": str(bt.id),
                "plan_id": str(bt.plan_id) if bt.plan_id else (str(plan.plan_id) if plan else str(bt.id)),
                "hypothesis_id": str(row.id),
                "config_snapshot": bt.config_snapshot or {},
                "metrics": bt.metrics,
                "trades": bt.trades or [],
                "equity_curve": bt.equity_curve or [],
            }
        )

    evaluation = None
    if row.evaluation and row.evaluation.payload:
        evaluation = EvaluationResult.model_validate(row.evaluation.payload)

    report_id = row.report.id if row.report else None

    if activities is None:
        activities = list(
            (
                await db.execute(
                    select(AgentActivity)
                    .where(AgentActivity.research_run_id == row.research_run_id)
                    .order_by(AgentActivity.started_at.asc())
                )
            ).scalars().all()
        )

    outcome = None
    if row.pipeline_outcome:
        from app.schemas.domain import HypothesisPipelineOutcome

        try:
            outcome = HypothesisPipelineOutcome(row.pipeline_outcome)
        except ValueError:
            outcome = None

    return HypothesisArtifact(
        hypothesis=hypothesis,
        pipeline_outcome=outcome,
        pipeline_reason=row.pipeline_reason,
        pipeline_stages=_rebuild_pipeline_stages(
            activities, row.pipeline_outcome, row.pipeline_reason
        ),
        opportunity=opportunity,
        anomalies=anomalies,
        plan=plan,
        backtest_result=backtest_result,
        evaluation=evaluation,
        report_id=report_id,
    )


@router.get("", response_model=HypothesisArtifactListResponse)
async def list_hypotheses(
    run_id: UUID = Query(..., alias="runId"),
    db: AsyncSession = Depends(get_db),
) -> HypothesisArtifactListResponse:
    run = await db.get(ResearchRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Research run not found")
    rows = (
        await db.execute(
            select(HypothesisRecord)
            .where(HypothesisRecord.research_run_id == run_id)
            .options(
                selectinload(HypothesisRecord.plan),
                selectinload(HypothesisRecord.backtest_result),
                selectinload(HypothesisRecord.evaluation),
                selectinload(HypothesisRecord.report),
            )
            .order_by(HypothesisRecord.confidence.desc())
        )
    ).scalars().all()
    activities = list(
        (
            await db.execute(
                select(AgentActivity)
                .where(AgentActivity.research_run_id == run_id)
                .order_by(AgentActivity.started_at.asc())
            )
        ).scalars().all()
    )
    artifacts = [await _build_artifact(db, r, activities=activities) for r in rows]
    return HypothesisArtifactListResponse(research_run_id=run_id, artifacts=artifacts)


@router.get("/{hypothesis_id}", response_model=Hypothesis)
async def get_hypothesis(
    hypothesis_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> Hypothesis:
    row = await db.get(HypothesisRecord, hypothesis_id)
    if row is None or not row.payload:
        raise HTTPException(status_code=404, detail="Hypothesis not found")
    return Hypothesis.model_validate(row.payload)


@router.get("/{hypothesis_id}/artifact", response_model=HypothesisArtifact)
async def get_hypothesis_artifact(
    hypothesis_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> HypothesisArtifact:
    row = (
        await db.execute(
            select(HypothesisRecord)
            .where(HypothesisRecord.id == hypothesis_id)
            .options(
                selectinload(HypothesisRecord.plan),
                selectinload(HypothesisRecord.backtest_result),
                selectinload(HypothesisRecord.evaluation),
                selectinload(HypothesisRecord.report),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Hypothesis not found")
    return await _build_artifact(db, row)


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
    row.pipeline_outcome = mapped.value
    await db.flush()
    return HumanReviewResponse(
        hypothesis_id=hypothesis_id,
        action=request.action,
        status=mapped,
        message=f"Human review recorded: {request.action.value}",
    )
