"""Program-level overview: where the evidence stands, across all runs.

The run brief answers "what happened in this run". This answers the
questions a reviewer starts with: is the autopilot healthy, how much has
been tested (the multiple-testing burden), which broad results are closest
to earning a pre-registration, and what the pre-registrations decided.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import HypothesisRecord, ResearchRun
from app.schemas.domain import ResearchTrigger, ResearchType
from app.services.experiment_history import list_experiments
from app.services.forward_tracking import forward_overview
from app.services.multiple_testing import adjusted_pvalues, latest_trials
from app.services.robustness import leave_one_year_out

# A pre-registration candidate is tested on a broad universe, measured under
# the current methodology, and not already closed by a pre-registration.
CANDIDATE_MIN_UNIVERSE = 10
CANDIDATE_LIMIT = 6
CANDIDATE_EXCLUDED_STATUSES = {"REJECTED", "INSUFFICIENT_EVIDENCE"}
# The bar for writing a pre-registration (see docs/preregistration).
BAR_MAX_BH_ADJUSTED_P = 0.10
# ...and the mean excess must stay positive with its best year left out.
PREREG_DIR = Path(__file__).resolve().parents[3] / "docs" / "preregistration"
DIGEST_MAX_CHARS = 20_000


def _consistent(row: dict[str, Any]) -> bool | None:
    """Same positive sign in the discovery and validation periods (None if unknown)."""
    a, b = row.get("in_sample_mean_excess"), row.get("oos_mean_excess")
    if a is None or b is None:
        return None
    return a > 0 and b > 0


async def _candidates(
    session: AsyncSession,
    rows: list[dict[str, Any]],
    trials: dict[tuple, tuple] | None = None,
) -> list[dict[str, Any]]:
    from app.services.autopilot import preregistered_rules, rule_key

    trials = trials if trials is not None else await latest_trials(session)
    adjusted = adjusted_pvalues(trials)["by_hypothesis"]
    latest = {str(hid): m for _rid, hid, m in trials.values()}
    pool = [
        r
        for r in rows
        if r["is_current_methodology"]
        and (r["universe_size"] or 0) >= CANDIDATE_MIN_UNIVERSE
        and r["status"] not in CANDIDATE_EXCLUDED_STATUSES
        and r["research_type"] != ResearchType.PREREGISTERED.value
        and r["pvalue"] is not None
        # Superseded by a later measurement of the same trial.
        and r["hypothesis_id"] in adjusted
    ]
    if not pool:
        return []
    closed = await preregistered_rules(session)
    payloads = dict(
        (
            await session.execute(
                select(HypothesisRecord.id, HypothesisRecord.payload).where(
                    HypothesisRecord.id.in_([_uuid(r["hypothesis_id"]) for r in pool])
                )
            )
        ).all()
    )
    open_pool = []
    for r in pool:
        if rule_key(payloads.get(_uuid(r["hypothesis_id"]))) in closed:
            continue
        consistent = _consistent(r)
        adj = adjusted[r["hypothesis_id"]]
        loyo = leave_one_year_out(latest[r["hypothesis_id"]].get("rolling_windows"))
        survives = None if loyo is None else bool(loyo["survives_without_best_year"])
        meets_bar = bool(consistent) and adj < BAR_MAX_BH_ADJUSTED_P and bool(survives)
        open_pool.append(
            {
                **r,
                "bh_adjusted_p": adj,
                "consistent": consistent,
                "best_year": int(loyo["best_year"]) if loyo else None,
                "mean_without_best_year": loyo["mean_without_best_year"] if loyo else None,
                "best_year_share": loyo["best_year_share"] if loyo else None,
                "survives_without_best_year": survives,
                "meets_bar": meets_bar,
            }
        )

    def rank(r: dict[str, Any]) -> tuple:
        adj = r["bh_adjusted_p"]
        return (0 if r["meets_bar"] else 1, adj if adj is not None else 1.0, r["pvalue"])

    return sorted(open_pool, key=rank)[:CANDIDATE_LIMIT]


def _uuid(value: str):
    from uuid import UUID

    return UUID(value)


def _preregistrations() -> list[dict[str, Any]]:
    if not PREREG_DIR.is_dir():
        return []
    out = []
    for path in sorted(PREREG_DIR.glob("*.md"), reverse=True):
        text = path.read_text(encoding="utf-8", errors="replace")
        title = next(
            (ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ")), path.stem
        )
        title = re.sub(r"^Pre-registration:\s*", "", title, flags=re.I)
        decision = re.search(r"#+\s*Decision:\s*\*\*(.+?)\*\*", text)
        written = re.search(r"\*\*Written:\*\*\s*([0-9-]{10})", text)
        out.append(
            {
                "name": path.stem,
                "title": title,
                "written": written.group(1) if written else path.stem[:10],
                "decision": decision.group(1).strip() if decision else None,
                "document": f"docs/preregistration/{path.name}",
            }
        )
    return out


def _latest_digest() -> dict[str, Any] | None:
    folder = get_settings().export_path / "autopilot"
    if not folder.is_dir():
        return None
    digests = sorted(folder.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not digests:
        return None
    path = digests[0]
    return {
        "name": path.name,
        "modified_at": datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(),
        "markdown": path.read_text(encoding="utf-8", errors="replace")[:DIGEST_MAX_CHARS],
    }


async def _autopilot(session: AsyncSession) -> dict[str, Any]:
    from app.scheduler.jobs import get_scheduler_status
    from app.services.autopilot import recent_failure_streak

    settings = get_settings()
    last = (
        await session.execute(
            select(ResearchRun)
            .where(ResearchRun.trigger == ResearchTrigger.SCHEDULED.value)
            .order_by(ResearchRun.started_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    streak = await recent_failure_streak(session)
    status = get_scheduler_status()
    return {
        "enabled": settings.autopilot_enabled,
        "scheduler_enabled": status.get("enabled"),
        "next_run": status.get("next_run"),
        "retests_per_night": settings.autopilot_retests_per_night,
        "failure_streak": streak,
        "max_consecutive_failures": settings.autopilot_max_consecutive_failures,
        "circuit_breaker_open": streak >= settings.autopilot_max_consecutive_failures,
        "last_scheduled_run": (
            {
                "research_run_id": str(last.id),
                "state": last.state,
                "started_at": last.started_at.isoformat() if last.started_at else None,
                "error": last.error,
            }
            if last
            else None
        ),
        "latest_digest": _latest_digest(),
    }


async def build_overview(session: AsyncSession) -> dict[str, Any]:
    history = await list_experiments(session)
    rows = history["experiments"]
    summary = history["summary"]
    trials = await latest_trials(session)
    counted = adjusted_pvalues(trials)
    return {
        "current_methodology_version": history["current_methodology_version"],
        "evidence": {
            "experiments": summary["experiments"],
            "ideas": summary["ideas"],
            "current_methodology": sum(1 for r in rows if r["is_current_methodology"]),
            "stale": summary["stale"],
            "with_pvalue": sum(1 for r in rows if r["pvalue"] is not None),
            "distinct_trials": counted["trials"],
            "distinct_rules": counted["rules"],
            "broad_universe": sum(
                1 for r in rows if (r["universe_size"] or 0) >= CANDIDATE_MIN_UNIVERSE
            ),
            "holdouts_evaluated": summary["holdouts_evaluated"],
            "by_status": summary["by_status"],
        },
        "candidates": await _candidates(session, rows, trials),
        "candidate_rule": (
            f"Tested on {CANDIDATE_MIN_UNIVERSE}+ stocks under the current methodology, "
            "not rejected, and not already decided by a pre-registration. It meets the "
            "bar for a pre-registration when its mean excess is positive in both the "
            "discovery and validation periods, stays positive with its best year left "
            "out, and its Benjamini-Hochberg adjusted p-value is below "
            f"{BAR_MAX_BH_ADJUSTED_P:.2f}. The adjustment is recomputed over the latest "
            "measurement of every distinct trial (one rule on one universe), so re-tests "
            "do not count as new tests."
        ),
        "preregistrations": _preregistrations(),
        "forward": await forward_overview(session),
        "autopilot": await _autopilot(session),
    }
