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
- it never evaluates a final holdout and never re-tests a rule that has been
  pre-registered, in any universe (its decision is fixed by its document; a
  rule a pre-registration rejected stays rejected);
- ``AUTOPILOT_ENABLED=false`` turns it off.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import (
    BacktestResultRecord,
    EvaluationRecord,
    HypothesisRecord,
    ResearchPlanRecord,
    ResearchRun,
)
from app.logging_config import get_logger
from app.schemas.domain import ResearchRunState, ResearchTrigger, ResearchType, ValidationStage
from app.services.experiment_equivalence import tested_rule
from app.services.methodology import METHODOLOGY_VERSION, methodology_version

logger = get_logger(__name__)

RETEST_STATUSES = ("PROMISING", "NEEDS_MORE_RESEARCH")
EXCLUDED_RESEARCH_TYPES = {ResearchType.PREREGISTERED.value, ResearchType.RETEST.value}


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


def rule_key(payload: dict[str, Any] | None) -> tuple:
    """The tested rule itself (entry conditions, side, holding period), ignoring universe."""
    p = payload or {}
    conditions = frozenset(
        (c.get("feature"), c.get("operator"), c.get("value"), c.get("value_high"))
        for c in p.get("signal_conditions") or []
    )
    return (p.get("side") or "LONG", p.get("holding_period"), conditions)


async def preregistered_rules(session: AsyncSession) -> set[tuple]:
    payloads = (await session.execute(select(HypothesisRecord.payload))).scalars()
    return {
        rule_key(p)
        for p in payloads
        if (p or {}).get("research_type") == ResearchType.PREREGISTERED.value
        and (p or {}).get("signal_conditions")
    }


async def select_stale_for_retest(session: AsyncSession, limit: int) -> list[dict[str, Any]]:
    """Most promising results measured under an older methodology, not yet re-tested.

    Eligible: PROMISING or NEEDS_MORE_RESEARCH verdicts, plus results that were
    backtested but never evaluated (a run that stopped before the critic), which
    otherwise have no verdict to qualify them.
    """
    if limit <= 0:
        return []
    # Work already done under the current methodology: re-tests (by the id
    # they re-test) and every rule backtested at that version, whether as a
    # re-test or as a fresh idea. One rule often appears under several titles
    # (follow-ups and cross-sectional expansions re-label it), and its result
    # under the current methodology is already known.
    retested: set[str] = set()
    current_rules: set[tuple] = set()
    current_rows = await session.execute(
        select(HypothesisRecord.payload, BacktestResultRecord.metrics).join(
            BacktestResultRecord, BacktestResultRecord.hypothesis_id == HypothesisRecord.id
        )
    )
    for payload, metrics in current_rows:
        if methodology_version(metrics) < METHODOLOGY_VERSION:
            continue
        if src := (payload or {}).get("retest_of"):
            retested.add(str(src))
        if (rule := tested_rule(payload)) is not None:
            current_rules.add(rule)

    rows = (
        await session.execute(
            select(HypothesisRecord, BacktestResultRecord.metrics)
            .join(BacktestResultRecord, BacktestResultRecord.hypothesis_id == HypothesisRecord.id)
            .where(
                or_(
                    HypothesisRecord.status.in_(RETEST_STATUSES),
                    ~exists().where(EvaluationRecord.hypothesis_id == HypothesisRecord.id),
                )
            )
        )
    ).all()
    closed_rules = await preregistered_rules(session)
    candidates = []
    for h, metrics in rows:
        if (h.payload or {}).get("research_type") in EXCLUDED_RESEARCH_TYPES:
            continue
        if rule_key(h.payload) in closed_rules:
            continue
        if str(h.id) in retested or methodology_version(metrics) >= METHODOLOGY_VERSION:
            continue
        if tested_rule(h.payload) in current_rules:
            continue
        p = (metrics or {}).get("independent_event_excess_pvalue")
        candidates.append(
            {
                "hypothesis": h,
                "metrics": metrics or {},
                # PROMISING first, then strongest evidence.
                "rank": (
                    0 if h.status == "PROMISING" else 1,
                    float(p) if isinstance(p, (int, float)) else 1.0,
                ),
            }
        )
    candidates.sort(key=lambda c: c["rank"])

    # One re-test per original idea even if it appears in several runs; plans
    # are loaded only for ideas still in the running.
    out: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    seen_rules: set[tuple] = set()
    for c in candidates:
        h = c["hypothesis"]
        rule = tested_rule(h.payload)
        if h.title in seen_titles or (rule is not None and rule in seen_rules):
            continue
        plan = await session.scalar(
            select(ResearchPlanRecord.payload).where(ResearchPlanRecord.hypothesis_id == h.id)
        )
        if not plan or plan.get("validation_stage") == ValidationStage.FINAL_HOLDOUT.value:
            continue
        seen_titles.add(h.title)
        if rule is not None:
            seen_rules.add(rule)
        out.append({**c, "plan": plan})
        if len(out) >= limit:
            break
    return out


