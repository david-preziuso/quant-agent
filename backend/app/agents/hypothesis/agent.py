"""Hypothesis Generation Agent — LLM structured outputs with deterministic fallback."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import HypothesisRecord
from app.logging_config import get_logger
from app.schemas.agents import HypothesisBatch, HypothesisRequest
from app.schemas.domain import (
    AnomalyType,
    ConditionOperator,
    FeatureName,
    Hypothesis,
    HypothesisType,
    MarketAnomaly,
    SignalCondition,
)
from app.services.llm import llm_available, structured_invoke

logger = get_logger(__name__)
PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "hypothesis_v1.md"


def _load_prompt(anomalies_json: str, max_hypotheses: int) -> tuple[str, str]:
    raw = PROMPT_PATH.read_text()
    body = (
        raw.replace("{{anomalies_json}}", anomalies_json)
        .replace("{{max_hypotheses}}", str(max_hypotheses))
    )
    system = (
        "You generate structured, testable quantitative research hypotheses. "
        "Prompt version: hypothesis_v1."
    )
    return system, body


def _fallback_hypothesis(anomaly: MarketAnomaly) -> Hypothesis:
    """Deterministic mapping when LLM is unavailable."""
    if anomaly.anomaly_type == AnomalyType.ABNORMAL_VOLUME:
        htype = HypothesisType.VOLUME_CONFIRMED_MOMENTUM
        conditions = [
            SignalCondition(
                feature=FeatureName.VOLUME_ZSCORE_30D,
                operator=ConditionOperator.GT,
                value=2.0,
            ),
            SignalCondition(
                feature=FeatureName.RETURN_5D,
                operator=ConditionOperator.GT,
                value=0.0,
            ),
        ]
        statement = (
            f"Assets such as {anomaly.symbol} with trading volume greater than two standard "
            "deviations above their 30-day average and positive 5-day momentum may experience "
            "positive excess returns versus SPY over the following 10 trading days."
        )
        title = f"Volume-confirmed momentum — {anomaly.symbol}"
    elif anomaly.anomaly_type in (AnomalyType.MOMENTUM, AnomalyType.LARGE_PRICE_MOVE):
        htype = HypothesisType.MOMENTUM
        conditions = [
            SignalCondition(
                feature=FeatureName.RETURN_5D,
                operator=ConditionOperator.GT,
                value=0.05,
            ),
        ]
        statement = (
            f"Assets such as {anomaly.symbol} with 5-day returns above 5% may continue to "
            "exhibit positive excess returns versus SPY over the next 10 trading days."
        )
        title = f"Short-term momentum continuation — {anomaly.symbol}"
    else:  # VOLATILITY_SPIKE → mean reversion
        htype = HypothesisType.MEAN_REVERSION
        conditions = [
            SignalCondition(
                feature=FeatureName.ABS_RETURN_1D,
                operator=ConditionOperator.GT,
                value=0.03,
            ),
            SignalCondition(
                feature=FeatureName.VOLATILITY_20D,
                operator=ConditionOperator.GT,
                value=0.25,
            ),
        ]
        statement = (
            f"Assets such as {anomaly.symbol} experiencing a volatility spike with a large "
            "1-day absolute move may mean-revert over the following 5 trading days relative to SPY."
        )
        title = f"Post-spike mean reversion — {anomaly.symbol}"

    return Hypothesis(
        title=title,
        hypothesis_statement=statement,
        rationale=f"Derived from {anomaly.anomaly_type.value}: {anomaly.description}",
        hypothesis_type=htype,
        asset_universe=[anomaly.symbol],
        signal_conditions=conditions,
        expected_behavior="Positive excess return vs SPY over holding period (research hypothesis only).",
        holding_period=10 if htype != HypothesisType.MEAN_REVERSION else 5,
        benchmark="SPY",
        confidence=min(0.85, max(0.4, anomaly.severity)),
        source_anomalies=[anomaly.anomaly_id],
    )


class HypothesisGenerationAgent:
    """Convert anomalies into structured, testable hypotheses."""

    async def run(
        self,
        session: AsyncSession,
        request: HypothesisRequest,
        *,
        research_run_id: UUID | None = None,
        persist: bool = True,
        force_fallback: bool = False,
    ) -> HypothesisBatch:
        anomalies = sorted(request.anomalies, key=lambda a: a.severity, reverse=True)
        top = anomalies[: max(request.max_hypotheses * 2, request.max_hypotheses)]

        hypotheses: list[Hypothesis] = []
        used_llm = False

        if not force_fallback and llm_available() and top:
            try:
                import json

                anomalies_json = json.dumps(
                    [a.model_dump(mode="json") for a in top],
                    indent=2,
                )
                system, user = _load_prompt(anomalies_json, request.max_hypotheses)
                batch = structured_invoke(HypothesisBatch, system, user)
                hypotheses = batch.hypotheses[: request.max_hypotheses]
                # Attach source anomalies if model omitted them
                for i, h in enumerate(hypotheses):
                    if not h.source_anomalies and i < len(top):
                        h.source_anomalies = [top[i].anomaly_id]
                used_llm = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("hypothesis_llm_failed_falling_back", error=str(exc))
                hypotheses = []

        if not hypotheses:
            for anomaly in top[: request.max_hypotheses]:
                hypotheses.append(_fallback_hypothesis(anomaly))

        batch = HypothesisBatch(hypotheses=hypotheses)
        logger.info(
            "hypotheses_generated",
            count=len(batch.hypotheses),
            used_llm=used_llm,
        )

        if persist and research_run_id is not None:
            await self._persist(session, research_run_id, batch.hypotheses)

        return batch

    async def _persist(
        self,
        session: AsyncSession,
        research_run_id: UUID,
        hypotheses: list[Hypothesis],
    ) -> None:
        for h in hypotheses:
            session.add(
                HypothesisRecord(
                    id=h.hypothesis_id,
                    research_run_id=research_run_id,
                    title=h.title,
                    status="GENERATED",
                    confidence=h.confidence,
                    payload=h.model_dump(mode="json"),
                )
            )
        await session.flush()
