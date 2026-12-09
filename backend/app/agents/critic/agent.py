"""Evaluation / Critic Agent — deterministic rules with optional LLM critique."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import EvaluationRecord
from app.logging_config import get_logger
from app.schemas.agents import CriticRequest
from app.schemas.domain import (
    BacktestResult,
    EvaluationResult,
    EvaluationStatus,
    Hypothesis,
    PerformanceMetrics,
    ResearchPlan,
)
from app.services.llm import llm_available, structured_invoke

logger = get_logger(__name__)
PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "critic_v1.md"

# Rule thresholds (sample size comes from settings.min_backtest_trades)
LARGE_DRAWDOWN = -0.25
POOR_SHARPE = 0.3
HIGH_TURNOVER_TRADES_PER_YEAR = 50.0

# Score deductions per flag
DEDUCTIONS = {
    "WEAK_SAMPLE_SIZE": 25,
    "ZERO_TRADES": 25,
    "INSUFFICIENT_EVIDENCE": 25,
    "LARGE_MAX_DRAWDOWN": 25,
    "POOR_SHARPE": 20,
    "HIGH_TURNOVER": 15,
    "NEGATIVE_EXCESS_RETURN": 20,
    "CI_CROSSES_ZERO": 15,
}


class CriticLLMInsights(BaseModel):
    """Qualitative critique only — score/status remain rule-driven."""

    strengths: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    recommended_next_steps: list[str] = Field(default_factory=list)


def _turnover_proxy(metrics: PerformanceMetrics, result: BacktestResult) -> float:
    """Approximate annualized trade rate from equity curve length."""
    n_days = max(len(result.equity_curve), 1)
    return metrics.n_trades * 252.0 / n_days


def apply_rule_checks(
    metrics: PerformanceMetrics,
    result: BacktestResult,
    *,
    min_backtest_trades: int | None = None,
) -> tuple[int, list[str], list[str], list[str], list[str]]:
    """
    Deterministic critic rules.

    Returns (score, risk_flags, strengths, weaknesses, recommended_next_steps).

    When n_trades is zero or below the configured minimum, flags include
    INSUFFICIENT_EVIDENCE (and ZERO_TRADES / WEAK_SAMPLE_SIZE). Callers must use
    status_from_score(..., risk_flags=...) so these short-circuit to
    INSUFFICIENT_EVIDENCE rather than REJECTED.
    """
    min_trades = (
        min_backtest_trades
        if min_backtest_trades is not None
        else get_settings().min_backtest_trades
    )
    flags: list[str] = []
    strengths: list[str] = []
    weaknesses: list[str] = []
    next_steps: list[str] = []

    insufficient = metrics.n_trades == 0
    # Uncertainty-aware sample assessment (no "need >= N = valid" claim).
    ci_low = metrics.event_excess_ci_low
    ci_high = metrics.event_excess_ci_high
    event_n = metrics.event_count if metrics.event_count is not None else metrics.n_trades
    soft_floor = min_trades  # configurable guardrail for obviously tiny samples

    if metrics.n_trades == 0:
        flags.append("ZERO_TRADES")
        flags.append("INSUFFICIENT_EVIDENCE")
        weaknesses.append("Zero trades — insufficient evidence to evaluate the hypothesis.")
        next_steps.append(
            "Relax entry thresholds or expand the universe to generate qualifying events."
        )
    elif event_n < soft_floor:
        flags.append("WEAK_SAMPLE_SIZE")
        flags.append("INSUFFICIENT_EVIDENCE")
        weaknesses.append(
            f"Only {event_n} qualifying events were observed, producing high uncertainty "
            "around the estimated effect."
        )
        if ci_low is not None and ci_high is not None:
            weaknesses.append(
                f"95% CI for mean event excess: [{ci_low:.2%}, {ci_high:.2%}]."
            )
        next_steps.append(
            "Expand cross-sectionally across the asset universe and/or extend history "
            "to reduce uncertainty; do not treat any fixed trade count as proof of validity."
        )
    else:
        strengths.append(f"Observed {event_n} qualifying events/trades.")
        if ci_low is not None and ci_high is not None:
            if ci_low <= 0 <= ci_high:
                flags.append("CI_CROSSES_ZERO")
                weaknesses.append(
                    f"95% CI for mean event excess crosses zero "
                    f"([{ci_low:.2%}, {ci_high:.2%}]) — effect is statistically inconclusive."
                )
            else:
                strengths.append(
                    f"95% CI for mean event excess: [{ci_low:.2%}, {ci_high:.2%}]."
                )

    insufficient = "INSUFFICIENT_EVIDENCE" in flags or "ZERO_TRADES" in flags

    # Empirical risk checks still recorded for context even when sample is weak,
    # but REJECTED is only assigned when evidence is sufficient (see status_from_score).
    if metrics.idea_max_drawdown < LARGE_DRAWDOWN:
        flags.append("LARGE_MAX_DRAWDOWN")
        weaknesses.append(
            f"Large max drawdown ({metrics.idea_max_drawdown:.1%}; threshold {LARGE_DRAWDOWN:.0%})."
        )
        if not insufficient:
            next_steps.append(
                "Investigate risk controls (stops, position sizing) or regime filters."
            )
    elif not insufficient:
        strengths.append(f"Drawdown within tolerance ({metrics.idea_max_drawdown:.1%}).")

    if metrics.idea_sharpe < POOR_SHARPE:
        flags.append("POOR_SHARPE")
        weaknesses.append(
            f"Poor Sharpe ratio ({metrics.idea_sharpe:.2f}; threshold {POOR_SHARPE})."
        )
        if not insufficient:
            next_steps.append(
                "Refine signal thresholds or account for costs before promoting further."
            )
    elif not insufficient:
        strengths.append(f"Acceptable Sharpe ({metrics.idea_sharpe:.2f}).")

    turnover = _turnover_proxy(metrics, result)
    if not insufficient and turnover > HIGH_TURNOVER_TRADES_PER_YEAR:
        flags.append("HIGH_TURNOVER")
        weaknesses.append(
            f"High turnover proxy (~{turnover:.0f} trades/year; threshold "
            f"{HIGH_TURNOVER_TRADES_PER_YEAR:.0f})."
        )
        next_steps.append(
            "Lengthen holding period or reduce re-entry frequency to cut turnover."
        )
    elif not insufficient:
        strengths.append(f"Turnover proxy acceptable (~{turnover:.0f} trades/year).")

    if metrics.event_mean_excess_return is not None:
        excess_for_flag = float(metrics.event_mean_excess_return)
        excess_label = "mean event excess return"
    else:
        excess_for_flag = float(metrics.excess_return)
        excess_label = (
            "hedged portfolio excess return"
            if metrics.excess_basis == "hedged"
            else "portfolio excess return vs buy-and-hold benchmark"
        )

    if excess_for_flag < 0:
        flags.append("NEGATIVE_EXCESS_RETURN")
        weaknesses.append(
            f"Negative {excess_label} ({excess_for_flag:.1%})."
        )
        if not insufficient:
            next_steps.append(
                "Revisit the thesis or reject unless a clear regime subset improves results."
            )
    elif not insufficient:
        strengths.append(f"Positive {excess_label} ({excess_for_flag:.1%}).")

    score = 100
    for flag in flags:
        score -= DEDUCTIONS.get(flag, 10)
    score = max(0, min(100, score))

    if not next_steps:
        next_steps.append("Run walk-forward / out-of-sample validation before human review.")
    else:
        next_steps.append("Add walk-forward validation to stress-test stability.")

    return score, flags, strengths, weaknesses, next_steps


def status_from_score(
    score: int,
    *,
    risk_flags: list[str] | None = None,
    n_trades: int | None = None,
    min_backtest_trades: int | None = None,
    metrics: PerformanceMetrics | None = None,
) -> EvaluationStatus:
    """Map score → status using uncertainty-aware evidence rules."""
    flags = risk_flags or []
    if "INSUFFICIENT_EVIDENCE" in flags or "ZERO_TRADES" in flags:
        return EvaluationStatus.INSUFFICIENT_EVIDENCE

    min_trades = (
        min_backtest_trades
        if min_backtest_trades is not None
        else get_settings().min_backtest_trades
    )
    event_n = None
    if metrics is not None:
        event_n = metrics.event_count if metrics.event_count is not None else metrics.n_trades
    elif n_trades is not None:
        event_n = n_trades
    if event_n is not None and event_n < min_trades:
        return EvaluationStatus.INSUFFICIENT_EVIDENCE

    # Adequate sample but inconclusive CI → needs more research, not rejection
    if "CI_CROSSES_ZERO" in flags:
        return EvaluationStatus.NEEDS_MORE_RESEARCH

    # OOS weakening: if OOS mean excess is materially worse / negative while IS positive
    if metrics and metrics.in_sample_metrics and metrics.out_of_sample_metrics:
        is_ex = metrics.in_sample_metrics.get("event_mean_excess_return")
        oos_ex = metrics.out_of_sample_metrics.get("event_mean_excess_return")
        if is_ex is not None and oos_ex is not None and is_ex > 0 and oos_ex <= 0:
            return EvaluationStatus.NEEDS_MORE_RESEARCH

    if score < 40:
        return EvaluationStatus.REJECTED
    if score < 65:
        return EvaluationStatus.NEEDS_MORE_RESEARCH
    return EvaluationStatus.PROMISING


def _merge_unique(base: list[str], extra: list[str]) -> list[str]:
    seen = {x.strip().lower() for x in base}
    out = list(base)
    for item in extra:
        key = item.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _load_prompt(
    hypothesis: Hypothesis,
    plan: ResearchPlan,
    result: BacktestResult,
    score: int,
    status: EvaluationStatus,
    flags: list[str],
) -> tuple[str, str]:
    raw = PROMPT_PATH.read_text()
    backtest_summary = {
        "result_id": str(result.result_id),
        "hypothesis_id": str(result.hypothesis_id),
        "plan_id": str(result.plan_id),
        "metrics": result.metrics.model_dump(mode="json"),
        "n_trades": result.metrics.n_trades,
        "n_equity_points": len(result.equity_curve),
    }
    body = (
        raw.replace("{{hypothesis_json}}", json.dumps(hypothesis.model_dump(mode="json"), indent=2))
        .replace("{{plan_json}}", json.dumps(plan.model_dump(mode="json"), indent=2))
        .replace("{{backtest_json}}", json.dumps(backtest_summary, indent=2))
        .replace("{{rule_flags_json}}", json.dumps(flags))
        .replace("{{validation_score}}", str(score))
        .replace("{{status}}", status.value)
    )
    system = (
        "You critique quantitative research experiments skeptically. "
        "Prompt version: critic_v1."
    )
    return system, body


class EvaluationCriticAgent:
    """Score backtests with deterministic rules; optionally enrich via LLM."""

    async def run(
        self,
        session: AsyncSession,
        request: CriticRequest,
        *,
        research_run_id: UUID | None = None,
        persist: bool = True,
        force_fallback: bool = False,
    ) -> EvaluationResult:
        score, flags, strengths, weaknesses, next_steps = apply_rule_checks(
            request.result.metrics,
            request.result,
        )
        from app.services.evidence_gates import evaluate_evidence_gates
        from app.services.signal_vs_strategy import signal_vs_strategy_assessment

        from app.services.multiple_testing import load_ledger, trial_key

        ledger = await load_ledger(
            session,
            exclude_result_id=request.result.result_id,
            exclude_trial=trial_key(request.result.config_snapshot),
        )
        gate_result = evaluate_evidence_gates(request.result.metrics, ledger=ledger)
        status = gate_result.classification
        score = gate_result.score
        flags = list(dict.fromkeys([*flags, *gate_result.risk_flags]))
        if gate_result.why:
            weaknesses = _merge_unique(
                weaknesses,
                [f"Evidence gates: {gate_result.why}"],
            )
        svs = signal_vs_strategy_assessment(request.result.metrics)
        if svs.get("interpretation"):
            weaknesses = _merge_unique(weaknesses, [str(svs["interpretation"])])
        if gate_result.unresolved_question:
            next_steps = _merge_unique(
                [gate_result.unresolved_question],
                next_steps,
            )
        used_llm = False

        if not force_fallback and llm_available():
            try:
                system, user = _load_prompt(
                    request.hypothesis,
                    request.plan,
                    request.result,
                    score,
                    status,
                    flags,
                )
                insights = structured_invoke(CriticLLMInsights, system, user)
                strengths = _merge_unique(strengths, insights.strengths)
                weaknesses = _merge_unique(weaknesses, insights.weaknesses)
                next_steps = _merge_unique(next_steps, insights.recommended_next_steps)
                used_llm = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("critic_llm_failed_rules_only", error=str(exc))

        evaluation = EvaluationResult(
            hypothesis_id=request.hypothesis.hypothesis_id,
            validation_score=score,
            status=status,
            strengths=strengths,
            weaknesses=weaknesses,
            risk_flags=flags,
            recommended_next_steps=next_steps,
            evidence_gates=[g.model_dump(mode="json") for g in gate_result.gates],
            classification_why=gate_result.why,
            unresolved_question=gate_result.unresolved_question,
            evidence_gate_target=gate_result.evidence_gate_target,
        )

        logger.info(
            "evaluation_complete",
            hypothesis_id=str(evaluation.hypothesis_id),
            score=score,
            status=status.value,
            risk_flags=flags,
            used_llm=used_llm,
        )

        if persist and research_run_id is not None:
            await self._persist(session, evaluation)

        return evaluation

    async def _persist(self, session: AsyncSession, evaluation: EvaluationResult) -> None:
        session.add(
            EvaluationRecord(
                id=evaluation.evaluation_id,
                hypothesis_id=evaluation.hypothesis_id,
                validation_score=evaluation.validation_score,
                status=evaluation.status.value,
                payload=evaluation.model_dump(mode="json"),
            )
        )
        await session.flush()
