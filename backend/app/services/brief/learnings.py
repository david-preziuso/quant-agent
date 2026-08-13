"""Synthesize research conclusions from completed experiments only."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from app.schemas.domain import (
    EvaluationStatus,
    Hypothesis,
    HypothesisPipelineOutcome,
    LearningKind,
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
        **(
            {"event_count": float(m.event_count)}
            if m.event_count is not None
            else {}
        ),
        **(
            {"event_mean_excess_return": float(m.event_mean_excess_return)}
            if m.event_mean_excess_return is not None
            else {}
        ),
        **(
            {"event_excess_ci_low": float(m.event_excess_ci_low)}
            if m.event_excess_ci_low is not None
            else {}
        ),
        **(
            {"event_excess_ci_high": float(m.event_excess_ci_high)}
            if m.event_excess_ci_high is not None
            else {}
        ),
        **(
            {
                "is_event_mean_excess_return": float(
                    (m.in_sample_metrics or {}).get("event_mean_excess_return")
                )
            }
            if (m.in_sample_metrics or {}).get("event_mean_excess_return") is not None
            else {}
        ),
        **(
            {
                "oos_event_mean_excess_return": float(
                    (m.out_of_sample_metrics or {}).get("event_mean_excess_return")
                )
            }
            if (m.out_of_sample_metrics or {}).get("event_mean_excess_return") is not None
            else {}
        ),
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
    lineage: dict[str, Any] | None = None,
) -> ResearchLearning:
    from app.services.experiment_lineage import experiment_subject_phrase, format_lineage_presentation

    lineage = lineage or {}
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
    if metrics:
        if metrics.independent_event_count is not None:
            grounded["independent_event_count"] = float(metrics.independent_event_count)
        if metrics.statistical_inference_available is not None:
            grounded["statistical_inference_available"] = (
                1.0 if metrics.statistical_inference_available else 0.0
            )
        if metrics.event_mean_excess_return is not None:
            grounded.setdefault(
                "event_mean_excess_return", float(metrics.event_mean_excess_return)
            )

    hyp_type = hypothesis.hypothesis_type.value.replace("_", " ").lower()
    subject = experiment_subject_phrase(lineage, fallback_title=title)
    # Display symbol for structured field: origin if present, else None for cross-section
    display_symbol = lineage.get("origin_hypothesis_symbol") or _symbol_from_hypothesis(
        hypothesis
    )
    if (lineage.get("experiment_mode") == "EVENT_STUDY") or len(
        lineage.get("experiment_universe") or []
    ) >= 5:
        # Avoid implying a single-symbol result label on the learning card
        display_symbol = lineage.get("origin_hypothesis_symbol")

    lineage_note = format_lineage_presentation(lineage)
    inference_ok = grounded.get("statistical_inference_available", 1.0) >= 0.5
    if "statistical_inference_available" not in grounded and metrics is not None:
        inference_ok = bool(metrics.statistical_inference_available is not False)

    if status == EvaluationStatus.REJECTED:
        sharpe = grounded.get("sharpe")
        dd = grounded.get("max_drawdown")
        excess = grounded.get("excess_return")
        parts = [
            f"{subject.capitalize() if subject[:1].islower() else subject} "
            f"was investigated under a {hyp_type} hypothesis.",
            "Historical testing did not support the tested rules.",
        ]
        if lineage_note:
            parts.insert(1, lineage_note)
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
        indep = grounded.get("independent_event_count")
        parts = [
            f"{subject[0].upper() + subject[1:] if subject else 'The experiment'} "
            f"could not be evaluated with adequate statistical power"
            + (
                f" ({int(indep)} independent / {n} raw events)"
                if indep is not None
                else (f" ({n} trades observed)" if n >= 0 else "")
            )
            + "."
        ]
        if lineage_note:
            parts.append(lineage_note)
        parts.append(
            "Descriptive metrics may be shown, but inferential conclusions "
            "(including confidence intervals) are unavailable. Historical evidence "
            "from this experiment is insufficient to accept or reject the hypothesis "
            "under the tested rules."
        )
        statement = " ".join(parts)
    elif status == EvaluationStatus.NEEDS_MORE_RESEARCH:
        n_events = grounded.get("event_count", grounded.get("n_trades"))
        mean_ex = grounded.get("event_mean_excess_return", grounded.get("excess_return"))
        ci_lo = grounded.get("event_excess_ci_low") if inference_ok else None
        ci_hi = grounded.get("event_excess_ci_high") if inference_ok else None
        oos_ex = grounded.get("oos_event_mean_excess_return")
        is_ex = grounded.get("is_event_mean_excess_return")
        is_n = grounded.get("is_event_count")
        bits = [
            f"Results for {subject} were inconclusive under the tested {hyp_type} rules."
        ]
        if lineage_note:
            bits.append(lineage_note)
        if n_events is not None and mean_ex is not None:
            clause = (
                f"Across {int(n_events)} historical events, descriptive mean excess "
                f"return was {mean_ex:.2%}"
            )
            if ci_lo is not None and ci_hi is not None:
                clause += f" (95% CI [{ci_lo:.2%}, {ci_hi:.2%}])"
            elif not inference_ok:
                clause += " (descriptive only; CI suppressed)"
            bits.append(clause + ".")
        if is_n is not None and float(is_n) <= 0:
            bits.append(
                "Discovery/in-sample had zero qualifying events, so the later period "
                "is not treated as meaningful out-of-sample validation."
            )
        elif (
            is_ex is not None
            and oos_ex is not None
            and float(is_ex) > 0
            and float(oos_ex) <= 0
        ):
            bits.append(
                "The apparent in-sample mean-excess effect weakened materially "
                "in the out-of-sample period."
            )
        else:
            bits.append(
                "Historical evidence from this experiment suggests further "
                "controlled research before drawing a firm conclusion."
            )
        statement = " ".join(bits)
    elif status == EvaluationStatus.PROMISING:
        sharpe = grounded.get("sharpe")
        excess = grounded.get("event_mean_excess_return", grounded.get("excess_return"))
        n_events = grounded.get("event_count", grounded.get("n_trades"))
        statement = (
            f"Under the tested conditions, {subject} produced promising empirical results"
            + (f" across {int(n_events)} events" if n_events is not None else "")
            + (f" with Sharpe {sharpe:.2f}" if sharpe is not None else "")
            + (f" and mean excess return {excess:.1%}" if excess is not None else "")
            + ". These findings apply only to the specific rules and sample tested "
            "and still require walk-forward confirmation."
        )
        if lineage_note:
            statement = lineage_note + " " + statement
    else:
        statement = (
            f"{subject[0].upper() + subject[1:] if subject else 'The experiment'} "
            "completed without a clear classification suitable for a research conclusion."
        )

    return ResearchLearning(
        symbol=display_symbol,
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


def synthesize_memory_learnings(
    *,
    hypotheses: list[Hypothesis],
    hyp_outcomes: dict[str, str | None],
    memory_meta_by_hid: dict[str, dict] | None = None,
) -> list[ResearchLearning]:
    """Research-memory activity learnings (even when no new backtest completed)."""
    memory_meta_by_hid = memory_meta_by_hid or {}
    memory_outcomes = {
        HypothesisPipelineOutcome.SKIPPED_DUPLICATE.value,
        HypothesisPipelineOutcome.FOLLOW_UP_CREATED.value,
        HypothesisPipelineOutcome.DUPLICATE_REJECTED.value,
    }
    matched = [
        h
        for h in hypotheses
        if hyp_outcomes.get(str(h.hypothesis_id)) in memory_outcomes
    ]
    if not matched:
        return []

    learnings: list[ResearchLearning] = []
    n = len(matched)
    n_gen = len(hypotheses)
    follow_ups = sum(
        1
        for h in matched
        if hyp_outcomes.get(str(h.hypothesis_id))
        == HypothesisPipelineOutcome.FOLLOW_UP_CREATED.value
    )
    rejected = sum(
        1
        for h in matched
        if hyp_outcomes.get(str(h.hypothesis_id))
        == HypothesisPipelineOutcome.DUPLICATE_REJECTED.value
    )
    weak = 0
    families: dict[str, int] = {}
    for h in matched:
        meta = memory_meta_by_hid.get(str(h.hypothesis_id)) or {}
        n_trades = meta.get("previous_n_trades")
        if n_trades is not None and int(n_trades) < 10:
            weak += 1
        fam = h.hypothesis_type.value.replace("_", " ").lower()
        families[fam] = families.get(fam, 0) + 1

    learnings.append(
        ResearchLearning(
            symbol=None,
            hypothesis_title="Research Memory overlap",
            classification=None,
            statement=strip_identifiers(
                f"{n}/{n_gen} generated hypotheses overlapped substantially with "
                "previous research in Research Memory."
                + (
                    f" {follow_ups} follow-up experiment(s) were proposed to progress "
                    "unresolved evidence."
                    if follow_ups
                    else ""
                )
                + (
                    f" {rejected} near-duplicate(s) were rejected because prior "
                    "REJECTED evidence already covered effectively identical tests."
                    if rejected
                    else ""
                )
            ),
            grounded_metrics={
                "memory_matches": float(n),
                "hypotheses_generated": float(n_gen),
                "follow_ups_created": float(follow_ups),
                "duplicate_rejected": float(rejected),
            },
            learning_kind=LearningKind.RESEARCH_MEMORY,
        )
    )
    if families:
        top_fam, top_n = max(families.items(), key=lambda kv: kv[1])
        if top_n >= 2:
            learnings.append(
                ResearchLearning(
                    symbol=None,
                    hypothesis_title="Hypothesis family concentration",
                    classification=None,
                    statement=strip_identifiers(
                        f"{top_fam.title()} hypotheses are highly represented in "
                        f"Research Memory matches this run ({top_n}/{n}). Future "
                        "hypothesis generation should prioritize less-explored "
                        "anomaly families when possible."
                    ),
                    grounded_metrics={"family_matches": float(top_n)},
                    learning_kind=LearningKind.RESEARCH_MEMORY,
                )
            )
    if weak:
        if follow_ups > 0:
            weak_action = (
                f"{follow_ups} follow-up(s) were created to expand unresolved evidence "
                "cross-sectionally rather than retesting a single symbol."
            )
        elif rejected > 0:
            weak_action = (
                f"{rejected} near-duplicate(s) were rejected (not re-expanded) because "
                "an equivalent follow-up already exists or prior parameters were identical."
            )
        else:
            weak_action = (
                "No new cross-sectional expansion was created in this run for those matches."
            )
        learnings.append(
            ResearchLearning(
                symbol=None,
                hypothesis_title="Inconclusive prior evidence",
                classification=EvaluationStatus.INSUFFICIENT_EVIDENCE,
                statement=strip_identifiers(
                    f"Previous evidence remains inconclusive because {weak} matched "
                    f"prior experiment(s) contain too few qualifying events. {weak_action}"
                ),
                grounded_metrics={
                    "weak_sample_matches": float(weak),
                    "follow_ups_created": float(follow_ups),
                    "duplicate_rejected": float(rejected),
                },
                learning_kind=LearningKind.RESEARCH_MEMORY,
            )
        )
    return learnings


def synthesize_learnings(
    *,
    hypotheses: list[Hypothesis],
    reports_by_hid: dict[str, ResearchReport],
    hyp_outcomes: dict[str, str | None],
    metrics_by_hid: dict[str, PerformanceMetrics | None] | None = None,
    memory_meta_by_hid: dict[str, dict] | None = None,
    lineage_by_hid: dict[str, dict] | None = None,
) -> list[ResearchLearning]:
    """Build empirical + research-memory learnings from run state."""
    metrics_by_hid = metrics_by_hid or {}
    lineage_by_hid = lineage_by_hid or {}
    learnings: list[ResearchLearning] = []
    for h in hypotheses:
        hid = str(h.hypothesis_id)
        outcome = hyp_outcomes.get(hid)
        if outcome not in _COMPLETED_OUTCOMES and hid not in reports_by_hid:
            continue
        # Duplicates / invalid / planning failures are not empirical learnings
        if outcome in {
            HypothesisPipelineOutcome.SKIPPED_DUPLICATE.value,
            HypothesisPipelineOutcome.FOLLOW_UP_CREATED.value,
            HypothesisPipelineOutcome.DUPLICATE_REJECTED.value,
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
                lineage=lineage_by_hid.get(hid),
            )
        )
    learnings.extend(synthesize_cross_experiment_patterns(learnings))
    learnings.extend(
        synthesize_memory_learnings(
            hypotheses=hypotheses,
            hyp_outcomes=hyp_outcomes,
            memory_meta_by_hid=memory_meta_by_hid,
        )
    )
    return learnings


def duplicate_note(duplicate_count: int, *, follow_ups_created: int = 0, duplicate_rejected: int = 0) -> str | None:
    if duplicate_count <= 0:
        return None
    noun = "hypothesis" if duplicate_count == 1 else "hypotheses"
    verb = "was" if duplicate_count == 1 else "were"
    parts = [
        f"{duplicate_count} proposed {noun} {verb} matched prior Research Memory entries."
    ]
    if follow_ups_created > 0:
        parts.append(
            f"{follow_ups_created} follow-up experiment(s) were created where prior "
            "evidence remained unresolved."
        )
    if duplicate_rejected > 0:
        parts.append(
            f"{duplicate_rejected} near-duplicate(s) were rejected without creating "
            "another equivalent follow-up."
        )
    if follow_ups_created == 0 and duplicate_rejected == 0:
        parts.append("No additional follow-ups were created from those matches.")
    return " ".join(parts)


def assert_no_raw_ids(text: str) -> bool:
    return _UUID_RE.search(text) is None


def extract_grounded_values(learning: ResearchLearning) -> dict[str, Any]:
    return dict(learning.grounded_metrics)
