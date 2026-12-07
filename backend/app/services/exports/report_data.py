"""Canonical research report data shared by dashboard brief and PDF export."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import (
    HypothesisRecord,
    ResearchPlanRecord,
    ResearchQueueRecord,
    ResearchRecommendation,
    ResearchRun,
    ResearchThreadRecord,
)
from app.schemas.agents import ResearchBrief
from app.schemas.domain import (
    AutonomousResearchSummary,
    BriefOpportunity,
    MarketObservation,
    PerformanceMetrics,
    RecommendedResearch,
    ResearchLearning,
    ResearchLearningLoop,
    ResearchQueueItem,
    ResearchRunCounts,
    ResearchThread,
    WhatHappensNext,
)
from app.services.brief import assemble_research_brief
from app.services.followup.queue import queue_item_from_row
from app.services.followup.threads import thread_from_row


class ExperimentSection(BaseModel):
    """One hypothesis / experiment for PDF and shared reporting."""

    hypothesis_id: UUID
    title: str
    symbol: str | None = None
    asset_universe: list[str] = Field(default_factory=list)
    research_type: str = "NEW"
    research_generation: int = 0
    parent_hypothesis_id: UUID | None = None
    root_hypothesis_id: UUID | None = None
    parent_title: str | None = None
    recommendation_id: UUID | None = None
    queue_item_id: str | None = None
    selection_reason: str | None = None
    ai_confidence: float | None = None
    hypothesis_statement: str = ""
    rationale: str = ""
    expected_behavior: str = ""
    holding_period: int | None = None
    research_question: str | None = None
    pipeline_outcome: str | None = None
    pipeline_reason: str | None = None
    skipped_duplicate: bool = False
    duplicate_note: str | None = None
    duplicate_similarity: float | None = None
    duplicate_hypothesis_id: str | None = None
    previous_classification: str | None = None
    # Plan / design
    backtest_start: str | None = None
    backtest_end: str | None = None
    entry_conditions: list[str] = Field(default_factory=list)
    exit_conditions: list[str] = Field(default_factory=list)
    benchmark: str | None = None
    transaction_cost_bps: float | None = None
    validation_method: str | None = None
    # Results
    reached_backtest: bool = False
    metrics: PerformanceMetrics | None = None
    validation_score: int | None = None
    classification: str | None = None
    strengths: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)
    recommended_next_steps: list[str] = Field(default_factory=list)
    why_investigated: str | None = None
    experiment_design: str | None = None
    critic_evaluation: str | None = None
    final_assessment: str | None = None
    opportunity_summary: str | None = None
    opportunity_score: int | None = None
    opportunity_priority: str | None = None
    triggering_signals: list[str] = Field(default_factory=list)
    source_anomalies: list[str] = Field(default_factory=list)
    followup_title: str | None = None
    followup_question: str | None = None
    followup_priority: str | None = None
    followup_status: str | None = None
    thread_id: UUID | None = None
    thread_status: str | None = None
    equity_curve: list[dict[str, Any]] = Field(default_factory=list)
    # When true, equity/metrics came from a prior near-duplicate in research memory
    equity_from_memory: bool = False
    memory_source_title: str | None = None
    memory_source_symbol: str | None = None
    memory_action: str | None = None
    unresolved_reason: str | None = None
    memory_follow_up_title: str | None = None
    memory_follow_up_status: str | None = None
    disposition: str | None = None
    score_components: dict[str, float] = Field(default_factory=dict)
    event_mean_excess_return: float | None = None
    portfolio_excess_return: float | None = None
    evidence_gates: list[dict[str, Any]] = Field(default_factory=list)
    unresolved_question: str | None = None
    evidence_gate_target: str | None = None
    evidence_why: str | None = None
    signal_vs_strategy_flag: str | None = None
    origin_hypothesis_symbol: str | None = None
    experiment_mode: str | None = None
    raw_event_count: int | None = None
    independent_event_count: int | None = None
    hypothesis_family: str | None = None


class ResearchReportData(BaseModel):
    """Canonical report payload for brief + PDF (and future delivery)."""

    research_run_id: UUID
    trigger: str
    state: str
    started_at: datetime | None = None
    completed_at: datetime | None = None
    headline: str = ""
    executive_summary: str = ""
    counts: ResearchRunCounts = Field(default_factory=ResearchRunCounts)
    autonomous_research: AutonomousResearchSummary | None = None
    market_observations: list[MarketObservation] = Field(default_factory=list)
    brief_opportunities: list[BriefOpportunity] = Field(default_factory=list)
    experiments: list[ExperimentSection] = Field(default_factory=list)
    what_the_ai_learned: list[ResearchLearning] = Field(default_factory=list)
    duplicate_research_note: str | None = None
    recommendations: list[RecommendedResearch] = Field(default_factory=list)
    learning_loops: list[ResearchLearningLoop] = Field(default_factory=list)
    what_happens_next: WhatHappensNext | None = None
    research_outcomes: dict[str, list[Any]] = Field(default_factory=dict)
    threads: list[ResearchThread] = Field(default_factory=list)
    queue_items: list[ResearchQueueItem] = Field(default_factory=list)
    memory_skips: list[dict[str, Any]] = Field(default_factory=list)


def _condition_lines(rules: dict[str, Any] | None) -> list[str]:
    if not rules:
        return []
    conditions = rules.get("conditions") or []
    lines: list[str] = []
    for c in conditions:
        if isinstance(c, dict):
            feature = c.get("feature", "?")
            op = c.get("operator", "?")
            value = c.get("value", "?")
            high = c.get("value_high")
            if high is not None:
                lines.append(f"{feature} {op} {value}–{high}")
            else:
                lines.append(f"{feature} {op} {value}")
        else:
            lines.append(str(c))
    logic = rules.get("logic")
    if logic and lines:
        return [f"({f' {logic} '.join(lines)})"]
    return lines


async def build_research_report_data(
    session: AsyncSession,
    run_id: UUID,
    *,
    persist_recommendations: bool = False,
) -> ResearchReportData:
    """
    Build the canonical report from the same brief assembler the dashboard uses,
    enriched with per-hypothesis experiment detail for PDF/CSV.
    """
    brief: ResearchBrief = await assemble_research_brief(
        session, run_id, persist_recommendations=persist_recommendations
    )
    run = await session.get(ResearchRun, run_id)
    if run is None:
        raise ValueError("Research run not found")

    hyp_rows = (
        await session.execute(
            select(HypothesisRecord)
            .where(HypothesisRecord.research_run_id == run_id)
            .options(
                selectinload(HypothesisRecord.backtest_result),
                selectinload(HypothesisRecord.evaluation),
                selectinload(HypothesisRecord.report),
                selectinload(HypothesisRecord.plan),
            )
            .order_by(HypothesisRecord.created_at.asc())
        )
    ).scalars().all()

    # Recommendations by source hypothesis
    rec_by_hyp: dict[str, ResearchRecommendation] = {}
    rec_rows = (
        await session.execute(
            select(ResearchRecommendation).where(
                ResearchRecommendation.research_run_id == run_id
            )
        )
    ).scalars().all()
    for r in rec_rows:
        if r.source_hypothesis_id:
            rec_by_hyp[str(r.source_hypothesis_id)] = r

    thread_by_root: dict[str, ResearchThreadRecord] = {}
    thread_rows = (await session.execute(select(ResearchThreadRecord))).scalars().all()
    for t in thread_rows:
        thread_by_root[str(t.root_hypothesis_id)] = t

    title_by_id = {str(h.id): h.title for h in hyp_rows}
    experiments: list[ExperimentSection] = []
    memory_skips: list[dict[str, Any]] = []

    # Resolve prior near-duplicate backtests so skipped runs can still show an equity chart.
    _uuid_re = re.compile(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
        re.I,
    )

    def _dup_id_for(row: HypothesisRecord) -> str | None:
        mem = row.memory_metadata or (row.payload or {}).get("memory_metadata") or {}
        if not isinstance(mem, dict):
            mem = {}
        similar = mem.get("similar_hypothesis_ids") or mem.get("duplicate_hypothesis_ids") or []
        if similar:
            return str(similar[0])
        if mem.get("duplicate_hypothesis_id"):
            return str(mem["duplicate_hypothesis_id"])
        if row.pipeline_reason:
            m = _uuid_re.search(row.pipeline_reason)
            if m:
                return m.group(0)
        return None

    prior_ids: list[UUID] = []
    memory_outcomes = {
        "SKIPPED_DUPLICATE",
        "FOLLOW_UP_CREATED",
        "DUPLICATE_REJECTED",
    }
    for h in hyp_rows:
        if (h.pipeline_outcome or "") not in memory_outcomes:
            continue
        if h.backtest_result is not None:
            continue
        raw = _dup_id_for(h)
        if not raw:
            continue
        try:
            prior_ids.append(UUID(str(raw)))
        except ValueError:
            continue

    prior_by_id: dict[str, HypothesisRecord] = {}
    if prior_ids:
        prior_rows = (
            await session.execute(
                select(HypothesisRecord)
                .where(HypothesisRecord.id.in_(prior_ids))
                .options(
                    selectinload(HypothesisRecord.backtest_result),
                    selectinload(HypothesisRecord.evaluation),
                    selectinload(HypothesisRecord.plan),
                )
            )
        ).scalars().all()
        prior_by_id = {str(p.id): p for p in prior_rows}
        for p in prior_rows:
            title_by_id.setdefault(str(p.id), p.title)

    for h in hyp_rows:
        payload = h.payload or {}
        universe = list(payload.get("asset_universe") or [])
        symbol = universe[0] if universe else None
        mem = h.memory_metadata or payload.get("memory_metadata") or {}
        if not isinstance(mem, dict):
            mem = {}

        plan_payload: dict[str, Any] = {}
        plan: ResearchPlanRecord | None = h.plan
        if plan and plan.payload:
            plan_payload = plan.payload

        report_payload = (h.report.payload if h.report else None) or {}
        ev_payload = (h.evaluation.payload if h.evaluation else None) or {}
        metrics = None
        equity: list[dict[str, Any]] = []
        equity_from_memory = False
        memory_source_title: str | None = None
        memory_source_symbol: str | None = None
        # Canonical display fields — never mix current-run narrative with prior metrics
        display_title = h.title
        display_statement = str(payload.get("hypothesis_statement") or "")
        display_symbol = symbol
        display_universe = list(universe)

        if h.backtest_result:
            try:
                metrics = PerformanceMetrics.model_validate(h.backtest_result.metrics or {})
            except Exception:  # noqa: BLE001
                metrics = None
            equity = list(h.backtest_result.equity_curve or [])

        outcome = h.pipeline_outcome or ""
        memory_hit = outcome in memory_outcomes
        dup_note = None
        dup_id = _dup_id_for(h)
        if memory_hit:
            dup_note = (
                mem.get("reason")
                or "Matched a substantially similar experiment in Research Memory."
            )
            prev_title = title_by_id.get(str(dup_id)) if dup_id else mem.get("previous_title")
            memory_skips.append(
                {
                    "hypothesis_title": h.title,
                    "outcome": outcome,
                    "previous_title": prev_title,
                    "previous_classification": mem.get("previous_classification"),
                    "similarity_score": mem.get("similarity_score"),
                    "previous_research_date": mem.get("previous_run_date")
                    or mem.get("previous_research_date"),
                    "action": mem.get("action"),
                    "unresolved_reason": mem.get("unresolved_reason"),
                    "follow_up_title": mem.get("follow_up_title"),
                }
            )
            # Reuse prior empirical path so the brief can still chart results.
            # Canonical object = prior experiment when metrics/chart come from memory.
            if not equity and dup_id and dup_id in prior_by_id:
                prior = prior_by_id[dup_id]
                prior_payload = prior.payload or {}
                equity_from_memory = True
                # Title, statement and symbol stay this hypothesis's own; the
                # reused chart/metrics are attributed to the prior via
                # memory_source_title and duplicate_hypothesis_id.
                memory_source_title = prior.title
                prior_universe = list(prior_payload.get("asset_universe") or [])
                if prior_universe:
                    memory_source_symbol = prior_universe[0]
                if prior.backtest_result and prior.backtest_result.equity_curve:
                    equity = list(prior.backtest_result.equity_curve or [])
                if metrics is None and prior.backtest_result and prior.backtest_result.metrics:
                    try:
                        metrics = PerformanceMetrics.model_validate(
                            prior.backtest_result.metrics or {}
                        )
                    except Exception:  # noqa: BLE001
                        metrics = None
                if not plan_payload and prior.plan and prior.plan.payload:
                    plan_payload = prior.plan.payload
                if h.evaluation is None and prior.evaluation:
                    ev_payload = prior.evaluation.payload or {}

        follow = rec_by_hyp.get(str(h.id))
        root_id = str(h.root_hypothesis_id or h.id)
        thread = thread_by_root.get(root_id)

        entry = _condition_lines(plan_payload.get("entry_rules"))
        exit_ = _condition_lines(plan_payload.get("exit_rules"))
        if plan_payload.get("exit_rules", {}).get("max_holding_period"):
            exit_.append(
                f"max holding period {plan_payload['exit_rules']['max_holding_period']} days"
            )

        matched_brief = next(
            (
                b
                for b in brief.brief_opportunities
                if str(b.opportunity.opportunity_id)
                == str(payload.get("source_opportunity_id") or h.opportunity_id)
            ),
            None,
        )

        score_components = {}
        if matched_brief and getattr(matched_brief.opportunity, "score_components", None):
            score_components = dict(matched_brief.opportunity.score_components or {})

        experiments.append(
            ExperimentSection(
                hypothesis_id=h.id,
                title=display_title,
                symbol=display_symbol,
                asset_universe=display_universe,
                research_type=str(
                    payload.get("research_type")
                    or (
                        "FOLLOW_UP"
                        if h.parent_hypothesis_id or int(h.research_generation or 0) > 0
                        else "NEW"
                    )
                ),
                research_generation=int(h.research_generation or 0),
                parent_hypothesis_id=h.parent_hypothesis_id,
                root_hypothesis_id=h.root_hypothesis_id or h.id,
                parent_title=title_by_id.get(str(h.parent_hypothesis_id))
                if h.parent_hypothesis_id
                else None,
                recommendation_id=UUID(str(payload["recommendation_id"]))
                if payload.get("recommendation_id")
                else (follow.id if follow else None),
                queue_item_id=str(payload.get("queue_item_id") or "") or None,
                selection_reason=str(payload.get("selection_reason") or "") or None,
                ai_confidence=h.confidence,
                hypothesis_statement=display_statement,
                rationale=str(payload.get("rationale") or ""),
                expected_behavior=str(payload.get("expected_behavior") or ""),
                holding_period=payload.get("holding_period")
                or plan_payload.get("holding_period"),
                research_question=payload.get("research_question")
                or report_payload.get("research_question"),
                pipeline_outcome=h.pipeline_outcome,
                pipeline_reason=h.pipeline_reason,
                skipped_duplicate=memory_hit,
                duplicate_note=dup_note,
                duplicate_similarity=mem.get("similarity_score"),
                duplicate_hypothesis_id=str(dup_id) if dup_id else None,
                previous_classification=mem.get("previous_classification"),
                backtest_start=str(plan_payload.get("backtest_start") or "") or None,
                backtest_end=str(plan_payload.get("backtest_end") or "") or None,
                entry_conditions=entry,
                exit_conditions=exit_,
                benchmark=plan_payload.get("benchmark") or payload.get("benchmark"),
                transaction_cost_bps=plan_payload.get("transaction_cost_bps"),
                validation_method=(
                    "Out-of-sample chronological split"
                    if (plan_payload.get("out_of_sample_start") or plan_payload.get("in_sample_end"))
                    else (
                        "Walk-forward"
                        if (plan_payload.get("walk_forward") or {}).get("enabled")
                        else "In-sample backtest"
                    )
                ),
                reached_backtest=h.backtest_result is not None and not equity_from_memory,
                metrics=metrics,
                validation_score=(
                    h.evaluation.validation_score
                    if h.evaluation
                    else (
                        prior_by_id[dup_id].evaluation.validation_score
                        if equity_from_memory
                        and dup_id
                        and dup_id in prior_by_id
                        and prior_by_id[dup_id].evaluation
                        else None
                    )
                ),
                classification=(
                    (h.evaluation.status if h.evaluation else None)
                    or (
                        prior_by_id[dup_id].evaluation.status
                        if equity_from_memory
                        and dup_id
                        and dup_id in prior_by_id
                        and prior_by_id[dup_id].evaluation
                        else None
                    )
                    or mem.get("previous_classification")
                    or h.pipeline_outcome
                ),
                strengths=list(ev_payload.get("strengths") or report_payload.get("strengths") or []),
                weaknesses=list(
                    ev_payload.get("weaknesses") or report_payload.get("weaknesses") or []
                ),
                risk_flags=list(
                    ev_payload.get("risk_flags") or report_payload.get("risk_flags") or []
                ),
                recommended_next_steps=list(
                    ev_payload.get("recommended_next_steps")
                    or report_payload.get("recommended_next_steps")
                    or []
                ),
                why_investigated=report_payload.get("why_investigated"),
                experiment_design=report_payload.get("experiment_design"),
                critic_evaluation=report_payload.get("critic_evaluation"),
                final_assessment=report_payload.get("final_assessment")
                or report_payload.get("classification_rationale"),
                opportunity_summary=(
                    matched_brief.opportunity.summary if matched_brief else None
                ),
                opportunity_score=(
                    matched_brief.opportunity.opportunity_score if matched_brief else None
                ),
                opportunity_priority=(
                    matched_brief.opportunity.priority.value if matched_brief else None
                ),
                triggering_signals=(
                    list(matched_brief.opportunity.signal_highlights)
                    if matched_brief
                    else []
                ),
                source_anomalies=[str(x) for x in (payload.get("source_anomalies") or [])],
                followup_title=follow.title if follow else mem.get("follow_up_title"),
                followup_question=follow.research_question
                if follow
                else mem.get("follow_up_research_question"),
                followup_priority=follow.priority if follow else None,
                followup_status=follow.status if follow else (
                    "PROPOSED" if mem.get("follow_up_title") else None
                ),
                thread_id=thread.id if thread else None,
                thread_status=thread.status if thread else None,
                equity_curve=equity,
                equity_from_memory=equity_from_memory,
                memory_source_title=memory_source_title,
                memory_source_symbol=memory_source_symbol,
                memory_action=mem.get("action"),
                unresolved_reason=mem.get("unresolved_reason"),
                memory_follow_up_title=mem.get("follow_up_title"),
                memory_follow_up_status=(
                    follow.status if follow else ("PROPOSED" if mem.get("follow_up_title") else None)
                ),
                disposition=mem.get("disposition") or outcome,
                score_components=score_components,
                event_mean_excess_return=(
                    float(metrics.event_mean_excess_return)
                    if metrics and metrics.event_mean_excess_return is not None
                    else None
                ),
                portfolio_excess_return=(
                    float(metrics.excess_return) if metrics else None
                ),
                evidence_gates=list(ev_payload.get("evidence_gates") or []),
                unresolved_question=ev_payload.get("unresolved_question"),
                evidence_gate_target=ev_payload.get("evidence_gate_target"),
                evidence_why=(
                    ev_payload.get("classification_why")
                    or ev_payload.get("evidence_why")
                    or ev_payload.get("why")
                ),
                signal_vs_strategy_flag=(
                    getattr(metrics, "signal_vs_strategy_flag", None) if metrics else None
                )
                or (metrics.model_dump().get("signal_vs_strategy_flag") if metrics else None),
                origin_hypothesis_symbol=(
                    (payload.get("lineage") or {}).get("origin_hypothesis_symbol")
                    or (payload.get("experiment_spec") or {}).get("origin_hypothesis_symbol")
                    or (payload.get("asset_universe") or [None])[0]
                ),
                experiment_mode=(
                    (payload.get("experiment_spec") or {}).get("experiment_mode")
                    or plan_payload.get("experiment_mode")
                ),
                raw_event_count=(
                    int(metrics.event_count)
                    if metrics and metrics.event_count is not None
                    else (int(metrics.n_trades) if metrics else None)
                ),
                independent_event_count=(
                    int(metrics.independent_event_count)
                    if metrics and getattr(metrics, "independent_event_count", None) is not None
                    else None
                ),
                hypothesis_family=str(payload.get("hypothesis_type") or "") or None,
            )
        )

    queue_rows = (
        await session.execute(
            select(ResearchQueueRecord)
            .where(
                ResearchQueueRecord.source_research_run_id == run_id
            )
            .order_by(ResearchQueueRecord.queued_at.desc())
        )
    ).scalars().all()
    # Also include queue items linked via recommendations of this run
    if not queue_rows and rec_rows:
        rec_ids = [r.id for r in rec_rows]
        queue_rows = (
            await session.execute(
                select(ResearchQueueRecord)
                .where(ResearchQueueRecord.recommendation_id.in_(rec_ids))
                .order_by(ResearchQueueRecord.queued_at.desc())
            )
        ).scalars().all()

    related_threads = [
        thread_from_row(t)
        for t in thread_rows
        if str(t.source_research_run_id) == str(run_id)
        or str(t.root_hypothesis_id) in {str(h.root_hypothesis_id or h.id) for h in hyp_rows}
    ]

    return ResearchReportData(
        research_run_id=run_id,
        trigger=run.trigger,
        state=run.state,
        started_at=run.started_at,
        completed_at=run.completed_at,
        headline=brief.headline,
        executive_summary=brief.executive_summary,
        counts=brief.counts,
        autonomous_research=brief.autonomous_research,
        market_observations=brief.market_observations,
        brief_opportunities=brief.brief_opportunities,
        experiments=experiments,
        what_the_ai_learned=brief.what_the_ai_learned,
        duplicate_research_note=brief.duplicate_research_note,
        recommendations=brief.recommendations,
        learning_loops=brief.learning_loops,
        what_happens_next=brief.what_happens_next,
        research_outcomes=brief.research_outcomes,
        threads=related_threads,
        queue_items=[queue_item_from_row(q) for q in queue_rows],
        memory_skips=memory_skips,
    )
