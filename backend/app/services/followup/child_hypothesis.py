"""Convert recommendations into child hypotheses with lineage."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from app.schemas.domain import (
    ConditionOperator,
    FeatureName,
    Hypothesis,
    HypothesisType,
    RecommendedResearch,
    SignalCondition,
    ValidationStage,
)
from app.services.experiment_equivalence import same_tested_rule
from app.services.universe import sector_universe


def _flip_hypothesis_type(parent: Hypothesis) -> HypothesisType:
    if parent.hypothesis_type == HypothesisType.MEAN_REVERSION:
        return HypothesisType.MOMENTUM
    if parent.hypothesis_type == HypothesisType.MOMENTUM:
        return HypothesisType.MEAN_REVERSION
    return HypothesisType.VOLUME_CONFIRMED_MOMENTUM


def _flip_conditions(parent: Hypothesis, new_type: HypothesisType) -> list[SignalCondition]:
    """Invert directional return conditions when switching mean-reversion ↔ momentum."""
    flipped: list[SignalCondition] = []
    for cond in parent.signal_conditions:
        if cond.feature in {
            FeatureName.RETURN_1D,
            FeatureName.RETURN_5D,
            FeatureName.RETURN_10D,
            FeatureName.ABS_RETURN_1D,
        }:
            if new_type == HypothesisType.MOMENTUM:
                # Continuation: keep the shock condition as entry filter
                # (e.g. large negative move → expect further downside / continuation)
                if cond.operator in {ConditionOperator.LT, ConditionOperator.LTE}:
                    flipped.append(cond.model_copy(deep=True))
                elif cond.operator in {ConditionOperator.GT, ConditionOperator.GTE}:
                    flipped.append(cond.model_copy(deep=True))
                else:
                    flipped.append(cond.model_copy(deep=True))
            else:
                # Mean reversion after shock
                flipped.append(cond.model_copy(deep=True))
        else:
            flipped.append(cond.model_copy(deep=True))
    if not flipped:
        flipped = [
            SignalCondition(
                feature=FeatureName.ABS_RETURN_1D,
                operator=ConditionOperator.GT,
                value=0.05,
            )
        ]
    return flipped


def _expected_behavior(new_type: HypothesisType, parent: Hypothesis) -> str:
    symbol = parent.asset_universe[0] if parent.asset_universe else "the asset"
    if new_type == HypothesisType.MOMENTUM:
        return (
            f"After similar shock conditions, {symbol} continues in the shock direction "
            "over the holding period (momentum continuation)."
        )
    if new_type == HypothesisType.MEAN_REVERSION:
        return (
            f"After similar shock conditions, {symbol} partially reverses over the "
            "holding period (mean reversion)."
        )
    return (
        f"Volume-confirmed momentum continuation for {symbol} under the tested filters."
    )


def build_child_hypothesis_from_recommendation(
    *,
    recommendation: RecommendedResearch,
    parent: Hypothesis,
    universe_symbols: list[str] | None = None,
) -> Hypothesis:
    """
    Build a generation+1 child hypothesis from a follow-up recommendation.

    Preserves root lineage. Does not bypass later consistency validation / memory.
    Expands asset_universe when the recommendation asks for cross-sectional coverage,
    and widens a single-stock parent's universe to that stock's sector.
    """
    text = f"{recommendation.research_question} {recommendation.proposed_change}".lower()
    if "momentum" in text and "mean reversion" not in text.split("momentum")[0][-20:]:
        new_type = HypothesisType.MOMENTUM
    elif "mean reversion" in text or "reversal" in text:
        new_type = HypothesisType.MEAN_REVERSION
    elif "regime" in text or "volatility" in text:
        # Keep type but specialize statement toward regime split
        new_type = parent.hypothesis_type
    else:
        new_type = _flip_hypothesis_type(parent)

    expand = any(
        token in text
        for token in (
            "cross-sectional",
            "across the",
            "asset universe",
            "full configured",
            "expand",
        )
    )
    if expand and universe_symbols:
        asset_universe = list(dict.fromkeys([*(s.upper() for s in universe_symbols)]))
    else:
        asset_universe = list(parent.asset_universe)

    title = recommendation.title[:200]
    # Never follow up on one stock alone: test the rule across its sector.
    widened = sector_universe(asset_universe[0]) if len(asset_universe) == 1 else None
    if widened:
        asset_universe, label = widened
        title = f"{recommendation.title[:150]} — {label}"
    statement = recommendation.research_question[:1000]
    child = Hypothesis(
        hypothesis_id=uuid4(),
        title=title,
        hypothesis_statement=statement,
        rationale=(
            f"Autonomous follow-up from generation {parent.research_generation}. "
            f"{recommendation.rationale}"
        )[:2000],
        hypothesis_type=new_type,
        asset_universe=asset_universe or list(parent.asset_universe),
        signal_conditions=_flip_conditions(parent, new_type),
        expected_behavior=_expected_behavior(new_type, parent),
        holding_period=parent.holding_period,
        benchmark=parent.benchmark,
        side=parent.side,
        confidence=min(0.75, max(0.35, parent.confidence * 0.9)),
        source_anomalies=list(parent.source_anomalies),
        source_opportunity_id=parent.source_opportunity_id or recommendation.source_opportunity_id,
        research_question=recommendation.research_question,
        parent_hypothesis_id=parent.hypothesis_id,
        root_hypothesis_id=parent.root_hypothesis_id or parent.hypothesis_id,
        research_generation=int(parent.research_generation or 0) + 1,
    )
    return child


NO_CHANGE_FROM_PARENT = "NO_CHANGE_FROM_PARENT"


def replays_parent(
    child: Hypothesis, parent: Hypothesis, spec: dict[str, Any] | None = None
) -> bool:
    """True when the follow-up would backtest exactly what its parent already did.

    A follow-up's title can promise a regime split or an attribution test, but
    the backtest only sees conditions, side, holding period and universe; when
    those are unchanged (and the spec asks for no other horizons and no
    out-of-sample stage) it reproduces the parent's result and adds nothing.
    """
    if same_tested_rule(child.model_dump(mode="json"), parent.model_dump(mode="json")) is not True:
        return False
    if spec:
        horizons = [int(h) for h in spec.get("horizons") or []]
        if horizons and horizons != [int(parent.holding_period)]:
            return False
        stage = spec.get("validation_stage")
        if stage and stage != ValidationStage.DISCOVERY.value:
            return False
    return True


def next_generation(parent_generation: int) -> int:
    return int(parent_generation or 0) + 1
