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
    ResearchOpportunity,
    SignalCondition,
)
from app.services.llm import llm_available, structured_invoke

logger = get_logger(__name__)
PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "hypothesis_v1.md"

_VOLUME_HIGH_TYPES = {
    AnomalyType.UNUSUALLY_HIGH_VOLUME,
    AnomalyType.ABNORMAL_VOLUME,
}
_VOLUME_LOW_TYPES = {AnomalyType.UNUSUALLY_LOW_VOLUME}
_MOMENTUM_TYPES = {AnomalyType.MOMENTUM, AnomalyType.LARGE_PRICE_MOVE}


def _load_prompt(
    anomalies_json: str,
    max_hypotheses: int,
    family_saturation_block: str = "",
) -> tuple[str, str]:
    raw = PROMPT_PATH.read_text()
    body = (
        raw.replace("{{anomalies_json}}", anomalies_json)
        .replace("{{max_hypotheses}}", str(max_hypotheses))
        .replace(
            "{{family_saturation}}",
            family_saturation_block or "(no prior family history)",
        )
    )
    system = (
        "You generate structured, testable quantitative research hypotheses. "
        "Prompt version: hypothesis_v1."
    )
    return system, body


def _dominant_types(types: list[AnomalyType]) -> set[AnomalyType]:
    return set(types)


def _fallback_from_types(
    symbol: str,
    types: list[AnomalyType],
    *,
    severity: float,
    anomaly_ids: list[UUID],
    description: str,
    opportunity_id: UUID | None = None,
    research_question: str | None = None,
) -> Hypothesis:
    """Deterministic mapping from dominant anomaly types."""
    type_set = _dominant_types(types)
    has_large_move = AnomalyType.LARGE_PRICE_MOVE in type_set
    has_vol = AnomalyType.VOLATILITY_SPIKE in type_set
    has_high_vol = bool(type_set & _VOLUME_HIGH_TYPES)
    has_low_vol = bool(type_set & _VOLUME_LOW_TYPES)

    # Mixed large move + vol → mean reversion
    if has_large_move and has_vol:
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
            f"Assets such as {symbol} with a large 1-day price move accompanied by a "
            "volatility spike may mean-revert over the following 5 trading days relative to SPY."
        )
        title = f"Post-shock mean reversion — {symbol}"
        question = research_question or (
            f"Does {symbol} mean-revert after large price moves with elevated volatility?"
        )
    elif has_low_vol:
        # LOW_VOLUME → mean reversion style
        htype = HypothesisType.MEAN_REVERSION
        conditions = [
            SignalCondition(
                feature=FeatureName.VOLUME_ZSCORE_30D,
                operator=ConditionOperator.LT,
                value=-2.0,
            ),
            SignalCondition(
                feature=FeatureName.ABS_RETURN_1D,
                operator=ConditionOperator.GT,
                value=0.02,
            ),
        ]
        statement = (
            f"Assets such as {symbol} with unusually low trading volume and a non-trivial "
            "absolute 1-day move may mean-revert over the following 5 trading days relative to SPY."
        )
        title = f"Low-volume mean reversion — {symbol}"
        question = research_question or (
            f"Does unusually low volume in {symbol} precede short-term mean reversion?"
        )
    elif has_high_vol:
        # HIGH_VOLUME like old ABNORMAL_VOLUME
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
            f"Assets such as {symbol} with trading volume greater than two standard "
            "deviations above their 30-day average and positive 5-day momentum may experience "
            "positive excess returns versus SPY over the following 10 trading days."
        )
        title = f"Volume-confirmed momentum — {symbol}"
        question = research_question or (
            f"Does unusually high volume confirm short-term momentum in {symbol}?"
        )
    elif type_set & _MOMENTUM_TYPES:
        htype = HypothesisType.MOMENTUM
        conditions = [
            SignalCondition(
                feature=FeatureName.RETURN_5D,
                operator=ConditionOperator.GT,
                value=0.05,
            ),
        ]
        statement = (
            f"Assets such as {symbol} with 5-day returns above 5% may continue to "
            "exhibit positive excess returns versus SPY over the next 10 trading days."
        )
        title = f"Short-term momentum continuation — {symbol}"
        question = research_question or (
            f"Does short-term momentum in {symbol} continue over the next 10 sessions?"
        )
    else:
        # VOLATILITY_SPIKE (and residual) → mean reversion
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
            f"Assets such as {symbol} experiencing a volatility spike with a large "
            "1-day absolute move may mean-revert over the following 5 trading days relative to SPY."
        )
        title = f"Post-spike mean reversion — {symbol}"
        question = research_question or (
            f"Does {symbol} mean-revert after volatility spikes?"
        )

    return Hypothesis(
        title=title,
        hypothesis_statement=statement,
        rationale=description,
        hypothesis_type=htype,
        asset_universe=[symbol],
        signal_conditions=conditions,
        expected_behavior="Positive excess return vs SPY over holding period (research hypothesis only).",
        holding_period=10 if htype != HypothesisType.MEAN_REVERSION else 5,
        benchmark="SPY",
        confidence=min(0.85, max(0.4, severity)),
        source_anomalies=anomaly_ids,
        source_opportunity_id=opportunity_id,
        research_question=question,
    )


