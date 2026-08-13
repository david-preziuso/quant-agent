"""Near-duplicate Research Memory → reason + follow-up (not terminal SKIP)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.schemas.domain import (
    EvaluationStatus,
    Hypothesis,
    HypothesisType,
    MemoryAction,
    OpportunityPriority,
)


# Observation counts are tracked for uncertainty; this is a soft evidence floor,
# not a claim that N trades equals statistical validity.
WEAK_SAMPLE_SOFT_FLOOR = 10


@dataclass
class PriorExperimentEvidence:
    hypothesis_id: UUID
    title: str
    classification: str | None
    validation_score: int | None = None
    n_trades: int = 0
    metrics: dict[str, float] = field(default_factory=dict)
    risk_flags: list[str] = field(default_factory=list)
    weaknesses: list[str] = field(default_factory=list)
    research_generation: int = 0
    asset_universe: list[str] = field(default_factory=list)
    hypothesis_type: str | None = None
    holding_period: int | None = None


@dataclass
class MemoryFollowUpDecision:
    action: MemoryAction
    reason: str
    follow_up_kind: str | None = None
    title: str | None = None
    research_question: str | None = None
    proposed_change: str | None = None
    rationale: str | None = None
    unresolved_reason: str | None = None
    priority: OpportunityPriority = OpportunityPriority.HIGH
    expand_universe: bool = False
    multi_horizon: bool = False
    validation_stage: str | None = None
    disposition: str = "MEMORY_REUSED"


def _as_status(raw: str | None) -> EvaluationStatus | None:
    if not raw:
        return None
    try:
        return EvaluationStatus(raw)
    except ValueError:
        # Pipeline outcomes that mirror evaluation statuses
        try:
            return EvaluationStatus(raw)
        except ValueError:
            return None


def _has_weak_sample(prior: PriorExperimentEvidence) -> bool:
    if "WEAK_SAMPLE_SIZE" in prior.risk_flags or "INSUFFICIENT_EVIDENCE" in prior.risk_flags:
        return True
    if prior.n_trades <= 0:
        return True
    if prior.n_trades < WEAK_SAMPLE_SOFT_FLOOR:
        return True
    return any("sample" in (w or "").lower() or "few" in (w or "").lower() for w in prior.weaknesses)


def _has_negative_excess(prior: PriorExperimentEvidence) -> bool:
    excess = prior.metrics.get("excess_return")
    total = prior.metrics.get("total_return")
    if excess is None:
        return "NEGATIVE_EXCESS_RETURN" in prior.risk_flags
    if total is not None and total > 0 and excess < 0:
        return True
    return excess < 0 and "NEGATIVE_EXCESS_RETURN" in prior.risk_flags


def _materially_different(
    candidate: Hypothesis,
    prior: PriorExperimentEvidence,
) -> bool:
    """Heuristic: different primary symbol or holding period or type → allow retest."""
    cand_sym = (candidate.asset_universe[0] if candidate.asset_universe else "").upper()
    prior_syms = {s.upper() for s in prior.asset_universe}
    if cand_sym and prior_syms and cand_sym not in prior_syms:
        return True
    if prior.holding_period and candidate.holding_period != prior.holding_period:
        return True
    if prior.hypothesis_type and candidate.hypothesis_type.value != prior.hypothesis_type:
        return True
    return False


def decide_near_duplicate_action(
    *,
    candidate: Hypothesis,
    prior: PriorExperimentEvidence,
    similarity: float,
) -> MemoryFollowUpDecision:
    """
    Convert a near-duplicate memory hit into FOLLOW_UP / DUPLICATE_REJECT / reuse.

    Research Memory prevents redundant work, not research progress.
    """
    settings = get_settings()
    max_depth = int(settings.max_research_generation_depth)
    gen = int(candidate.research_generation or 0)
    status = _as_status(prior.classification)
    n = prior.n_trades
    sym = candidate.asset_universe[0] if candidate.asset_universe else "the asset"
    hyp_type = candidate.hypothesis_type.value.replace("_", " ").lower()

    lineage_note = (
        f"Near-duplicate of prior experiment “{prior.title}” "
        f"(similarity={similarity:.3f}; prior status={prior.classification or 'unknown'}; "
        f"prior events/trades={n})."
    )

    if gen >= max_depth:
        return MemoryFollowUpDecision(
            action=MemoryAction.DUPLICATE_REJECT,
            reason=(
                f"{lineage_note} Follow-up depth limit ({max_depth}) reached; "
                "not generating another recursive follow-up."
            ),
            unresolved_reason=f"Max follow-up depth ({max_depth}) reached.",
            disposition="DUPLICATE_REJECTED",
        )

    # Pending / unexecuted follow-ups are NOT evidence — reuse, do not recurse.
    from app.services.experiment_equivalence import (
        COMPLETED_ZERO_EVENTS,
        ZERO_EVENTS_AFTER_EXECUTION,
        is_executed_zero_events,
        is_pending_memory_state,
    )
    from app.services.experiment_lineage import cross_sectional_title

    prior_class = (prior.classification or "").upper()
    if is_pending_memory_state(prior_class):
        return MemoryFollowUpDecision(
            action=MemoryAction.DUPLICATE_REJECT,
            reason=(
                f"{lineage_note} Matched prior is still pending/unexecuted "
                f"({prior.classification}). Reusing the existing follow-up lifecycle "
                "instead of creating another equivalent follow-up."
            ),
            unresolved_reason="Prior follow-up exists but has not been executed yet.",
            disposition="DUPLICATE",
            follow_up_kind=None,
        )

    if is_executed_zero_events(
        classification=prior_class,
        n_trades=n,
        has_backtest=prior_class
        in {COMPLETED_ZERO_EVENTS, ZERO_EVENTS_AFTER_EXECUTION, "INSUFFICIENT_EVIDENCE"}
        or ("ZERO_TRADES" in prior.risk_flags and n <= 0),
    ) and prior_class in {
        COMPLETED_ZERO_EVENTS,
        ZERO_EVENTS_AFTER_EXECUTION,
    }:
        # Genuine zero-event execution — may expand once, but fingerprint prevents dupes.
        pass

    # REJECTED: do not blindly rerun identical work
    if status == EvaluationStatus.REJECTED:
        if _materially_different(candidate, prior):
            return MemoryFollowUpDecision(
                action=MemoryAction.FOLLOW_UP,
                reason=(
                    f"{lineage_note} Prior result was REJECTED, but candidate parameters "
                    "differ materially — proposing a controlled variant."
                ),
                follow_up_kind="REJECTED_VARIANT",
                title=f"Controlled variant after rejected {sym} {hyp_type}",
                research_question=(
                    f"Under materially different parameters than the rejected prior "
                    f"(“{prior.title}”), does a related {hyp_type} rule show evaluable "
                    "edge with event-matched benchmark excess returns?"
                ),
                proposed_change=(
                    "Keep the same anomaly family but vary holding period and/or "
                    "entry thresholds; evaluate event-matched SPY excess returns."
                ),
                rationale=lineage_note,
                unresolved_reason="Prior REJECTED under different parameters; variant warranted.",
                priority=OpportunityPriority.MEDIUM,
                disposition="FOLLOW_UP_CREATED",
            )
        return MemoryFollowUpDecision(
            action=MemoryAction.DUPLICATE_REJECT,
            reason=(
                f"{lineage_note} Prior experiment was REJECTED with effectively identical "
                "parameters — not re-running the same test."
            ),
            unresolved_reason="Prior REJECTED; no material parameter or market-condition difference.",
            disposition="DUPLICATE_REJECTED",
        )

    # PROMISING → robustness / OOS validation
    if status == EvaluationStatus.PROMISING:
        return MemoryFollowUpDecision(
            action=MemoryAction.FOLLOW_UP,
            reason=(
                f"{lineage_note} Prior result was PROMISING — proposing out-of-sample / "
                "robustness validation rather than repeating the same in-sample test."
            ),
            follow_up_kind="ROBUSTNESS_OOS",
            title=f"Out-of-sample robustness for {sym} {hyp_type}",
            research_question=(
                f"Do the frozen parameters from the promising prior experiment "
                f"(“{prior.title}”) hold on a later chronological out-of-sample window?"
            ),
            proposed_change=(
                "Freeze entry/exit parameters from the prior experiment; evaluate on a "
                "later chronological out-of-sample period with event-matched SPY excess returns."
            ),
            rationale=lineage_note,
            unresolved_reason="Promising in-sample result not yet out-of-sample validated.",
            priority=OpportunityPriority.HIGH,
            validation_stage="OUT_OF_SAMPLE",
            disposition="FOLLOW_UP_CREATED",
        )

    # INSUFFICIENT_EVIDENCE or weak sample → expand cross-sectionally
    if status == EvaluationStatus.INSUFFICIENT_EVIDENCE or _has_weak_sample(prior):
        return MemoryFollowUpDecision(
            action=MemoryAction.FOLLOW_UP,
            reason=(
                f"{lineage_note} Prior evidence is weak (only {n} qualifying events/trades) "
                "— expanding cross-sectionally across the supported asset universe."
            ),
            follow_up_kind="EXPAND_CROSS_SECTION",
            title=cross_sectional_title(
                hyp_type=candidate.hypothesis_type.value,
                origin_symbol=sym if sym != "the asset" else None,
                matched_prior_symbol=(
                    prior.asset_universe[0] if prior.asset_universe else None
                ),
            ),
            research_question=(
                f"Across the current asset universe, how many qualifying events match the "
                f"prior {hyp_type} filters (from “{prior.title}”), and what are the "
                "event-matched multi-horizon returns vs SPY?"
            ),
            proposed_change=(
                "Expand the experiment across the full configured asset universe; collect "
                "all qualifying historical events; test subsequent 1-, 3-, 5-, and 10-day "
                "forward returns with event-matched SPY excess returns. Track observation "
                "counts and uncertainty rather than declaring a fixed trade threshold valid."
            ),
            rationale=lineage_note,
            unresolved_reason=f"Only {n} qualifying events/trades were observed.",
            priority=OpportunityPriority.HIGH,
            expand_universe=True,
            multi_horizon=True,
            disposition="FOLLOW_UP_CREATED",
        )

    # NEEDS_MORE_RESEARCH → target weakness
    if status == EvaluationStatus.NEEDS_MORE_RESEARCH:
        if _has_negative_excess(prior):
            return MemoryFollowUpDecision(
                action=MemoryAction.FOLLOW_UP,
                reason=(
                    f"{lineage_note} Prior needs more research; raw returns may look fine "
                    "but benchmark-relative results are weak — proposing event-matched "
                    "excess-return evaluation."
                ),
                follow_up_kind="EVENT_MATCHED_BENCHMARK",
                title=f"Event-matched SPY excess for {hyp_type} (origin {sym})",
                research_question=(
                    f"When each signal's holding window is paired with SPY over the exact "
                    f"same dates, does “{prior.title}” retain positive mean excess return?"
                ),
                proposed_change=(
                    "Re-evaluate using event-matched benchmark returns (asset forward return "
                    "minus SPY return over the same entry→horizon window), aggregated across events."
                ),
                rationale=lineage_note,
                unresolved_reason="Benchmark-relative (excess) results remain unresolved.",
                priority=OpportunityPriority.HIGH,
                disposition="FOLLOW_UP_CREATED",
            )
        if "SIGNAL_POSITIVE_STRATEGY_WEAK" in prior.risk_flags:
            return MemoryFollowUpDecision(
                action=MemoryAction.FOLLOW_UP,
                reason=(
                    f"{lineage_note} Event-level edge did not translate into portfolio excess "
                    "— proposing turnover/overlap/exposure attribution."
                ),
                follow_up_kind="STRATEGY_ATTRIBUTION",
                title=f"Signal-vs-strategy attribution for {hyp_type}",
                research_question=(
                    "Why does positive event excess fail to produce positive portfolio excess "
                    "(turnover, overlap, exposure, or costs)?"
                ),
                proposed_change=(
                    "Analyze independent vs overlapping events, turnover, and cost scenarios "
                    "without optimizing for profitability."
                ),
                rationale=lineage_note,
                unresolved_reason="Signal-positive / strategy-weak divergence.",
                priority=OpportunityPriority.HIGH,
                disposition="FOLLOW_UP_CREATED",
            )
        if "OOS_WEAKENED" in prior.risk_flags or any(
            "out-of-sample" in (w or "").lower() or "oos" in (w or "").lower()
            for w in prior.weaknesses
        ):
            return MemoryFollowUpDecision(
                action=MemoryAction.FOLLOW_UP,
                reason=(
                    f"{lineage_note} IS/OOS divergence detected — proposing regime attribution."
                ),
                follow_up_kind="REGIME_ATTRIBUTION",
                title=f"Regime attribution for {hyp_type}",
                research_question=(
                    "Why does the effect appear in the validation period but not discovery "
                    "(volatility / trend regime)?"
                ),
                proposed_change=(
                    "Partition events by high vs low realized volatility regimes using only "
                    "features known as-of each signal date; compare event excess by regime."
                ),
                rationale=lineage_note,
                unresolved_reason="Chronological periods disagree on effect direction.",
                priority=OpportunityPriority.HIGH,
                disposition="FOLLOW_UP_CREATED",
            )
        return MemoryFollowUpDecision(
            action=MemoryAction.FOLLOW_UP,
            reason=(
                f"{lineage_note} Prior status NEEDS_MORE_RESEARCH — proposing a follow-up "
                "that targets the recorded weakness / parameter sensitivity."
            ),
            follow_up_kind="PARAMETER_SENSITIVITY",
            title=f"Parameter sensitivity for {hyp_type} (origin {sym})",
            research_question=(
                f"How sensitive are results for “{prior.title}” to small changes in "
                "entry thresholds and holding period?"
            ),
            proposed_change=(
                prior.weaknesses[0]
                if prior.weaknesses
                else (
                    "Sweep entry thresholds ±20% and holding periods {1,3,5,10} around the "
                    "original parameters; report event counts and event-matched excess returns."
                )
            ),
            rationale=lineage_note,
            unresolved_reason=(
                prior.weaknesses[0]
                if prior.weaknesses
                else "Prior evidence inconclusive; needs controlled variants."
            ),
            priority=OpportunityPriority.HIGH,
            multi_horizon=True,
            disposition="FOLLOW_UP_CREATED",
        )

    # Unknown classification with no evaluation — do NOT invent another expand follow-up
    return MemoryFollowUpDecision(
        action=MemoryAction.DUPLICATE_REJECT,
        reason=(
            f"{lineage_note} Prior classification missing or not an evaluated experiment — "
            "not generating a speculative follow-up."
        ),
        unresolved_reason="Prior experiment lacks a conclusive evaluation.",
        disposition="DUPLICATE_REJECTED",
    )


def build_recommendation_payload(
    *,
    decision: MemoryFollowUpDecision,
    candidate: Hypothesis,
    prior: PriorExperimentEvidence,
    similarity: float,
    research_run_id: UUID,
) -> dict[str, Any]:
    """Structured recommendation fields for persistence / brief."""
    grounded = dict(prior.metrics)
    grounded["similarity_score"] = float(similarity)
    grounded["prior_n_trades"] = float(prior.n_trades)
    return {
        "research_run_id": research_run_id,
        "source_hypothesis_id": candidate.hypothesis_id,
        "source_opportunity_id": candidate.source_opportunity_id,
        "title": decision.title or f"Follow-up for {candidate.title}",
        "research_question": decision.research_question or "",
        "rationale": decision.rationale or decision.reason,
        "proposed_change": decision.proposed_change or "",
        "priority": decision.priority,
        "grounded_metrics": grounded,
        "source_classification": _as_status(prior.classification),
        "follow_up_kind": decision.follow_up_kind,
        "expand_universe": decision.expand_universe,
        "multi_horizon": decision.multi_horizon,
        "validation_stage": decision.validation_stage,
        "unresolved_reason": decision.unresolved_reason,
        "prior_hypothesis_id": str(prior.hypothesis_id),
        "similarity_score": similarity,
    }


def apply_follow_up_to_child_universe(
    parent: Hypothesis,
    *,
    expand_universe: bool,
    universe_symbols: list[str],
) -> list[str]:
    if not expand_universe:
        return list(parent.asset_universe)
    merged = list(dict.fromkeys([*(s.upper() for s in universe_symbols)]))
    return merged or list(parent.asset_universe)


def follow_up_fingerprint(kind: str | None, prior_id: UUID, candidate_type: HypothesisType) -> str:
    """Dedupe key to avoid recursive identical follow-ups."""
    return f"{kind or 'GENERIC'}|{prior_id}|{candidate_type.value}"
