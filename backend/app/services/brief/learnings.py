"""Synthesize research conclusions from completed experiments only."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from app.schemas.domain import (
    EvaluationStatus,
    Hypothesis,
    HypothesisPipelineOutcome,
    PerformanceMetrics,
    ResearchLearning,
    ResearchReport,
)

_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)

_COMPLETED_OUTCOMES = {
    HypothesisPipelineOutcome.PROMISING.value,
    HypothesisPipelineOutcome.NEEDS_MORE_RESEARCH.value,
    HypothesisPipelineOutcome.REJECTED.value,
    HypothesisPipelineOutcome.INSUFFICIENT_EVIDENCE.value,
    EvaluationStatus.PROMISING.value,
    EvaluationStatus.NEEDS_MORE_RESEARCH.value,
    EvaluationStatus.REJECTED.value,
    EvaluationStatus.INSUFFICIENT_EVIDENCE.value,
}


def strip_identifiers(text: str) -> str:
    """Remove UUIDs and run-id style fragments from prose."""
    cleaned = _UUID_RE.sub("", text)
    cleaned = re.sub(r"\brun\s+[0-9a-f]{6,}\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" .;")
    return cleaned


def _metrics_from_report(report: ResearchReport) -> dict[str, float]:
    if not report.metrics:
        return {}
    m = report.metrics
    return {
        "sharpe": float(m.sharpe),
        "max_drawdown": float(m.max_drawdown),
        "excess_return": float(m.excess_return),
        "total_return": float(m.total_return),
        "n_trades": float(m.n_trades),
        "win_rate": float(m.win_rate),
        "cagr": float(m.cagr),
    }


def _symbol_from_hypothesis(hypothesis: Hypothesis | None) -> str | None:
    if hypothesis is None:
        return None
    if hypothesis.asset_universe:
        return hypothesis.asset_universe[0]
    return None


def _learning_for_experiment(
    *,
    hypothesis: Hypothesis,
    report: ResearchReport | None,
    classification: str | None,
    metrics: PerformanceMetrics | None,
) -> ResearchLearning:
    symbol = _symbol_from_hypothesis(hypothesis)
    title = hypothesis.title
    status = None
    if classification:
        try:
            status = EvaluationStatus(classification)
        except ValueError:
            status = report.status if report else None
    elif report:
        status = report.status

    grounded = _metrics_from_report(report) if report else {}
    if metrics and not grounded:
        grounded = {
            "sharpe": float(metrics.sharpe),
            "max_drawdown": float(metrics.max_drawdown),
            "excess_return": float(metrics.excess_return),
            "total_return": float(metrics.total_return),
            "n_trades": float(metrics.n_trades),
            "win_rate": float(metrics.win_rate),
            "cagr": float(metrics.cagr),
        }

    hyp_type = hypothesis.hypothesis_type.value.replace("_", " ").lower()
    sym = symbol or "the tested universe"

    if status == EvaluationStatus.REJECTED:
        sharpe = grounded.get("sharpe")
        dd = grounded.get("max_drawdown")
        excess = grounded.get("excess_return")
        parts = [
            f"{sym} was investigated under a {hyp_type} hypothesis "
            f"titled “{title}”.",
            "Historical testing did not support the tested rules.",
        ]
        evidence: list[str] = []
        if sharpe is not None:
            evidence.append(f"Sharpe ratio of {sharpe:.2f}")
        if dd is not None:
            evidence.append(f"maximum drawdown of {dd:.1%}")
        if excess is not None:
            evidence.append(f"excess return of {excess:.1%} versus the benchmark")
        if evidence:
            parts.append(
                "The tested strategy produced "
                + (", ".join(evidence[:-1]) + f", and {evidence[-1]}" if len(evidence) > 1 else evidence[0])
                + "."
            )
        parts.append(
            "This suggests that under the tested conditions, the specific hypothesis "
            "was not supported by the historical evidence — not that the broader "
            "market regime has been proven."
        )
        statement = " ".join(parts)
    elif status == EvaluationStatus.INSUFFICIENT_EVIDENCE:
        n = int(grounded.get("n_trades", 0))
        statement = (
            f"The experiment on {sym} (“{title}”) could not be evaluated with "
            f"adequate statistical power"
            + (f" ({n} trades observed)" if n >= 0 else "")
            + ". Historical evidence from this experiment is insufficient to accept "
            "or reject the hypothesis under the tested rules."
        )
    elif status == EvaluationStatus.NEEDS_MORE_RESEARCH:
        sharpe = grounded.get("sharpe")
        statement = (
            f"Results for {sym} (“{title}”) were inconclusive under the tested "
            f"{hyp_type} rules"
            + (f" (Sharpe {sharpe:.2f})" if sharpe is not None else "")
            + ". Historical evidence from this experiment suggests further "
            "controlled research before drawing a firm conclusion."
        )
    elif status == EvaluationStatus.PROMISING:
        sharpe = grounded.get("sharpe")
        excess = grounded.get("excess_return")
        statement = (
            f"Under the tested conditions, the {hyp_type} hypothesis on {sym} "
            f"(“{title}”) produced promising empirical results"
            + (f" with Sharpe {sharpe:.2f}" if sharpe is not None else "")
            + (f" and excess return {excess:.1%}" if excess is not None else "")
            + ". These findings apply only to the specific rules and sample tested "
            "and still require walk-forward confirmation."
        )
    else:
        statement = (
            f"The experiment on {sym} (“{title}”) completed without a clear "
            "classification suitable for a research conclusion."
        )

    return ResearchLearning(
        symbol=symbol,
        hypothesis_title=title,
        classification=status,
        statement=strip_identifiers(statement),
        grounded_metrics=grounded,
    )


def synthesize_cross_experiment_patterns(
    learnings: list[ResearchLearning],
) -> list[ResearchLearning]:
    """Add cautious cross-experiment notes when patterns are present."""
    if len(learnings) < 2:
        return []
    rejected = [L for L in learnings if L.classification == EvaluationStatus.REJECTED]
    insufficient = [
        L for L in learnings if L.classification == EvaluationStatus.INSUFFICIENT_EVIDENCE
    ]
    extras: list[ResearchLearning] = []
    if len(rejected) >= 2:
        types_note = "multiple hypotheses"
        extras.append(
            ResearchLearning(
                symbol=None,
                hypothesis_title="Cross-experiment pattern",
                classification=EvaluationStatus.REJECTED,
                statement=(
                    f"Across {len(rejected)} completed experiments, {types_note} "
                    "failed validation under the tested rules. This suggests the "
                    "specific setups evaluated in this run were not robust — not "
                    "that related strategies cannot work under different conditions."
                ),
                grounded_metrics={},
            )
        )
    if len(insufficient) >= 2:
        extras.append(
            ResearchLearning(
                symbol=None,
                hypothesis_title="Sample-size pattern",
                classification=EvaluationStatus.INSUFFICIENT_EVIDENCE,
                statement=(
                    f"{len(insufficient)} experiments produced too few trades for "
                    "reliable inference. Expanding the universe or relaxing entry "
                    "thresholds may be required before those hypotheses can be evaluated."
                ),
                grounded_metrics={},
            )
        )
    return extras


def synthesize_learnings(
    *,
    hypotheses: list[Hypothesis],
    reports_by_hid: dict[str, ResearchReport],
    hyp_outcomes: dict[str, str | None],
    metrics_by_hid: dict[str, PerformanceMetrics | None] | None = None,
) -> list[ResearchLearning]:
    """Build learnings only from hypotheses that completed empirical evaluation."""
    metrics_by_hid = metrics_by_hid or {}
    learnings: list[ResearchLearning] = []
    for h in hypotheses:
        hid = str(h.hypothesis_id)
        outcome = hyp_outcomes.get(hid)
        if outcome not in _COMPLETED_OUTCOMES and hid not in reports_by_hid:
            continue
        # Duplicates / invalid / planning failures are not empirical learnings
        if outcome in {
            HypothesisPipelineOutcome.SKIPPED_DUPLICATE.value,
            HypothesisPipelineOutcome.INVALID_HYPOTHESIS.value,
            HypothesisPipelineOutcome.RESEARCH_PLANNING_FAILED.value,
            HypothesisPipelineOutcome.INSUFFICIENT_DATA.value,
            HypothesisPipelineOutcome.BACKTEST_FAILED.value,
            HypothesisPipelineOutcome.REJECTED_BEFORE_BACKTESTING.value,
        }:
            continue
        report = reports_by_hid.get(hid)
        if report is None and outcome not in _COMPLETED_OUTCOMES:
            continue
        classification = outcome
        if report is not None:
            classification = report.status.value
        learnings.append(
            _learning_for_experiment(
                hypothesis=h,
                report=report,
                classification=classification,
                metrics=metrics_by_hid.get(hid),
            )
        )
    learnings.extend(synthesize_cross_experiment_patterns(learnings))
    return learnings


def duplicate_note(duplicate_count: int) -> str | None:
    if duplicate_count <= 0:
        return None
    noun = "hypothesis" if duplicate_count == 1 else "hypotheses"
    verb = "was" if duplicate_count == 1 else "were"
    return (
        f"{duplicate_count} proposed {noun} {verb} not retested because substantially "
        "similar experiments already existed in Research Memory. The system reused "
        "prior research rather than repeating the same experiments."
    )


def assert_no_raw_ids(text: str) -> bool:
    return _UUID_RE.search(text) is None


def extract_grounded_values(learning: ResearchLearning) -> dict[str, Any]:
    return dict(learning.grounded_metrics)