def _fallback_hypothesis(anomaly: MarketAnomaly) -> Hypothesis:
    """Deterministic mapping when LLM is unavailable (single anomaly)."""
    return _fallback_from_types(
        anomaly.symbol,
        [anomaly.anomaly_type],
        severity=anomaly.severity,
        anomaly_ids=[anomaly.anomaly_id],
        description=f"Derived from {anomaly.anomaly_type.value}: {anomaly.description}",
    )


def _fallback_from_opportunity(opp: ResearchOpportunity) -> Hypothesis:
    """Prefer generating one hypothesis per top opportunity."""
    severity = opp.opportunity_score / 100.0
    return _fallback_from_types(
        opp.symbol,
        list(opp.source_anomaly_types),
        severity=severity,
        anomaly_ids=list(opp.anomaly_ids),
        description=f"Derived from opportunity: {opp.summary}",
        opportunity_id=opp.opportunity_id,
        research_question=(
            f"What research hypothesis best explains the combined signals in {opp.symbol}?"
        ),
    )


class HypothesisGenerationAgent:
    """Convert anomalies/opportunities into structured, testable hypotheses."""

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

        # Soft novelty re-rank when opportunity scores are near-ties.
        opportunities = list(request.opportunities)
        sat = request.family_saturation or {}
        if opportunities and sat:
            from app.services.family_saturation import novelty_adjusted_score

            def _opp_family(opp: ResearchOpportunity) -> str:
                # Mirror deterministic fallback mapping for ranking purposes only.
                probe = _fallback_from_opportunity(opp)
                return probe.hypothesis_type.value

            peer_scores = [o.opportunity_score for o in opportunities]
            opportunities = sorted(
                opportunities,
                key=lambda o: (
                    -novelty_adjusted_score(
                        o.opportunity_score,
                        _opp_family(o),
                        sat,
                        peer_scores=peer_scores,
                    ),
                    -o.opportunity_score,
                    o.symbol,
                ),
            )
            # Expose novelty metadata on score_components for transparency.
            for o in opportunities:
                fam = _opp_family(o)
                adj = novelty_adjusted_score(
                    o.opportunity_score, fam, sat, peer_scores=peer_scores
                )
                comps = dict(o.score_components or {})
                comps["research_novelty_adjusted"] = float(adj)
                comps["hypothesis_family_saturation"] = float(
                    sat.get(fam, {}).get("priorExperimentCount") or 0
                )
                o.score_components = comps
        else:
            opportunities = sorted(
                opportunities,
                key=lambda o: o.opportunity_score,
                reverse=True,
            )

        hypotheses: list[Hypothesis] = []
        used_llm = False

        # Prefer opportunities as primary signal grouping
        if opportunities:
            top_opps = opportunities[: request.max_hypotheses]
            llm_payload = top_opps
            llm_mode = "opportunities"
        else:
            top_opps = []
            llm_payload = anomalies[: max(request.max_hypotheses * 2, request.max_hypotheses)]
            llm_mode = "anomalies"

        if not force_fallback and llm_available() and llm_payload:
            try:
                import json

                payload_json = json.dumps(
                    [x.model_dump(mode="json") for x in llm_payload],
                    indent=2,
                )
                from app.services.family_saturation import saturation_prompt_block

                sat_block = saturation_prompt_block(request.family_saturation or {})
                system, user = _load_prompt(
                    payload_json,
                    request.max_hypotheses,
                    family_saturation_block=sat_block,
                )
                batch = structured_invoke(HypothesisBatch, system, user)
                hypotheses = batch.hypotheses[: request.max_hypotheses]
                for i, h in enumerate(hypotheses):
                    if llm_mode == "opportunities" and i < len(top_opps):
                        opp = top_opps[i]
                        if not h.source_anomalies:
                            h.source_anomalies = list(opp.anomaly_ids)
                        if h.source_opportunity_id is None:
                            h.source_opportunity_id = opp.opportunity_id
                        if not h.research_question:
                            h.research_question = (
                                f"What follows the combined signals observed in {opp.symbol}?"
                            )
                    elif not h.source_anomalies and i < len(anomalies):
                        h.source_anomalies = [anomalies[i].anomaly_id]
                used_llm = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("hypothesis_llm_failed_falling_back", error=str(exc))
                hypotheses = []

        used_generator = False
        if not hypotheses:
            try:
                from app.services.idea_generator import generate_novel_hypotheses

                hypotheses = await generate_novel_hypotheses(
                    session,
                    opportunities=opportunities,
                    anomalies=anomalies,
                    max_hypotheses=request.max_hypotheses,
                )
                used_generator = bool(hypotheses)
            except Exception as exc:  # noqa: BLE001
                logger.warning("idea_generator_failed_using_templates", error=str(exc))
                hypotheses = []

        if not hypotheses:
            if top_opps:
                for opp in top_opps[: request.max_hypotheses]:
                    hypotheses.append(_fallback_from_opportunity(opp))
            else:
                top = anomalies[: request.max_hypotheses]
                for anomaly in top:
                    hypotheses.append(_fallback_hypothesis(anomaly))

        batch = HypothesisBatch(hypotheses=hypotheses)
        logger.info(
            "hypotheses_generated",
            count=len(batch.hypotheses),
            used_llm=used_llm,
            used_idea_generator=used_generator,
            from_opportunities=bool(top_opps),
        )

        if persist and research_run_id is not None:
            await self._persist(session, research_run_id, batch.hypotheses)

        return batch

    async def regenerate(
        self,
        session: AsyncSession,
        *,
        opportunity: ResearchOpportunity | None = None,
        anomaly: MarketAnomaly | None = None,
        feedback: str,
        previous: Hypothesis,
        research_run_id: UUID | None = None,
        persist: bool = True,
    ) -> Hypothesis:
        """
        Rebuild a hypothesis after consistency validation failure.

        Uses deterministic fallback informed by source signals and feedback.
        Preserves lineage: parent=previous, root from previous, generation+1.
        """
        if opportunity is not None:
            rebuilt = _fallback_from_opportunity(opportunity)
        elif anomaly is not None:
            rebuilt = _fallback_hypothesis(anomaly)
        else:
            # Last resort: keep structure but drop contradictory RETURN_5D GT positive
            rebuilt = previous.model_copy(deep=True)

        # Apply feedback-driven corrections for common contradictions
        rebuilt = _apply_feedback_corrections(rebuilt, opportunity, anomaly, feedback)

        from uuid import uuid4

        child = rebuilt.model_copy(
            update={
                "hypothesis_id": uuid4(),
                "parent_hypothesis_id": previous.hypothesis_id,
                "root_hypothesis_id": previous.root_hypothesis_id or previous.hypothesis_id,
                "research_generation": int(previous.research_generation or 0) + 1,
                "source_anomalies": list(previous.source_anomalies) or list(rebuilt.source_anomalies),
                "source_opportunity_id": previous.source_opportunity_id or rebuilt.source_opportunity_id,
                "rationale": (
                    f"{rebuilt.rationale} Regenerated after validation feedback: {feedback}"
                )[:2000],
            }
        )

        logger.info(
            "hypothesis_regenerated",
            parent_id=str(previous.hypothesis_id),
            child_id=str(child.hypothesis_id),
            generation=child.research_generation,
            feedback=feedback[:200],
        )

        if persist and research_run_id is not None:
            await self._persist(session, research_run_id, [child])

        return child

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
                    pipeline_outcome="GENERATED",
                    opportunity_id=h.source_opportunity_id,
                    parent_hypothesis_id=h.parent_hypothesis_id,
                    root_hypothesis_id=h.root_hypothesis_id or h.hypothesis_id,
                    research_generation=h.research_generation or 0,
                )
            )
        await session.flush()


