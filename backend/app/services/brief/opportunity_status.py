"""Derive per-opportunity research status from linked hypotheses."""

from __future__ import annotations

from uuid import UUID

from app.schemas.domain import (
    BriefOpportunity,
    HypothesisPipelineOutcome,
    OpportunityResearchStatus,
    ResearchOpportunity,
)

_TERMINAL = {
    HypothesisPipelineOutcome.PROMISING.value: OpportunityResearchStatus.PROMISING,
    HypothesisPipelineOutcome.NEEDS_MORE_RESEARCH.value: OpportunityResearchStatus.NEEDS_MORE_RESEARCH,
    HypothesisPipelineOutcome.REJECTED.value: OpportunityResearchStatus.HYPOTHESIS_REJECTED,
    HypothesisPipelineOutcome.INSUFFICIENT_EVIDENCE.value: OpportunityResearchStatus.INSUFFICIENT_EVIDENCE,
    HypothesisPipelineOutcome.INVALID_HYPOTHESIS.value: OpportunityResearchStatus.HYPOTHESIS_REJECTED,
}

_IN_PROGRESS = {
    HypothesisPipelineOutcome.GENERATED.value,
    HypothesisPipelineOutcome.ADVANCED_TO_BACKTESTING.value,
}


def opportunity_research_status(
    outcomes: list[str | None],
) -> OpportunityResearchStatus:
    cleaned = [o for o in outcomes if o]
    if not cleaned:
        return OpportunityResearchStatus.NOT_INVESTIGATED
    if any(o in _IN_PROGRESS for o in cleaned) and not any(
        o in _TERMINAL for o in cleaned
    ):
        return OpportunityResearchStatus.RESEARCHING

    mapped = [_TERMINAL[o] for o in cleaned if o in _TERMINAL]
    if not mapped:
        # Only skipped/failed before completion
        if all(
            o
            in {
                HypothesisPipelineOutcome.SKIPPED_DUPLICATE.value,
                HypothesisPipelineOutcome.RESEARCH_PLANNING_FAILED.value,
                HypothesisPipelineOutcome.INSUFFICIENT_DATA.value,
                HypothesisPipelineOutcome.BACKTEST_FAILED.value,
                HypothesisPipelineOutcome.REJECTED_BEFORE_BACKTESTING.value,
            }
            for o in cleaned
        ):
            return OpportunityResearchStatus.NOT_INVESTIGATED
        return OpportunityResearchStatus.RESEARCHING

    unique = set(mapped)
    if len(unique) > 1:
        return OpportunityResearchStatus.MULTIPLE_RESULTS
    return next(iter(unique))


def why_interesting(opportunity: ResearchOpportunity) -> str:
    highlights = opportunity.signal_highlights[:3]
    score = opportunity.opportunity_score
    base = (
        f"Research Opportunity Score {score}/100 reflects how unusual and "
        "information-rich these market conditions are — not expected return or "
        "strategy success probability."
    )
    if highlights:
        joined = "; ".join(highlights)
        return f"{opportunity.summary} Key signals: {joined}. {base}"
    return f"{opportunity.summary} {base}"


def build_brief_opportunities(
    opportunities: list[ResearchOpportunity],
    *,
    hyp_by_opportunity: dict[str, list[tuple[UUID, str | None]]],
) -> list[BriefOpportunity]:
    items: list[BriefOpportunity] = []
    for opp in opportunities:
        linked = hyp_by_opportunity.get(str(opp.opportunity_id), [])
        outcomes = [o for _, o in linked]
        items.append(
            BriefOpportunity(
                opportunity=opp,
                research_status=opportunity_research_status(outcomes),
                hypotheses_generated=len(linked),
                why_interesting=why_interesting(opp),
            )
        )
    return items