async def retest_one(
    session: AsyncSession, research_run_id: UUID, candidate: dict[str, Any]
) -> dict[str, Any]:
    """Re-run a stored plan under the current methodology as a linked new record."""
    from uuid import uuid4

    from app.schemas.domain import Hypothesis, ResearchPlan
    from app.services.experiment_history import retest_title
    from app.services.experiment_runner import run_and_record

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
            title=retest_title(original.title, METHODOLOGY_VERSION),
            status="GENERATED",
            confidence=hyp.confidence,
            payload={
                **hyp.model_dump(mode="json"),
                "research_type": ResearchType.RETEST.value,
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
    result, evaluation = await run_and_record(
        session,
        research_run_id,
        hyp,
        plan,
        reason=(
            f"Autopilot re-test of {original.id} "
            f"(methodology {old_version} -> {METHODOLOGY_VERSION})."
        ),
    )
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
                "| Idea | Status | Excess vs market / event | p | Excess vs own sector | p | Side |",
                "|---|---|---|---|---|---|---|",
            ]
            for h, m in tested:
                side = (h.payload or {}).get("side", "LONG")
                sector = m.get("sector_comparison") or {}
                lines.append(
                    f"| {h.title} | {h.status} | {_pct(m.get('event_mean_excess_return'))} "
                    f"| {_p(m.get('independent_event_excess_pvalue'))} "
                    f"| {_pct(sector.get('mean_excess'))} | {_p(sector.get('pvalue'))} | {side} |"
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


async def _track_forward(session: AsyncSession, notes: list[str]) -> list[str]:
    """Record new signals of every frozen rule; returns the digest section."""
    from app.services.forward_tracking import digest_lines, forward_overview, track_all
    from app.services.paper_ledger import digest_line, export_ledger

    try:
        results = await track_all(session)
        summaries = (await forward_overview(session))["rules"]
    except Exception as exc:  # noqa: BLE001 — forward tracking must not fail the night
        await session.rollback()
        notes.append(f"Forward tracking failed: {exc}")
        logger.exception("autopilot_forward_tracking_failed")
        return []
    lines = digest_lines(results, summaries)
    try:
        # Calls count as live only if they are exported before their entry date,
        # so this has to happen the same night.
        exported = await export_ledger(session)
    except Exception as exc:  # noqa: BLE001 — the ledger must not fail the night
        await session.rollback()
        notes.append(f"Paper ledger export failed: {exc}")
        logger.exception("autopilot_paper_ledger_failed")
        return lines
    if exported is not None:
        lines.append(digest_line(exported))
    return lines


async def run_autopilot_cycle(*, force: bool = False) -> dict[str, Any]:
    """One autopilot night. ``force`` skips the trading-day and once-a-day guards.

    Any night that produces no results is reported (see app/services/alerts.py):
    a crash, including the database being unreachable, a research cycle that
    failed, or the circuit breaker refusing to run. Skips that are expected
    (already ran for this session, autopilot disabled) are not.
    """
    from app.services import alerts

    settings = get_settings()
    try:
        result = await _run_autopilot_cycle(force=force)
    except Exception as exc:  # noqa: BLE001 — reported, then the exit code says it failed
        logger.exception("autopilot_crashed")
        reason = alerts.describe_failure(exc)
        note = alerts.alert_failure(
            settings.export_dir, reason, notify_user=settings.autopilot_notify
        )
        return {"failed": reason, "failure_note": str(note)}

    skipped = str(result.get("skipped") or "")
    if skipped.startswith("circuit_breaker"):
        reason = (
            f"Stopped by the circuit breaker ({skipped.split(':', 1)[-1]}). "
            "No run will start until one succeeds: fix the cause, then run "
            "scripts/autopilot.py --force."
        )
        note = alerts.alert_failure(
            settings.export_dir, reason, notify_user=settings.autopilot_notify
        )
        return {**result, "failed": reason, "failure_note": str(note)}
    if result.get("research_error"):
        reason = f"Research cycle failed: {result['research_error']}"[:500]
        note = alerts.alert_failure(
            settings.export_dir,
            reason,
            f"Re-tests and the digest still ran: {result.get('digest_path')}",
            notify_user=settings.autopilot_notify,
        )
        return {**result, "failed": reason, "failure_note": str(note)}
    return result


async def _run_autopilot_cycle(*, force: bool = False) -> dict[str, Any]:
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
        return {"skipped": jobs.record_skip(f"circuit_breaker:{streak}_consecutive_failures").skip_reason}

    outcome = await jobs.run_scheduled_research_cycle(force=force)
    if outcome.error:
        notes.append(f"Research cycle failed: {outcome.error}")  # re-tests still run
    run_id = outcome.run_id
    if run_id is None:
        if outcome.error:
            return {"skipped": "no_run", "research_error": outcome.error}
        return {"skipped": outcome.skip_reason or "no_run"}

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
        forward_lines = await _track_forward(session, notes)
        digest = await build_digest(session, run_id, retests, notes)
        digest += "\n".join(forward_lines) + ("\n" if forward_lines else "")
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
    out = {"research_run_id": str(run_id), "retests": retests, "digest_path": str(path)}
    if outcome.error:
        out["research_error"] = outcome.error
    return out
