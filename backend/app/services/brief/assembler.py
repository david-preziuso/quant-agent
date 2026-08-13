"""Assemble the daily Research Brief from persisted Quant Lab data."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    BacktestResultRecord,
    EvaluationRecord,
    HypothesisRecord,
    ReportRecord,
    ResearchOpportunityRecord,
    ResearchRun,
)
from app.schemas.agents import ResearchBrief
from app.schemas.domain import (
    EvaluationStatus,
    Hypothesis,
    HypothesisPipelineOutcome,
    PerformanceMetrics,
    RecommendationStatus,
    ResearchOpportunity,
    ResearchReport,
    ResearchRunCounts,
    WhatHappensNext,
)
from app.services.brief.learnings import duplicate_note, synthesize_learnings
from app.services.brief.learning_loops import build_learning_loops
from app.services.brief.observations import synthesize_market_observations
from app.services.brief.opportunity_status import build_brief_opportunities
from app.services.brief.recommendations import (
    build_recommendation_from_experiment,
    generate_and_persist_recommendations,
    load_recommendations,
)
from app.services import research_runs as svc


def _build_outcomes(
    hyp_rows: list[HypothesisRecord],
) -> dict[str, list[dict]]:
    outcomes: dict[str, list[dict]] = {
        "promising": [],
        "needs_more_research": [],
        "rejected": [],
        "insufficient_evidence": [],
        "invalid_hypotheses": [],
        "stopped_before_backtest": [],
    }
    stopped = {
        HypothesisPipelineOutcome.SKIPPED_DUPLICATE.value,
        HypothesisPipelineOutcome.REJECTED_BEFORE_BACKTESTING.value,
        HypothesisPipelineOutcome.RESEARCH_PLANNING_FAILED.value,
        HypothesisPipelineOutcome.INSUFFICIENT_DATA.value,
        HypothesisPipelineOutcome.BACKTEST_FAILED.value,
    }
    for h in hyp_rows:
        entry = {
            "hypothesis_id": str(h.id),
            "title": h.title,
            "pipeline_outcome": h.pipeline_outcome,
            "pipeline_reason": h.pipeline_reason,
        }
        outcome = h.pipeline_outcome or h.status
        if outcome == HypothesisPipelineOutcome.PROMISING.value:
            outcomes["promising"].append(entry)
        elif outcome == HypothesisPipelineOutcome.NEEDS_MORE_RESEARCH.value:
            outcomes["needs_more_research"].append(entry)
        elif outcome == HypothesisPipelineOutcome.REJECTED.value:
            outcomes["rejected"].append(entry)
        elif outcome == HypothesisPipelineOutcome.INSUFFICIENT_EVIDENCE.value:
            outcomes["insufficient_evidence"].append(entry)
        elif outcome == HypothesisPipelineOutcome.INVALID_HYPOTHESIS.value:
            outcomes["invalid_hypotheses"].append(entry)
        elif outcome in stopped:
            outcomes["stopped_before_backtest"].append(entry)
    return outcomes


def _what_happens_next(recommendations: list) -> WhatHappensNext:
    proposed = [r for r in recommendations if r.status == RecommendationStatus.PROPOSED]
    queued = [r for r in recommendations if r.status == RecommendationStatus.QUEUED]
    deferred = [r for r in recommendations if r.status == RecommendationStatus.DEFERRED]
    awaiting = [
        r
        for r in recommendations
        if r.status in {RecommendationStatus.QUEUED, RecommendationStatus.APPROVED}
    ]
    priority_order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    top = None
    candidates = queued or proposed
    if candidates:
        top = sorted(
            candidates,
            key=lambda r: (priority_order.get(r.priority.value, 9), r.title),
        )[0]

    summary = (
        f"{len(proposed)} follow-up experiment{'s' if len(proposed) != 1 else ''} "
        f"PROPOSED"
        f"{' (NOT QUEUED)' if not queued else ''} · "
        f"{len(queued)} currently queued · "
        f"{len(deferred)} deferred · "
        f"{len(awaiting)} awaiting results"
    )
    if top:
        summary += f". Highest-priority next experiment: “{top.research_question}”"
    else:
        summary += ". No follow-up experiments are queued for automatic execution."

    return WhatHappensNext(
        proposed_count=len(proposed),
        queued_count=len(queued),
        awaiting_results_count=len(awaiting),
        deferred_count=len(deferred),
        highest_priority_title=top.research_question if top else None,
        summary=summary,
    )


def _executive_from_learnings(
    learnings: list,
    observations: list,
    duplicate: str | None,
) -> str:
    """Insight-first headline prose — no pipeline counts or UUIDs."""
    parts: list[str] = []
    if observations:
        parts.append(observations[0].statement)
    if learnings:
        # Prefer a concrete experiment learning over cross-pattern notes
        primary = next(
            (L for L in learnings if L.hypothesis_title != "Cross-experiment pattern"),
            learnings[0],
        )
        parts.append(primary.statement)
    if duplicate:
        parts.append(duplicate)
    if not parts:
        return (
            "This research cycle did not produce completed experiments with "
            "empirical conclusions yet."
        )
    return " ".join(parts)


async def assemble_research_brief(
    session: AsyncSession,
    run_id: UUID,
    *,
    persist_recommendations: bool = True,
) -> ResearchBrief:
    run = await session.get(ResearchRun, run_id)
    if run is None:
        raise ValueError("Research run not found")

    summary = svc.run_to_summary(run)
    counts = summary.counts

    report_rows = (
        await session.execute(
            select(ReportRecord)
            .where(ReportRecord.research_run_id == run_id)
            .order_by(ReportRecord.created_at.desc())
        )
    ).scalars().all()
    reports = [ResearchReport.model_validate(r.payload) for r in report_rows if r.payload]
    reports_by_hid = {str(r.hypothesis_id): r for r in reports}
    promising_ids = [
        r.hypothesis_id for r in reports if r.status == EvaluationStatus.PROMISING
    ]

    opp_rows = (
        await session.execute(
            select(ResearchOpportunityRecord)
            .where(ResearchOpportunityRecord.research_run_id == run_id)
            .order_by(ResearchOpportunityRecord.opportunity_score.desc())
        )
    ).scalars().all()
    opportunities = [
        ResearchOpportunity.model_validate(r.payload) for r in opp_rows if r.payload
    ]

    hyp_rows = (
        await session.execute(
            select(HypothesisRecord).where(HypothesisRecord.research_run_id == run_id)
        )
    ).scalars().all()

    hypotheses: list[Hypothesis] = []
    hyp_outcomes: dict[str, str | None] = {}
    hyp_by_opportunity: dict[str, list[tuple[UUID, str | None]]] = {}
    for row in hyp_rows:
        hyp_outcomes[str(row.id)] = row.pipeline_outcome
        if row.payload:
            try:
                h = Hypothesis.model_validate(row.payload)
            except Exception:  # noqa: BLE001
                continue
            hypotheses.append(h)
            oid = row.opportunity_id or h.source_opportunity_id
            if oid is not None:
                hyp_by_opportunity.setdefault(str(oid), []).append(
                    (row.id, row.pipeline_outcome)
                )

    outcomes = _build_outcomes(hyp_rows)

    # Metrics for grounding
    metrics_by_hid: dict[str, PerformanceMetrics | None] = {}
    if hyp_rows:
        bt_rows = (
            await session.execute(
                select(BacktestResultRecord).where(
                    BacktestResultRecord.hypothesis_id.in_([h.id for h in hyp_rows])
                )
            )
        ).scalars().all()
        for bt in bt_rows:
            try:
                metrics_by_hid[str(bt.hypothesis_id)] = PerformanceMetrics.model_validate(
                    bt.metrics
                )
            except Exception:  # noqa: BLE001
                metrics_by_hid[str(bt.hypothesis_id)] = None

    observations = synthesize_market_observations(opportunities, limit=5)
    memory_meta_by_hid: dict[str, dict] = {}
    lineage_by_hid: dict[str, dict] = {}
    for row in hyp_rows:
        meta = row.memory_metadata or (row.payload or {}).get("memory_metadata") or {}
        if isinstance(meta, dict) and meta:
            memory_meta_by_hid[str(row.id)] = meta
        payload = row.payload or {}
        lineage = payload.get("lineage") if isinstance(payload, dict) else None
        spec = payload.get("experiment_spec") if isinstance(payload, dict) else None
        merged: dict = {}
        if isinstance(lineage, dict):
            merged.update(lineage)
        if isinstance(spec, dict):
            for key in (
                "origin_hypothesis_symbol",
                "matched_prior_symbol",
                "experiment_universe",
                "experiment_mode",
                "representative_asset",
                "hypothesis_family",
            ):
                if key in spec and key not in merged:
                    merged[key] = spec[key]
            if "asset_universe" in spec and "experiment_universe" not in merged:
                merged["experiment_universe"] = spec["asset_universe"]
        if not merged.get("origin_hypothesis_symbol") and isinstance(payload, dict):
            univ = payload.get("asset_universe") or []
            if isinstance(univ, list) and univ and len(univ) < 5:
                merged["origin_hypothesis_symbol"] = univ[0]
            elif isinstance(univ, list) and univ:
                # Prefer lineage-style origin when available on payload
                merged["origin_hypothesis_symbol"] = (
                    payload.get("origin_hypothesis_symbol") or univ[0]
                )
                merged.setdefault("experiment_universe", univ)
                merged.setdefault("experiment_mode", "EVENT_STUDY")
        if isinstance(payload, dict) and payload.get("hypothesis_type"):
            merged.setdefault("hypothesis_family", payload.get("hypothesis_type"))
        if merged:
            lineage_by_hid[str(row.id)] = merged
    learnings = synthesize_learnings(
        hypotheses=hypotheses,
        reports_by_hid=reports_by_hid,
        hyp_outcomes=hyp_outcomes,
        metrics_by_hid=metrics_by_hid,
        memory_meta_by_hid=memory_meta_by_hid,
        lineage_by_hid=lineage_by_hid,
    )
    actual_dups = sum(
        1
        for h in hyp_rows
        if h.pipeline_outcome
        in {
            HypothesisPipelineOutcome.SKIPPED_DUPLICATE.value,
            HypothesisPipelineOutcome.FOLLOW_UP_CREATED.value,
            HypothesisPipelineOutcome.DUPLICATE_REJECTED.value,
        }
    )
    follow_ups_created = sum(
        1
        for h in hyp_rows
        if h.pipeline_outcome == HypothesisPipelineOutcome.FOLLOW_UP_CREATED.value
    )
    duplicate_rejected = sum(
        1
        for h in hyp_rows
        if h.pipeline_outcome == HypothesisPipelineOutcome.DUPLICATE_REJECTED.value
    )
    dup_note = duplicate_note(
        actual_dups,
        follow_ups_created=follow_ups_created,
        duplicate_rejected=duplicate_rejected,
    )

    brief_opportunities = build_brief_opportunities(
        opportunities,
        hyp_by_opportunity=hyp_by_opportunity,
    )

    # Recommendations: load or generate from completed experiments
    recommendations = await load_recommendations(session, run_id)
    if persist_recommendations:
        eval_rows = (
            await session.execute(
                select(EvaluationRecord).where(
                    EvaluationRecord.hypothesis_id.in_([h.id for h in hyp_rows])
                )
            )
        ).scalars().all() if hyp_rows else []
        eval_by_hid = {str(e.hypothesis_id): e for e in eval_rows}
        opp_score_by_id = {str(o.opportunity_id): o.opportunity_score for o in opportunities}
        already_sourced = {
            str(r.source_hypothesis_id)
            for r in recommendations
            if r.source_hypothesis_id is not None
        }

        generated = []
        for h in hypotheses:
            hid = str(h.hypothesis_id)
            outcome = hyp_outcomes.get(hid)
            report = reports_by_hid.get(hid)
            if outcome not in {
                HypothesisPipelineOutcome.PROMISING.value,
                HypothesisPipelineOutcome.NEEDS_MORE_RESEARCH.value,
                HypothesisPipelineOutcome.REJECTED.value,
                HypothesisPipelineOutcome.INSUFFICIENT_EVIDENCE.value,
            } and report is None:
                continue
            if outcome in {
                HypothesisPipelineOutcome.SKIPPED_DUPLICATE.value,
                HypothesisPipelineOutcome.FOLLOW_UP_CREATED.value,
                HypothesisPipelineOutcome.DUPLICATE_REJECTED.value,
            }:
                # Memory node already created actionable follow-ups / reject dispositions.
                continue
            if hid in already_sourced:
                continue
            ev = eval_by_hid.get(hid)
            payload = ev.payload if ev else {}
            critic_steps = list(
                (report.recommended_next_steps if report else None)
                or payload.get("recommended_next_steps")
                or []
            )
            risk_flags = list(
                (report.risk_flags if report else None) or payload.get("risk_flags") or []
            )
            unresolved_question = payload.get("unresolved_question")
            evidence_gate_target = payload.get("evidence_gate_target")
            classification = report.status if report else None
            if classification is None and outcome:
                try:
                    classification = EvaluationStatus(outcome)
                except ValueError:
                    classification = None
            metrics: dict[str, float] = {}
            m = metrics_by_hid.get(hid)
            if m:
                metrics = {
                    "sharpe": float(m.sharpe),
                    "max_drawdown": float(m.max_drawdown),
                    "excess_return": float(m.excess_return),
                    "n_trades": float(m.n_trades),
                    "total_return": float(m.total_return),
                }
            oid = h.source_opportunity_id
            generated.append(
                build_recommendation_from_experiment(
                    research_run_id=run_id,
                    hypothesis=h,
                    report=report,
                    evaluation_id=ev.id if ev else None,
                    critic_steps=critic_steps,
                    risk_flags=risk_flags,
                    classification=classification,
                    metrics=metrics,
                    opportunity_score=opp_score_by_id.get(str(oid)) if oid else None,
                    unresolved_question=unresolved_question,
                    evidence_gate_target=evidence_gate_target,
                )
            )
        if generated:
            recommendations = await generate_and_persist_recommendations(
                session,
                research_run_id=run_id,
                items=generated,
                append=True,
            )

    learning_loops = build_learning_loops(
        brief_opportunities=brief_opportunities,
        hypotheses=hypotheses,
        reports_by_hid=reports_by_hid,
        hyp_outcomes=hyp_outcomes,
        recommendations=recommendations,
    )

    next_strings = [r.research_question for r in recommendations]
    what_next = _what_happens_next(recommendations)
    executive = _executive_from_learnings(learnings, observations, dup_note)

    completed = sum(
        1
        for o in hyp_outcomes.values()
        if o
        in {
            HypothesisPipelineOutcome.PROMISING.value,
            HypothesisPipelineOutcome.NEEDS_MORE_RESEARCH.value,
            HypothesisPipelineOutcome.REJECTED.value,
            HypothesisPipelineOutcome.INSUFFICIENT_EVIDENCE.value,
        }
    )
    followup_count = sum(
        1
        for row in hyp_rows
        if (row.payload or {}).get("research_type") == "FOLLOW_UP"
        or int(row.research_generation or 0) > 0
    )
    new_completed = max(0, completed - int(counts.followups_executed or 0))
    from app.services.run_summary import build_canonical_run_summary

    canonical = build_canonical_run_summary(
        counts,
        recommendations=recommendations,
        observations_count=len(observations),
        completed_experiments=completed,
    )
    counts = canonical.apply_to_counts(
        counts if isinstance(counts, ResearchRunCounts) else ResearchRunCounts.model_validate(counts)
    )
    autonomous = canonical.to_autonomous(
        assets=counts.assets_analyzed,
        opportunities=counts.opportunities_identified,
        new_hypotheses=max(0, counts.hypotheses_generated - followup_count),
        new_experiments_completed=new_completed,
        followups_failed=int(((run.metadata_ or {}).get("followup_stats") or {}).get("failed") or 0),
    )
    headline = canonical.headline

    return ResearchBrief(
        research_run_id=run_id,
        state=summary.state,
        headline=headline,
        counts=counts,
        promising_hypothesis_ids=promising_ids,
        reports=reports,
        executive_summary=executive,
        what_the_ai_found=[o.statement for o in observations],
        market_observations=observations,
        what_the_ai_learned=learnings,
        duplicate_research_note=dup_note,
        research_outcomes=outcomes,
        recommended_next_research=next_strings,
        recommendations=recommendations,
        brief_opportunities=brief_opportunities,
        learning_loops=learning_loops,
        what_happens_next=what_next,
        autonomous_research=autonomous,
        opportunities=opportunities,
        funnel=counts,
    )
