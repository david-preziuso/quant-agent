"""History view: grouping, re-test links and verdicts."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import (
    BacktestResultRecord,
    Base,
    EvaluationRecord,
    HypothesisRecord,
    ResearchPlanRecord,
    ResearchRun,
)
from app.services.experiment_history import idea_key, list_experiments
from app.services.methodology import METHODOLOGY_VERSION


def test_idea_key_strips_retest_prefix():
    assert idea_key("Re-test (methodology 6): Dip buying — S&P 500") == "Dip buying — S&P 500"
    assert idea_key("Dip buying") == "Dip buying"


def test_lists_experiments_with_links_and_evaluation_verdict():
    async def go():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as s:
            run = ResearchRun(
                trigger="SCHEDULED", state="COMPLETED", metadata_={}, counts={},
                ranked_finding_ids=[], started_at=datetime.now(timezone.utc),
            )
            s.add(run)
            await s.flush()
            orig = HypothesisRecord(
                research_run_id=run.id, title="Dip buying", status="ADVANCED_TO_BACKTESTING",
                confidence=0.5, payload={"side": "LONG"},
            )
            s.add(orig)
            await s.flush()
            re = HypothesisRecord(
                research_run_id=run.id, title=f"Re-test (methodology {METHODOLOGY_VERSION}): Dip buying",
                status="REJECTED", confidence=0.5, parent_hypothesis_id=orig.id,
                payload={"research_type": "RETEST", "retest_of": str(orig.id), "side": "LONG"},
            )
            s.add(re)
            await s.flush()
            s.add_all([
                BacktestResultRecord(hypothesis_id=orig.id, metrics={
                    "methodology_version": 3, "event_mean_excess_return": 0.008,
                    "period_exposure": {"final_holdout_status": "UNTOUCHED"},
                }),
                BacktestResultRecord(hypothesis_id=re.id, metrics={
                    "methodology_version": METHODOLOGY_VERSION, "event_mean_excess_return": 0.001,
                    "hedge_method": "beta",
                }),
                ResearchPlanRecord(hypothesis_id=orig.id, payload={"asset_universe": ["A", "B"]}),
                EvaluationRecord(hypothesis_id=orig.id, validation_score=60, status="NEEDS_MORE_RESEARCH",
                                 payload={"status": "NEEDS_MORE_RESEARCH", "evidence_gates": [
                                     {"name": "MULTIPLE_TESTING", "state": "FAIL",
                                      "metrics": {"deflated_sharpe_probability": 0.2}}]}),
            ])
            await s.flush()
            out = await list_experiments(s)
        await engine.dispose()
        return out, str(orig.id), str(re.id)

    out, orig_id, re_id = asyncio.run(go())
    rows = {r["hypothesis_id"]: r for r in out["experiments"]}
    o, r = rows[orig_id], rows[re_id]
    assert o["status"] == "NEEDS_MORE_RESEARCH"  # evaluation verdict, not pipeline status
    assert o["retested_by"] == [re_id] and r["retest_of"] == orig_id
    assert o["idea_key"] == r["idea_key"] == "Dip buying"
    assert r["research_type"] == "RETEST" and o["research_type"] == "NEW"
    assert o["holdout_status"] == "UNTOUCHED" and o["universe_size"] == 2
    assert o["deflated_sharpe"] == 0.2 and o["gates"] == [{"name": "MULTIPLE_TESTING", "state": "FAIL"}]
    assert not o["is_current_methodology"] and r["is_current_methodology"]
    assert out["summary"]["stale"] == 1 and out["summary"]["ideas"] == 1
