"""Hypothesis-family saturation stats for novelty-aware generation."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import EvaluationRecord, HypothesisRecord
from app.schemas.domain import EvaluationStatus, HypothesisType


def empty_family_stats() -> dict[str, dict[str, Any]]:
    return {
        ht.value: {
            "hypothesisFamily": ht.value,
            "priorExperimentCount": 0,
            "recentExperimentCount": 0,
            "unresolvedCount": 0,
            "rejectedCount": 0,
            "promisingCount": 0,
            "insufficientEvidenceCount": 0,
        }
        for ht in HypothesisType
    }


async def compute_family_saturation(
    session: AsyncSession,
    *,
    recent_run_ids: list[UUID] | None = None,
) -> dict[str, dict[str, Any]]:
    """
    Aggregate prior research by hypothesis family for novelty feedback.

    Counts are deterministic from stored records — not LLM-estimated.
    """
    stats = empty_family_stats()
    recent = {str(x) for x in (recent_run_ids or [])}

    rows = (
        await session.execute(
            select(
                HypothesisRecord.id,
                HypothesisRecord.research_run_id,
                HypothesisRecord.payload,
                HypothesisRecord.pipeline_outcome,
            )
        )
    ).all()

    eval_by_hid: dict[UUID, str] = {}
    evals = (await session.execute(select(EvaluationRecord))).scalars().all()
    for ev in evals:
        eval_by_hid[ev.hypothesis_id] = str(ev.status)

    for hid, run_id, payload, pipeline_outcome in rows:
        payload = payload or {}
        family = str(payload.get("hypothesis_type") or "").upper()
        if family not in stats:
            continue
        bucket = stats[family]
        bucket["priorExperimentCount"] += 1
        if str(run_id) in recent:
            bucket["recentExperimentCount"] += 1

        status = eval_by_hid.get(hid) or (pipeline_outcome or "")
        status_u = str(status).upper()
        if status_u == EvaluationStatus.REJECTED.value:
            bucket["rejectedCount"] += 1
        elif status_u == EvaluationStatus.PROMISING.value:
            bucket["promisingCount"] += 1
        elif status_u in {
            EvaluationStatus.INSUFFICIENT_EVIDENCE.value,
            "INSUFFICIENT_DATA",
        }:
            bucket["insufficientEvidenceCount"] += 1
            bucket["unresolvedCount"] += 1
        elif status_u in {
            EvaluationStatus.NEEDS_MORE_RESEARCH.value,
            "FOLLOW_UP_CREATED",
            "WEAK_SAMPLE",
        }:
            bucket["unresolvedCount"] += 1

    return stats


def novelty_penalty_for_family(
    family: str,
    saturation: dict[str, dict[str, Any]],
) -> float:
    """0 = fully novel; 1 = heavily saturated. Used for opportunity novelty."""
    bucket = saturation.get(family) or {}
    prior = int(bucket.get("priorExperimentCount") or 0)
    unresolved = int(bucket.get("unresolvedCount") or 0)
    return min(1.0, (prior + 0.5 * unresolved) / 8.0)


def novelty_adjusted_score(
    base_score: int,
    family: str,
    saturation: dict[str, dict[str, Any]],
    *,
    peer_scores: list[int] | None = None,
) -> int:
    """
    Soft demotion for saturated families when peers have similar opportunity scores.

    Does not ban a family; only breaks near-ties toward novelty.
    """
    penalty = novelty_penalty_for_family(family, saturation)
    peer_scores = peer_scores or [base_score]
    close = [s for s in peer_scores if abs(s - base_score) <= 8]
    # Soft demotion only for meaningfully saturated families in a near-tie.
    # Lightly explored families keep their raw score so they win near-ties.
    if len(close) <= 1 or penalty < 0.35:
        return base_score
    # Up to 12-point demotion for heavily saturated families in a near-tie
    adj = int(round(penalty * 12))
    return max(0, min(100, base_score - adj))


def rank_hypotheses_by_novelty(
    items: list[tuple[str, int]],
    saturation: dict[str, dict[str, Any]],
) -> list[tuple[str, int]]:
    """
    items: list of (family, opportunity_score).
    Returns same items reordered by novelty-adjusted score descending.
    """
    scores = [s for _, s in items]
    ranked = sorted(
        (
            (fam, novelty_adjusted_score(score, fam, saturation, peer_scores=scores), score)
            for fam, score in items
        ),
        key=lambda x: (-x[1], -x[2], x[0]),
    )
    return [(fam, orig) for fam, _adj, orig in ranked]


def saturation_prompt_block(saturation: dict[str, dict[str, Any]]) -> str:
    """Compact JSON-ish text for the hypothesis prompt."""
    lines = [
        "Research Memory family saturation (prefer less-explored families when "
        "opportunities are similarly compelling; do NOT ban mean reversion):"
    ]
    for family, bucket in sorted(
        saturation.items(),
        key=lambda kv: -int(kv[1].get("priorExperimentCount") or 0),
    ):
        prior = int(bucket.get("priorExperimentCount") or 0)
        if prior == 0:
            continue
        lines.append(
            f"- {family}: prior={prior}, unresolved={bucket.get('unresolvedCount', 0)}, "
            f"rejected={bucket.get('rejectedCount', 0)}, "
            f"promising={bucket.get('promisingCount', 0)}"
        )
    if len(lines) == 1:
        lines.append("- (no prior family history)")
    return "\n".join(lines)
