"""Follow-ups left RUNNING by a failed or abandoned run are released."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Base, ResearchQueueRecord, ResearchRecommendation, ResearchRun
from app.services.followup.queue import EXECUTING_RUN_FAILED, release_orphaned_running_items
from app.services.followup.same_run import _existing_fingerprints


async def _session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)()


def _run(state, hours_ago=0.0, error=None):
    return ResearchRun(
        trigger="MANUAL",
        state=state,
        error=error,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
        started_at=datetime.now(timezone.utc) - timedelta(hours=hours_ago),
    )


async def _item(s, source_run, executing_run, fingerprint):
    rec = ResearchRecommendation(
        research_run_id=source_run.id,
        title=f"Follow-up {fingerprint}",
        status="QUEUED",
        payload={"experiment_spec": {"experiment_fingerprint": fingerprint}},
    )
    s.add(rec)
    await s.flush()
    row = ResearchQueueRecord(
        recommendation_id=rec.id,
        source_research_run_id=source_run.id,
        executing_research_run_id=executing_run.id if executing_run else None,
        status="RUNNING",
        started_at=datetime.now(timezone.utc),
    )
    s.add(row)
    await s.flush()
    # mark_running links the child, which is what makes the fingerprint block.
    rec.child_hypothesis_id = rec.id
    await s.flush()
    return row, rec


def test_items_of_failed_and_abandoned_runs_are_released_others_kept():
    async def go():
        engine, s = await _session()
        source = _run("COMPLETED")
        failed = _run("FAILED", error="KeyError: boom")
        abandoned = _run("BACKTESTING", hours_ago=7)
        live = _run("BACKTESTING", hours_ago=1)
        s.add_all([source, failed, abandoned, live])
        await s.flush()
        f_row, f_rec = await _item(s, source, failed, "fp-failed")
        a_row, a_rec = await _item(s, source, abandoned, "fp-abandoned")
        l_row, l_rec = await _item(s, source, live, "fp-live")

        released = await release_orphaned_running_items(s)
        blocking = await _existing_fingerprints(s, research_run_id=source.id)
        await engine.dispose()
        return released, (f_row, f_rec), (a_row, a_rec), (l_row, l_rec), blocking

    released, (f_row, f_rec), (a_row, a_rec), (l_row, l_rec), blocking = asyncio.run(go())

    assert {r.id for r in released} == {f_row.id, a_row.id}
    assert f_row.status == "FAILED" and "KeyError: boom" in f_row.error
    assert f_row.completed_at is not None
    assert a_row.status == "FAILED" and "abandoned" in a_row.error
    for rec in (f_rec, a_rec):
        assert rec.status == "DEFERRED"
        assert rec.deferred_reason == EXECUTING_RUN_FAILED
        assert rec.payload["execution_status"] == "FAILED"
    # A run still within its time limit keeps its item.
    assert l_row.status == "RUNNING" and l_rec.status == "QUEUED"
    # Released experiments no longer count as executed.
    assert blocking == {"fp-live"}


def test_release_is_idempotent():
    async def go():
        engine, s = await _session()
        source, failed = _run("COMPLETED"), _run("FAILED")
        s.add_all([source, failed])
        await s.flush()
        await _item(s, source, failed, "fp")
        first = await release_orphaned_running_items(s)
        second = await release_orphaned_running_items(s)
        await engine.dispose()
        return len(first), len(second)

    assert asyncio.run(go()) == (1, 0)
