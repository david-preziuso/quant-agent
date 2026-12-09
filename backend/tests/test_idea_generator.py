"""Memory-aware deterministic idea generator."""

from __future__ import annotations

import numpy as np

from app.schemas.domain import (
    AnomalyType,
    ConditionOperator,
    FeatureName,
    OpportunityPriority,
    ResearchOpportunity,
)
from app.services.hypothesis_validation import validate_hypothesis_consistency
from app.services.idea_generator import (
    MAX_MARKET_WIDE_PER_BATCH,
    Seed,
    build_candidates,
    select_novel,
)

SECTORS = {
    **{f"T{i}": "Information Technology" for i in range(8)},
    **{f"H{i}": "Health Care" for i in range(8)},
    "NVDA": "Information Technology",
    "JNJ": "Health Care",
}


def _opp(symbol, metrics, types, score=70):
    return ResearchOpportunity(
        symbol=symbol,
        opportunity_score=score,
        priority=OpportunityPriority.MEDIUM,
        summary="test",
        supporting_metrics=metrics,
        source_anomaly_types=types,
    )


def _empty():
    return np.zeros((0, 0))


def test_candidates_never_contradict_the_signal():
    opp = _opp(
        "NVDA",
        {"return_1d": -0.06, "return_5d": -0.09, "volume_zscore_30d": 3.0},
        [AnomalyType.LARGE_PRICE_MOVE, AnomalyType.UNUSUALLY_HIGH_VOLUME],
    )
    cands = build_candidates(Seed.from_opportunity(opp), SECTORS)
    assert len(cands) > 50
    for c in cands:
        ok, why = validate_hypothesis_consistency(c.hypothesis, opportunity=opp)
        assert ok, why
        for cond in c.hypothesis.signal_conditions:
            # A falling stock never gets a "returns above a positive threshold" rule.
            if cond.feature in {FeatureName.RETURN_1D, FeatureName.RETURN_5D}:
                assert cond.operator == ConditionOperator.LT
        assert "NVDA" == c.hypothesis.asset_universe[0]


def test_scopes_are_sector_and_market_not_the_stock_alone():
    opp = _opp("JNJ", {"return_5d": -0.06}, [AnomalyType.LARGE_PRICE_MOVE])
    scopes = {
        (c.scope, len(c.universe))
        for c in build_candidates(Seed.from_opportunity(opp), SECTORS)
    }
    assert scopes == {("sector", 9), ("market", len(SECTORS))}


def test_stock_without_sector_data_falls_back_to_single():
    opp = _opp("ZZZ", {"return_5d": -0.06}, [AnomalyType.LARGE_PRICE_MOVE])
    cands = build_candidates(Seed.from_opportunity(opp), {"ZZZ": "Utilities"})
    assert cands and {(c.scope, len(c.universe)) for c in cands} == {("single", 1)}


def test_batch_is_diverse_and_caps_market_wide():
    seeds = [
        Seed.from_opportunity(_opp(s, {"return_5d": 0.07}, [AnomalyType.MOMENTUM]))
        for s in ("T1", "T2", "T3", "H1", "H2")
    ]
    chosen = select_novel(seeds, SECTORS, _empty(), 5)
    assert len(chosen) == 5
    assert len({(c.family.key, c.scope) for c in chosen}) == 5
    assert sum(c.scope == "market" for c in chosen) <= MAX_MARKET_WIDE_PER_BATCH
    assert len({c.hypothesis.hypothesis_statement for c in chosen}) == 5


def test_memory_steers_away_from_tested_ideas():
    seed = Seed.from_opportunity(_opp("T1", {"return_5d": 0.07}, [AnomalyType.MOMENTUM]))
    first = select_novel([seed], SECTORS, _empty(), 1)[0]
    memory = first.vector[None, :]
    second = select_novel([seed], SECTORS, memory, 1)[0]
    assert second.hypothesis.hypothesis_statement != first.hypothesis.hypothesis_statement
    assert second.novelty > 1.0 - 0.92  # below memory's duplicate threshold


def test_deterministic():
    seed = Seed.from_opportunity(_opp("H3", {"return_1d": -0.04}, [AnomalyType.VOLATILITY_SPIKE]))
    a = select_novel([seed], SECTORS, _empty(), 1)[0].hypothesis.hypothesis_statement
    b = select_novel([seed], SECTORS, _empty(), 1)[0].hypothesis.hypothesis_statement
    assert a == b


def test_only_slow_holds_by_default_and_slow_families_are_offered():
    opp = _opp(
        "NVDA",
        {"return_1d": 0.03, "return_5d": 0.06, "volume_zscore_30d": 2.5},
        [AnomalyType.MOMENTUM, AnomalyType.UNUSUALLY_HIGH_VOLUME],
    )
    seed = Seed.from_opportunity(opp)
    cands = build_candidates(seed, SECTORS)
    assert cands and all(c.horizon >= 20 for c in cands)
    families = {c.family.key for c in cands}
    assert {"momentum_12_1", "momentum_near_high", "low_volatility", "low_vol_momentum"} <= families
    # Fast families come back when the minimum is lowered.
    fast = {c.family.key for c in build_candidates(seed, SECTORS, min_hold=1)}
    assert "short_term_continuation" in fast and "short_term_continuation" not in families
