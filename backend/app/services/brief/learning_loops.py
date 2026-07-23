"""Research learning-loop visualization builders."""

from __future__ import annotations

from app.schemas.domain import (
    BriefOpportunity,
    EvaluationStatus,
    Hypothesis,
    LearningLoopStep,
    OpportunityResearchStatus,
    RecommendedResearch,
    ResearchLearningLoop,
    ResearchReport,
)


def build_learning_loops(
    *,
    brief_opportunities: list[BriefOpportunity],
    hypotheses: list[Hypothesis],
    reports_by_hid: dict[str, ResearchReport],
    hyp_outcomes: dict[str, str | None],
    recommendations: list[RecommendedResearch],
    limit: int = 3,
) -> list[ResearchLearningLoop]:
    """Build simple OBSERVE → HYPOTHESIS → OUTCOME → LEARN → NEXT chains."""
    hyp_by_opp: dict[str, list[Hypothesis]] = {}
    for h in hypotheses:
        if h.source_opportunity_id is None:
            continue
        hyp_by_opp.setdefault(str(h.source_opportunity_id), []).append(h)

    rec_by_hyp: dict[str, list[RecommendedResearch]] = {}
    for r in recommendations:
        if r.source_hypothesis_id:
            rec_by_hyp.setdefault(str(r.source_hypothesis_id), []).append(r)

    loops: list[ResearchLearningLoop] = []
    candidates = [
        b
        for b in brief_opportunities
        if b.research_status
        not in {
            OpportunityResearchStatus.NOT_INVESTIGATED,
            OpportunityResearchStatus.RESEARCHING,
        }
        and b.hypotheses_generated > 0
    ]
    candidates.sort(
        key=lambda b: b.opportunity.opportunity_score,
        reverse=True,
    )

    for brief_opp in candidates[:limit]:
        opp = brief_opp.opportunity
        steps: list[LearningLoopStep] = [
            LearningLoopStep(
                kind="opportunity",
                title=f"{opp.symbol} Research Opportunity",
                detail=(
                    f"Research Opportunity Score: {opp.opportunity_score}/100. "
                    "Score measures unusual, information-rich conditions — not "
                    "expected return or strategy success probability."
                ),
                metrics={"research_opportunity_score": float(opp.opportunity_score)},
            )
        ]
        linked = hyp_by_opp.get(str(opp.opportunity_id), [])
        for h in linked[:2]:
            hid = str(h.hypothesis_id)
            report = reports_by_hid.get(hid)
            outcome = hyp_outcomes.get(hid) or (report.status.value if report else None)
            steps.append(
                LearningLoopStep(
                    kind="hypothesis",
                    title=h.title,
                    detail=h.hypothesis_statement[:240],
                )
            )
            metrics: dict[str, float] = {}
            if report and report.metrics:
                metrics = {
                    "sharpe": float(report.metrics.sharpe),
                    "max_drawdown": float(report.metrics.max_drawdown),
                    "excess_return": float(report.metrics.excess_return),
                }
            outcome_detail = outcome or "UNKNOWN"
            if metrics:
                bits = []
                if "sharpe" in metrics:
                    bits.append(f"Sharpe: {metrics['sharpe']:.2f}")
                if "max_drawdown" in metrics:
                    bits.append(f"Max Drawdown: {metrics['max_drawdown']:.1%}")
                if metrics.get("excess_return", 0) < 0:
                    bits.append("Negative excess return")
                outcome_detail = f"{outcome} — " + "; ".join(bits) if bits else outcome_detail
            steps.append(
                LearningLoopStep(
                    kind="outcome",
                    title=outcome or "OUTCOME",
                    detail=outcome_detail,
                    metrics=metrics,
                )
            )
            learning_text = ""
            if outcome == EvaluationStatus.REJECTED.value:
                learning_text = (
                    "Historical evidence did not support the tested hypothesis "
                    "under the evaluated rules."
                )
            elif outcome == EvaluationStatus.INSUFFICIENT_EVIDENCE.value:
                learning_text = (
                    "Too few trades to evaluate the hypothesis reliably."
                )
            elif outcome == EvaluationStatus.PROMISING.value:
                learning_text = (
                    "Under the tested conditions, results looked promising and "
                    "warrant confirmatory research."
                )
            elif outcome == EvaluationStatus.NEEDS_MORE_RESEARCH.value:
                learning_text = (
                    "Results were inconclusive; further controlled variants are needed."
                )
            if learning_text:
                steps.append(
                    LearningLoopStep(
                        kind="learning",
                        title="AI Learning",
                        detail=learning_text,
                        metrics=metrics,
                    )
                )
            for rec in rec_by_hyp.get(hid, [])[:1]:
                steps.append(
                    LearningLoopStep(
                        kind="recommendation",
                        title="Recommended Next Research",
                        detail=rec.research_question,
                    )
                )
        loops.append(
            ResearchLearningLoop(
                opportunity_id=opp.opportunity_id,
                symbol=opp.symbol,
                research_opportunity_score=opp.opportunity_score,
                steps=steps,
            )
        )
    return loops
