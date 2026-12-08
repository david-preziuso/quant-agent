"""Autopilot: one unattended research night.

Each night (NYSE trading days) it:

1. runs the normal research cycle: scan the market, generate and test new
   ideas, and drain the queue of autonomous follow-ups (existing caps apply:
   follow-ups per run, research depth, market-wide tests per batch);
2. re-tests a few of the most promising results that were measured under an
   older methodology, so the evidence base and the deflated-Sharpe ledger
   catch up after a methodology change;
3. writes a short digest of what happened.

Guardrails:
- trading-day and one-run-per-day guards (shared with the API scheduler);
- a circuit breaker: after ``AUTOPILOT_MAX_CONSECUTIVE_FAILURES`` failed
  scheduled runs in a row it stops starting new ones until a run succeeds
  (start one manually, or run the CLI with --force);
- it never evaluates a final holdout and never re-tests pre-registered
  experiments (their decisions are fixed by their documents);
- ``AUTOPILOT_ENABLED=false`` turns it off.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import BacktestResultRecord, HypothesisRecord, ResearchPlanRecord, ResearchRun
from app.logging_config import get_logger
from app.schemas.domain import ResearchRunState, ResearchTrigger, ValidationStage
from app.services.methodology import METHODOLOGY_VERSION, methodology_version

logger = get_logger(__name__)

RETEST_STATUSES = ("PROMISING", "NEEDS_MORE_RESEARCH")
EXCLUDED_RESEARCH_TYPES = {"PREREGISTERED", "RETEST"}


async def recent_failure_streak(session: AsyncSession, window: int = 10) -> int:
    """Consecutive FAILED scheduled runs, most recent first."""
    rows = (
        await session.execute(
            select(ResearchRun.state)
            .where(ResearchRun.trigger == ResearchTrigger.SCHEDULED.value)
            .order_by(ResearchRun.started_at.desc())
            .limit(window)
        )
    ).scalars()
    streak = 0
    for state in rows:
        if state != ResearchRunState.FAILED.value:
            break
        streak += 1
    return streak


async def select_stale_for_retest(session: AsyncSession, limit: int) -> list[dict[str, Any]]:
    """Most promising results measured under an older methodology, not yet re-tested."""
    if limit <= 0:
        return []
    rows = (
        await session.execute(
            select(HypothesisRecord, BacktestResultRecord.metrics, ResearchPlanRecord.payload)
            .join(BacktestResultRecord, BacktestResultRecord.hypothesis_id == HypothesisRecord.id)
            .join(ResearchPlanRecord, ResearchPlanRecord.hypothesis_id == HypothesisRecord.id)
        )
    ).all()

    retested: set[str] = set()
    for h, metrics, _plan in rows:
        src = (h.payload or {}).get("retest_of")
        if src and methodology_version(metrics) >= METHODOLOGY_VERSION:
            retested.add(str(src))

    candidates = []
    for h, metrics, plan in rows:
        payload = h.payload or {}
        if payload.get("research_type") in EXCLUDED_RESEARCH_TYPES:
            continue
        if (plan or {}).get("validation_stage") == ValidationStage.FINAL_HOLDOUT.value:
            continue
        if h.status not in RETEST_STATUSES or str(h.id) in retested:
            continue
        if methodology_version(metrics) >= METHODOLOGY_VERSION:
            continue
        p = (metrics or {}).get("independent_event_excess_pvalue")
        candidates.append(
            {
                "hypothesis": h,
                "plan": plan,
                "metrics": metrics or {},
                # PROMISING first, then strongest evidence.
                "rank": (
                    0 if h.status == "PROMISING" else 1,
                    float(p) if isinstance(p, (int, float)) else 1.0,
                ),
            }
        )
    candidates.sort(key=lambda c: c["rank"])
    # One re-test per original idea even if it appears in several runs.
    seen_titles: set[str] = set()
    out = []
    for c in candidates:
        title = c["hypothesis"].title
        if title in seen_titles:
            continue
        seen_titles.add(title)
        out.append(c)
        if len(out) >= limit:
            break
    return out


async def retest_one(
    session: AsyncSession, research_run_id: UUID, candidate: dict[str, Any]
) -> dict[str, Any]:
    """Re-run a stored plan under the current methodology as a linked new record."""
    from uuid import uuid4

    from app.agents.backtesting.agent import BacktestingAgent
    from app.agents.critic.agent import EvaluationCriticAgent
    from app.agents.memory.agent import ResearchMemoryAgent, embed_text
    from app.agents.planning.agent import ResearchPlanningAgent
    from app.schemas.agents import CriticRequest
    from app.schemas.domain import Hypothesis, ResearchPlan

    original: HypothesisRecord = candidate["hypothesis"]
    old_metrics: dict = candidate["metrics"]
    old_version = methodology_version(old_metrics)

    hyp = Hypothesis.model_validate(original.payload).model_copy(
        update={"hypothesis_id": uuid4()}
    )
    session.add(
        HypothesisRecord(
            id=hyp.hypothesis_id,
            research_run_id=research_run_id,
            title=f"Re-test (methodology {METHODOLOGY_VERSION}): {original.title}"[:512],
            status="GENERATED",
            confidence=hyp.confidence,
            payload={
                **hyp.model_dump(mode="json"),
                "research_type": "RETEST",
                "retest_of": str(original.id),
            },
            pipeline_outcome="ADVANCED_TO_BACKTESTING",
            parent_hypothesis_id=original.id,
            root_hypothesis_id=original.root_hypothesis_id or original.id,
            research_generation=original.research_generation,
            memory_metadata={"retest_of": str(original.id), "previous_methodology": old_version},
        )
    )
    # Same rule, universe and window; the backtester re-applies the
    # discovery / validation / holdout split, so the holdout stays untouched.
    plan = ResearchPlan.model_validate(candidate["plan"]).model_copy(
        update={
            "plan_id": uuid4(),
            "hypothesis_id": hyp.hypothesis_id,
            "in_sample_end": None,
            "out_of_sample_start": None,
            "period_exposure": None,
            "validation_stage": ValidationStage.DISCOVERY,
        }
    )
    await ResearchPlanningAgent()._persist(session, plan)
    result = await BacktestingAgent().run(session, plan, research_run_id=research_run_id, persist=True)
    evaluation = await EvaluationCriticAgent().run(
        session,
        CriticRequest(hypothesis=hyp, plan=plan, result=result),
        research_run_id=research_run_id,
        persist=True,
    )
    rec = await session.get(HypothesisRecord, hyp.hypothesis_id)
    rec.status = evaluation.status.value
    rec.pipeline_outcome = evaluation.status.value
    rec.pipeline_reason = (
        f"Autopilot re-test of {original.id} (methodology {old_version} -> {METHODOLOGY_VERSION})."
    )
    vec, model = embed_text(hyp.hypothesis_statement)
    await ResearchMemoryAgent()._persist_embedding(session, hyp.hypothesis_id, vec, model)
    await session.commit()

    m = result.metrics
    return {
        "title": original.title,
        "original_id": str(original.id),
        "retest_id": str(hyp.hypothesis_id),
        "old_status": original.status,
        "new_status": evaluation.status.value,
        "old_version": old_version,
        "old_mean_excess": old_metrics.get("event_mean_excess_return"),
        "new_mean_excess": m.event_mean_excess_return,
        "old_p": old_metrics.get("independent_event_excess_pvalue"),
        "new_p": m.independent_event_excess_pvalue,
    }


def _pct(x: Any) -> str:
    return "n/a" if not isinstance(x, (int, float)) else f"{x:+.2%}"


def _p(x: Any) -> str:
    return "n/a" if not isinstance(x, (int, float)) else f"{x:.3f}"


async def build_digest(
    session: AsyncSession, run_id: UUID | None, retests: list[dict], notes: list[str]
) -> str:
    lines = [f"# Autopilot — {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC", ""]
    lines += [f"- {n}" for n in notes]
    if run_id is not None:
        run = await session.get(ResearchRun, run_id)
        hyps = (
            await session.execute(
                select(HypothesisRecord, BacktestResultRecord.metrics)
                .outerjoin(
                    BacktestResultRecord, BacktestResultRecord.hypothesis_id == HypothesisRecord.id
                )
                .where(HypothesisRecord.research_run_id == run_id)
                .order_by(HypothesisRecord.created_at)
            )
        ).all()
        lines += ["", f"## Research run `{run_id}` — {run.state if run else 'unknown'}", ""]
        tested = [(h, m) for h, m in hyps if m]
        if not tested:
            lines.append("No experiments were backtested.")
        else:
            lines += [
                "| Idea | Status | Mean excess / event | p | Side |",
                "|---|---|---|---|---|",
            ]
            for h, m in tested:
                side = (h.payload or {}).get("side", "LONG")
                lines.append(
                    f"| {h.title} | {h.status} | {_pct(m.get('event_mean_excess_return'))} "
                    f"| {_p(m.get('independent_event_excess_pvalue'))} | {side} |"
                )
            promising = [h.title for h, _ in tested if h.status == "PROMISING"]
            lines += [
                "",
                "**Promising:** " + ("; ".join(promising) if promising else "none tonight."),
            ]
    if retests:
        lines += [
            "",
            "## Re-tests under the current methodology",
            "",
            "| Idea | Before (version, status, excess, p) | After (status, excess, p) |",
            "|---|---|---|",
        ]
        for r in retests:
            lines.append(
                f"| {r['title']} | v{r['old_version']}, {r['old_status']}, "
                f"{_pct(r['old_mean_excess'])}, {_p(r['old_p'])} | {r['new_status']}, "
                f"{_pct(r['new_mean_excess'])}, {_p(r['new_p'])} |"
            )
    lines += [
        "",
        "Research output only, not investment advice. Nothing is promoted without a "
        "pre-registered holdout test.",
    ]
    return "\n".join(lines) + "\n"


async def run_autopilot_cycle(*, force: bool = False) -> dict[str, Any]:
    """One autopilot night. ``force`` skips the trading-day and once-a-day guards."""
    from app.db.session import AsyncSessionLocal
    from app.scheduler import jobs

    settings = get_settings()
    notes: list[str] = []
    if not settings.autopilot_enabled:
        logger.info("autopilot_skipped", reason="disabled")
        return {"skipped": "disabled"}

    async with AsyncSessionLocal() as session:
        streak = await recent_failure_streak(session)
    if streak >= settings.autopilot_max_consecutive_failures and not force:
        reason = f"circuit_breaker:{streak}_consecutive_failures"
        jobs._LAST_EXECUTION["last_skip_reason"] = reason
        logger.warning("autopilot_skipped", reason=reason)
        return {"skipped": reason}

    run_id: UUID | None = None
    try:
        run_id = await jobs.run_scheduled_research_cycle(force=force)
    except Exception as exc:  # noqa: BLE001 — recorded; re-tests still run
        notes.append(f"Research cycle failed: {type(exc).__name__}: {exc}")
        run_id = (
            UUID(jobs._LAST_EXECUTION["last_run_id"])
            if jobs._LAST_EXECUTION.get("last_run_id")
            else None
        )
    if run_id is None:
        reason = jobs._LAST_EXECUTION.get("last_skip_reason") or "no_run"
        return {"skipped": reason}

    retests: list[dict] = []
    async with AsyncSessionLocal() as session:
        for cand in await select_stale_for_retest(session, settings.autopilot_retests_per_night):
            try:
                retests.append(await retest_one(session, run_id, cand))
            except Exception as exc:  # noqa: BLE001 — one failed re-test must not stop the night
                await session.rollback()
                notes.append(f"Re-test of {cand['hypothesis'].title!r} failed: {exc}")
                logger.exception("autopilot_retest_failed")
        if not retests:
            notes.append("No stale results needed re-testing.")
        digest = await build_digest(session, run_id, retests, notes)
        run = await session.get(ResearchRun, run_id)
        if run is not None:
            run.metadata_ = {
                **(run.metadata_ or {}),
                "autopilot": {"retests": retests, "notes": notes},
            }
            await session.commit()

    out_dir = Path(settings.export_dir) / "autopilot"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{datetime.now(timezone.utc):%Y-%m-%d}-{str(run_id)[:8]}.md"
    path.write_text(digest)
    logger.info("autopilot_complete", research_run_id=str(run_id), digest=str(path))
    return {"research_run_id": str(run_id), "retests": retests, "digest_path": str(path)}
