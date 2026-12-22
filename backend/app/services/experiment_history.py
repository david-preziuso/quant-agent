"""Every backtested experiment, for the history / review view.

One row per experiment (hypothesis with a backtest), with the headline
evidence, the evidence-gate states, the methodology it was measured under and
links between an experiment and its re-tests, so a reviewer can see how the
evidence for an idea changed as the methodology improved.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    BacktestResultRecord,
    EvaluationRecord,
    HypothesisRecord,
    ResearchPlanRecord,
    ResearchRun,
)
from app.schemas.domain import ResearchType
from app.services.methodology import METHODOLOGY_VERSION, methodology_version

_RETEST_PREFIX = re.compile(r"^Re-test \(methodology \d+\):\s*")


def retest_title(title: str, version: int) -> str:
    """Title of a re-test record; ``idea_key`` maps it back to the original idea."""
    return f"Re-test (methodology {version}): {title}"[:512]


def idea_key(title: str) -> str:
    """Group an experiment with its re-tests (same idea, different methodology)."""
    return _RETEST_PREFIX.sub("", title or "").strip()


def _num(x: Any) -> float | None:
    return float(x) if isinstance(x, (int, float)) else None


def _research_type(payload: dict, parent_id: Any, run_meta: dict) -> str:
    rt = payload.get("research_type")
    if rt in {ResearchType.PREREGISTERED, ResearchType.RETEST}:
        return rt
    if run_meta.get("preregistration"):
        return ResearchType.PREREGISTERED.value
    if rt == ResearchType.FOLLOW_UP or parent_id is not None:
        return ResearchType.FOLLOW_UP.value
    return ResearchType.NEW.value


def build_row(
    h: HypothesisRecord,
    metrics: dict,
    plan: dict,
    evaluation: dict,
    run: ResearchRun | None,
) -> dict[str, Any]:
    payload = h.payload or {}
    run_meta = (run.metadata_ if run else None) or {}
    gates = evaluation.get("evidence_gates") or []
    mt = next((g for g in gates if g.get("name") == "MULTIPLE_TESTING"), {}).get("metrics") or {}
    exposure = metrics.get("period_exposure") or {}
    holdout = metrics.get("final_holdout_metrics")
    if plan.get("validation_stage") == "FINAL_HOLDOUT" or holdout:
        holdout_status = "EVALUATED"
    elif exposure.get("final_holdout_status") == "UNTOUCHED":
        holdout_status = "UNTOUCHED"
    else:
        holdout_status = "NONE"
    version = methodology_version(metrics)
    return {
        "hypothesis_id": str(h.id),
        "research_run_id": str(h.research_run_id),
        "run_trigger": run.trigger if run else None,
        "preregistration": run_meta.get("preregistration"),
        "created_at": h.created_at.isoformat() if h.created_at else None,
        "title": h.title,
        "idea_key": idea_key(h.title),
        # The evaluation is the verdict; the hypothesis row can lag (pipeline status).
        "status": evaluation.get("status") or h.status,
        "human_review": h.human_review,
        "research_type": _research_type(payload, h.parent_hypothesis_id, run_meta),
        "retest_of": payload.get("retest_of"),
        "side": payload.get("side") or (plan.get("entry_rules") or {}).get("side") or "LONG",
        "hypothesis_type": payload.get("hypothesis_type"),
        "holding_period": plan.get("holding_period") or payload.get("holding_period"),
        "universe_size": len(plan.get("asset_universe") or payload.get("asset_universe") or []),
        "methodology_version": version,
        "is_current_methodology": version >= METHODOLOGY_VERSION,
        "hedge_method": metrics.get("hedge_method"),
        "event_count": _num(metrics.get("event_count")),
        "independent_event_count": _num(metrics.get("independent_event_count")),
        "mean_excess": _num(metrics.get("event_mean_excess_return")),
        "pvalue": _num(metrics.get("independent_event_excess_pvalue")),
        "sector_mean_excess": _num((metrics.get("sector_comparison") or {}).get("mean_excess")),
        "sector_pvalue": _num((metrics.get("sector_comparison") or {}).get("pvalue")),
        "in_sample_mean_excess": _num(
            (metrics.get("in_sample_metrics") or {}).get("event_mean_excess_return")
        ),
        "oos_mean_excess": _num(
            (metrics.get("out_of_sample_metrics") or {}).get("event_mean_excess_return")
        ),
        "portfolio_excess": _num(metrics.get("excess_return")),
        "deflated_sharpe": _num(mt.get("deflated_sharpe_probability")),
        "bh_adjusted_p": _num(mt.get("bh_adjusted_pvalue")),
        "holdout_status": holdout_status,
        "holdout_mean_excess": _num((holdout or {}).get("event_mean_excess_return")),
        "validation_score": evaluation.get("validation_score"),
        "gates": [{"name": g.get("name"), "state": g.get("state")} for g in gates],
        "risk_flags": evaluation.get("risk_flags") or [],
        "retested_by": [],
    }


async def list_experiments(session: AsyncSession, limit: int = 1000) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(
                HypothesisRecord,
                BacktestResultRecord.metrics,
                ResearchPlanRecord.payload,
                EvaluationRecord.payload,
            )
            .join(BacktestResultRecord, BacktestResultRecord.hypothesis_id == HypothesisRecord.id)
            .outerjoin(ResearchPlanRecord, ResearchPlanRecord.hypothesis_id == HypothesisRecord.id)
            .outerjoin(EvaluationRecord, EvaluationRecord.hypothesis_id == HypothesisRecord.id)
            .order_by(HypothesisRecord.created_at.desc())
            .limit(limit)
        )
    ).all()
    run_ids = {h.research_run_id for h, *_ in rows}
    runs = {
        r.id: r
        for r in (
            await session.execute(select(ResearchRun).where(ResearchRun.id.in_(run_ids)))
        ).scalars()
    } if run_ids else {}

    out = [
        build_row(h, metrics or {}, plan or {}, evaluation or {}, runs.get(h.research_run_id))
        for h, metrics, plan, evaluation in rows
    ]
    by_id = {r["hypothesis_id"]: r for r in out}
    for r in out:
        src = by_id.get(r["retest_of"] or "")
        if src is not None:
            src["retested_by"].append(r["hypothesis_id"])

    def count(key: str) -> dict[str, int]:
        return dict(sorted(Counter(str(r[key]) for r in out).items()))

    return {
        "current_methodology_version": METHODOLOGY_VERSION,
        "summary": {
            "experiments": len(out),
            "ideas": len({r["idea_key"] for r in out}),
            "by_status": count("status"),
            "by_methodology_version": count("methodology_version"),
            "by_research_type": count("research_type"),
            "stale": sum(1 for r in out if not r["is_current_methodology"]),
            "holdouts_evaluated": sum(1 for r in out if r["holdout_status"] == "EVALUATED"),
        },
        "experiments": out,
    }
