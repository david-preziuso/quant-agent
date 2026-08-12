"""Research Planning Agent — LLM structured outputs with deterministic fallback."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ResearchPlanRecord
from app.logging_config import get_logger
from app.schemas.agents import PlanningRequest
from app.schemas.domain import (
    EntryRules,
    ExitRules,
    ExperimentMode,
    FeatureName,
    Hypothesis,
    ResearchPlan,
    WalkForwardConfig,
)
from app.services.llm import llm_available, structured_invoke

logger = get_logger(__name__)
PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "planning_v1.md"

DEFAULT_EVALUATION_METRICS = [
    "total_return",
    "cagr",
    "sharpe",
    "sortino",
    "max_drawdown",
    "win_rate",
    "n_trades",
    "excess_return",
]


def _load_prompt(hypothesis_json: str, default_lookback_years: int) -> tuple[str, str]:
    raw = PROMPT_PATH.read_text()
    body = (
        raw.replace("{{hypothesis_json}}", hypothesis_json)
        .replace("{{default_lookback_years}}", str(default_lookback_years))
    )
    system = (
        "You generate structured, executable quantitative research plans. "
        "Prompt version: planning_v1."
    )
    return system, body


def hypothesis_to_plan(
    hypothesis: Hypothesis,
    *,
    default_lookback_years: int = 3,
    as_of: date | None = None,
) -> ResearchPlan:
    """Deterministic Hypothesis → ResearchPlan mapping (no LLM)."""
    end = as_of or date.today()
    start = end - timedelta(days=365 * default_lookback_years)
    required: list[FeatureName] = []
    seen: set[FeatureName] = set()
    for cond in hypothesis.signal_conditions:
        if cond.feature not in seen:
            seen.add(cond.feature)
            required.append(cond.feature)

    return ResearchPlan(
        hypothesis_id=hypothesis.hypothesis_id,
        asset_universe=list(hypothesis.asset_universe),
        required_features=required,
        entry_rules=EntryRules(
            conditions=list(hypothesis.signal_conditions),
            logic="AND",
            side="LONG",
        ),
        exit_rules=ExitRules(
            holding_period_days=hypothesis.holding_period,
            stop_loss_pct=None,
            take_profit_pct=None,
            conditions=[],
            logic="OR",
        ),
        holding_period=hypothesis.holding_period,
        backtest_start=start,
        backtest_end=end,
        benchmark=hypothesis.benchmark or "SPY",
        transaction_cost_bps=5.0,
        walk_forward=WalkForwardConfig(enabled=False),
        experiment_mode=(
            ExperimentMode.EVENT_STUDY
            if len(hypothesis.asset_universe) >= 5
            else ExperimentMode.PORTFOLIO
        ),
        evaluation_metrics=list(DEFAULT_EVALUATION_METRICS),
    )


def _normalize_plan(plan: ResearchPlan, hypothesis: Hypothesis, request: PlanningRequest) -> ResearchPlan:
    """Ensure LLM output is linked and executable relative to the hypothesis."""
    fallback = hypothesis_to_plan(
        hypothesis,
        default_lookback_years=request.default_lookback_years,
    )
    return plan.model_copy(
        update={
            "hypothesis_id": hypothesis.hypothesis_id,
            "asset_universe": plan.asset_universe or fallback.asset_universe,
            "required_features": plan.required_features or fallback.required_features,
            "entry_rules": plan.entry_rules if plan.entry_rules.conditions else fallback.entry_rules,
            "exit_rules": plan.exit_rules,
            "holding_period": plan.holding_period or fallback.holding_period,
            "benchmark": plan.benchmark or fallback.benchmark,
            "transaction_cost_bps": plan.transaction_cost_bps
            if plan.transaction_cost_bps is not None
            else 5.0,
            "walk_forward": plan.walk_forward or fallback.walk_forward,
            "evaluation_metrics": plan.evaluation_metrics or fallback.evaluation_metrics,
        }
    )


class ResearchPlanningAgent:
    """Convert a hypothesis into a fully structured ResearchPlan."""

    async def run(
        self,
        session: AsyncSession,
        request: PlanningRequest,
        *,
        research_run_id: UUID | None = None,
        persist: bool = True,
        force_fallback: bool = False,
    ) -> ResearchPlan:
        hypothesis = request.hypothesis
        plan: ResearchPlan | None = None
        used_llm = False

        if not force_fallback and llm_available():
            try:
                hypothesis_json = json.dumps(hypothesis.model_dump(mode="json"), indent=2)
                system, user = _load_prompt(hypothesis_json, request.default_lookback_years)
                raw_plan = structured_invoke(ResearchPlan, system, user)
                plan = _normalize_plan(raw_plan, hypothesis, request)
                used_llm = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("planning_llm_failed_falling_back", error=str(exc))
                plan = None

        if plan is None:
            plan = hypothesis_to_plan(
                hypothesis,
                default_lookback_years=request.default_lookback_years,
            )

        logger.info(
            "research_plan_created",
            plan_id=str(plan.plan_id),
            hypothesis_id=str(plan.hypothesis_id),
            used_llm=used_llm,
        )

        if persist and research_run_id is not None:
            await self._persist(session, plan)

        return plan

    async def _persist(self, session: AsyncSession, plan: ResearchPlan) -> None:
        session.add(
            ResearchPlanRecord(
                id=plan.plan_id,
                hypothesis_id=plan.hypothesis_id,
                payload=plan.model_dump(mode="json"),
            )
        )
        await session.flush()
