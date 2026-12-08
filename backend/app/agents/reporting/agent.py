"""Reporting Agent — structured research reports with deterministic fallback."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ReportRecord
from app.logging_config import get_logger
from app.schemas.agents import ReportRequest
from app.schemas.domain import (
    BacktestResult,
    EvaluationResult,
    EvaluationStatus,
    Hypothesis,
    MarketAnomaly,
    ResearchPlan,
    ResearchReport,
)
from app.services.llm import llm_available, structured_invoke

logger = get_logger(__name__)
PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "report_v1.md"


def _anomaly_summary(anomalies: list[MarketAnomaly]) -> str:
    if not anomalies:
        return "No linked anomalies recorded for this hypothesis."
    parts = []
    for a in anomalies[:5]:
        parts.append(
            f"{a.symbol} {a.anomaly_type.value} (severity={a.severity:.2f}): {a.description}"
        )
    return "; ".join(parts)


def build_report_fallback(request: ReportRequest) -> ResearchReport:
    """Deterministic ResearchReport template (no LLM)."""
    h = request.hypothesis
    plan = request.plan
    result = request.result
    ev = request.evaluation
    m = result.metrics

    research_question = h.research_question or h.hypothesis_statement

    why = (
        f"Investigated '{h.title}' because monitoring surfaced related market anomalies "
        f"and the hypothesis ({h.hypothesis_type.value}) was deemed testable."
    )
    design = (
        f"Universe={', '.join(plan.asset_universe)}; "
        f"entry={len(plan.entry_rules.conditions)} condition(s) ({plan.entry_rules.logic}); "
        f"side={plan.entry_rules.side}; holding_period={plan.holding_period}d; "
        f"costs={plan.transaction_cost_bps} bps; "
        f"window={plan.backtest_start.isoformat()}→{plan.backtest_end.isoformat()}; "
        f"benchmark={plan.benchmark}."
    )
    backtest = (
        f"n_trades={m.n_trades}, total_return={m.total_return:.2%}, "
        f"sharpe={m.sharpe:.2f}, max_drawdown={m.max_drawdown:.2%}, "
        f"win_rate={m.win_rate:.2%}, excess_return={m.excess_return:.2%}"
        + (
            f" (hedged vs {plan.benchmark}: sharpe={m.idea_sharpe:.2f}, "
            f"max_drawdown={m.idea_max_drawdown:.2%})"
            if m.excess_basis == "hedged"
            else ""
        )
        + ". "
        "Metrics are research-only and not investable signals."
    )
    benchmark = (
        f"Strategy total_return={m.total_return:.2%} vs benchmark "
        f"({plan.benchmark}) return={m.benchmark_return:.2%} "
        + (
            f"(hedged excess, each position offset by {plan.benchmark}: {m.excess_return:.2%})."
            if m.excess_basis == "hedged"
            else f"(excess={m.excess_return:.2%})."
        )
    )
    critic = (
        f"Critic status={ev.status.value}, validation_score={ev.validation_score}/100, "
        f"risk_flags={ev.risk_flags or ['none']}."
    )
    risks = (
        "Limitations include possible overfitting, sample bias, transaction-cost sensitivity, "
        "and lack of live slippage. This is research output only — not investment advice."
    )
    if ev.weaknesses:
        risks = risks + " Critic weaknesses: " + "; ".join(ev.weaknesses[:3])

    rationale_parts = [
        f"Classified as {ev.status.value} with validation score {ev.validation_score}/100."
    ]
    if ev.weaknesses:
        rationale_parts.append("Weaknesses: " + "; ".join(ev.weaknesses[:3]) + ".")
    if ev.risk_flags:
        rationale_parts.append("Risk flags: " + "; ".join(ev.risk_flags[:3]) + ".")
    if ev.strengths and ev.status == EvaluationStatus.PROMISING:
        rationale_parts.append("Supporting strengths: " + "; ".join(ev.strengths[:3]) + ".")
    if not ev.weaknesses and not ev.risk_flags:
        rationale_parts.append("No major weaknesses or risk flags were recorded by the critic.")
    classification_rationale = " ".join(rationale_parts)

    assessment = (
        f"Final assessment: {ev.status.value} (score {ev.validation_score}). "
        f"{classification_rationale} "
        f"{h.hypothesis_statement} "
        "This does not guarantee profitability."
    )

    return ResearchReport(
        hypothesis_id=h.hypothesis_id,
        research_run_id=request.research_run_id,
        status=ev.status,
        title=h.title,
        why_investigated=why,
        triggering_anomaly_summary=_anomaly_summary(request.anomalies),
        experiment_design=design,
        backtest_summary=backtest,
        benchmark_comparison=benchmark,
        critic_evaluation=critic,
        risks_and_limitations=risks,
        final_assessment=assessment,
        research_question=research_question,
        classification_rationale=classification_rationale,
        strengths=list(ev.strengths) if ev.strengths else [],
        weaknesses=list(ev.weaknesses) if ev.weaknesses else [],
        risk_flags=list(ev.risk_flags) if ev.risk_flags else [],
        recommended_next_steps=list(ev.recommended_next_steps)
        if ev.recommended_next_steps
        else [],
        validation_score=ev.validation_score,
        metrics=m,
        plan_snapshot=plan.model_dump(mode="json"),
    )


def _normalize_report(report: ResearchReport, request: ReportRequest) -> ResearchReport:
    fallback = build_report_fallback(request)
    return report.model_copy(
        update={
            "hypothesis_id": request.hypothesis.hypothesis_id,
            "research_run_id": request.research_run_id,
            "status": request.evaluation.status,
            "title": report.title or fallback.title,
            "why_investigated": report.why_investigated or fallback.why_investigated,
            "triggering_anomaly_summary": report.triggering_anomaly_summary
            or fallback.triggering_anomaly_summary,
            "experiment_design": report.experiment_design or fallback.experiment_design,
            "backtest_summary": report.backtest_summary or fallback.backtest_summary,
            "benchmark_comparison": report.benchmark_comparison or fallback.benchmark_comparison,
            "critic_evaluation": report.critic_evaluation or fallback.critic_evaluation,
            "risks_and_limitations": report.risks_and_limitations
            or fallback.risks_and_limitations,
            "final_assessment": report.final_assessment or fallback.final_assessment,
            "research_question": report.research_question or fallback.research_question,
            "classification_rationale": report.classification_rationale
            or fallback.classification_rationale,
            "strengths": report.strengths if report.strengths is not None else fallback.strengths,
            "weaknesses": report.weaknesses
            if report.weaknesses is not None
            else fallback.weaknesses,
            "risk_flags": report.risk_flags
            if report.risk_flags is not None
            else fallback.risk_flags,
            "recommended_next_steps": report.recommended_next_steps
            if report.recommended_next_steps is not None
            else fallback.recommended_next_steps,
            "validation_score": fallback.validation_score,
            "metrics": fallback.metrics,
            "plan_snapshot": report.plan_snapshot or fallback.plan_snapshot,
        }
    )


def _load_prompt(request: ReportRequest) -> tuple[str, str]:
    raw = PROMPT_PATH.read_text()
    body = (
        raw.replace(
            "{{hypothesis_json}}",
            json.dumps(request.hypothesis.model_dump(mode="json"), indent=2),
        )
        .replace(
            "{{anomalies_json}}",
            json.dumps([a.model_dump(mode="json") for a in request.anomalies], indent=2),
        )
        .replace("{{plan_json}}", json.dumps(request.plan.model_dump(mode="json"), indent=2))
        .replace(
            "{{backtest_json}}",
            json.dumps(
                {
                    "metrics": request.result.metrics.model_dump(mode="json"),
                    "n_trades": request.result.metrics.n_trades,
                },
                indent=2,
            ),
        )
        .replace(
            "{{evaluation_json}}",
            json.dumps(request.evaluation.model_dump(mode="json"), indent=2),
        )
    )
    system = (
        "You write structured quantitative research reports for human review. "
        "Prompt version: report_v1."
    )
    return system, body


class ReportingAgent:
    """Assemble ResearchReport from pipeline artifacts."""

    async def run(
        self,
        session: AsyncSession,
        request: ReportRequest,
        *,
        persist: bool = True,
        force_fallback: bool = False,
    ) -> ResearchReport:
        report: ResearchReport | None = None
        used_llm = False

        if not force_fallback and llm_available():
            try:
                system, user = _load_prompt(request)
                raw_report = structured_invoke(ResearchReport, system, user)
                report = _normalize_report(raw_report, request)
                used_llm = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("reporting_llm_failed_falling_back", error=str(exc))
                report = None

        if report is None:
            report = build_report_fallback(request)

        logger.info(
            "report_generated",
            report_id=str(report.report_id),
            hypothesis_id=str(report.hypothesis_id),
            status=report.status.value,
            used_llm=used_llm,
        )

        if persist:
            await self._persist(session, report)

        return report

    async def _persist(self, session: AsyncSession, report: ResearchReport) -> None:
        session.add(
            ReportRecord(
                id=report.report_id,
                hypothesis_id=report.hypothesis_id,
                research_run_id=report.research_run_id,
                status=report.status.value,
                title=report.title,
                payload=report.model_dump(mode="json"),
            )
        )
        await session.flush()
