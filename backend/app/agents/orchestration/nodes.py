"""Stub agent nodes for Phase 1 orchestration.

Real implementations land in later phases; stubs produce structured placeholder
outputs and persist agent_activity rows so the state machine is end-to-end testable.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.orchestration.activity import complete_activity, start_activity, update_run_state
from app.agents.orchestration.state import GraphState
from app.config import get_settings
from app.logging_config import get_logger
from app.schemas.domain import (
    AgentActivityStatus,
    ConditionOperator,
    EvaluationStatus,
    FeatureName,
    HypothesisType,
    MemoryAction,
    ResearchRunState,
)

logger = get_logger(__name__)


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
        return {
            "anomalies": anomalies,
            "assets_analyzed": result.assets_analyzed,
            "output_summary": {
                "anomalies_detected": len(anomalies),
                "assets_analyzed": result.assets_analyzed,
                "by_type": _count_by_type(anomalies),
            },
            "decision": f"Detected {len(anomalies)} anomalies across {result.assets_analyzed} assets",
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
    await update_run_state(
        session, run_id, ResearchRunState.OPPORTUNITIES_DETECTED, counts=counts
    )
    return {
        "state": ResearchRunState.OPPORTUNITIES_DETECTED.value,
        "anomalies": result["anomalies"],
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
        hypotheses = []
        for anomaly in (state.get("anomalies") or [])[: state["max_hypotheses"]]:
            hid = str(uuid4())
            hypotheses.append(
                {
                    "hypothesis_id": hid,
                    "title": f"[STUB] Volume-confirmed momentum — {anomaly['symbol']}",
                    "hypothesis_statement": (
                        f"Assets like {anomaly['symbol']} with volume > 2σ above 30-day average "
                        "and positive 5-day momentum may show positive excess returns over 10 days."
                    ),
                    "rationale": "Stub hypothesis derived from monitoring anomaly.",
                    "hypothesis_type": HypothesisType.VOLUME_CONFIRMED_MOMENTUM.value,
                    "asset_universe": [anomaly["symbol"]],
                    "signal_conditions": [
                        {
                            "feature": FeatureName.VOLUME_ZSCORE_30D.value,
                            "operator": ConditionOperator.GT.value,
                            "value": 2.0,
                        },
                        {
                            "feature": FeatureName.RETURN_5D.value,
                            "operator": ConditionOperator.GT.value,
                            "value": 0.0,
                        },
                    ],
                    "expected_behavior": "Positive excess return vs SPY over holding period",
                    "holding_period": 10,
                    "benchmark": "SPY",
                    "confidence": 0.6,
                    "source_anomalies": [anomaly["anomaly_id"]],
                }
            )
        return {
            "hypotheses": hypotheses,
            "output_summary": {"hypotheses_generated": len(hypotheses)},
            "decision": f"Generated {len(hypotheses)} stub hypotheses",
        }

    result = await _run_with_retries(
        session,
        run_id,
        "HypothesisGenerationAgent",
        {"anomaly_count": len(state.get("anomalies") or [])},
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
        decisions = []
        skipped = 0
        # Stub: always PROCEED (duplicate detection in Phase 7)
        for h in state.get("hypotheses") or []:
            decisions.append(
                {
                    "hypothesis_id": h["hypothesis_id"],
                    "action": MemoryAction.PROCEED.value,
                    "similar_hypothesis_ids": [],
                    "similar_run_ids": [],
                    "reason": "[STUB] No historical similarity check yet",
                }
            )
        return {
            "memory_decisions": decisions,
            "skipped": skipped,
            "output_summary": {
                "decisions": len(decisions),
                "duplicates_skipped": skipped,
            },
            "decision": f"Memory: {skipped} duplicates skipped (stub)",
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
        plans = []
        today = date.today()
        active = set(state.get("active_hypothesis_ids") or [])
        for h in state.get("hypotheses") or []:
            if h["hypothesis_id"] not in active:
                continue
            plans.append(
                {
                    "plan_id": str(uuid4()),
                    "hypothesis_id": h["hypothesis_id"],
                    "asset_universe": h["asset_universe"],
                    "required_features": [
                        FeatureName.VOLUME_ZSCORE_30D.value,
                        FeatureName.RETURN_5D.value,
                    ],
                    "entry_rules": {
                        "conditions": h["signal_conditions"],
                        "logic": "AND",
                        "side": "LONG",
                    },
                    "exit_rules": {
                        "holding_period_days": h["holding_period"],
                        "stop_loss_pct": None,
                        "take_profit_pct": None,
                        "conditions": [],
                        "logic": "OR",
                    },
                    "holding_period": h["holding_period"],
                    "backtest_start": (today - timedelta(days=365 * 3)).isoformat(),
                    "backtest_end": today.isoformat(),
                    "benchmark": h.get("benchmark", "SPY"),
                    "transaction_cost_bps": 5.0,
                    "walk_forward": {"enabled": False, "train_days": 252, "test_days": 63, "step_days": 21},
                    "evaluation_metrics": [
                        "total_return",
                        "cagr",
                        "sharpe",
                        "sortino",
                        "max_drawdown",
                        "win_rate",
                        "n_trades",
                        "excess_return",
                    ],
                }
            )
        return {
            "plans": plans,
            "output_summary": {"plans_created": len(plans)},
            "decision": f"Created {len(plans)} stub research plans",
        }

    result = await _run_with_retries(
        session,
        run_id,
        "ResearchPlanningAgent",
        {"active_hypotheses": len(state.get("active_hypothesis_ids") or [])},
        work,
    )
    await update_run_state(session, run_id, ResearchRunState.RESEARCH_PLANNED)
    return {
        "state": ResearchRunState.RESEARCH_PLANNED.value,
        "plans": result["plans"],
    }


async def backtesting_node(state: GraphState, session: AsyncSession) -> GraphState:
    run_id = UUID(state["research_run_id"])
    await update_run_state(session, run_id, ResearchRunState.BACKTESTING)

    async def work() -> dict[str, Any]:
        results = []
        for plan in state.get("plans") or []:
            results.append(
                {
                    "result_id": str(uuid4()),
                    "plan_id": plan["plan_id"],
                    "hypothesis_id": plan["hypothesis_id"],
                    "config_snapshot": plan,
                    "metrics": {
                        "total_return": 0.05,
                        "cagr": 0.016,
                        "sharpe": 0.4,
                        "sortino": 0.55,
                        "max_drawdown": -0.12,
                        "win_rate": 0.52,
                        "n_trades": 24,
                        "average_trade_return": 0.002,
                        "volatility": 0.15,
                        "benchmark_return": 0.04,
                        "excess_return": 0.01,
                    },
                    "trades": [],
                    "equity_curve": [],
                }
            )
        return {
            "backtest_results": results,
            "output_summary": {"strategies_backtested": len(results)},
            "decision": f"Completed {len(results)} stub backtests",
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
    }


async def critic_node(state: GraphState, session: AsyncSession) -> GraphState:
    run_id = UUID(state["research_run_id"])
    await update_run_state(session, run_id, ResearchRunState.EVALUATING)

    async def work() -> dict[str, Any]:
        evaluations = []
        promising = needs = rejected = passed = 0
        for i, result in enumerate(state.get("backtest_results") or []):
            if i == 0:
                status = EvaluationStatus.PROMISING
                score = 72
                promising += 1
                passed += 1
            elif i == 1:
                status = EvaluationStatus.NEEDS_MORE_RESEARCH
                score = 48
                needs += 1
            else:
                status = EvaluationStatus.REJECTED
                score = 25
                rejected += 1
            evaluations.append(
                {
                    "evaluation_id": str(uuid4()),
                    "hypothesis_id": result["hypothesis_id"],
                    "validation_score": score,
                    "status": status.value,
                    "strengths": ["[STUB] Placeholder strength"],
                    "weaknesses": ["[STUB] Placeholder weakness — not a real validation"],
                    "risk_flags": ["STUB_DATA"],
                    "recommended_next_steps": ["Replace stub critic with real evaluation (Phase 6)"],
                }
            )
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
        reports = []
        hyp_by_id = {h["hypothesis_id"]: h for h in (state.get("hypotheses") or [])}
        eval_by_id = {e["hypothesis_id"]: e for e in (state.get("evaluations") or [])}
        for hid in state.get("active_hypothesis_ids") or []:
            h = hyp_by_id.get(hid)
            ev = eval_by_id.get(hid)
            if not h or not ev:
                continue
            reports.append(
                {
                    "report_id": str(uuid4()),
                    "hypothesis_id": hid,
                    "research_run_id": state["research_run_id"],
                    "status": ev["status"],
                    "title": h["title"],
                    "why_investigated": "[STUB] Triggered by market monitoring anomaly",
                    "triggering_anomaly_summary": "[STUB] See linked anomalies",
                    "experiment_design": "[STUB] See research plan",
                    "backtest_summary": "[STUB] Placeholder metrics — not investable",
                    "benchmark_comparison": "[STUB] vs SPY",
                    "critic_evaluation": f"[STUB] status={ev['status']} score={ev['validation_score']}",
                    "risks_and_limitations": "Stub pipeline; do not treat as investment advice.",
                    "final_assessment": (
                        f"Assessment: {ev['status']}. "
                        "This is not a guarantee of profitability."
                    ),
                }
            )
        return {
            "reports": reports,
            "output_summary": {"reports_generated": len(reports)},
            "decision": f"Generated {len(reports)} stub reports",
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
