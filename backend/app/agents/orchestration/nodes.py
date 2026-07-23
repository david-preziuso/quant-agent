"""Orchestration agent nodes — full pipeline through reporting."""

from __future__ import annotations

from typing import Any
from uuid import UUID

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

    async def work() -> dict[str, Any]:
        from app.agents.hypothesis import HypothesisGenerationAgent
        from app.schemas.agents import HypothesisRequest
        from app.schemas.domain import MarketAnomaly, ResearchOpportunity

        anomalies = [
            MarketAnomaly.model_validate(a) for a in (state.get("anomalies") or [])
        ]
        opportunities = [
            ResearchOpportunity.model_validate(o)
            for o in (state.get("opportunities") or [])
        ]
        agent = HypothesisGenerationAgent()
        batch = await agent.run(
            session,
            HypothesisRequest(
                anomalies=anomalies,
                opportunities=opportunities,
                max_hypotheses=int(state["max_hypotheses"]),
            ),
            research_run_id=run_id,
            persist=True,
        )
        hypotheses = [h.model_dump(mode="json") for h in batch.hypotheses]
        return {
            "hypotheses": hypotheses,
            "output_summary": {
                "hypotheses_generated": len(hypotheses),
                "types": [h.get("hypothesis_type") for h in hypotheses],
                "from_opportunities": len(opportunities),
            },
            "decision": f"Generated {len(hypotheses)} hypotheses",
        }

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
    counts = dict(state.get("counts") or {})
    counts["hypotheses_generated"] = len(result["hypotheses"])
    await update_run_state(session, run_id, ResearchRunState.HYPOTHESES_GENERATED, counts=counts)
    return {
        "state": ResearchRunState.HYPOTHESES_GENERATED.value,
        "hypotheses": result["hypotheses"],
        "active_hypothesis_ids": [h["hypothesis_id"] for h in result["hypotheses"]],
        "counts": counts,
    }


async def memory_node(state: GraphState, session: AsyncSession) -> GraphState:
    run_id = UUID(state["research_run_id"])

    async def work() -> dict[str, Any]:
        from app.agents.memory import ResearchMemoryAgent
        from app.schemas.agents import SimilarityQuery
        from app.schemas.domain import Hypothesis

        agent = ResearchMemoryAgent()
        decisions = []
        skipped = 0
        for h_data in state.get("hypotheses") or []:
            hypothesis = Hypothesis.model_validate(h_data)
            decision = await agent.run(
                session,
                SimilarityQuery(hypothesis=hypothesis),
                persist_embedding=True,
            )
            if decision.action == MemoryAction.SKIP:
                skipped += 1
                await _set_hypothesis_outcome(
                    session,
                    hypothesis.hypothesis_id,
                    HypothesisPipelineOutcome.SKIPPED_DUPLICATE,
                    decision.reason,
                )
            decisions.append(decision.model_dump(mode="json"))
        return {
            "memory_decisions": decisions,
            "skipped": skipped,
            "output_summary": {
                "decisions": len(decisions),
                "duplicates_skipped": skipped,
            },
            "decision": f"Memory: {skipped} duplicates skipped",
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
    active = [
        d["hypothesis_id"]
        for d in result["memory_decisions"]
        if d["action"] != MemoryAction.SKIP.value
    ]
    return {
        "memory_decisions": result["memory_decisions"],
        "active_hypothesis_ids": active,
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
                    PlanningRequest(hypothesis=hypothesis),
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
            "output_summary": {"strategies_backtested": len(results)},
            "decision": f"Completed {len(results)} backtests",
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
        promising = needs = rejected = passed = 0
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
            evaluations.append(evaluation.model_dump(mode="json"))
        return {
            "evaluations": evaluations,
            "promising": promising,
            "needs": needs,
            "rejected": rejected,
            "passed": passed,
            "output_summary": {
                "promising": promising,
                "needs_more_research": needs,
                "rejected": rejected,
            },
            "decision": (
                f"Critic: {promising} promising, {needs} need more research, {rejected} rejected"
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
