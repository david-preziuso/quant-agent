"""Orchestration agent nodes — full pipeline through reporting."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.orchestration.activity import complete_activity, start_activity, update_run_state
from app.agents.orchestration.state import GraphState
from app.config import get_settings
from app.db.models import HypothesisRecord
from app.logging_config import get_logger
from app.schemas.domain import (
    AgentActivityStatus,
    EvaluationStatus,
    HypothesisPipelineOutcome,
    MemoryAction,
    ResearchRunState,
)

logger = get_logger(__name__)


async def followup_intake_node(state: GraphState, session: AsyncSession) -> GraphState:
    """Drain eligible queued follow-ups into child hypotheses (future-cycle only)."""
    run_id = UUID(state["research_run_id"])
    from app.services.followup.intake import intake_followups_for_run

    result = await intake_followups_for_run(
        session,
        research_run_id=run_id,
        process_followups=bool(state.get("process_followups")),
    )
    return {
        "followup_hypotheses": result["followup_hypotheses"],
        "followup_queue_ids": result["followup_queue_ids"],
        "followup_stats": {
            "considered": result["followups_considered"],
            "started": result["followups_started"],
            "failed": result["followups_failed"],
        },
    }


async def _set_hypothesis_outcome(
    session: AsyncSession,
    hypothesis_id: UUID | str,
    outcome: HypothesisPipelineOutcome,
    reason: str | None = None,
    *,
    status: str | None = None,
) -> None:
    hid = UUID(str(hypothesis_id))
    row = await session.get(HypothesisRecord, hid)
    if row is None:
        return
    row.pipeline_outcome = outcome.value
    if reason is not None:
        row.pipeline_reason = reason
    if status is not None:
        row.status = status
    elif outcome.value not in ("GENERATED", "ADVANCED_TO_BACKTESTING"):
        row.status = outcome.value
    await session.flush()


async def _run_with_retries(
    session: AsyncSession,
    research_run_id: UUID,
    agent_name: str,
    input_summary: dict[str, Any],
    work,
) -> dict[str, Any]:
    settings = get_settings()
    last_error: Exception | None = None
    for attempt in range(settings.max_agent_retries + 1):
        activity = await start_activity(
            session,
            research_run_id,
            agent_name,
            input_summary=input_summary,
            retry_count=attempt,
        )
        try:
            result = await work()
            await complete_activity(
                session,
                activity,
                status=AgentActivityStatus.SUCCEEDED,
                output_summary=result.get("output_summary", {}),
                decision=result.get("decision"),
            )
            return result
        except Exception as exc:  # noqa: BLE001 — stub boundary; persist then retry
            last_error = exc
            if isinstance(exc, SQLAlchemyError) and session.info.get("checkpoint"):
                # A dropped connection leaves the session unusable until rolled
                # back. Earlier steps are committed, so this only discards the
                # failed attempt; keep its activity row for the record.
                await session.rollback()
                session.add(activity)
            logger.warning(
                "agent_step_failed",
                agent=agent_name,
                attempt=attempt,
                error=str(exc),
                research_run_id=str(research_run_id),
            )
            await complete_activity(
                session,
                activity,
                status=AgentActivityStatus.RETRYING
                if attempt < settings.max_agent_retries
                else AgentActivityStatus.FAILED,
                error=str(exc),
            )
    raise RuntimeError(f"{agent_name} failed after retries: {last_error}")


async def monitoring_node(state: GraphState, session: AsyncSession) -> GraphState:
    run_id = UUID(state["research_run_id"])
    await update_run_state(session, run_id, ResearchRunState.MONITORING)

    async def work() -> dict[str, Any]:
        from app.agents.monitoring import MarketMonitoringAgent
        from app.schemas.agents import MonitoringRequest

        agent = MarketMonitoringAgent()
        result = await agent.run(
            session,
            MonitoringRequest(
                universe=list(state["universe"]),
                lookback_days=int(state["lookback_days"]),
            ),
            research_run_id=run_id,
            persist=True,
            max_anomalies=50,
        )
        anomalies = [a.model_dump(mode="json") for a in result.anomalies]
        opportunities = [o.model_dump(mode="json") for o in result.opportunities]
        return {
            "anomalies": anomalies,
            "opportunities": opportunities,
            "assets_analyzed": result.assets_analyzed,
            "output_summary": {
                "anomalies_detected": len(anomalies),
                "opportunities_identified": len(opportunities),
                "assets_analyzed": result.assets_analyzed,
                "by_type": _count_by_type(anomalies),
            },
            "decision": (
                f"Detected {len(anomalies)} anomalies / {len(opportunities)} opportunities "
                f"across {result.assets_analyzed} assets"
            ),
        }

    result = await _run_with_retries(
        session,
        run_id,
        "MarketMonitoringAgent",
        {"universe_size": len(state["universe"]), "lookback_days": state["lookback_days"]},
        work,
    )
    counts = dict(state.get("counts") or {})
    counts["assets_analyzed"] = result.get("assets_analyzed", len(state["universe"]))
    counts["anomalies_detected"] = len(result["anomalies"])
    counts["opportunities_identified"] = len(result.get("opportunities") or [])
    await update_run_state(
        session, run_id, ResearchRunState.OPPORTUNITIES_DETECTED, counts=counts
    )
    return {
        "state": ResearchRunState.OPPORTUNITIES_DETECTED.value,
        "anomalies": result["anomalies"],
        "opportunities": result.get("opportunities") or [],
        "counts": counts,
    }


def _count_by_type(anomalies: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for a in anomalies:
        key = a.get("anomaly_type", "UNKNOWN")
        out[key] = out.get(key, 0) + 1
    return out


async def hypothesis_node(state: GraphState, session: AsyncSession) -> GraphState:
    run_id = UUID(state["research_run_id"])
    await update_run_state(session, run_id, ResearchRunState.HYPOTHESES_GENERATED)

    followups = list(state.get("followup_hypotheses") or [])
    has_market_signal = bool(state.get("anomalies") or state.get("opportunities"))

    async def work() -> dict[str, Any]:
        from app.agents.hypothesis import HypothesisGenerationAgent
        from app.schemas.agents import HypothesisRequest
        from app.schemas.domain import MarketAnomaly, ResearchOpportunity, ResearchType

        if not has_market_signal:
            return {
                "hypotheses": [],
                "output_summary": {
                    "hypotheses_generated": 0,
                    "followups_merged": len(followups),
                },
                "decision": f"No new market hypotheses; {len(followups)} follow-ups ready",
            }

        anomalies = [
            MarketAnomaly.model_validate(a) for a in (state.get("anomalies") or [])
        ]
        opportunities = [
            ResearchOpportunity.model_validate(o)
            for o in (state.get("opportunities") or [])
        ]
        agent = HypothesisGenerationAgent()
        from app.services.family_saturation import compute_family_saturation

        family_saturation = await compute_family_saturation(session)
        batch = await agent.run(
            session,
            HypothesisRequest(
                anomalies=anomalies,
                opportunities=opportunities,
                max_hypotheses=int(state["max_hypotheses"]),
                family_saturation=family_saturation,
            ),
            research_run_id=run_id,
            persist=True,
        )
        hypotheses = [h.model_dump(mode="json") for h in batch.hypotheses]
        for h in hypotheses:
            h.setdefault("research_type", ResearchType.NEW.value)
        return {
            "hypotheses": hypotheses,
            "output_summary": {
                "hypotheses_generated": len(hypotheses),
                "types": [h.get("hypothesis_type") for h in hypotheses],
                "from_opportunities": len(opportunities),
                "followups_merged": len(followups),
            },
            "decision": (
                f"Generated {len(hypotheses)} new hypotheses; "
                f"merged {len(followups)} follow-ups"
            ),
        }

    if has_market_signal:
        result = await _run_with_retries(
            session,
            run_id,
            "HypothesisGenerationAgent",
            {
                "anomaly_count": len(state.get("anomalies") or []),
                "opportunity_count": len(state.get("opportunities") or []),
            },
            work,
        )
        new_hyps = result["hypotheses"]
    else:
        new_hyps = []

    merged = list(new_hyps) + list(followups)
    counts = dict(state.get("counts") or {})
    counts["hypotheses_generated"] = len(merged)
    await update_run_state(session, run_id, ResearchRunState.HYPOTHESES_GENERATED, counts=counts)
    return {
        "state": ResearchRunState.HYPOTHESES_GENERATED.value,
        "hypotheses": merged,
        "active_hypothesis_ids": [h["hypothesis_id"] for h in merged],
        "counts": counts,
    }


async def memory_node(state: GraphState, session: AsyncSession) -> GraphState:
    run_id = UUID(state["research_run_id"])

    async def work() -> dict[str, Any]:
        from app.agents.memory import ResearchMemoryAgent
        from app.config import get_settings
        from app.schemas.agents import SimilarityQuery
        from app.schemas.domain import (
            EvaluationStatus,
            Hypothesis,
            OpportunityPriority,
            RecommendedResearch,
            RecommendationStatus,
        )
        from app.services.brief.recommendations import generate_and_persist_recommendations
        from app.services.followup.same_run import (
            build_experiment_spec,
            materialize_same_run_followups,
        )
        from app.services.memory_followup import follow_up_fingerprint
        from app.services.universe import get_universe_symbols

        agent = ResearchMemoryAgent()
        decisions = []
        skipped = 0
        follow_ups = 0
        duplicate_rejected = 0
        memory_matches = 0
        novel = 0
        pending_recs: list[RecommendedResearch] = []
        seen_follow_up_keys: set[str] = set()
        hyp_objs: list[Hypothesis] = []
        universe = get_universe_symbols()

        for h_data in state.get("hypotheses") or []:
            hypothesis = Hypothesis.model_validate(h_data)
            hyp_objs.append(hypothesis)
            decision = await agent.run(
                session,
                SimilarityQuery(hypothesis=hypothesis),
                persist_embedding=True,
            )
            action = decision.action

            if action in {
                MemoryAction.SKIP,
                MemoryAction.FOLLOW_UP,
                MemoryAction.DUPLICATE_REJECT,
            }:
                memory_matches += 1

            if action == MemoryAction.FOLLOW_UP:
                follow_ups += 1
                await _set_hypothesis_outcome(
                    session,
                    hypothesis.hypothesis_id,
                    HypothesisPipelineOutcome.FOLLOW_UP_CREATED,
                    decision.reason,
                )
                key = follow_up_fingerprint(
                    decision.follow_up_kind,
                    decision.previous_hypothesis_id or hypothesis.hypothesis_id,
                    hypothesis.hypothesis_type,
                )
                if key not in seen_follow_up_keys and decision.follow_up_title:
                    seen_follow_up_keys.add(key)
                    cls = None
                    if decision.previous_classification:
                        try:
                            cls = EvaluationStatus(decision.previous_classification)
                        except ValueError:
                            cls = None
                    expand = decision.follow_up_kind in {
                        "EXPAND_CROSS_SECTION",
                        "EVENT_MATCHED_BENCHMARK",
                    } or "cross-sectional" in (decision.follow_up_proposed_change or "").lower()
                    multi = decision.follow_up_kind in {
                        "EXPAND_CROSS_SECTION",
                        "PARAMETER_SENSITIVITY",
                    } or "1-" in (decision.follow_up_proposed_change or "")
                    prior_sym = None
                    if decision.previous_metrics is not None:
                        # Prefer prior asset from memory metadata lineage
                        pass
                    # prior universe may be in decision lineage
                    prior_title = decision.previous_title
                    if decision.lineage and decision.lineage.get("matched_prior_hypothesis_id"):
                        pass
                    # Infer prior symbol from previous_title like "… — AMD" / "- JNJ"
                    if prior_title:
                        for token in reversed(prior_title.replace("—", "-").split("-")):
                            t = token.strip()
                            if t.isupper() and 1 <= len(t) <= 5:
                                prior_sym = t
                                break
                    spec = build_experiment_spec(
                        follow_up_kind=decision.follow_up_kind,
                        parent=hypothesis,
                        expand_universe=expand or decision.follow_up_kind == "EXPAND_CROSS_SECTION",
                        multi_horizon=multi or expand,
                        validation_stage=(
                            "OUT_OF_SAMPLE"
                            if decision.follow_up_kind == "ROBUSTNESS_OOS"
                            else "DISCOVERY"
                        ),
                        universe_symbols=universe,
                        prior_hypothesis_id=(
                            str(decision.previous_hypothesis_id)
                            if decision.previous_hypothesis_id
                            else None
                        ),
                        prior_title=prior_title,
                        prior_symbol=prior_sym,
                        prior_classification=decision.previous_classification,
                        similarity=decision.similarity_score,
                        unresolved_reason=decision.unresolved_reason,
                    )
                    pending_recs.append(
                        RecommendedResearch(
                            research_run_id=run_id,
                            source_hypothesis_id=hypothesis.hypothesis_id,
                            source_opportunity_id=hypothesis.source_opportunity_id,
                            title=decision.follow_up_title,
                            research_question=decision.follow_up_research_question or "",
                            rationale=decision.follow_up_rationale or decision.reason,
                            proposed_change=decision.follow_up_proposed_change or "",
                            priority=OpportunityPriority.HIGH,
                            status=RecommendationStatus.PROPOSED,
                            grounded_metrics={
                                **(decision.previous_metrics or {}),
                                "similarity_score": float(decision.similarity_score or 0),
                                "prior_n_trades": float(decision.previous_n_trades or 0),
                            },
                            source_classification=cls,
                            experiment_spec=spec,
                        )
                    )
            elif action in {MemoryAction.SKIP, MemoryAction.DUPLICATE_REJECT}:
                if action == MemoryAction.DUPLICATE_REJECT:
                    duplicate_rejected += 1
                    outcome = HypothesisPipelineOutcome.DUPLICATE_REJECTED
                else:
                    skipped += 1
                    outcome = HypothesisPipelineOutcome.SKIPPED_DUPLICATE
                await _set_hypothesis_outcome(
                    session,
                    hypothesis.hypothesis_id,
                    outcome,
                    decision.reason,
                )
            else:
                novel += 1

            decisions.append(decision.model_dump(mode="json"))

        if pending_recs:
            await generate_and_persist_recommendations(
                session,
                research_run_id=run_id,
                items=pending_recs,
                append=True,
            )

        child_hyps: list[dict[str, Any]] = []
        same_run_started = 0
        same_run_failed = 0
        same_run_queue_ids: list[str] = []
        settings = get_settings()
        if pending_recs and settings.autonomous_followups_enabled:
            materialized = await materialize_same_run_followups(
                session,
                research_run_id=run_id,
                parent_hypotheses=hyp_objs,
            )
            child_hyps = list(materialized.get("child_hypotheses") or [])
            same_run_started = int(materialized.get("started") or 0)
            same_run_failed = int(materialized.get("failed") or 0)
            same_run_queue_ids = list(materialized.get("queue_ids") or [])

        return {
            "memory_decisions": decisions,
            "skipped": skipped,
            "follow_ups": follow_ups,
            "duplicate_rejected": duplicate_rejected,
            "memory_matches": memory_matches,
            "novel": novel,
            "child_hypotheses": child_hyps,
            "same_run_started": same_run_started,
            "same_run_failed": same_run_failed,
            "same_run_queue_ids": same_run_queue_ids,
            "output_summary": {
                "decisions": len(decisions),
                "duplicates_skipped": skipped,
                "follow_ups_created": follow_ups,
                "duplicate_rejected": duplicate_rejected,
                "memory_matches": memory_matches,
                "novel_hypotheses": novel,
                "same_run_followups_started": same_run_started,
                "same_run_followups_failed": same_run_failed,
            },
            "decision": (
                f"Memory: {follow_ups} follow-ups, {same_run_started} same-run executions, "
                f"{duplicate_rejected} rejected dupes, {skipped} legacy skips, {novel} novel"
            ),
        }

    result = await _run_with_retries(
        session,
        run_id,
        "ResearchMemory",
        {"hypothesis_count": len(state.get("hypotheses") or [])},
        work,
    )
    counts = dict(state.get("counts") or {})
    counts["duplicates_skipped"] = result["skipped"]
    counts["follow_ups_created"] = result.get("follow_ups", 0)
    counts["followups_generated"] = result.get("follow_ups", 0)
    counts["duplicate_rejected"] = result.get("duplicate_rejected", 0)
    counts["memory_matches"] = result.get("memory_matches", 0)
    counts["novel_hypotheses"] = result.get("novel", 0)
    counts["followups_executed"] = result.get("same_run_started", 0)
    counts["followups_queued"] = result.get("same_run_started", 0)
    counts["failed_experiments"] = (
        int(counts.get("failed_experiments") or 0) + int(result.get("same_run_failed") or 0)
    )
    dispositions = dict(counts.get("dispositions") or {})
    dispositions["FOLLOW_UP_CREATED"] = dispositions.get("FOLLOW_UP_CREATED", 0) + result.get(
        "follow_ups", 0
    )
    dispositions["DUPLICATE_REJECTED"] = dispositions.get("DUPLICATE_REJECTED", 0) + result.get(
        "duplicate_rejected", 0
    )
    dispositions["MEMORY_REUSED"] = dispositions.get("MEMORY_REUSED", 0) + result.get("skipped", 0)
    dispositions["FOLLOW_UP_EXECUTING"] = result.get("same_run_started", 0)
    counts["dispositions"] = dispositions

    terminal_actions = {
        MemoryAction.SKIP.value,
        MemoryAction.FOLLOW_UP.value,
        MemoryAction.DUPLICATE_REJECT.value,
    }
    # Novel / EXTEND / PROCEED remain active
    active = [
        d["hypothesis_id"]
        for d in result["memory_decisions"]
        if d["action"] not in terminal_actions
    ]
    # Same-run child follow-ups enter the validation→backtest path
    child_hyps = list(result.get("child_hypotheses") or [])
    for ch in child_hyps:
        hid = ch.get("hypothesis_id")
        if hid and str(hid) not in {str(x) for x in active}:
            active.append(hid)

    merged_hyps = list(state.get("hypotheses") or []) + child_hyps
    followup_queue_ids = list(state.get("followup_queue_ids") or [])
    for qid in result.get("same_run_queue_ids") or []:
        if qid not in followup_queue_ids:
            followup_queue_ids.append(qid)
    return {
        "memory_decisions": result["memory_decisions"],
        "hypotheses": merged_hyps,
        "active_hypothesis_ids": active,
        "counts": counts,
        "followup_queue_ids": followup_queue_ids,
    }


async def validation_node(state: GraphState, session: AsyncSession) -> GraphState:
    """Validate active hypotheses for consistency; one regeneration attempt on failure."""
    run_id = UUID(state["research_run_id"])

    async def work() -> dict[str, Any]:
        from app.agents.hypothesis import HypothesisGenerationAgent
        from app.agents.orchestration.activity import complete_activity, start_activity
        from app.schemas.domain import Hypothesis, MarketAnomaly, ResearchOpportunity
        from app.services.hypothesis_validation import validate_hypothesis_consistency

        anomalies = [
            MarketAnomaly.model_validate(a) for a in (state.get("anomalies") or [])
        ]
        opportunities = [
            ResearchOpportunity.model_validate(o)
            for o in (state.get("opportunities") or [])
        ]
        opp_by_id = {str(o.opportunity_id): o for o in opportunities}
        anomaly_by_id = {str(a.anomaly_id): a for a in anomalies}

        active = {str(x) for x in (state.get("active_hypothesis_ids") or [])}
        hypotheses = [Hypothesis.model_validate(h) for h in (state.get("hypotheses") or [])]
        hyp_map = {str(h.hypothesis_id): h for h in hypotheses}

        agent = HypothesisGenerationAgent()
        invalid = 0
        still_active: list[str] = []
        updated_hyps: list[Hypothesis] = list(hypotheses)

        for hid in list(active):
            h = hyp_map.get(hid)
            if h is None:
                continue

            opp = None
            if h.source_opportunity_id is not None:
                opp = opp_by_id.get(str(h.source_opportunity_id))
            linked_anomalies = [
                anomaly_by_id[str(aid)]
                for aid in h.source_anomalies
                if str(aid) in anomaly_by_id
            ]
            if opp is None and linked_anomalies:
                # Fall back to first matching opportunity by symbol
                sym = linked_anomalies[0].symbol
                opp = next((o for o in opportunities if o.symbol == sym), None)

            # Follow-up children may lack a linked opportunity; validate signals only.
            is_followup = bool(
                h.parent_hypothesis_id
                or int(h.research_generation or 0) > 0
            )
            ok, failures = validate_hypothesis_consistency(
                h,
                opportunity=None if is_followup else opp,
                anomalies=None if is_followup else (linked_anomalies or None),
            )
            if is_followup and not h.signal_conditions:
                ok, failures = False, ["Follow-up missing signal conditions"]
            elif is_followup and h.signal_conditions:
                ok, failures = True, []
            if ok:
                still_active.append(hid)
                continue

            feedback = "; ".join(failures)
            activity = await start_activity(
                session,
                run_id,
                "HypothesisValidationAgent",
                input_summary={
                    "hypothesis_id": hid,
                    "failures": failures,
                },
            )
            await complete_activity(
                session,
                activity,
                status=AgentActivityStatus.FAILED,
                output_summary={"valid": False, "failures": failures},
                decision=f"Consistency validation failed: {feedback}",
                error=feedback,
            )

            # One regeneration attempt
            try:
                primary_anomaly = linked_anomalies[0] if linked_anomalies else None
                regenerated = await agent.regenerate(
                    session,
                    opportunity=opp,
                    anomaly=primary_anomaly,
                    feedback=feedback,
                    previous=h,
                    research_run_id=run_id,
                    persist=True,
                )
                ok2, failures2 = validate_hypothesis_consistency(
                    regenerated,
                    opportunity=opp,
                    anomalies=linked_anomalies or None,
                )
                if ok2:
                    # Supersede previous in map; mark parent invalid-ish as regenerated
                    await _set_hypothesis_outcome(
                        session,
                        h.hypothesis_id,
                        HypothesisPipelineOutcome.INVALID_HYPOTHESIS,
                        f"Superseded after regeneration. Original failures: {feedback}",
                        status="INVALID_HYPOTHESIS",
                    )
                    updated_hyps = [
                        x for x in updated_hyps if str(x.hypothesis_id) != hid
                    ] + [regenerated]
                    hyp_map[str(regenerated.hypothesis_id)] = regenerated
                    still_active.append(str(regenerated.hypothesis_id))
                    regen_activity = await start_activity(
                        session,
                        run_id,
                        "HypothesisValidationAgent",
                        input_summary={
                            "hypothesis_id": str(regenerated.hypothesis_id),
                            "parent_hypothesis_id": hid,
                        },
                    )
                    await complete_activity(
                        session,
                        regen_activity,
                        status=AgentActivityStatus.SUCCEEDED,
                        output_summary={"valid": True, "regenerated": True},
                        decision="Regenerated hypothesis passed consistency validation",
                    )
                else:
                    reason = "; ".join(failures2) if failures2 else feedback
                    await _set_hypothesis_outcome(
                        session,
                        h.hypothesis_id,
                        HypothesisPipelineOutcome.INVALID_HYPOTHESIS,
                        reason,
                        status="INVALID_HYPOTHESIS",
                    )
                    await _set_hypothesis_outcome(
                        session,
                        regenerated.hypothesis_id,
                        HypothesisPipelineOutcome.INVALID_HYPOTHESIS,
                        reason,
                        status="INVALID_HYPOTHESIS",
                    )
                    updated_hyps.append(regenerated)
                    invalid += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "hypothesis_regeneration_failed",
                    hypothesis_id=hid,
                    error=str(exc),
                )
                await _set_hypothesis_outcome(
                    session,
                    h.hypothesis_id,
                    HypothesisPipelineOutcome.INVALID_HYPOTHESIS,
                    feedback,
                    status="INVALID_HYPOTHESIS",
                )
                invalid += 1

        return {
            "hypotheses": [h.model_dump(mode="json") for h in updated_hyps],
            "active_hypothesis_ids": still_active,
            "invalid": invalid,
            "output_summary": {
                "active_after_validation": len(still_active),
                "invalid_hypotheses": invalid,
            },
            "decision": (
                f"Validation: {len(still_active)} active, {invalid} invalid hypotheses"
            ),
        }

    result = await _run_with_retries(
        session,
        run_id,
        "HypothesisValidationAgent",
        {"active_hypotheses": len(state.get("active_hypothesis_ids") or [])},
        work,
    )
    counts = dict(state.get("counts") or {})
    counts["invalid_hypotheses"] = int(counts.get("invalid_hypotheses") or 0) + int(
        result.get("invalid") or 0
    )
    return {
        "hypotheses": result["hypotheses"],
        "active_hypothesis_ids": result["active_hypothesis_ids"],
        "counts": counts,
    }


async def planning_node(state: GraphState, session: AsyncSession) -> GraphState:
    run_id = UUID(state["research_run_id"])
    await update_run_state(session, run_id, ResearchRunState.RESEARCH_PLANNED)

    async def work() -> dict[str, Any]:
        from app.agents.planning import ResearchPlanningAgent
        from app.schemas.agents import PlanningRequest
        from app.schemas.domain import Hypothesis

        agent = ResearchPlanningAgent()
        active = {str(x) for x in (state.get("active_hypothesis_ids") or [])}
        plans = []
        advanced = 0
        for h in state.get("hypotheses") or []:
            hid = str(h["hypothesis_id"])
            if hid not in active:
                continue
            hypothesis = Hypothesis.model_validate(h)
            try:
                plan = await agent.run(
                    session,
                    PlanningRequest(
                        hypothesis=hypothesis,
                        experiment_spec=dict(h.get("experiment_spec") or {}),
                    ),
                    research_run_id=run_id,
                    persist=True,
                )
                plans.append(plan.model_dump(mode="json"))
                await _set_hypothesis_outcome(
                    session,
                    hypothesis.hypothesis_id,
                    HypothesisPipelineOutcome.ADVANCED_TO_BACKTESTING,
                    "Research plan created; advancing to backtesting",
                    status="ADVANCED_TO_BACKTESTING",
                )
                advanced += 1
            except Exception as exc:  # noqa: BLE001 — record outcome, continue others
                logger.warning(
                    "planning_failed_for_hypothesis",
                    hypothesis_id=hid,
                    error=str(exc),
                )
                await _set_hypothesis_outcome(
                    session,
                    hypothesis.hypothesis_id,
                    HypothesisPipelineOutcome.RESEARCH_PLANNING_FAILED,
                    str(exc),
                )
        return {
            "plans": plans,
            "advanced": advanced,
            "output_summary": {
                "plans_created": len(plans),
                "hypotheses_advanced_to_backtesting": advanced,
            },
            "decision": f"Created {len(plans)} research plans",
        }

    result = await _run_with_retries(
        session,
        run_id,
        "ResearchPlanningAgent",
        {"active_hypotheses": len(state.get("active_hypothesis_ids") or [])},
        work,
    )
    counts = dict(state.get("counts") or {})
    counts["hypotheses_advanced_to_backtesting"] = result.get("advanced", len(result["plans"]))
    await update_run_state(session, run_id, ResearchRunState.RESEARCH_PLANNED, counts=counts)
    return {
        "state": ResearchRunState.RESEARCH_PLANNED.value,
        "plans": result["plans"],
        "counts": counts,
        "active_hypothesis_ids": [p["hypothesis_id"] for p in result["plans"]],
    }


async def backtesting_node(state: GraphState, session: AsyncSession) -> GraphState:
    run_id = UUID(state["research_run_id"])
    await update_run_state(session, run_id, ResearchRunState.BACKTESTING)

    async def work() -> dict[str, Any]:
        from app.agents.backtesting import BacktestingAgent
        from app.schemas.domain import ResearchPlan

        agent = BacktestingAgent()
        results = []
        failed = 0
        for plan_data in state.get("plans") or []:
            plan = ResearchPlan.model_validate(plan_data)
            try:
                result = await agent.run(
                    session,
                    plan,
                    research_run_id=run_id,
                    persist=True,
                )
                results.append(result.model_dump(mode="json"))
            except Exception as exc:  # noqa: BLE001 — record outcome per hypothesis
                failed += 1
                msg = str(exc)
                outcome = HypothesisPipelineOutcome.BACKTEST_FAILED
                lower = msg.lower()
                if "insufficient" in lower or "not enough" in lower or "no data" in lower:
                    outcome = HypothesisPipelineOutcome.INSUFFICIENT_DATA
                logger.warning(
                    "backtest_failed_for_hypothesis",
                    hypothesis_id=str(plan.hypothesis_id),
                    error=msg,
                )
                await _set_hypothesis_outcome(
                    session,
                    plan.hypothesis_id,
                    outcome,
                    msg,
                )
        return {
            "backtest_results": results,
            "failed": failed,
            "output_summary": {
                "strategies_backtested": len(results),
                "failed_experiments": failed,
            },
            "decision": f"Completed {len(results)} backtests ({failed} failed)",
        }

    result = await _run_with_retries(
        session,
        run_id,
        "BacktestingAgent",
        {"plan_count": len(state.get("plans") or [])},
        work,
    )
    counts = dict(state.get("counts") or {})
    counts["strategies_backtested"] = len(result["backtest_results"])
    counts["failed_experiments"] = int(counts.get("failed_experiments") or 0) + int(
        result.get("failed") or 0
    )
    await update_run_state(session, run_id, ResearchRunState.BACKTESTING, counts=counts)
    return {
        "state": ResearchRunState.BACKTESTING.value,
        "backtest_results": result["backtest_results"],
        "counts": counts,
        "active_hypothesis_ids": [r["hypothesis_id"] for r in result["backtest_results"]],
    }


async def critic_node(state: GraphState, session: AsyncSession) -> GraphState:
    run_id = UUID(state["research_run_id"])
    await update_run_state(session, run_id, ResearchRunState.EVALUATING)

    async def work() -> dict[str, Any]:
        from app.agents.critic import EvaluationCriticAgent
        from app.schemas.agents import CriticRequest
        from app.schemas.domain import BacktestResult, Hypothesis, ResearchPlan

        agent = EvaluationCriticAgent()
        hyp_by_id = {
            str(h["hypothesis_id"]): h for h in (state.get("hypotheses") or [])
        }
        plan_by_hid = {
            str(p["hypothesis_id"]): p for p in (state.get("plans") or [])
        }
        evaluations = []
        promising = needs = rejected = passed = insufficient = 0
        zero_event = 0
        for result_data in state.get("backtest_results") or []:
            result = BacktestResult.model_validate(result_data)
            hid = str(result.hypothesis_id)
            h_data = hyp_by_id.get(hid)
            p_data = plan_by_hid.get(hid)
            if not h_data or not p_data:
                await _set_hypothesis_outcome(
                    session,
                    result.hypothesis_id,
                    HypothesisPipelineOutcome.REJECTED_BEFORE_BACKTESTING,
                    "Missing hypothesis or plan for critic evaluation",
                )
                continue
            n_trades = int(result.metrics.n_trades or 0)
            event_count = int(
                result.metrics.event_count
                if result.metrics.event_count is not None
                else n_trades
            )
            if event_count <= 0 and n_trades <= 0:
                zero_event += 1
            evaluation = await agent.run(
                session,
                CriticRequest(
                    hypothesis=Hypothesis.model_validate(h_data),
                    plan=ResearchPlan.model_validate(p_data),
                    result=result,
                ),
                research_run_id=run_id,
                persist=True,
            )
            if evaluation.status == EvaluationStatus.PROMISING:
                promising += 1
                passed += 1
                outcome = HypothesisPipelineOutcome.PROMISING
            elif evaluation.status == EvaluationStatus.NEEDS_MORE_RESEARCH:
                needs += 1
                outcome = HypothesisPipelineOutcome.NEEDS_MORE_RESEARCH
            elif evaluation.status == EvaluationStatus.INSUFFICIENT_EVIDENCE:
                insufficient += 1
                outcome = HypothesisPipelineOutcome.INSUFFICIENT_EVIDENCE
            else:
                rejected += 1
                outcome = HypothesisPipelineOutcome.REJECTED
            rationale_bits = []
            if evaluation.weaknesses:
                rationale_bits.append("weaknesses: " + "; ".join(evaluation.weaknesses[:3]))
            if evaluation.risk_flags:
                rationale_bits.append("risks: " + "; ".join(evaluation.risk_flags[:3]))
            reason = (
                f"Critic classified as {evaluation.status.value} "
                f"(score={evaluation.validation_score}). "
                + (" ".join(rationale_bits) if rationale_bits else "No major weaknesses flagged.")
            )
            await _set_hypothesis_outcome(
                session,
                result.hypothesis_id,
                outcome,
                reason,
            )
            # Write completed follow-ups back into Research Memory embeddings
            research_type = str(h_data.get("research_type") or "").upper()
            if research_type == "FOLLOW_UP" or int(h_data.get("research_generation") or 0) > 0:
                from app.agents.memory.agent import ResearchMemoryAgent, embed_text

                hyp_obj = Hypothesis.model_validate(h_data)
                text = hyp_obj.hypothesis_statement or hyp_obj.title
                vector, model = embed_text(text)
                mem = ResearchMemoryAgent()
                await mem._persist_embedding(
                    session, hyp_obj.hypothesis_id, vector, model
                )
                row = await session.get(HypothesisRecord, result.hypothesis_id)
                if row is not None:
                    payload = dict(row.payload or {})
                    payload["last_evaluation_status"] = evaluation.status.value
                    payload["last_validation_score"] = evaluation.validation_score
                    payload["last_metrics"] = result.metrics.model_dump(mode="json")
                    payload["research_lineage"] = h_data.get("lineage") or payload.get(
                        "research_lineage"
                    )
                    row.payload = payload
                    await session.flush()
            evaluations.append(evaluation.model_dump(mode="json"))
        return {
            "evaluations": evaluations,
            "promising": promising,
            "needs": needs,
            "rejected": rejected,
            "passed": passed,
            "insufficient": insufficient,
            "zero_event": zero_event,
            "experiments_completed": len(evaluations),
            "output_summary": {
                "promising": promising,
                "needs_more_research": needs,
                "rejected": rejected,
                "insufficient_evidence": insufficient,
                "experiments_completed": len(evaluations),
                "zero_event_experiments": zero_event,
            },
            "decision": (
                f"Critic: {promising} promising, {needs} need more research, "
                f"{rejected} rejected, {insufficient} insufficient evidence, "
                f"{zero_event} zero-event"
            ),
        }

    result = await _run_with_retries(
        session,
        run_id,
        "EvaluationCriticAgent",
        {"backtest_count": len(state.get("backtest_results") or [])},
        work,
    )
    counts = dict(state.get("counts") or {})
    counts["promising"] = result["promising"]
    counts["needs_more_research"] = result["needs"]
    counts["rejected"] = result["rejected"]
    counts["passed_validation"] = result["passed"]
    counts["insufficient_evidence"] = result["insufficient"]
    counts["experiments_completed"] = result.get("experiments_completed", 0)
    counts["zero_event_experiments"] = result.get("zero_event", 0)
    ranked = [
        e["hypothesis_id"]
        for e in sorted(result["evaluations"], key=lambda x: x["validation_score"], reverse=True)
    ]
    await update_run_state(
        session,
        run_id,
        ResearchRunState.EVALUATING,
        counts=counts,
        ranked_finding_ids=ranked,
    )
    return {
        "state": ResearchRunState.EVALUATING.value,
        "evaluations": result["evaluations"],
        "counts": counts,
        "ranked_finding_ids": ranked,
    }


async def reporting_node(state: GraphState, session: AsyncSession) -> GraphState:
    run_id = UUID(state["research_run_id"])
    await update_run_state(session, run_id, ResearchRunState.REPORTING)

    async def work() -> dict[str, Any]:
        from app.agents.reporting import ReportingAgent
        from app.schemas.agents import ReportRequest
        from app.schemas.domain import (
            BacktestResult,
            EvaluationResult,
            Hypothesis,
            MarketAnomaly,
            ResearchPlan,
        )

        agent = ReportingAgent()
        hyp_by_id = {str(h["hypothesis_id"]): h for h in (state.get("hypotheses") or [])}
        plan_by_hid = {str(p["hypothesis_id"]): p for p in (state.get("plans") or [])}
        result_by_hid = {
            str(r["hypothesis_id"]): r for r in (state.get("backtest_results") or [])
        }
        eval_by_id = {str(e["hypothesis_id"]): e for e in (state.get("evaluations") or [])}
        anomalies = [
            MarketAnomaly.model_validate(a) for a in (state.get("anomalies") or [])
        ]
        reports = []
        for hid in state.get("active_hypothesis_ids") or []:
            hid_s = str(hid)
            h = hyp_by_id.get(hid_s)
            plan = plan_by_hid.get(hid_s)
            result = result_by_hid.get(hid_s)
            ev = eval_by_id.get(hid_s)
            if not h or not plan or not result or not ev:
                continue
            hypothesis = Hypothesis.model_validate(h)
            source_ids = {str(x) for x in hypothesis.source_anomalies}
            linked = [a for a in anomalies if str(a.anomaly_id) in source_ids] or anomalies[:3]
            report = await agent.run(
                session,
                ReportRequest(
                    research_run_id=run_id,
                    hypothesis=hypothesis,
                    anomalies=linked,
                    plan=ResearchPlan.model_validate(plan),
                    result=BacktestResult.model_validate(result),
                    evaluation=EvaluationResult.model_validate(ev),
                ),
                persist=True,
            )
            reports.append(report.model_dump(mode="json"))
        return {
            "reports": reports,
            "output_summary": {"reports_generated": len(reports)},
            "decision": f"Generated {len(reports)} reports",
        }

    result = await _run_with_retries(
        session,
        run_id,
        "ReportingAgent",
        {"active_hypotheses": len(state.get("active_hypothesis_ids") or [])},
        work,
    )
    return {
        "state": ResearchRunState.REPORTING.value,
        "reports": result["reports"],
    }


async def complete_node(state: GraphState, session: AsyncSession) -> GraphState:
    run_id = UUID(state["research_run_id"])
    await update_run_state(
        session,
        run_id,
        ResearchRunState.COMPLETED,
        counts=state.get("counts"),
        ranked_finding_ids=state.get("ranked_finding_ids"),
        completed=True,
    )
    logger.info(
        "research_run_completed",
        research_run_id=str(run_id),
        counts=state.get("counts"),
    )

    # Mark running follow-up queue items completed (or leave FAILED if already marked)
    try:
        from app.db.models import ResearchQueueRecord
        from app.services.followup import queue as queue_svc
        from app.services.followup.threads import refresh_thread_stats
        from sqlalchemy import select

        qids = [UUID(x) for x in (state.get("followup_queue_ids") or [])]
        for qid in qids:
            row = await session.get(ResearchQueueRecord, qid)
            if row and row.status == "RUNNING":
                await queue_svc.mark_completed(session, row)
                if row.research_thread_id:
                    await refresh_thread_stats(session, row.research_thread_id)
                from datetime import datetime, timezone
                from uuid import uuid4

                from app.db.models import AgentActivity

                now = datetime.now(timezone.utc)
                session.add(
                    AgentActivity(
                        id=uuid4(),
                        research_run_id=run_id,
                        agent_name="FollowUpIntakeAgent",
                        status=AgentActivityStatus.SUCCEEDED.value,
                        input_summary={
                            "event": "FOLLOWUP_COMPLETED",
                            "queue_item_id": str(qid),
                        },
                        output_summary={
                            "child_hypothesis_id": str(row.child_hypothesis_id)
                            if row.child_hypothesis_id
                            else None
                        },
                        decision="COMPLETED",
                        started_at=now,
                        completed_at=now,
                    )
                )
    except Exception as exc:  # noqa: BLE001
        logger.exception(
            "followup_complete_bookkeeping_failed",
            research_run_id=str(run_id),
            error=str(exc),
        )

    # Persist recommendations then select/queue for a *future* cycle
    try:
        from app.services.brief import assemble_research_brief
        from app.services.followup import select_and_queue_followups

        await assemble_research_brief(session, run_id, persist_recommendations=True)
        await select_and_queue_followups(session, run_id)
    except Exception as exc:  # noqa: BLE001
        logger.exception(
            "brief_recommendations_after_complete_failed",
            research_run_id=str(run_id),
            error=str(exc),
        )
    # Post-run CSV + PDF exports — never fail the research run
    try:
        from app.services.exports.csv_exporter import export_research_run_csv

        await export_research_run_csv(session, run_id)
    except Exception as exc:  # noqa: BLE001
        logger.exception(
            "csv_export_after_complete_failed",
            research_run_id=str(run_id),
            error=str(exc),
        )
    try:
        from app.services.exports.pdf_exporter import export_research_run_pdf

        await export_research_run_pdf(session, run_id)
    except Exception as exc:  # noqa: BLE001
        logger.exception(
            "pdf_export_after_complete_failed",
            research_run_id=str(run_id),
            error=str(exc),
        )
    return {"state": ResearchRunState.COMPLETED.value}


async def fail_node(state: GraphState, session: AsyncSession) -> GraphState:
    run_id = UUID(state["research_run_id"])
    await update_run_state(
        session,
        run_id,
        ResearchRunState.FAILED,
        error=state.get("error") or "Unknown orchestration failure",
        completed=True,
    )
    return {"state": ResearchRunState.FAILED.value}
