"""LangGraph orchestration graph for a research run."""

from __future__ import annotations

from uuid import UUID

from langgraph.graph import END, START, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.orchestration.nodes import (
    backtesting_node,
    complete_node,
    critic_node,
    fail_node,
    followup_intake_node,
    hypothesis_node,
    memory_node,
    monitoring_node,
    planning_node,
    reporting_node,
    validation_node,
)
from app.agents.orchestration.state import GraphState, initial_graph_state
from app.logging_config import get_logger

logger = get_logger(__name__)


def build_research_graph(session: AsyncSession, *, checkpoint: bool = False):
    """Compile the research workflow state machine with DB-bound nodes.

    With ``checkpoint`` the session is committed after every node, so a
    failure in a later node does not roll back the work of earlier ones.
    """

    def bind(node):
        async def run(state: GraphState) -> GraphState:
            out = await node(state, session)
            if checkpoint:
                await session.commit()
            return out

        return run

    followup_intake = bind(followup_intake_node)
    monitoring = bind(monitoring_node)
    hypothesis = bind(hypothesis_node)
    memory = bind(memory_node)
    validation = bind(validation_node)
    planning = bind(planning_node)
    backtesting = bind(backtesting_node)
    critic = bind(critic_node)
    reporting = bind(reporting_node)
    complete = bind(complete_node)
    fail = bind(fail_node)

    def route_after_monitoring(state: GraphState) -> str:
        if state.get("error"):
            return "fail"
        # Continue if new market signals OR queued follow-ups were started
        if state.get("anomalies") or state.get("followup_hypotheses"):
            return "hypothesis"
        return "complete"

    def route_after_hypothesis(state: GraphState) -> str:
        if state.get("error"):
            return "fail"
        if not state.get("hypotheses"):
            return "complete"
        return "memory"

    def route_after_memory(state: GraphState) -> str:
        if state.get("error"):
            return "fail"
        if not state.get("active_hypothesis_ids"):
            return "complete"
        return "validation"

    def route_after_validation(state: GraphState) -> str:
        if state.get("error"):
            return "fail"
        if not state.get("active_hypothesis_ids"):
            return "complete"
        return "planning"

    graph = StateGraph(GraphState)
    graph.add_node("followup_intake", followup_intake)
    graph.add_node("monitoring", monitoring)
    graph.add_node("hypothesis", hypothesis)
    graph.add_node("memory", memory)
    graph.add_node("validation", validation)
    graph.add_node("planning", planning)
    graph.add_node("backtesting", backtesting)
    graph.add_node("critic", critic)
    graph.add_node("reporting", reporting)
    graph.add_node("complete", complete)
    graph.add_node("fail", fail)

    graph.add_edge(START, "followup_intake")
    graph.add_edge("followup_intake", "monitoring")
    graph.add_conditional_edges(
        "monitoring",
        route_after_monitoring,
        {"hypothesis": "hypothesis", "complete": "complete", "fail": "fail"},
    )
    graph.add_conditional_edges(
        "hypothesis",
        route_after_hypothesis,
        {"memory": "memory", "complete": "complete", "fail": "fail"},
    )
    graph.add_conditional_edges(
        "memory",
        route_after_memory,
        {"validation": "validation", "complete": "complete", "fail": "fail"},
    )
    graph.add_conditional_edges(
        "validation",
        route_after_validation,
        {"planning": "planning", "complete": "complete", "fail": "fail"},
    )
    graph.add_edge("planning", "backtesting")
    graph.add_edge("backtesting", "critic")
    graph.add_edge("critic", "reporting")
    graph.add_edge("reporting", "complete")
    graph.add_edge("complete", END)
    graph.add_edge("fail", END)

    return graph.compile()


async def run_research_cycle(
    session: AsyncSession,
    *,
    research_run_id: UUID,
    trigger: str,
    universe: list[str],
    lookback_days: int,
    max_hypotheses: int,
    process_followups: bool = False,
    checkpoint: bool = False,
) -> GraphState:
    """Execute the full orchestration graph for one research run."""
    compiled = build_research_graph(session, checkpoint=checkpoint)
    # Lets a step that hit a database error roll back and retry: with
    # checkpoints only that step's own uncommitted work is lost.
    session.info["checkpoint"] = checkpoint
    initial = initial_graph_state(
        research_run_id=research_run_id,
        trigger=trigger,
        universe=universe,
        lookback_days=lookback_days,
        max_hypotheses=max_hypotheses,
        process_followups=process_followups,
    )
    logger.info(
        "research_cycle_started",
        research_run_id=str(research_run_id),
        trigger=trigger,
        universe_size=len(universe),
        process_followups=process_followups,
    )
    try:
        final_state: GraphState = await compiled.ainvoke(initial)
        return final_state
    except Exception as exc:
        logger.exception("research_cycle_failed", research_run_id=str(research_run_id))
        # A database error leaves the session unusable until rolled back;
        # without this the run could not even be marked FAILED.
        await session.rollback()
        fail_state = dict(initial)
        fail_state["error"] = str(exc)
        await fail_node(fail_state, session)  # type: ignore[arg-type]
        fail_state["state"] = "FAILED"
        return fail_state  # type: ignore[return-value]