def _apply_feedback_corrections(
    hypothesis: Hypothesis,
    opportunity: ResearchOpportunity | None,
    anomaly: MarketAnomaly | None,
    feedback: str,
) -> Hypothesis:
    """Nudge regenerated conditions toward consistency with source metrics/types."""
    from app.services.hypothesis_validation import (
        _collect_metrics,
        _source_anomaly_types,
    )

    anomalies = [anomaly] if anomaly is not None else None
    metrics = _collect_metrics(opportunity, anomalies)
    types = _source_anomaly_types(opportunity, anomalies)
    return_5d = metrics.get("return_5d")
    return_1d = metrics.get("return_1d")

    conditions: list[SignalCondition] = []
    for cond in hypothesis.signal_conditions:
        if (
            cond.feature == FeatureName.RETURN_5D
            and return_5d is not None
            and return_5d < 0
            and cond.operator in (ConditionOperator.GT, ConditionOperator.GTE)
            and cond.value >= 0
        ):
            conditions.append(
                SignalCondition(
                    feature=FeatureName.RETURN_5D,
                    operator=ConditionOperator.LT,
                    value=0.0,
                )
            )
            continue
        if (
            cond.feature == FeatureName.RETURN_1D
            and return_1d is not None
            and return_1d < 0
            and cond.operator in (ConditionOperator.GT, ConditionOperator.GTE)
            and cond.value >= 0
        ):
            conditions.append(
                SignalCondition(
                    feature=FeatureName.ABS_RETURN_1D,
                    operator=ConditionOperator.GT,
                    value=0.03,
                )
            )
            continue
        if cond.feature == FeatureName.VOLUME_ZSCORE_30D:
            if types & {AnomalyType.UNUSUALLY_LOW_VOLUME}:
                conditions.append(
                    SignalCondition(
                        feature=FeatureName.VOLUME_ZSCORE_30D,
                        operator=ConditionOperator.LT,
                        value=-2.0,
                    )
                )
                continue
            if types & {
                AnomalyType.UNUSUALLY_HIGH_VOLUME,
                AnomalyType.ABNORMAL_VOLUME,
            }:
                conditions.append(
                    SignalCondition(
                        feature=FeatureName.VOLUME_ZSCORE_30D,
                        operator=ConditionOperator.GT,
                        value=2.0,
                    )
                )
                continue
        conditions.append(cond)

    if not conditions:
        conditions = list(hypothesis.signal_conditions)

    holding = min(max(hypothesis.holding_period, 1), 60)
    updated = hypothesis.model_copy(
        update={
            "signal_conditions": conditions,
            "holding_period": holding,
            "hypothesis_statement": (
                f"{hypothesis.hypothesis_statement} "
                f"[Adjusted for consistency: {feedback[:180]}]"
            )[:2000],
        }
    )
    return updated
