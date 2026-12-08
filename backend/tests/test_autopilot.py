"""Autopilot guardrails, re-test selection and digest."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import (
    BacktestResultRecord,
    Base,
    EvaluationRecord,
    HypothesisRecord,
    ResearchPlanRecord,
    ResearchRun,
)
from app.services import autopilot
from app.services.methodology import METHODOLOGY_VERSION


async def _session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)()


def _run(state="COMPLETED", trigger="SCHEDULED", minutes_ago=0):
    return ResearchRun(
        trigger=trigger,
        state=state,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
        started_at=datetime.now(timezone.utc) - timedelta(minutes=minutes_ago),
    )


def test_failure_streak_counts_only_recent_consecutive_failures():
    async def go():
        engine, s = await _session()
        for i, state in enumerate(["FAILED", "FAILED", "COMPLETED", "FAILED"]):
            s.add(_run(state, minutes_ago=i))
        s.add(_run("FAILED", trigger="MANUAL", minutes_ago=-5))  # manual runs ignored
        await s.flush()
        n = await autopilot.recent_failure_streak(s)
        await engine.dispose()
        return n

    assert asyncio.run(go()) == 2


UNEVALUATED = {"GENERATED", "ADVANCED_TO_BACKTESTING"}


async def _add(
    s, run, title, status, version, *, p=0.05, payload=None, stage="DISCOVERY", parent=None
):
    h = HypothesisRecord(
        research_run_id=run.id, title=title, status=status, confidence=0.5,
        payload=payload or {}, parent_hypothesis_id=parent,
    )
    s.add(h)
    await s.flush()
    s.add(BacktestResultRecord(
        hypothesis_id=h.id,
        metrics={"methodology_version": version, "independent_event_excess_pvalue": p},
    ))
    s.add(ResearchPlanRecord(hypothesis_id=h.id, payload={"validation_stage": stage}))
    if status not in UNEVALUATED:  # a verdict always comes with an evaluation
        s.add(EvaluationRecord(hypothesis_id=h.id, status=status, validation_score=0, payload={}))
    await s.flush()
    return h


def test_stale_selection_ranks_filters_and_dedupes():
    old = METHODOLOGY_VERSION - 1

    async def go():
        engine, s = await _session()
        run = _run()
        s.add(run)
        await s.flush()
        a = await _add(s, run, "A", "NEEDS_MORE_RESEARCH", old, p=0.01)
        b = await _add(s, run, "B", "PROMISING", old, p=0.20)
        await _add(s, run, "B", "PROMISING", old, p=0.30)  # same idea, other run
        await _add(s, run, "C", "REJECTED", old, p=0.001)  # not worth re-testing
        await _add(s, run, "D", "PROMISING", METHODOLOGY_VERSION)  # already current
        await _add(s, run, "E", "PROMISING", old, payload={"research_type": "PREREGISTERED"})
        await _add(s, run, "F", "PROMISING", old, stage="FINAL_HOLDOUT")
        done = await _add(s, run, "G", "PROMISING", old)
        await _add(
            s, run, "Re-test G", "REJECTED", METHODOLOGY_VERSION,
            payload={"research_type": "RETEST", "retest_of": str(done.id)}, parent=done.id,
        )
        picked = await autopilot.select_stale_for_retest(s, limit=5)
        capped = await autopilot.select_stale_for_retest(s, limit=1)
        await engine.dispose()
        return [c["hypothesis"].id for c in picked], [c["hypothesis"].id for c in capped], a, b

    picked, capped, a, b = asyncio.run(go())
    # PROMISING first, then by p; one per idea; nothing excluded sneaks in.
    assert picked == [b.id, a.id]
    assert capped == [b.id]


def test_stale_selection_skips_rules_already_preregistered():
    old = METHODOLOGY_VERSION - 1
    laggard = [{"feature": "SECTOR_REL_RETURN_20D", "operator": "LT", "value": -0.1}]

    def rule(conditions, **extra):
        return {"signal_conditions": conditions, "holding_period": 20, **extra}

    async def go():
        engine, s = await _session()
        run = _run()
        s.add(run)
        await s.flush()
        # The pre-registered test of the rule, in a different universe.
        await _add(s, run, "Laggard pooled", "NEEDS_MORE_RESEARCH", METHODOLOGY_VERSION,
                   payload=rule(laggard, side="LONG", research_type="PREREGISTERED"))
        # Older single-sector result of the same rule (no side stored = LONG).
        await _add(s, run, "Laggard IT", "PROMISING", old, p=0.01, payload=rule(laggard))
        # Same conditions, other side or holding period: a different rule.
        short = await _add(s, run, "Laggard short", "PROMISING", old,
                           payload=rule(laggard, side="SHORT"))
        longer = await _add(s, run, "Laggard 40d", "PROMISING", old,
                            payload={**rule(laggard), "holding_period": 40})
        picked = await autopilot.select_stale_for_retest(s, limit=5)
        await engine.dispose()
        return {c["hypothesis"].id for c in picked}, {short.id, longer.id}

    picked, expected = asyncio.run(go())
    assert picked == expected


def test_stale_selection_includes_results_never_evaluated():
    old = METHODOLOGY_VERSION - 1

    async def go():
        engine, s = await _session()
        run = _run()
        s.add(run)
        await s.flush()
        # Backtested, but the run stopped before the critic: no evaluation.
        orphan = await _add(s, run, "Orphan", "ADVANCED_TO_BACKTESTING", old, p=0.01)
        # Same stuck status but evaluated (e.g. rejected later): not eligible.
        judged = await _add(s, run, "Judged", "ADVANCED_TO_BACKTESTING", old, p=0.01)
        s.add(EvaluationRecord(hypothesis_id=judged.id, status="REJECTED", validation_score=0, payload={}))
        await s.flush()
        picked = await autopilot.select_stale_for_retest(s, limit=5)
        await engine.dispose()
        return [c["hypothesis"].id for c in picked], orphan.id

    picked, orphan_id = asyncio.run(go())
    assert picked == [orphan_id]


def test_disabled_and_circuit_breaker_skip_before_running(monkeypatch):
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "autopilot_enabled", False)
    assert asyncio.run(autopilot.run_autopilot_cycle()) == {"skipped": "disabled"}

    monkeypatch.setattr(settings, "autopilot_enabled", True)

    async def streak(_s, window=10):
        return 5

    class _Ctx:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *a):
            return False

    called = {"cycle": False}

    async def cycle(**_kw):
        called["cycle"] = True

    import app.db.session as db_session
    from app.scheduler import jobs

    monkeypatch.setattr(autopilot, "recent_failure_streak", streak)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", lambda: _Ctx())
    monkeypatch.setattr(jobs, "run_scheduled_research_cycle", cycle)
    out = asyncio.run(autopilot.run_autopilot_cycle())
    assert out["skipped"].startswith("circuit_breaker")
    assert called["cycle"] is False


def test_digest_lists_results_and_retests():
    async def go():
        engine, s = await _session()
        run = _run()
        s.add(run)
        await s.flush()
        await _add(s, run, "Idea X", "PROMISING", METHODOLOGY_VERSION, payload={"side": "SHORT"})
        text = await autopilot.build_digest(
            s,
            run.id,
            [{
                "title": "Old idea", "old_version": 3, "old_status": "PROMISING",
                "old_mean_excess": 0.004, "old_p": 0.01, "new_status": "REJECTED",
                "new_mean_excess": -0.001, "new_p": 0.6,
            }],
            ["note one"],
        )
        await engine.dispose()
        return text

    text = asyncio.run(go())
    assert "Idea X" in text and "SHORT" in text
    assert "**Promising:** Idea X" in text
    assert "v3, PROMISING, +0.40%, 0.010" in text and "REJECTED, -0.10%, 0.600" in text
    assert "note one" in text


def test_abandoned_active_run_does_not_block_new_cycles(monkeypatch):
    from app.scheduler import jobs

    async def go():
        engine, maker = await _session_maker()
        async with maker() as s:
            s.add(_run("PENDING", trigger="MANUAL", minutes_ago=60 * 24 * 100))
            await s.commit()
        monkeypatch.setattr(jobs, "AsyncSessionLocal", maker)
        stale_only = await jobs.has_active_or_today_scheduled_run(include_today=False)
        async with maker() as s:
            s.add(_run("BACKTESTING", trigger="MANUAL", minutes_ago=5))
            await s.commit()
        with_fresh = await jobs.has_active_or_today_scheduled_run(include_today=False)
        await engine.dispose()
        return stale_only, with_fresh

    assert asyncio.run(go()) == (False, True)


async def _session_maker():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
