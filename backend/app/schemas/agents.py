"""Agent request/response contracts."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.domain import (
    AgentActivityEvent,
    AutonomousResearchSummary,
    BacktestResult,
    BriefOpportunity,
    EvaluationResult,
    EvaluationStatus,
    Hypothesis,
    HypothesisArtifact,
    HumanReviewAction,
    MarketAnomaly,
    MarketObservation,
    MemoryAction,
    RecommendedResearch,
    ResearchLearning,
    ResearchLearningLoop,
    ResearchOpportunity,
    ResearchPlan,
    ResearchReport,
    ResearchRunCounts,
    ResearchRunState,
    ResearchRunSummary,
    ResearchTrigger,
    WhatHappensNext,
)


# ---------------------------------------------------------------------------
# Market Monitoring
# ---------------------------------------------------------------------------


class MonitoringRequest(BaseModel):
    universe: list[str]
    as_of: date | None = None
    lookback_days: int = Field(default=60, ge=5, le=756)


class MonitoringResult(BaseModel):
    anomalies: list[MarketAnomaly]
    opportunities: list[ResearchOpportunity] = Field(default_factory=list)
    assets_analyzed: int


# ---------------------------------------------------------------------------
# Hypothesis Generation
# ---------------------------------------------------------------------------


class HypothesisRequest(BaseModel):
    anomalies: list[MarketAnomaly]
    opportunities: list[ResearchOpportunity] = Field(default_factory=list)
    max_hypotheses: int = Field(default=5, ge=1, le=20)
    # Deterministic Research Memory saturation by hypothesis family
    family_saturation: dict[str, dict[str, Any]] = Field(default_factory=dict)


class HypothesisBatch(BaseModel):
    hypotheses: list[Hypothesis]


# ---------------------------------------------------------------------------
# Research Memory
# ---------------------------------------------------------------------------


class SimilarityQuery(BaseModel):
    hypothesis: Hypothesis
    similarity_threshold: float = Field(default=0.85, ge=0, le=1)


class MemoryDecision(BaseModel):
    hypothesis_id: UUID
    action: MemoryAction
    similar_hypothesis_ids: list[UUID] = Field(default_factory=list)
    similar_run_ids: list[UUID] = Field(default_factory=list)
    reason: str
    modified_hypothesis: Hypothesis | None = None
    similarity_score: float | None = None
    previous_classification: str | None = None
    previous_validation_score: int | None = None
    previous_report_id: UUID | None = None
    previous_run_date: date | None = None
    # Prior experiment evidence used for follow-up decisions
    previous_hypothesis_id: UUID | None = None
    previous_title: str | None = None
    previous_n_trades: int | None = None
    previous_metrics: dict[str, float] = Field(default_factory=dict)
    previous_risk_flags: list[str] = Field(default_factory=list)
    previous_weaknesses: list[str] = Field(default_factory=list)
    follow_up_kind: str | None = None
    follow_up_title: str | None = None
    follow_up_research_question: str | None = None
    follow_up_proposed_change: str | None = None
    follow_up_rationale: str | None = None
    unresolved_reason: str | None = None
    disposition: str | None = None
    lineage: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Research Planning
# ---------------------------------------------------------------------------


def _default_lookback_years() -> int:
    from app.config import get_settings

    return get_settings().backtest_lookback_years


class PlanningRequest(BaseModel):
    hypothesis: Hypothesis
    default_lookback_years: int = Field(
        default_factory=lambda: _default_lookback_years(), ge=1, le=30
    )
    experiment_spec: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Backtesting — input is ResearchPlan directly
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Critic
# ---------------------------------------------------------------------------


class CriticRequest(BaseModel):
    hypothesis: Hypothesis
    plan: ResearchPlan
    result: BacktestResult


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


class ReportRequest(BaseModel):
    research_run_id: UUID
    hypothesis: Hypothesis
    anomalies: list[MarketAnomaly]
    plan: ResearchPlan
    result: BacktestResult
    evaluation: EvaluationResult


# ---------------------------------------------------------------------------
# API — Research Runs
# ---------------------------------------------------------------------------


class CreateResearchRunRequest(BaseModel):
    trigger: ResearchTrigger = ResearchTrigger.MANUAL
    universe: list[str] | None = None
    lookback_days: int | None = Field(default=None, ge=5, le=756)
    max_hypotheses: int = Field(default=5, ge=1, le=20)
    process_followups: bool | None = Field(
        default=None,
        description=(
            "When true, drain eligible queued follow-ups at the start of this run. "
            "Defaults to true when AUTONOMOUS_FOLLOWUPS_ENABLED is set (including MANUAL runs); "
            "otherwise true only for SCHEDULED runs."
        ),
    )


class CreateResearchRunResponse(BaseModel):
    research_run_id: UUID
    state: ResearchRunState
    message: str = "Research run accepted"


class ResearchRunDetail(ResearchRunSummary):
    metadata: dict = Field(default_factory=dict)


class ResearchBrief(BaseModel):
    research_run_id: UUID
    state: ResearchRunState
    headline: str
    counts: ResearchRunCounts
    promising_hypothesis_ids: list[UUID] = Field(default_factory=list)
    reports: list[ResearchReport] = Field(default_factory=list)
    executive_summary: str = ""
    what_the_ai_found: list[str] = Field(default_factory=list)
    market_observations: list[MarketObservation] = Field(default_factory=list)
    what_the_ai_learned: list[ResearchLearning] = Field(default_factory=list)
    duplicate_research_note: str | None = None
    research_outcomes: dict[str, list[Any]] = Field(default_factory=dict)
    recommended_next_research: list[str] = Field(default_factory=list)
    recommendations: list[RecommendedResearch] = Field(default_factory=list)
    brief_opportunities: list[BriefOpportunity] = Field(default_factory=list)
    learning_loops: list[ResearchLearningLoop] = Field(default_factory=list)
    what_happens_next: WhatHappensNext | None = None
    autonomous_research: AutonomousResearchSummary | None = None
    opportunities: list[ResearchOpportunity] = Field(default_factory=list)
    funnel: ResearchRunCounts | None = None


class HumanReviewRequest(BaseModel):
    action: HumanReviewAction
    notes: str | None = None


class HumanReviewResponse(BaseModel):
    hypothesis_id: UUID
    action: HumanReviewAction
    status: EvaluationStatus | None = None
    message: str


class ActivityListResponse(BaseModel):
    research_run_id: UUID
    activities: list[AgentActivityEvent]


class OpportunityListResponse(BaseModel):
    research_run_id: UUID
    opportunities: list[ResearchOpportunity]


class HypothesisArtifactListResponse(BaseModel):
    research_run_id: UUID
    artifacts: list[HypothesisArtifact]


class HealthResponse(BaseModel):
    status: str
    app: str
    version: str = "0.1.0"
