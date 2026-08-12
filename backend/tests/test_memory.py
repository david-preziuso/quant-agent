"""Research memory agent tests (no network — hash embeddings)."""

from __future__ import annotations

from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.memory.agent import (
    EXTEND_THRESHOLD,
    SKIP_THRESHOLD,
    ResearchMemoryAgent,
    bag_of_words_embedding,
    cosine_similarity,
)
from app.db.models import Base, HypothesisEmbedding, HypothesisRecord, ResearchRun
from app.schemas.agents import SimilarityQuery
from app.schemas.domain import (
    ConditionOperator,
    FeatureName,
    Hypothesis,
    HypothesisType,
    MemoryAction,
    ResearchRunState,
    ResearchTrigger,
    SignalCondition,
)


def _hypothesis(statement: str, hyp_id=None) -> Hypothesis:
    return Hypothesis(
        hypothesis_id=hyp_id or uuid4(),
        title="Mem test",
        hypothesis_statement=statement,
        rationale="test",
        hypothesis_type=HypothesisType.MOMENTUM,
        asset_universe=["AAPL"],
        signal_conditions=[
            SignalCondition(
                feature=FeatureName.RETURN_5D,
                operator=ConditionOperator.GT,
                value=0.05,
            )
        ],
        expected_behavior="Positive excess return",
        holding_period=10,
        confidence=0.6,
    )


def test_bag_of_words_deterministic():
    a = bag_of_words_embedding("volume confirmed momentum continuation")
    b = bag_of_words_embedding("volume confirmed momentum continuation")
    assert a == b
    assert abs(sum(x * x for x in a) - 1.0) < 1e-6


def test_cosine_identical_is_one():
    v = bag_of_words_embedding("identical text for cosine")
    assert cosine_similarity(v, v) == pytest.approx(1.0, abs=1e-9)


@pytest_asyncio.fixture
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


async def _seed_hypothesis(
    session: AsyncSession,
    run: ResearchRun,
    hypothesis: Hypothesis,
    embedding: list[float],
) -> None:
    session.add(
        HypothesisRecord(
            id=hypothesis.hypothesis_id,
            research_run_id=run.id,
            title=hypothesis.title,
            status="GENERATED",
            confidence=hypothesis.confidence,
            payload=hypothesis.model_dump(mode="json"),
        )
    )
    session.add(
        HypothesisEmbedding(
            hypothesis_id=hypothesis.hypothesis_id,
            embedding=embedding,
            model="hash-bow-v1",
        )
    )
    await session.flush()


@pytest.mark.asyncio
async def test_memory_proceed_and_persist(db_session: AsyncSession):
    run = ResearchRun(
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.HYPOTHESES_GENERATED.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
    )
    db_session.add(run)
    await db_session.flush()

    h = _hypothesis("Unique mean-reversion after volatility spike in semiconductors")
    db_session.add(
        HypothesisRecord(
            id=h.hypothesis_id,
            research_run_id=run.id,
            title=h.title,
            status="GENERATED",
            confidence=h.confidence,
            payload=h.model_dump(mode="json"),
        )
    )
    await db_session.flush()

    agent = ResearchMemoryAgent()
    decision = await agent.run(
        db_session,
        SimilarityQuery(hypothesis=h),
        persist_embedding=True,
        force_fallback=True,
    )
    assert decision.action == MemoryAction.PROCEED
    assert decision.hypothesis_id == h.hypothesis_id

    rows = (
        await db_session.execute(
            select(HypothesisEmbedding).where(
                HypothesisEmbedding.hypothesis_id == h.hypothesis_id
            )
        )
    ).scalars().all()
    assert len(rows) == 1
    assert len(rows[0].embedding) > 0


@pytest.mark.asyncio
async def test_memory_near_duplicate_creates_follow_up(db_session: AsyncSession):
    """Near-duplicate of inconclusive prior → FOLLOW_UP (not terminal SKIP)."""
    from app.db.models import EvaluationRecord

    run = ResearchRun(
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.HYPOTHESES_GENERATED.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
    )
    db_session.add(run)
    await db_session.flush()

    statement = (
        "Assets with trading volume greater than two standard deviations above their "
        "thirty day average and positive five day momentum may experience positive "
        "excess returns versus spy over the following ten trading days"
    )
    prior = _hypothesis(statement)
    emb = bag_of_words_embedding(statement)
    await _seed_hypothesis(db_session, run, prior, emb)
    db_session.add(
        EvaluationRecord(
            hypothesis_id=prior.hypothesis_id,
            status="NEEDS_MORE_RESEARCH",
            validation_score=55,
            payload={
                "risk_flags": ["WEAK_SAMPLE_SIZE"],
                "weaknesses": ["Only 5 qualifying events were observed."],
            },
        )
    )
    await db_session.flush()

    twin = _hypothesis(statement)
    db_session.add(
        HypothesisRecord(
            id=twin.hypothesis_id,
            research_run_id=run.id,
            title=twin.title,
            status="GENERATED",
            confidence=twin.confidence,
            payload=twin.model_dump(mode="json"),
        )
    )
    await db_session.flush()

    agent = ResearchMemoryAgent()
    decision = await agent.run(
        db_session,
        SimilarityQuery(hypothesis=twin),
        persist_embedding=True,
        force_fallback=True,
    )
    assert decision.action == MemoryAction.FOLLOW_UP
    assert decision.follow_up_kind is not None
    assert prior.hypothesis_id in decision.similar_hypothesis_ids
    assert decision.lineage.get("action_taken") == MemoryAction.FOLLOW_UP.value


