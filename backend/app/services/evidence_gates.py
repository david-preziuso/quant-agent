"""Deterministic evidence gates for explainable experiment classification."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

import numpy as np
from pydantic import BaseModel, Field

from app.schemas.domain import EvaluationStatus, PerformanceMetrics
from app.services.multiple_testing import (
    FDR_Q,
    TestingLedger,
    bh_discovery,
    deflated_sharpe,
)


class GateState(StrEnum):
    PASS = "PASS"
    PARTIAL = "PARTIAL"
    FAIL = "FAIL"
    NOT_TESTED = "NOT_TESTED"


class EvidenceGate(BaseModel):
    name: str
    state: GateState
    detail: str = ""
    metrics: dict[str, float] = Field(default_factory=dict)


class EvidenceGateResult(BaseModel):
    gates: list[EvidenceGate] = Field(default_factory=list)
    classification: EvaluationStatus
    score: int = 50
    why: str = ""
    unresolved_question: str | None = None
    evidence_gate_target: str | None = None
    risk_flags: list[str] = Field(default_factory=list)


def _f(m: dict[str, Any] | PerformanceMetrics | None, key: str) -> float | None:
    if m is None:
        return None
    if isinstance(m, PerformanceMetrics):
        v = getattr(m, key, None)
        if v is None and m.in_sample_metrics:
            v = m.in_sample_metrics.get(key)
        return float(v) if v is not None and isinstance(v, (int, float)) else None
    v = m.get(key)
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def evaluate_evidence_gates(
    metrics: PerformanceMetrics,
    *,
    min_independent_events: int = 20,
    soft_floor: int = 10,
    ledger: TestingLedger | None = None,
) -> EvidenceGateResult:
    """Deterministic gate evaluation — LLM must not decide these."""
    gates: list[EvidenceGate] = []
    flags: list[str] = []

    raw_n = float(metrics.event_count if metrics.event_count is not None else metrics.n_trades)
    indep_n = _f(metrics.model_dump(), "independent_event_count")
    if indep_n is None:
        indep_n = raw_n
    unique = float(metrics.unique_assets or 0)
    inference_ok = metrics.statistical_inference_available
    if inference_ok is None:
        inference_ok = indep_n > soft_floor

    # SAMPLE QUALITY
    if raw_n <= 0:
        sample = EvidenceGate(
            name="SAMPLE_QUALITY",
            state=GateState.FAIL,
            detail="Zero qualifying events after execution.",
            metrics={"raw_event_count": raw_n, "independent_event_count": indep_n},
        )
        flags.append("ZERO_EVENTS_AFTER_EXECUTION")
        flags.append("ZERO_TRADES")
        flags.append("INSUFFICIENT_EVIDENCE")
    elif indep_n <= soft_floor:
        sample = EvidenceGate(
            name="SAMPLE_QUALITY",
            state=GateState.FAIL,
            detail=(
                f"Only {int(indep_n)} independent events "
                f"({int(raw_n)} raw) — high uncertainty."
            ),
            metrics={"raw_event_count": raw_n, "independent_event_count": indep_n},
        )
        flags.append("WEAK_SAMPLE_SIZE")
        flags.append("INSUFFICIENT_EVIDENCE")
        flags.append("STATISTICAL_INFERENCE_UNAVAILABLE")
    elif indep_n < min_independent_events:
        sample = EvidenceGate(
            name="SAMPLE_QUALITY",
            state=GateState.PARTIAL,
            detail=(
                f"{int(raw_n)} raw / {int(indep_n)} independent events; "
                f"{int(unique)} assets — sample still limited."
            ),
            metrics={
                "raw_event_count": raw_n,
                "independent_event_count": indep_n,
                "unique_assets": unique,
            },
        )
        flags.append("WEAK_SAMPLE_SIZE")
    else:
        sample = EvidenceGate(
            name="SAMPLE_QUALITY",
            state=GateState.PASS,
            detail=(
                f"{int(raw_n)} raw / {int(indep_n)} independent events across "
                f"{int(unique) or 'n/a'} assets."
            ),
            metrics={
                "raw_event_count": raw_n,
                "independent_event_count": indep_n,
                "unique_assets": unique,
            },
        )
    pit = metrics.point_in_time_universe or {}
    if pit:
        cov = float(pit.get("member_day_coverage") or 0.0)
        former = int(pit.get("former_members_in_window") or 0)
        former_ok = int(pit.get("former_members_with_data") or 0)
        sample = sample.model_copy(
            update={
                "detail": (
                    f"{sample.detail} Point-in-time index membership; price data for "
                    f"{former_ok}/{former} former members, {cov:.0%} of member-days covered."
                ),
                "metrics": {**sample.metrics, "member_day_coverage": cov},
            }
        )
        if cov < 0.95:
            # Missing members are mostly acquired or failed companies: results
            # may still be biased toward survivors.
            flags.append("RESIDUAL_SURVIVORSHIP_BIAS")
    elif metrics.universe_survivorship_biased and unique >= 5:
        flags.append("SURVIVORSHIP_BIASED_UNIVERSE")
    gates.append(sample)

    sample_blocks_inference = (
        sample.state == GateState.FAIL and "INSUFFICIENT_EVIDENCE" in flags
    )

    mean_ex = metrics.event_mean_excess_return
    ci_lo = metrics.event_excess_ci_low
    ci_hi = metrics.event_excess_ci_high

    # STATISTICAL EVIDENCE — hierarchical: do not claim inference from weak samples
    if sample_blocks_inference or not inference_ok:
        desc = ""
        if mean_ex is not None and raw_n > 0:
            desc = (
                f" Descriptive mean event excess is {mean_ex:.2%} "
                "(not an inferential conclusion)."
            )
        stat = EvidenceGate(
            name="STATISTICAL_EVIDENCE",
            state=GateState.NOT_TESTED,
            detail=(
                "Statistical inference unavailable: insufficient independent events "
                "for a meaningful confidence interval."
                + desc
            ),
            metrics=(
                {"event_mean_excess_return": mean_ex}
                if mean_ex is not None
                else {}
            ),
        )
        flags.append("STATISTICAL_INFERENCE_UNAVAILABLE")
    elif mean_ex is None or raw_n <= 0:
        stat = EvidenceGate(
            name="STATISTICAL_EVIDENCE",
            state=GateState.NOT_TESTED,
            detail="Event excess not available.",
        )
    elif ci_lo is not None and ci_hi is not None and ci_lo <= 0 <= ci_hi:
        stat = EvidenceGate(
            name="STATISTICAL_EVIDENCE",
            state=GateState.PARTIAL,
            detail=f"Mean event excess {mean_ex:.2%}; 95% CI crosses zero.",
            metrics={
                "event_mean_excess_return": mean_ex,
                "event_excess_ci_low": ci_lo,
                "event_excess_ci_high": ci_hi,
            },
        )
        flags.append("CI_CROSSES_ZERO")
    elif mean_ex > 0 and (ci_lo is None or ci_lo > 0):
        stat = EvidenceGate(
            name="STATISTICAL_EVIDENCE",
            state=GateState.PASS,
            detail=f"Mean event excess {mean_ex:.2%} with CI excluding zero (or unavailable).",
            metrics={"event_mean_excess_return": mean_ex},
        )
    elif mean_ex < 0:
        stat = EvidenceGate(
            name="STATISTICAL_EVIDENCE",
            state=GateState.FAIL,
            detail=f"Mean event excess {mean_ex:.2%} is negative.",
            metrics={"event_mean_excess_return": mean_ex},
        )
        flags.append("NEGATIVE_EXCESS_RETURN")
    else:
        stat = EvidenceGate(
            name="STATISTICAL_EVIDENCE",
            state=GateState.PARTIAL,
            detail=f"Mean event excess {mean_ex:.2%}; evidence inconclusive.",
            metrics={"event_mean_excess_return": mean_ex},
        )
    sector = metrics.sector_comparison or {}
    if sector and stat.state != GateState.NOT_TESTED:
        # Reported, not graded: the gate states are part of the methodology version.
        sector_ex = sector["mean_excess"]
        note = f" Against its own sector's average stock: {sector_ex:+.2%}"
        if sector.get("pvalue") is not None:
            note += f" (p={sector['pvalue']:.3f})"
        note += "."
        if sector["market_mean_excess"] > 0 >= sector_ex:
            flags.append("EDGE_IS_SECTOR_EFFECT")
            note += " The gain over the market comes from the sector, not from the rule."
        stat = stat.model_copy(
            update={
                "detail": stat.detail + note,
                "metrics": {**stat.metrics, "sector_mean_excess": sector_ex},
            }
        )
    gates.append(stat)

    # VALIDATION
    is_m = metrics.in_sample_metrics or {}
    oos_m = metrics.out_of_sample_metrics or {}
    hold_m = getattr(metrics, "final_holdout_metrics", None) or {}
    if not isinstance(hold_m, dict):
        hold_m = {}

    is_n = is_m.get("event_count", is_m.get("n_trades"))
    is_ex = is_m.get("event_mean_excess_return")
    oos_ex = oos_m.get("event_mean_excess_return")

    if sample_blocks_inference:
        val = EvidenceGate(
            name="VALIDATION",
            state=GateState.NOT_TESTED,
            detail=(
                "Validation not assessed: sample quality is insufficient for "
                "inferential OOS conclusions."
            ),
        )
    elif not oos_m:
        val = EvidenceGate(
            name="VALIDATION",
            state=GateState.NOT_TESTED,
            detail="Chronological validation metrics not available.",
        )
    elif is_n is not None and float(is_n) <= 0:
        val = EvidenceGate(
            name="VALIDATION",
            state=GateState.NOT_TESTED,
            detail=(
                "No in-sample/discovery qualifying events; the later period is not "
                "meaningful out-of-sample validation."
            ),
            metrics={
                "is_event_count": float(is_n),
                **(
                    {"oos_event_mean_excess_return": float(oos_ex)}
                    if oos_ex is not None
                    else {}
                ),
            },
        )
        flags.append("INVALID_OOS_WITHOUT_IS")
    elif is_ex is not None and oos_ex is not None and float(is_ex) > 0 and float(oos_ex) <= 0:
        val = EvidenceGate(
            name="VALIDATION",
            state=GateState.FAIL,
            detail="In-sample positive effect weakened/disappeared out of sample.",
            metrics={
                "is_event_mean_excess_return": float(is_ex),
                "oos_event_mean_excess_return": float(oos_ex),
            },
        )
        flags.append("OOS_WEAKENED")
    elif oos_ex is not None and float(oos_ex) > 0:
        oos_ci_lo = oos_m.get("event_excess_ci_low")
        oos_ci_hi = oos_m.get("event_excess_ci_high")
        if (
            oos_ci_lo is not None
            and oos_ci_hi is not None
            and float(oos_ci_lo) <= 0 <= float(oos_ci_hi)
        ):
            val = EvidenceGate(
                name="VALIDATION",
                state=GateState.PARTIAL,
                detail=f"OOS mean excess {float(oos_ex):.2%} but OOS CI crosses zero.",
                metrics={"oos_event_mean_excess_return": float(oos_ex)},
            )
        else:
            val = EvidenceGate(
                name="VALIDATION",
                state=GateState.PASS,
                detail=f"OOS mean excess {float(oos_ex):.2%}.",
                metrics={"oos_event_mean_excess_return": float(oos_ex)},
            )
    else:
        val = EvidenceGate(
            name="VALIDATION",
            state=GateState.PARTIAL,
            detail="Validation present but inconclusive.",
            metrics={k: float(v) for k, v in oos_m.items() if isinstance(v, (int, float))},
        )
    gates.append(val)

    if hold_m and not sample_blocks_inference:
        gates.append(
            EvidenceGate(
                name="FINAL_HOLDOUT",
                state=GateState.PASS if (hold_m.get("event_mean_excess_return") or 0) > 0 else GateState.PARTIAL,
                detail="Final holdout metrics recorded.",
                metrics={k: float(v) for k, v in hold_m.items() if isinstance(v, (int, float))},
            )
        )
    else:
        gates.append(
            EvidenceGate(
                name="FINAL_HOLDOUT",
                state=GateState.NOT_TESTED,
                detail=(
                    "Final holdout not assessed due to insufficient sample."
                    if sample_blocks_inference
                    else "Final holdout not yet evaluated (untouched)."
                ),
            )
        )

    # PORTFOLIO VIABILITY (descriptive path-level — allowed even when inference blocked)
    port_ex = metrics.excess_return
    # Hedged: each position is paired with an offsetting benchmark position, so
    # drawdown and excess reflect the idea, not the market's moves.
    hedged = metrics.excess_basis == "hedged"
    basis_txt = " (hedged vs benchmark)" if hedged else ""
    event_ex = mean_ex
    if raw_n <= 0:
        port = EvidenceGate(
            name="PORTFOLIO_VIABILITY",
            state=GateState.NOT_TESTED,
            detail="No trades to form a portfolio path.",
        )
    elif event_ex is not None and event_ex > 0 and port_ex < 0:
        port = EvidenceGate(
            name="PORTFOLIO_VIABILITY",
            state=GateState.FAIL,
            detail=(
                f"Signal event excess {event_ex:.2%} but portfolio excess{basis_txt} {port_ex:.2%}."
            ),
            metrics={
                "event_mean_excess_return": event_ex,
                "portfolio_excess_return": port_ex,
            },
        )
        flags.append("SIGNAL_POSITIVE_STRATEGY_WEAK")
    elif port_ex < 0:
        port = EvidenceGate(
            name="PORTFOLIO_VIABILITY",
            state=GateState.FAIL,
            detail=f"Portfolio excess{basis_txt} {port_ex:.2%}.",
            metrics={"portfolio_excess_return": port_ex},
        )
        flags.append("NEGATIVE_EXCESS_RETURN")
    elif metrics.idea_max_drawdown < -0.25:
        port = EvidenceGate(
            name="PORTFOLIO_VIABILITY",
            state=GateState.PARTIAL,
            detail=f"Positive portfolio excess{basis_txt} but large drawdown {metrics.idea_max_drawdown:.1%}.",
            metrics={
                "portfolio_excess_return": port_ex,
                "max_drawdown": metrics.idea_max_drawdown,
            },
        )
        flags.append("LARGE_MAX_DRAWDOWN")
    else:
        port = EvidenceGate(
            name="PORTFOLIO_VIABILITY",
            state=GateState.PASS,
            detail=f"Portfolio excess{basis_txt} {port_ex:.2%}; drawdown {metrics.idea_max_drawdown:.1%}.",
            metrics={
                "portfolio_excess_return": port_ex,
                "max_drawdown": metrics.idea_max_drawdown,
            },
        )
    gates.append(port)

    # IMPLEMENTATION COSTS
    cost_flag = None
    dump = metrics.model_dump()
    net_ex = dump.get("net_excess_return_5bps")
    if net_ex is None:
        cost = EvidenceGate(
            name="IMPLEMENTATION_COSTS",
            state=GateState.NOT_TESTED,
            detail="Transaction-cost scenarios not computed.",
        )
    elif float(net_ex) > 0 and port_ex > 0:
        cost = EvidenceGate(
            name="IMPLEMENTATION_COSTS",
            state=GateState.PASS,
            detail=f"Net excess at 5bps/side ≈ {float(net_ex):.2%}.",
            metrics={"net_excess_return_5bps": float(net_ex)},
        )
        cost_flag = "EDGE_SURVIVES_COSTS"
    elif float(net_ex) <= 0 < port_ex or (event_ex or 0) > 0 >= float(net_ex):
        cost = EvidenceGate(
            name="IMPLEMENTATION_COSTS",
            state=GateState.FAIL,
            detail=f"Edge disappears after 5bps/side costs (net excess {float(net_ex):.2%}).",
            metrics={"net_excess_return_5bps": float(net_ex)},
        )
        cost_flag = "EDGE_DISAPPEARS_AFTER_COSTS"
    else:
        cost = EvidenceGate(
            name="IMPLEMENTATION_COSTS",
            state=GateState.PARTIAL,
            detail=f"Edge weakens after costs (net excess {float(net_ex):.2%}).",
            metrics={"net_excess_return_5bps": float(net_ex)},
        )
        cost_flag = "EDGE_WEAKENS_AFTER_COSTS"
    if cost_flag:
        flags.append(cost_flag)
    gates.append(cost)

    # ROBUSTNESS — hierarchical: rolling yearly windows + market regimes
    rsum = metrics.robustness_summary or {}
    regimes = metrics.regime_breakdown or {}
    min_regime_n = 10
    tested = {
        r: m for r, m in regimes.items()
        if float(m.get("independent_event_count", 0)) >= min_regime_n
    }
    pos_regimes = sorted(r for r, m in tested.items() if float(m.get("mean_excess_return", 0)) > 0)
    neg_regimes = sorted(r for r, m in tested.items() if float(m.get("mean_excess_return", 0)) <= 0)
    win_n = float(rsum.get("windows_tested", 0))
    win_frac = float(rsum.get("window_positive_fraction", 0))
    r_metrics = {
        "windows_tested": win_n,
        "window_positive_fraction": win_frac,
        "regimes_tested": float(len(tested)),
        "regimes_positive": float(len(pos_regimes)),
    }
    if sample_blocks_inference:
        robust = EvidenceGate(
            name="ROBUSTNESS",
            state=GateState.NOT_TESTED,
            detail="Robustness not assessed: insufficient independent observations.",
        )
    elif "INVALID_OOS_WITHOUT_IS" in flags:
        robust = EvidenceGate(
            name="ROBUSTNESS",
            state=GateState.NOT_TESTED,
            detail="Robustness not assessed without valid discovery evidence.",
        )
    elif not rsum:
        robust = EvidenceGate(
            name="ROBUSTNESS",
            state=GateState.NOT_TESTED,
            detail="No rolling-window or regime breakdown recorded.",
        )
    elif mean_ex is None or mean_ex <= 0:
        robust = EvidenceGate(
            name="ROBUSTNESS",
            state=GateState.NOT_TESTED,
            detail="No positive effect to test for stability.",
            metrics=r_metrics,
        )
    else:
        trend_both = "BULL" in tested and "BEAR" in tested
        trend_pos = trend_both and "BULL" in pos_regimes and "BEAR" in pos_regimes
        unstable = "OOS_WEAKENED" in flags or (win_n >= 3 and win_frac < 0.4)
        regime_dependent = len(pos_regimes) == 1 and len(neg_regimes) >= 1
        if unstable or regime_dependent:
            reasons = []
            if "OOS_WEAKENED" in flags:
                reasons.append("effect disappeared out of sample")
            if win_n >= 3 and win_frac < 0.4:
                reasons.append(f"positive in only {win_frac:.0%} of {int(win_n)} yearly windows")
            if regime_dependent:
                reasons.append(
                    f"positive only in {pos_regimes[0]}; not in {', '.join(neg_regimes)}"
                )
                flags.append("REGIME_DEPENDENT")
            flags.append("UNSTABLE_ACROSS_TIME")
            robust = EvidenceGate(
                name="ROBUSTNESS",
                state=GateState.FAIL,
                detail="Unstable: " + "; ".join(reasons) + ".",
                metrics=r_metrics,
            )
        elif trend_pos and win_n >= 3 and win_frac >= 0.6:
            robust = EvidenceGate(
                name="ROBUSTNESS",
                state=GateState.PASS,
                detail=(
                    f"Positive in {win_frac:.0%} of {int(win_n)} yearly windows and in both "
                    f"bull and bear markets ({', '.join(pos_regimes)} positive)."
                ),
                metrics=r_metrics,
            )
        else:
            gaps = []
            if not trend_both:
                missing = [r for r in ("BULL", "BEAR") if r not in tested]
                gaps.append(f"too few events in {', '.join(missing)} markets")
            elif not trend_pos:
                gaps.append("not positive in both bull and bear markets")
            if win_n < 3:
                gaps.append(f"only {int(win_n)} yearly windows with enough events")
            elif win_frac < 0.6:
                gaps.append(f"positive in {win_frac:.0%} of yearly windows")
            robust = EvidenceGate(
                name="ROBUSTNESS",
                state=GateState.PARTIAL,
                detail="Partly stable: " + "; ".join(gaps) + ".",
                metrics=r_metrics,
            )
    without_best = rsum.get("mean_without_best_year")
    if mean_ex is not None and mean_ex > 0 and without_best is not None and without_best <= 0:
        # Reported, not graded: the gate states are part of the methodology version.
        flags.append("EDGE_CONCENTRATED_IN_ONE_YEAR")
        robust = robust.model_copy(
            update={
                "detail": robust.detail
                + f" Without {int(rsum.get('best_year', 0))} the mean excess is "
                f"{without_best:+.2%}: the edge comes from one year."
            }
        )
    gates.append(robust)

    # MULTIPLE TESTING — every experiment ever run counts toward the bar
    gates.append(_multiple_testing_gate(metrics, ledger or TestingLedger(), flags))

    # Classification from gates
    by_name = {g.name: g for g in gates}
    if by_name["SAMPLE_QUALITY"].state == GateState.FAIL and raw_n <= 0:
        classification = EvaluationStatus.INSUFFICIENT_EVIDENCE
    elif by_name["SAMPLE_QUALITY"].state == GateState.FAIL:
        classification = EvaluationStatus.INSUFFICIENT_EVIDENCE
    elif by_name["STATISTICAL_EVIDENCE"].state == GateState.FAIL and by_name[
        "PORTFOLIO_VIABILITY"
    ].state == GateState.FAIL:
        classification = EvaluationStatus.REJECTED
    elif (
        by_name["STATISTICAL_EVIDENCE"].state == GateState.PASS
        and by_name["VALIDATION"].state == GateState.PASS
        and by_name["PORTFOLIO_VIABILITY"].state == GateState.PASS
        and by_name["SAMPLE_QUALITY"].state in {GateState.PASS, GateState.PARTIAL}
        # An edge must hold across time and market environments...
        and by_name["ROBUSTNESS"].state == GateState.PASS
        # ...and survive correction for how many ideas have been tested.
        and by_name["MULTIPLE_TESTING"].state == GateState.PASS
    ):
        classification = EvaluationStatus.PROMISING
    elif by_name["STATISTICAL_EVIDENCE"].state == GateState.FAIL and mean_ex is not None and mean_ex < -0.002:
        classification = EvaluationStatus.REJECTED
    else:
        classification = EvaluationStatus.NEEDS_MORE_RESEARCH

    # Score
    score = 70
    for g in gates:
        if g.state == GateState.FAIL:
            score -= 15
        elif g.state == GateState.PARTIAL:
            score -= 5
        elif g.state == GateState.PASS:
            score += 3
    score = max(0, min(100, score))

    failed = [g for g in gates if g.state == GateState.FAIL]
    partial = [g for g in gates if g.state == GateState.PARTIAL]
    why_bits = [f"{g.name}={g.state.value}" for g in gates]
    why = "; ".join(why_bits)

    # Targeted unresolved question
    target = None
    question = None
    if by_name["SAMPLE_QUALITY"].state in {GateState.FAIL, GateState.PARTIAL}:
        target = "SAMPLE_QUALITY"
        question = "Can we obtain more independent qualifying events without inventing weaker thresholds first?"
    elif "SIGNAL_POSITIVE_STRATEGY_WEAK" in flags:
        target = "PORTFOLIO_VIABILITY"
        question = (
            "Why does positive event-level excess fail to translate into portfolio excess "
            "(turnover, overlap, exposure, or costs)?"
        )
    elif "NOT_SIGNIFICANT_AFTER_MULTIPLE_TESTING" in flags:
        target = "MULTIPLE_TESTING"
        question = (
            "Does the effect replicate on fresh data (later period or other assets), "
            "so it is not one of the expected false discoveries?"
        )
    elif "REGIME_DEPENDENT" in flags:
        target = "ROBUSTNESS"
        question = (
            "Is the effect a genuine regime-conditional signal, or an artifact of one "
            "market environment?"
        )
    elif by_name["VALIDATION"].state == GateState.FAIL or "OOS_WEAKENED" in flags:
        target = "VALIDATION"
        question = (
            "Why does the effect appear in one chronological period but not the other "
            "(regime attribution)?"
        )
    elif by_name["STATISTICAL_EVIDENCE"].state == GateState.PARTIAL:
        target = "STATISTICAL_EVIDENCE"
        question = "Does a cleaner independent-event sample make the CI exclude zero?"
    elif by_name["IMPLEMENTATION_COSTS"].state == GateState.FAIL:
        target = "IMPLEMENTATION_COSTS"
        question = "Does the edge survive lower-turnover implementations under realistic costs?"
    elif partial:
        target = partial[0].name
        question = f"What additional test would resolve uncertainty in {partial[0].name}?"
    elif failed:
        target = failed[0].name
        question = f"What follow-up addresses the failed {failed[0].name} gate?"

    return EvidenceGateResult(
        gates=gates,
        classification=classification,
        score=score,
        why=why,
        unresolved_question=question,
        evidence_gate_target=target,
        risk_flags=list(dict.fromkeys(flags)),
    )


def _multiple_testing_gate(
    metrics: PerformanceMetrics, ledger: TestingLedger, flags: list[str]
) -> EvidenceGate:
    """Benjamini-Hochberg FDR across all experiments + deflated Sharpe."""
    p = metrics.independent_event_excess_pvalue
    n_trials = ledger.n_prior + 1
    gm: dict[str, float] = {
        "experiments_tested": float(max(ledger.n_experiments, ledger.n_prior) + 1),
        "distinct_trials": float(n_trials),
    }

    dsr = None
    sr = metrics.sharpe_per_period
    if sr is not None and metrics.n_return_periods:
        trial_srs = [*ledger.sharpes_per_period, sr]
        var_sr = float(np.var(trial_srs, ddof=1)) if len(trial_srs) >= 2 else 0.0
        dsr = deflated_sharpe(
            sr,
            int(metrics.n_return_periods),
            float(metrics.returns_skew or 0.0),
            float(metrics.returns_kurtosis or 3.0),
            # Every distinct trial counts, even those whose Sharpe was computed
            # on an older basis and is left out of the variance.
            n_trials=max(len(trial_srs), n_trials, 1),
            var_sharpe=var_sr,
        )
        if dsr is not None:
            gm["deflated_sharpe_probability"] = dsr
            if sr > 0 and dsr < 0.5:
                flags.append("LOW_DEFLATED_SHARPE")
    basis = {
        "hedged_vs_benchmark": " (hedged vs benchmark)",
        "active_vs_benchmark": " (excess over benchmark)",
    }.get(metrics.sharpe_basis or "", "")
    dsr_txt = f" Deflated Sharpe probability{basis} {dsr:.0%}." if dsr is not None else ""

    if p is None:
        return EvidenceGate(
            name="MULTIPLE_TESTING",
            state=GateState.NOT_TESTED,
            detail=(
                f"No p-value (insufficient independent events); {n_trials} distinct trials "
                f"tested to date.{dsr_txt}"
            ),
            metrics=gm,
        )
    significant, adj_p, m = bh_discovery(float(p), ledger.pvalues)
    gm.update({"raw_pvalue": float(p), "bh_adjusted_pvalue": adj_p, "fdr_q": FDR_Q})
    if significant and (metrics.event_mean_excess_return or 0) > 0:
        return EvidenceGate(
            name="MULTIPLE_TESTING",
            state=GateState.PASS,
            detail=(
                f"Survives false-discovery control across {m} distinct trials "
                f"(p={p:.4f}, adjusted {adj_p:.3f} <= {FDR_Q:.2f}).{dsr_txt}"
            ),
            metrics=gm,
        )
    if significant:
        # Survives FDR, but the effect is not positive.
        why = (
            f"Statistically distinguishable from zero after adjusting for {m} distinct trials "
            f"(p={p:.4f}, adjusted {adj_p:.3f}), but the effect is negative: the rule "
            "underperforms the benchmark."
        )
    elif p < 0.05:
        flags.append("NOT_SIGNIFICANT_AFTER_MULTIPLE_TESTING")
        why = (
            f"p={p:.4f} looks significant alone, but adjusted for {m} distinct trials it is "
            f"{adj_p:.3f} > {FDR_Q:.2f}: consistent with a lucky find at this volume of testing."
        )
    else:
        why = (
            f"Not statistically significant (independent-event p={p:.4f}; "
            f"{m} distinct trial{'s' if m != 1 else ''} in the testing ledger)."
        )
    return EvidenceGate(
        name="MULTIPLE_TESTING",
        state=GateState.PARTIAL,
        detail=why + dsr_txt,
        metrics=gm,
    )
