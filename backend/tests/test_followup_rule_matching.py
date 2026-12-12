"""Follow-ups and retests are matched on the rule they test, not on their wording.

Regression tests for the Dec 10 run: generic follow-up statements made
unrelated follow-ups look identical (similarity 1.0), so one reused another
stock's result; "attribution" follow-ups re-ran their parent's rule unchanged;
and one rule was retested under several titles.
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest

from app.agents.memory.agent import ResearchMemoryAgent, bag_of_words_embedding
from app.db.models import EvaluationRecord, HypothesisRecord, ResearchRun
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
    ValidationStage,
)
from app.services import autopilot
from app.services import experiment_equivalence as eq
from app.services.experiment_equivalence import same_tested_rule
from app.services.followup.child_hypothesis import (
    build_child_hypothesis_from_recommendation,
    replays_parent,
)
from app.services.methodology import METHODOLOGY_VERSION
from tests.test_autonomous_followup import _rec
from tests.test_autopilot import _add, _run, _session
from tests.test_memory import _seed_hypothesis, db_session  # noqa: F401

SECTOR_LEADER = [
    SignalCondition(feature=FeatureName.SECTOR_REL_RETURN_20D, operator=ConditionOperator.GT, value=0.05)
]
GENERIC = "What additional test would resolve uncertainty in VALIDATION?"


def _hyp(universe: list[str], statement: str = GENERIC, **kw) -> Hypothesis:
    base = dict(
        hypothesis_id=uuid4(),
        title="Regime attribution",
        hypothesis_statement=statement,
        rationale="test",
        hypothesis_type=HypothesisType.MOMENTUM,
        asset_universe=universe,
        signal_conditions=SECTOR_LEADER,
        expected_behavior="continuation",
        holding_period=20,
        confidence=0.6,
    )
    base.update(kw)
    return Hypothesis(**base)


# --- the tested rule ---------------------------------------------------------


def test_tested_rule_ignores_wording_but_not_universe_side_or_holding():
    a = _hyp(["AAPL", "MSFT"], title="Sector leader").model_dump(mode="json")
    b = _hyp(["MSFT", "AAPL"], statement="Completely different words").model_dump(mode="json")
    assert same_tested_rule(a, b) is True
    assert same_tested_rule(a, _hyp(["AAPL"]).model_dump(mode="json")) is False
    assert same_tested_rule(a, _hyp(["AAPL", "MSFT"], side="SHORT").model_dump(mode="json")) is False
    assert same_tested_rule(a, _hyp(["AAPL", "MSFT"], holding_period=40).model_dump(mode="json")) is False
    assert eq.tested_rule({"title": "no conditions"}) is None
    assert same_tested_rule(a, {"title": "no conditions"}) is None


# --- follow-ups that change nothing are skipped --------------------------------


def test_follow_up_that_reruns_its_parent_is_detected():
    parent = _hyp(["AAPL", "MSFT", "NVDA"], hypothesis_type=HypothesisType.MOMENTUM)
    rec = _rec(
        title="Regime attribution for NVDA momentum",
        research_question=GENERIC,
        proposed_change="Split results by market regime",
    )
    child = build_child_hypothesis_from_recommendation(recommendation=rec, parent=parent)
    assert child.title != parent.title
    assert replays_parent(child, parent) is True
    assert replays_parent(child, parent, {"horizons": [20], "validation_stage": "DISCOVERY"}) is True


def test_follow_up_that_changes_the_experiment_still_runs():
    parent = _hyp(["AAPL", "MSFT", "NVDA"])
    same = parent.model_copy(update={"hypothesis_id": uuid4()})
    wider = same.model_copy(update={"asset_universe": ["AAPL", "MSFT", "NVDA", "AMD"]})
    assert replays_parent(wider, parent) is False
    assert replays_parent(same, parent, {"horizons": [1, 3, 5, 10]}) is False
    oos = {"validation_stage": ValidationStage.OUT_OF_SAMPLE.value}
    assert replays_parent(same, parent, oos) is False


# --- memory: identical wording, different rule ---------------------------------


async def _memory_decision(session, prior: Hypothesis, candidate: Hypothesis):
    run = ResearchRun(
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.HYPOTHESES_GENERATED.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
    )
    session.add(run)
    await session.flush()
    await _seed_hypothesis(session, run, prior, bag_of_words_embedding(GENERIC))
    session.add(
        EvaluationRecord(
            hypothesis_id=prior.hypothesis_id,
            status="NEEDS_MORE_RESEARCH",
            validation_score=55,
            payload={"risk_flags": ["WEAK_SAMPLE_SIZE"], "weaknesses": []},
        )
    )
    session.add(
        HypothesisRecord(
            id=candidate.hypothesis_id,
            research_run_id=run.id,
            title=candidate.title,
            status="GENERATED",
            confidence=candidate.confidence,
            payload=candidate.model_dump(mode="json"),
        )
    )
    await session.flush()
    return await ResearchMemoryAgent().run(
        session, SimilarityQuery(hypothesis=candidate), persist_embedding=True, force_fallback=True
    )


@pytest.mark.asyncio
async def test_same_words_different_rule_is_tested_not_reused(db_session):  # noqa: F811
    nvda = _hyp(["NVDA"], title="Regime attribution for NVDA momentum")
    chtr = _hyp(["CHTR", "META", "GOOGL"], title="Regime attribution for CHTR momentum")
    decision = await _memory_decision(db_session, nvda, chtr)
    assert decision.action not in {MemoryAction.FOLLOW_UP, MemoryAction.DUPLICATE_REJECT}
    assert decision.previous_metrics in ({}, None)  # no borrowed result


@pytest.mark.asyncio
async def test_same_words_same_rule_is_still_a_near_duplicate(db_session):  # noqa: F811
    prior = _hyp(["NVDA"])
    twin = _hyp(["NVDA"])
    decision = await _memory_decision(db_session, prior, twin)
    assert decision.action == MemoryAction.FOLLOW_UP


# --- retests ---------------------------------------------------------------------


def test_retest_picks_one_rule_once_whatever_its_titles():
    old = METHODOLOGY_VERSION - 1
    shock = {
        "signal_conditions": [{"feature": "ABS_RETURN_1D", "operator": "GT", "value": 0.03}],
        "holding_period": 20,
        "asset_universe": ["NVDA"],
    }
    other = {**shock, "asset_universe": ["AMD"]}

    async def go():
        engine, s = await _session()
        run = _run()
        s.add(run)
        await s.flush()
        a = await _add(s, run, "Post-shock mean reversion — NVDA", "NEEDS_MORE_RESEARCH", old,
                       p=0.01, payload=shock)
        await _add(s, run, "Regime attribution for NVDA mean reversion", "NEEDS_MORE_RESEARCH",
                   old, p=0.02, payload=shock)
        amd = await _add(s, run, "Post-shock mean reversion — AMD", "NEEDS_MORE_RESEARCH", old,
                         p=0.03, payload=other)
        first = {c["hypothesis"].id for c in await autopilot.select_stale_for_retest(s, limit=5)}
        # Once the rule is retested under the current methodology, its other
        # titles are not picked on later nights either.
        await _add(s, run, "Re-test: post-shock NVDA", "NEEDS_MORE_RESEARCH", METHODOLOGY_VERSION,
                   payload={**shock, "research_type": "RETEST", "retest_of": str(a.id)}, parent=a.id)
        later = {c["hypothesis"].id for c in await autopilot.select_stale_for_retest(s, limit=5)}
        await engine.dispose()
        return first, later, a.id, amd.id

    first, later, nvda_id, amd_id = asyncio.run(go())
    assert first == {nvda_id, amd_id}
    assert later == {amd_id}


def test_retest_skips_rule_already_tested_fresh_under_current_method():
    """Dec 11: a stale cross-sectional rule was re-tested although the same
    rule had already been backtested as a new idea under the current method."""
    old = METHODOLOGY_VERSION - 1
    rule = {
        "signal_conditions": [{"feature": "VOLUME_ZSCORE_30D", "operator": "GT", "value": 2.0}],
        "holding_period": 10,
        "asset_universe": ["AKAM", "NVDA", "AMD"],
    }

    async def go():
        engine, s = await _session()
        run = _run()
        s.add(run)
        await s.flush()
        stale = await _add(s, run, "Cross-sectional expansion of AKAM-derived rule",
                           "NEEDS_MORE_RESEARCH", old, p=0.01, payload=rule)
        before = {c["hypothesis"].id for c in await autopilot.select_stale_for_retest(s, limit=5)}
        # Same rule, new title, no parent, no retest_of: a fresh idea.
        await _add(s, run, "Volume-confirmed momentum across semis", "REJECTED",
                   METHODOLOGY_VERSION, payload={**rule, "asset_universe": ["NVDA", "AMD", "AKAM"]})
        after = {c["hypothesis"].id for c in await autopilot.select_stale_for_retest(s, limit=5)}
        await engine.dispose()
        return before, after, stale.id

    before, after, stale_id = asyncio.run(go())
    assert before == {stale_id}
    assert after == set()
