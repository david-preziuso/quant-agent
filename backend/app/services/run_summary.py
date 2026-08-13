"""Canonical research-run summary for API / dashboard / PDF."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.schemas.domain import (
    AutonomousResearchSummary,
    RecommendationStatus,
    RecommendedResearch,
    ResearchRunCounts,
)


@dataclass(frozen=True)
class CanonicalRunSummary:
    """Single source of truth for run counters and headline prose."""

    followups_created: int
    followups_queued: int
    followups_executed: int
    recommendations_generated: int
    recommendations_deferred: int
    recommendations_proposed: int
    duplicate_rejected: int
    memory_matches: int
    experiments_completed: int
    strategies_backtested: int
    novel_hypotheses: int
    headline: str
    autonomous_summary_text: str
    memory_disposition_note: str

    def apply_to_counts(self, counts: ResearchRunCounts) -> ResearchRunCounts:
        return counts.model_copy(
            update={
                "follow_ups_created": self.followups_created,
                "followups_generated": self.followups_created,
                "followups_queued": self.followups_queued,
                "followups_executed": self.followups_executed,
                "recommendations_generated": self.recommendations_generated,
                "recommendations_deferred": self.recommendations_deferred,
                "recommendations_proposed": self.recommendations_proposed,
                "duplicate_rejected": self.duplicate_rejected,
                "memory_matches": self.memory_matches,
                "experiments_completed": self.experiments_completed,
            }
        )

    def to_autonomous(
        self,
        *,
        assets: int,
        opportunities: int,
        new_hypotheses: int,
        new_experiments_completed: int,
        followups_failed: int = 0,
    ) -> AutonomousResearchSummary:
        return AutonomousResearchSummary(
            new_assets_scanned=assets,
            new_opportunities=opportunities,
            new_hypotheses=new_hypotheses,
            new_experiments_completed=new_experiments_completed,
            followups_created=self.followups_created,
            followups_queued=self.followups_queued,
            followups_executed=self.followups_executed,
            followups_considered=self.followups_created + self.recommendations_generated,
            followups_completed=self.followups_executed,
            followups_deferred=self.recommendations_deferred,
            followups_failed=followups_failed,
            recommendations_generated=self.recommendations_generated,
            recommendations_deferred=self.recommendations_deferred,
            recommendations_proposed=self.recommendations_proposed,
            summary=self.autonomous_summary_text,
        )


def build_canonical_run_summary(
    counts: ResearchRunCounts | dict[str, Any],
    *,
    recommendations: list[RecommendedResearch] | None = None,
    observations_count: int = 0,
    completed_experiments: int | None = None,
) -> CanonicalRunSummary:
    if isinstance(counts, dict):
        counts = ResearchRunCounts.model_validate(counts)

    recs = list(recommendations or [])
    rec_generated = len(recs)
    rec_deferred = sum(1 for r in recs if r.status == RecommendationStatus.DEFERRED)
    rec_proposed = sum(1 for r in recs if r.status == RecommendationStatus.PROPOSED)

    followups_created = int(counts.follow_ups_created or counts.followups_generated or 0)
    # Prefer disposition when present and consistent
    disp = counts.dispositions or {}
    if "FOLLOW_UP_CREATED" in disp:
        followups_created = int(disp.get("FOLLOW_UP_CREATED") or 0)

    followups_queued = int(counts.followups_queued or 0)
    followups_executed = int(counts.followups_executed or 0)
    duplicate_rejected = int(counts.duplicate_rejected or disp.get("DUPLICATE_REJECTED") or 0)
    memory_matches = int(counts.memory_matches or 0)
    experiments_completed = (
        int(completed_experiments)
        if completed_experiments is not None
        else int(counts.experiments_completed or 0)
    )

    headline = (
        f"{observations_count} notable market observation"
        f"{'s' if observations_count != 1 else ''} · "
        f"{experiments_completed} completed experiment"
        f"{'s' if experiments_completed != 1 else ''} · "
        f"{followups_created} follow-up{'s' if followups_created != 1 else ''} created · "
        f"{rec_generated} recommendation{'s' if rec_generated != 1 else ''} "
        f"({rec_proposed} proposed, {rec_deferred} deferred)"
    )

    autonomous_summary_text = (
        f"New market research: {counts.assets_analyzed} assets scanned, "
        f"{counts.opportunities_identified} opportunities, "
        f"{counts.novel_hypotheses} novel hypotheses, "
        f"{max(0, experiments_completed - followups_executed)} new experiments completed. "
        f"Follow-ups created={followups_created}, queued={followups_queued}, "
        f"executed={followups_executed}. "
        f"Recommendations generated={rec_generated}, "
        f"proposed={rec_proposed}, deferred={rec_deferred}."
    )

    memory_disposition_note = (
        f"Research Memory: {memory_matches} matches, "
        f"{duplicate_rejected} duplicate rejects, "
        f"{followups_created} follow-ups created, "
        f"{followups_queued} queued, {followups_executed} executed this run, "
        f"{rec_generated} recommendations generated ({rec_deferred} deferred)."
    )

    return CanonicalRunSummary(
        followups_created=followups_created,
        followups_queued=followups_queued,
        followups_executed=followups_executed,
        recommendations_generated=rec_generated,
        recommendations_deferred=rec_deferred,
        recommendations_proposed=rec_proposed,
        duplicate_rejected=duplicate_rejected,
        memory_matches=memory_matches,
        experiments_completed=experiments_completed,
        strategies_backtested=int(counts.strategies_backtested or 0),
        novel_hypotheses=int(counts.novel_hypotheses or 0),
        headline=headline,
        autonomous_summary_text=autonomous_summary_text,
        memory_disposition_note=memory_disposition_note,
    )