@pytest.mark.asyncio
async def test_memory_rejected_duplicate_not_rerun(db_session: AsyncSession):
    from app.db.models import EvaluationRecord

    run = ResearchRun(
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.HYPOTHESES_GENERATED.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
    )
    db_session.add(run)
    await db_session.flush()

    statement = (
        "identical rejected mean reversion after volatility spike for single name testing"
    )
    prior = _hypothesis(statement)
    emb = bag_of_words_embedding(statement)
    await _seed_hypothesis(db_session, run, prior, emb)
    db_session.add(
        EvaluationRecord(
            hypothesis_id=prior.hypothesis_id,
            status="REJECTED",
            validation_score=20,
            payload={"risk_flags": ["POOR_SHARPE"], "weaknesses": ["Negative edge."]},
        )
    )
    await db_session.flush()

    twin = _hypothesis(statement)
    twin = twin.model_copy(
        update={"asset_universe": ["AAPL"], "holding_period": 10, "hypothesis_type": HypothesisType.MOMENTUM}
    )
    # Ensure same params as prior payload
    prior_row = await db_session.get(HypothesisRecord, prior.hypothesis_id)
    assert prior_row is not None
    twin = twin.model_copy(
        update={
            "asset_universe": list((prior_row.payload or {}).get("asset_universe") or ["AAPL"]),
            "holding_period": int((prior_row.payload or {}).get("holding_period") or 10),
            "hypothesis_type": HypothesisType(
                (prior_row.payload or {}).get("hypothesis_type") or "MOMENTUM"
            ),
        }
    )
    db_session.add(
        HypothesisRecord(
            id=twin.hypothesis_id,
            research_run_id=run.id,
            title=twin.title,
            status="GENERATED",
            confidence=twin.confidence,
            payload=twin.model_dump(mode="json"),
        )
    )
    await db_session.flush()

    agent = ResearchMemoryAgent()
    decision = await agent.run(
        db_session,
        SimilarityQuery(hypothesis=twin),
        persist_embedding=True,
        force_fallback=True,
    )
    assert decision.action == MemoryAction.DUPLICATE_REJECT
    rows = (
        await db_session.execute(
            select(HypothesisEmbedding).where(
                HypothesisEmbedding.hypothesis_id == twin.hypothesis_id
            )
        )
    ).scalars().all()
    assert len(rows) == 0


# Backward-compatible alias name used by older references
test_memory_skip_near_duplicate = test_memory_near_duplicate_creates_follow_up


@pytest.mark.asyncio
async def test_memory_extend_band(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch):
    """Force similarity into the EXTEND band via monkeypatched cosine."""
    run = ResearchRun(
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.HYPOTHESES_GENERATED.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
    )
    db_session.add(run)
    await db_session.flush()

    prior = _hypothesis("Prior momentum continuation experiment alpha beta")
    await _seed_hypothesis(db_session, run, prior, bag_of_words_embedding(prior.hypothesis_statement))

    new_h = _hypothesis("Somewhat related momentum idea with different wording")
    db_session.add(
        HypothesisRecord(
            id=new_h.hypothesis_id,
            research_run_id=run.id,
            title=new_h.title,
            status="GENERATED",
            confidence=new_h.confidence,
            payload=new_h.model_dump(mode="json"),
        )
    )
    await db_session.flush()

    mid = (EXTEND_THRESHOLD + SKIP_THRESHOLD) / 2

    def fake_cosine(a, b):
        return mid

    monkeypatch.setattr("app.agents.memory.agent.cosine_similarity", fake_cosine)

    agent = ResearchMemoryAgent()
    decision = await agent.run(
        db_session,
        SimilarityQuery(hypothesis=new_h),
        persist_embedding=True,
        force_fallback=True,
    )
    assert decision.action == MemoryAction.EXTEND
    assert "EXTEND" in decision.reason
    rows = (
        await db_session.execute(
            select(HypothesisEmbedding).where(
                HypothesisEmbedding.hypothesis_id == new_h.hypothesis_id
            )
        )
    ).scalars().all()
    assert len(rows) == 1
