"""Stale-evidence re-tests, export identity on duplicate rows, active-return DSR."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.backtesting.agent import _return_distribution
from app.agents.memory.agent import ResearchMemoryAgent, bag_of_words_embedding
from app.db.models import BacktestResultRecord, EvaluationRecord, HypothesisRecord, ResearchRun
from app.schemas.agents import SimilarityQuery
from app.schemas.domain import MemoryAction, ResearchRunState, ResearchTrigger
from app.services.methodology import METHODOLOGY_VERSION, is_current, methodology_version
from tests.test_memory import _hypothesis, _seed_hypothesis, db_session  # noqa: F401

STATEMENT = (
    "identical rejected mean reversion after volatility spike for single name testing"
)


async def _run(session: AsyncSession) -> ResearchRun:
    run = ResearchRun(
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.HYPOTHESES_GENERATED.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
    )
    session.add(run)
    await session.flush()
    return run


async def _seed_rejected_prior(session: AsyncSession, run, metrics: dict):
    prior = _hypothesis(STATEMENT)
    await _seed_hypothesis(session, run, prior, bag_of_words_embedding(STATEMENT))
    session.add(
        EvaluationRecord(
            hypothesis_id=prior.hypothesis_id,
            status="REJECTED",
            validation_score=20,
            payload={"risk_flags": ["POOR_SHARPE"], "weaknesses": ["Negative edge."]},
        )
    )
    session.add(BacktestResultRecord(hypothesis_id=prior.hypothesis_id, metrics=metrics))
    await session.flush()
    return prior


async def _decide(session: AsyncSession, run):
    twin = _hypothesis(STATEMENT)
    session.add(
        HypothesisRecord(
            id=twin.hypothesis_id,
            research_run_id=run.id,
            title=twin.title,
            status="GENERATED",
            confidence=twin.confidence,
            payload=twin.model_dump(mode="json"),
        )
    )
    await session.flush()
    return await ResearchMemoryAgent().run(
        session, SimilarityQuery(hypothesis=twin), persist_embedding=True, force_fallback=True
    )


def test_methodology_version_defaults_to_one():
    assert methodology_version({}) == 1
    assert methodology_version(None) == 1
    assert not is_current({"sharpe": 1.0})
    assert is_current({"methodology_version": METHODOLOGY_VERSION})


@pytest.mark.asyncio
async def test_duplicate_of_stale_evidence_is_retested(db_session: AsyncSession):  # noqa: F811
    run = await _run(db_session)
    prior = await _seed_rejected_prior(db_session, run, {"sharpe": -0.4})  # unstamped = v1
    decision = await _decide(db_session, run)
    assert decision.action == MemoryAction.PROCEED
    assert decision.disposition == "RETEST_STALE_EVIDENCE"
    assert decision.previous_hypothesis_id == prior.hypothesis_id


@pytest.mark.asyncio
async def test_duplicate_of_current_evidence_is_still_rejected(db_session: AsyncSession):  # noqa: F811
    run = await _run(db_session)
    await _seed_rejected_prior(
        db_session, run, {"sharpe": -0.4, "methodology_version": METHODOLOGY_VERSION}
    )
    decision = await _decide(db_session, run)
    assert decision.action != MemoryAction.PROCEED
    assert decision.disposition != "RETEST_STALE_EVIDENCE"


def _curve(strategy_returns, bench_returns):
    eq, be = [100.0], [100.0]
    for rs, rb in zip(strategy_returns, bench_returns):
        eq.append(eq[-1] * (1 + rs))
        be.append(be[-1] * (1 + rb))
    return [SimpleNamespace(equity=e, benchmark_equity=b) for e, b in zip(eq, be)]


def test_dsr_inputs_use_active_returns():
    import numpy as np

    rng = np.random.default_rng(0)
    z = rng.normal(0.0, 0.01, 2500)
    market = z - z.mean() + 0.001  # exact market drift: raw Sharpe ~0.1/day
    e = rng.normal(0.0, 0.002, 2500)
    noise = e - e.mean()  # tracking noise with zero mean: no alpha
    tracker = _return_distribution(_curve(market + noise, market))
    assert tracker["sharpe_basis"] == "active_vs_benchmark"
    assert abs(tracker["sharpe_per_period"]) < 0.06  # beta alone earns ~nothing

    raw_sharpe = float(np.mean(market + noise) / np.std(market + noise, ddof=1))
    assert raw_sharpe > 0.08

    alpha = _return_distribution(_curve(market + noise + 0.0004, market))
    assert alpha["sharpe_per_period"] > 0.15


def test_dsr_falls_back_to_raw_without_benchmark():
    curve = [SimpleNamespace(equity=v, benchmark_equity=0.0) for v in (100, 101, 100.5, 102)]
    assert _return_distribution(curve)["sharpe_basis"] == "raw"


@pytest.mark.asyncio
async def test_export_duplicate_row_shows_new_hypothesis(db_session: AsyncSession):  # noqa: F811
    from datetime import datetime, timezone
    from uuid import uuid4

    from app.services.exports.csv_exporter import rows_for_research_run

    run = await _run(db_session)
    run.started_at = datetime.now(timezone.utc)
    prior_id, new_id = uuid4(), uuid4()
    db_session.add(
        HypothesisRecord(
            id=prior_id,
            research_run_id=run.id,
            title="Post-spike mean reversion — NVDA",
            status="REJECTED",
            confidence=0.5,
            payload={"hypothesis_statement": "prior statement", "asset_universe": ["NVDA"]},
            pipeline_outcome="REJECTED",
        )
    )
    db_session.add(
        BacktestResultRecord(
            hypothesis_id=prior_id,
            metrics={"sharpe": -0.3, "n_trades": 12},
            equity_curve=[{"date": "2024-01-02", "equity": 100.0, "benchmark_equity": 100.0}],
        )
    )
    db_session.add(
        HypothesisRecord(
            id=new_id,
            research_run_id=run.id,
            title="Post-spike mean reversion — JNJ",
            status="DUPLICATE_REJECTED",
            confidence=0.5,
            payload={"hypothesis_statement": "new statement", "asset_universe": ["JNJ"]},
            pipeline_outcome="DUPLICATE_REJECTED",
            memory_metadata={"similar_hypothesis_ids": [str(prior_id)], "similarity_score": 0.95},
        )
    )
    await db_session.flush()

    rows = await rows_for_research_run(db_session, run)
    row = next(r for r in rows if r["hypothesis_id"] == str(new_id))
    assert row["hypothesis_title"] == "Post-spike mean reversion — JNJ"
    assert row["symbol"] == "JNJ"
    assert row["hypothesis_statement"] == "new statement"
    assert row["duplicate_hypothesis_id"] == str(prior_id)
    assert row["duplicate_hypothesis_title"] == "Post-spike mean reversion — NVDA"
    assert row["metrics_source"] == "PRIOR_EXPERIMENT"


@pytest.mark.asyncio
async def test_placeholder_pointing_at_stale_evidence_does_not_block(db_session: AsyncSession):  # noqa: F811
    """A FOLLOW_UP_CREATED placeholder inherits the staleness of the backtest it points to."""
    run = await _run(db_session)
    stale = _hypothesis("unrelated old engine experiment on another idea entirely")
    db_session.add(
        HypothesisRecord(
            id=stale.hypothesis_id, research_run_id=run.id, title="old", status="REJECTED",
            confidence=0.5, payload=stale.model_dump(mode="json"),
        )
    )
    db_session.add(BacktestResultRecord(hypothesis_id=stale.hypothesis_id, metrics={"sharpe": 0.1}))
    placeholder = _hypothesis(STATEMENT)
    db_session.add(
        HypothesisRecord(
            id=placeholder.hypothesis_id, research_run_id=run.id, title=placeholder.title,
            status="FOLLOW_UP_CREATED", pipeline_outcome="FOLLOW_UP_CREATED", confidence=0.5,
            payload=placeholder.model_dump(mode="json"),
            memory_metadata={"similar_hypothesis_ids": [str(stale.hypothesis_id)]},
        )
    )
    from app.db.models import HypothesisEmbedding

    db_session.add(
        HypothesisEmbedding(
            hypothesis_id=placeholder.hypothesis_id,
            embedding=bag_of_words_embedding(STATEMENT),
            model="hash-bow-v1",
        )
    )
    await db_session.flush()

    decision = await _decide(db_session, run)
    assert decision.action == MemoryAction.PROCEED
    assert decision.disposition == "RETEST_STALE_EVIDENCE"
