"""LangGraph research-run state definition."""

from __future__ import annotations

from typing import Annotated, Any, TypedDict
from uuid import UUID


def merge_dicts(left: dict[str, Any] | None, right: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(left or {})
    merged.update(right or {})
    return merged


def extend_list(left: list[Any] | None, right: list[Any] | None) -> list[Any]:
    return list(left or []) + list(right or [])


class GraphState(TypedDict, total=False):
    """Mutable state flowing through the research orchestration graph."""

    research_run_id: str
    trigger: str
    state: str
    universe: list[str]
    lookback_days: int
    max_hypotheses: int
    process_followups: bool
    error: str | None
    retry_counts: Annotated[dict[str, int], merge_dicts]

    anomalies: Annotated[list[dict[str, Any]], extend_list]
    opportunities: Annotated[list[dict[str, Any]], extend_list]
    # Overwrite (not extend) so validation can replace regenerated hypotheses
    hypotheses: list[dict[str, Any]]
    followup_hypotheses: list[dict[str, Any]]
    followup_queue_ids: list[str]
    followup_stats: dict[str, Any]
    memory_decisions: Annotated[list[dict[str, Any]], extend_list]
    plans: Annotated[list[dict[str, Any]], extend_list]
    backtest_results: Annotated[list[dict[str, Any]], extend_list]
    evaluations: Annotated[list[dict[str, Any]], extend_list]
    reports: Annotated[list[dict[str, Any]], extend_list]

    counts: Annotated[dict[str, Any], merge_dicts]
    ranked_finding_ids: list[str]
    active_hypothesis_ids: list[str]


def initial_graph_state(
    research_run_id: UUID,
    trigger: str,
    universe: list[str],
    lookback_days: int,
    max_hypotheses: int,
    process_followups: bool = False,
) -> GraphState:
    return GraphState(
        research_run_id=str(research_run_id),
        trigger=trigger,
        state="PENDING",
        universe=universe,
        lookback_days=lookback_days,
        max_hypotheses=max_hypotheses,
        process_followups=process_followups,
        error=None,
        retry_counts={},
        anomalies=[],
        opportunities=[],
        hypotheses=[],
        followup_hypotheses=[],
        followup_queue_ids=[],
        followup_stats={},
        memory_decisions=[],
        plans=[],
        backtest_results=[],
        evaluations=[],
        reports=[],
        counts={
            "assets_analyzed": 0,
            "anomalies_detected": 0,
            "opportunities_identified": 0,
            "hypotheses_generated": 0,
            "hypotheses_advanced_to_backtesting": 0,
            "strategies_backtested": 0,
            "passed_validation": 0,
            "promising": 0,
            "needs_more_research": 0,
            "rejected": 0,
            "duplicates_skipped": 0,
            "insufficient_evidence": 0,
            "invalid_hypotheses": 0,
        },
        ranked_finding_ids=[],
        active_hypothesis_ids=[],
    )
