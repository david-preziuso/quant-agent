"""Deterministic follow-up recommendation selection."""

from __future__ import annotations

from app.config import get_settings
from app.schemas.domain import (
    EvaluationStatus,
    FollowUpDecision,
    FollowUpSelectionResult,
    OpportunityPriority,
    RecommendedResearch,
)

_PRIORITY_RANK = {
    OpportunityPriority.HIGH: 3,
    OpportunityPriority.MEDIUM: 2,
    OpportunityPriority.LOW: 1,
}


def min_priority_rank() -> int:
    settings = get_settings()
    try:
        return _PRIORITY_RANK[OpportunityPriority(settings.min_followup_priority.upper())]
    except (KeyError, ValueError):
        return _PRIORITY_RANK[OpportunityPriority.MEDIUM]


def select_followup(
    recommendation: RecommendedResearch,
    *,
    opportunity_score: int | None,
    parent_generation: int,
    validation_score: int | None,
    queue_size: int,
    similar_to_existing: bool,
    similar_reason: str | None = None,
) -> FollowUpSelectionResult:
    """
    Decide QUEUED / DEFERRED / DISMISSED for one PROPOSED recommendation.

    Never auto-executes — only selects for a future cycle's queue.
    """
    settings = get_settings()
    if not settings.autonomous_followups_enabled:
        return FollowUpSelectionResult(
            decision=FollowUpDecision.DEFERRED,
            reason="Autonomous follow-ups are disabled globally.",
            priority=recommendation.priority,
        )

    if similar_to_existing:
        return FollowUpSelectionResult(
            decision=FollowUpDecision.DISMISSED,
            reason=similar_reason
            or "Substantially similar research already exists in memory or the queue.",
            priority=recommendation.priority,
        )

    next_gen = parent_generation + 1
    if next_gen > settings.max_research_generation_depth:
        return FollowUpSelectionResult(
            decision=FollowUpDecision.DEFERRED,
            reason="MAX_RESEARCH_DEPTH_REACHED",
            priority=recommendation.priority,
        )

    if queue_size >= settings.max_queued_research_items:
        return FollowUpSelectionResult(
            decision=FollowUpDecision.DEFERRED,
            reason="MAX_QUEUED_RESEARCH_ITEMS reached; deferring until capacity frees.",
            priority=recommendation.priority,
        )

    if _PRIORITY_RANK.get(recommendation.priority, 0) < min_priority_rank():
        return FollowUpSelectionResult(
            decision=FollowUpDecision.DEFERRED,
            reason=(
                f"Priority {recommendation.priority.value} is below configured "
                f"MIN_FOLLOWUP_PRIORITY={settings.min_followup_priority}."
            ),
            priority=recommendation.priority,
        )

    # Prefer follow-ups that address rejected high-score opportunities or weak samples
    score = opportunity_score if opportunity_score is not None else 0
    classification = recommendation.source_classification
    addresses_weakness = bool(
        recommendation.proposed_change
        and len(recommendation.proposed_change) > 20
    )

    if classification == EvaluationStatus.REJECTED and score >= 75 and addresses_weakness:
        return FollowUpSelectionResult(
            decision=FollowUpDecision.QUEUED,
            reason=(
                "Tests an alternative explanation for a high Research Opportunity Score "
                f"({score}/100) after the prior hypothesis was rejected."
            ),
            priority=OpportunityPriority.HIGH,
        )

    if classification == EvaluationStatus.INSUFFICIENT_EVIDENCE and addresses_weakness:
        return FollowUpSelectionResult(
            decision=FollowUpDecision.QUEUED,
            reason=(
                "Expands the sample for an underpowered experiment so the hypothesis "
                "can be evaluated with adequate evidence."
            ),
            priority=recommendation.priority,
        )

    if classification == EvaluationStatus.NEEDS_MORE_RESEARCH and (
        recommendation.priority == OpportunityPriority.HIGH or score >= 70
    ):
        return FollowUpSelectionResult(
            decision=FollowUpDecision.QUEUED,
            reason=(
                "Continues an inconclusive but high-priority research thread with a "
                "controlled variant suggested by the Critic."
            ),
            priority=recommendation.priority,
        )

    if classification == EvaluationStatus.PROMISING and (validation_score or 0) >= 70:
        return FollowUpSelectionResult(
            decision=FollowUpDecision.QUEUED,
            reason=(
                "Confirmatory follow-up for a promising result before broader promotion."
            ),
            priority=OpportunityPriority.HIGH,
        )

    if recommendation.priority == OpportunityPriority.HIGH and addresses_weakness:
        return FollowUpSelectionResult(
            decision=FollowUpDecision.QUEUED,
            reason="High-priority Critic follow-up addressing a specific weakness.",
            priority=OpportunityPriority.HIGH,
        )

    return FollowUpSelectionResult(
        decision=FollowUpDecision.DEFERRED,
        reason=(
            "Does not yet clear autonomous selection thresholds "
            "(priority/opportunity score/classification)."
        ),
        priority=recommendation.priority,
    )
