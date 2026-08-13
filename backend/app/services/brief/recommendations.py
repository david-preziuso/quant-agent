"""Structured follow-up research recommendations with lineage."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ResearchRecommendation
from app.schemas.domain import (
    EvaluationStatus,
    Hypothesis,
    HypothesisType,
    OpportunityPriority,
    RecommendedResearch,
    RecommendationStatus,
    ResearchReport,
)


def _priority_for(status: EvaluationStatus | None, score: int | None) -> OpportunityPriority:
    if status == EvaluationStatus.PROMISING:
        return OpportunityPriority.HIGH
    if status == EvaluationStatus.INSUFFICIENT_EVIDENCE:
        return OpportunityPriority.HIGH
    if status == EvaluationStatus.REJECTED:
        return OpportunityPriority.MEDIUM
    if score is not None and score >= 70:
        return OpportunityPriority.HIGH
    return OpportunityPriority.MEDIUM


def _opposite_behavior(hypothesis: Hypothesis) -> str:
    if hypothesis.hypothesis_type == HypothesisType.MEAN_REVERSION:
        return "short-term momentum continuation rather than mean reversion"
    if hypothesis.hypothesis_type == HypothesisType.MOMENTUM:
        return "short-term mean reversion rather than momentum continuation"
    return "an alternative reaction (continuation vs reversal) under the same shock conditions"


def build_recommendation_from_experiment(
    *,
    research_run_id: UUID,
    hypothesis: Hypothesis,
    report: ResearchReport | None,
    evaluation_id: UUID | None,
    critic_steps: list[str],
    risk_flags: list[str],
    classification: EvaluationStatus | None,
    metrics: dict[str, float],
    opportunity_score: int | None = None,
    unresolved_question: str | None = None,
    evidence_gate_target: str | None = None,
) -> RecommendedResearch:
    """Create one concrete follow-up experiment grounded in critic + results."""
    symbol = hypothesis.asset_universe[0] if hypothesis.asset_universe else "the universe"
    hyp_type = hypothesis.hypothesis_type.value.replace("_", " ").lower()
    status = classification or (report.status if report else None)
    gate = (evidence_gate_target or "").upper()

    # Prefer gate-targeted follow-ups when evidence gates identify the unresolved question.
    if gate == "PORTFOLIO_VIABILITY" or "SIGNAL_POSITIVE_STRATEGY_WEAK" in risk_flags:
        title = f"Strategy attribution for {symbol} {hyp_type}"
        research_question = unresolved_question or (
            f"Why does positive event-level excess for “{hypothesis.title}” fail to "
            "translate into portfolio excess (turnover, overlap, exposure, or costs)?"
        )
        rationale = (
            f"Evidence gates show signal quality without portfolio viability for "
            f"“{hypothesis.title}”. Next step should diagnose implementation, not re-fit."
        )
        proposed_change = (
            critic_steps[0]
            if critic_steps
            else (
                "Attribute portfolio underperformance vs event excess via turnover, "
                "holding-window overlap, exposure, and transaction-cost scenarios."
            )
        )
    elif gate == "VALIDATION" or "OOS_WEAKENED" in risk_flags:
        title = f"Regime attribution for {symbol} {hyp_type}"
        research_question = unresolved_question or (
            f"Why does the effect for “{hypothesis.title}” differ between discovery "
            "and validation periods?"
        )
        rationale = (
            "Chronological validation diverged from discovery. Propose regime attribution "
            "before expanding parameters for profit."
        )
        proposed_change = (
            critic_steps[0]
            if critic_steps
            else (
                "Split events by high/low volatility and bull/bear market regimes; "
                "compare event excess with frozen parameters."
            )
        )
    elif gate == "SAMPLE_QUALITY":
        from app.services.experiment_lineage import cross_sectional_title

        title = cross_sectional_title(
            hyp_type=hypothesis.hypothesis_type.value,
            origin_symbol=symbol if symbol != "the universe" else None,
        )
        research_question = unresolved_question or (
            f"Across the supported universe, can we obtain more independent events for "
            f"the {hyp_type} rule from “{hypothesis.title}” without weakening thresholds first?"
        )
        rationale = (
            f"Sample-quality gate failed/partial for “{hypothesis.title}”. "
            "Expand universe/history before arbitrarily weakening filters."
        )
        proposed_change = (
            "Expand across the full configured asset universe; collect qualifying events; "
            "report raw vs independent event counts with event-matched SPY excess."
        )
    elif gate == "STATISTICAL_EVIDENCE" or "CI_CROSSES_ZERO" in risk_flags:
        title = f"Independent-event sample expansion for {symbol} {hyp_type}"
        research_question = unresolved_question or (
            "Does a cleaner independent-event sample (cooldown / cross-section / longer "
            "history) make the confidence interval exclude zero?"
        )
        rationale = (
            f"Statistical evidence for “{hypothesis.title}” remains inconclusive "
            "(CI crosses zero or effect size weak)."
        )
        proposed_change = (
            critic_steps[0]
            if critic_steps
            else (
                "Increase independent events via universe expansion and non-overlap cooldown; "
                "recompute block-bootstrap CI."
            )
        )
    elif gate == "IMPLEMENTATION_COSTS" or any(
        f.startswith("EDGE_") and "COST" in f for f in risk_flags
    ):
        title = f"Lower-turnover cost survival test for {symbol} {hyp_type}"
        research_question = unresolved_question or (
            "Does the edge survive lower-turnover implementations under 1/5/10 bps costs?"
        )
        rationale = (
            f"Implementation-cost gate indicates edge weakens/disappears after costs for "
            f"“{hypothesis.title}”."
        )
        proposed_change = (
            "Segment by signal strength; reduce trade frequency on weaker signals; "
            "recompute net excess under 1/5/10 bps per side."
        )
    elif status == EvaluationStatus.INSUFFICIENT_EVIDENCE:
        n = int(metrics.get("n_trades", 0))
        from app.services.experiment_lineage import cross_sectional_title

        title = cross_sectional_title(
            hyp_type=hypothesis.hypothesis_type.value,
            origin_symbol=symbol if symbol != "the universe" else None,
        )
        research_question = unresolved_question or (
            f"Across the current asset universe, how many qualifying events match the "
            f"{hyp_type} filters from “{hypothesis.title}”, and what are event-matched "
            "multi-horizon returns versus SPY?"
        )
        rationale = (
            f"The prior experiment on “{hypothesis.title}” yielded insufficient evidence"
            + (f" ({n} trades/events)" if n or n == 0 else "")
            + ". Expanding cross-sectionally is required before accepting or rejecting the idea."
        )
        proposed_change = (
            "Expand across the full configured asset universe; collect all qualifying "
            "historical events; test 1-, 3-, 5-, and 10-day forward returns with "
            "event-matched SPY excess returns. Track observation counts and uncertainty."
        )
    elif status == EvaluationStatus.REJECTED:
        alt = _opposite_behavior(hypothesis)
        title = f"Test {alt} after {symbol}-like shocks"
        research_question = unresolved_question or (
            f"Do {symbol}-like conditions (as observed in the source opportunity) "
            f"exhibit {alt} under otherwise comparable entry filters?"
        )
        sharpe = metrics.get("sharpe")
        dd = metrics.get("max_drawdown")
        rationale_bits = [
            f"The tested hypothesis “{hypothesis.title}” was not supported by historical evidence."
        ]
        if sharpe is not None:
            rationale_bits.append(f"Observed Sharpe was {sharpe:.2f}.")
        if dd is not None:
            rationale_bits.append(f"Max drawdown was {dd:.1%}.")
        if risk_flags:
            rationale_bits.append(f"Critic risk flags: {', '.join(risk_flags[:4])}.")
        rationale = " ".join(rationale_bits)
        proposed_change = (
            f"Invert the expected behavior from {hyp_type} toward {alt}, keeping "
            "comparable shock/volume/volatility filters, then re-evaluate empirically."
        )
        for step in critic_steps:
            if len(step) > 40 and "walk-forward" not in step.lower():
                proposed_change = step
                break
    elif status == EvaluationStatus.NEEDS_MORE_RESEARCH:
        title = f"Targeted retest of {symbol} {hyp_type}"
        research_question = unresolved_question or (
            f"Is performance of the {symbol} {hyp_type} strategy regime-dependent "
            "(e.g. high-volatility vs low-volatility market periods)?"
        )
        rationale = (
            f"Results for “{hypothesis.title}” were inconclusive. Evidence gates indicate "
            "the need for a controlled follow-up before promotion."
        )
        proposed_change = (
            critic_steps[0]
            if critic_steps
            else "Evaluate the strategy separately in high-volatility and low-volatility regimes."
        )
    else:
        title = f"Walk-forward validation for {symbol} {hyp_type}"
        research_question = unresolved_question or (
            f"Does the promising {symbol} {hyp_type} result hold under walk-forward "
            "and out-of-sample validation?"
        )
        rationale = (
            f"“{hypothesis.title}” looked promising under the initial sample and should "
            "be stress-tested before any human promotion decision."
        )
        proposed_change = (
            critic_steps[0]
            if critic_steps
            else "Run walk-forward / out-of-sample validation before human review."
        )

    return RecommendedResearch(
        recommendation_id=uuid4(),
        research_run_id=research_run_id,
        source_hypothesis_id=hypothesis.hypothesis_id,
        source_opportunity_id=hypothesis.source_opportunity_id,
        evaluation_id=evaluation_id,
        title=title,
        research_question=research_question,
        rationale=rationale,
        proposed_change=proposed_change,
        priority=_priority_for(status, opportunity_score),
        status=RecommendationStatus.PROPOSED,
        grounded_metrics=metrics,
        source_classification=status,
        experiment_spec={
            "unresolved_question": unresolved_question or research_question,
            "evidence_gate_target": evidence_gate_target,
            "parent_experiment_id": str(hypothesis.hypothesis_id),
        },
    )


def recommendation_from_row(row: ResearchRecommendation) -> RecommendedResearch:
    payload = row.payload or {}
    status = RecommendationStatus(row.status)
    priority = OpportunityPriority(row.priority)
    classification = None
    if row.source_classification:
        try:
            classification = EvaluationStatus(row.source_classification)
        except ValueError:
            classification = None
    decision = None
    if getattr(row, "selection_decision", None):
        try:
            from app.schemas.domain import FollowUpDecision

            decision = FollowUpDecision(row.selection_decision)
        except ValueError:
            decision = None
    return RecommendedResearch(
        recommendation_id=row.id,
        research_run_id=row.research_run_id,
        source_hypothesis_id=row.source_hypothesis_id,
        source_opportunity_id=row.source_opportunity_id,
        evaluation_id=row.evaluation_id,
        title=row.title,
        research_question=row.research_question,
        rationale=row.rationale,
        proposed_change=row.proposed_change,
        priority=priority,
        status=status,
        grounded_metrics=dict(row.grounded_metrics or payload.get("grounded_metrics") or {}),
        source_classification=classification,
        selection_decision=decision,
        selection_reason=getattr(row, "selection_reason", None),
        research_thread_id=getattr(row, "research_thread_id", None),
        child_hypothesis_id=getattr(row, "child_hypothesis_id", None),
        deferred_reason=getattr(row, "deferred_reason", None),
        experiment_spec=dict(payload.get("experiment_spec") or {}),
    )


async def load_recommendations(
    session: AsyncSession,
    research_run_id: UUID,
) -> list[RecommendedResearch]:
    rows = (
        await session.execute(
            select(ResearchRecommendation)
            .where(ResearchRecommendation.research_run_id == research_run_id)
            .order_by(ResearchRecommendation.created_at.asc())
        )
    ).scalars().all()
    return [recommendation_from_row(r) for r in rows]


async def generate_and_persist_recommendations(
    session: AsyncSession,
    *,
    research_run_id: UUID,
    items: list[RecommendedResearch],
    append: bool = False,
) -> list[RecommendedResearch]:
    """
    Persist recommendations for a run.

    By default idempotent: if rows already exist, return them.
    Pass append=True (memory follow-ups) to add without blocking later experiment recs.
    Never auto-queues or executes follow-ups (status stays PROPOSED).
    """
    existing = await load_recommendations(session, research_run_id)
    if existing and not append:
        return existing

    existing_titles = {r.title for r in existing}
    persisted: list[RecommendedResearch] = list(existing) if append else []
    for item in items:
        if append and item.title in existing_titles:
            continue
        # Enforce PROPOSED — never auto-execute
        item.status = RecommendationStatus.PROPOSED
        row = ResearchRecommendation(
            id=item.recommendation_id,
            research_run_id=research_run_id,
            source_hypothesis_id=item.source_hypothesis_id,
            source_opportunity_id=item.source_opportunity_id,
            evaluation_id=item.evaluation_id,
            title=item.title,
            research_question=item.research_question,
            rationale=item.rationale,
            proposed_change=item.proposed_change,
            priority=item.priority.value,
            status=RecommendationStatus.PROPOSED.value,
            grounded_metrics=item.grounded_metrics,
            source_classification=(
                item.source_classification.value if item.source_classification else None
            ),
            payload=item.model_dump(mode="json"),
        )
        session.add(row)
        persisted.append(item)
        existing_titles.add(item.title)
    await session.flush()
    return persisted
