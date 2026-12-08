"""Run one already-recorded hypothesis through plan, backtest and critic.

Used outside the orchestration graph (pre-registered batches, autopilot
re-tests): the caller creates the HypothesisRecord; this persists the plan,
runs the backtest and the critic, records the verdict and the memory
embedding, and commits.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import HypothesisRecord
from app.schemas.domain import BacktestResult, EvaluationResult, Hypothesis, ResearchPlan


async def run_and_record(
    session: AsyncSession,
    research_run_id: UUID,
    hypothesis: Hypothesis,
    plan: ResearchPlan,
    *,
    reason: str,
) -> tuple[BacktestResult, EvaluationResult]:
    from app.agents.backtesting.agent import BacktestingAgent
    from app.agents.critic.agent import EvaluationCriticAgent
    from app.agents.memory.agent import ResearchMemoryAgent, embed_text
    from app.agents.planning.agent import ResearchPlanningAgent
    from app.schemas.agents import CriticRequest

    await ResearchPlanningAgent()._persist(session, plan)
    result = await BacktestingAgent().run(
        session, plan, research_run_id=research_run_id, persist=True
    )
    evaluation = await EvaluationCriticAgent().run(
        session,
        CriticRequest(hypothesis=hypothesis, plan=plan, result=result),
        research_run_id=research_run_id,
        persist=True,
    )
    rec = await session.get(HypothesisRecord, hypothesis.hypothesis_id)
    rec.status = evaluation.status.value
    rec.pipeline_outcome = evaluation.status.value
    rec.pipeline_reason = reason
    vec, model = embed_text(hypothesis.hypothesis_statement)
    await ResearchMemoryAgent()._persist_embedding(session, hypothesis.hypothesis_id, vec, model)
    await session.commit()
    return result, evaluation
