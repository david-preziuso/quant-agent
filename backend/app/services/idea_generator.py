"""Deterministic, memory-aware hypothesis generator (no LLM required).

The old fallback mapped each anomaly type to one fixed template, so every run
produced the same handful of ideas and Research Memory rejected them as
duplicates. This generator instead:

1. Builds a grid of candidate rules from several *families* (dip buying,
   capitulation, trend following, volume breakouts...), each with a few
   thresholds and holding periods, tested over the triggering stock's GICS
   sector or the whole S&P 500. The triggering stock picks the rule; it is
   not tested on its own (one stock gives too few independent events, so
   single-stock results are mostly chance). A stock with no sector data falls
   back to a single-stock test.
2. Drops candidates that contradict what the stock is actually doing (a
   "buy the dip" rule for a stock that just rallied) or that fail the
   standard consistency validation.
3. Scores every survivor for *novelty* against Research Memory using the same
   embedding memory uses, plus relevance to the triggering signals, and picks
   the best — so the system explores untested ideas first instead of
   resubmitting what it has already tried.

Rules are signed (e.g. "5-day return below -8%"), so the backtested
direction always matches the idea's story; SHORT families say so explicitly.

Only holds of at least ``settings.idea_min_holding_days`` (default 20) are
proposed: the program has moved from short-hold price rules to slower
signals (momentum, 52-week highs, low volatility) held 20-60 days.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from itertools import product
from uuid import UUID

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.universe import MIN_SECTOR_SIZE, sector_universe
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

GT, LT = ConditionOperator.GT, ConditionOperator.LT
_HIGH_VOL = {AnomalyType.UNUSUALLY_HIGH_VOLUME, AnomalyType.ABNORMAL_VOLUME}
_LOW_VOL = {AnomalyType.UNUSUALLY_LOW_VOLUME}
_SHOCK = {AnomalyType.LARGE_PRICE_MOVE, AnomalyType.VOLATILITY_SPIKE}
_MOM = {AnomalyType.MOMENTUM, AnomalyType.LARGE_PRICE_MOVE}

# Weights in the final score.
NOVELTY_WEIGHT = 0.65
RELEVANCE_WEIGHT = 0.35
# At most this many whole-market (500-stock) experiments per batch: they are
# the slowest to backtest (about a minute each).
MAX_MARKET_WIDE_PER_BATCH = 2

# Feature -> key in anomaly/opportunity supporting_metrics.
_METRIC_KEY = {
    FeatureName.RETURN_1D: "return_1d",
    FeatureName.RETURN_5D: "return_5d",
    FeatureName.VOLATILITY_20D: "volatility_20d",
    FeatureName.VOLUME_ZSCORE_30D: "volume_zscore_30d",
}

_FEATURE_TEXT = {
    FeatureName.RETURN_1D: "1-day return",
    FeatureName.RETURN_5D: "5-day return",
    FeatureName.RETURN_20D: "20-day return",
    FeatureName.VOLATILITY_20D: "20-day annualised volatility",
    FeatureName.VOLUME_ZSCORE_30D: "volume z-score vs 30-day average",
    FeatureName.PRICE_VS_SMA_20: "distance from 20-day moving average",
    FeatureName.DIST_52W_HIGH: "distance from 52-week high",
    FeatureName.GAP_OPEN: "overnight gap at the open",
    FeatureName.SECTOR_REL_RETURN_20D: "20-day return relative to its sector",
    FeatureName.MOMENTUM_12_1: "12-1 month return",
}
_PCT_FEATURES = {
    FeatureName.RETURN_1D,
    FeatureName.RETURN_5D,
    FeatureName.RETURN_20D,
    FeatureName.VOLATILITY_20D,
    FeatureName.PRICE_VS_SMA_20,
    FeatureName.DIST_52W_HIGH,
    FeatureName.GAP_OPEN,
    FeatureName.SECTOR_REL_RETURN_20D,
    FeatureName.MOMENTUM_12_1,
}


@dataclass(frozen=True)
class Family:
    key: str
    label: str
    story: str
    htype: HypothesisType
    # Each condition: (feature, operator, candidate thresholds)
    conditions: tuple[tuple[FeatureName, ConditionOperator, tuple[float, ...]], ...]
    horizons: tuple[int, ...]
    # Anomaly types this family is a natural reading of.
    affinity: frozenset[AnomalyType]
    # Where the rule can be tested (cross-sectional features need peers).
    scopes: tuple[str, ...] = ("single", "sector", "market")
    # SHORT ideas are graded as short stock / long SPY.
    side: str = "LONG"


FAMILIES: tuple[Family, ...] = (
    Family(
        "oversold_reversal", "Oversold reversal",
        "sharp multi-day losses overshoot and partially reverse",
        HypothesisType.MEAN_REVERSION,
        ((FeatureName.RETURN_5D, LT, (-0.05, -0.08, -0.12)),),
        (3, 5, 10), frozenset(_SHOCK),
    ),
    Family(
        "one_day_drop_reversal", "One-day drop reversal",
        "single-day selloffs are partly liquidity-driven and bounce",
        HypothesisType.MEAN_REVERSION,
        ((FeatureName.RETURN_1D, LT, (-0.03, -0.05, -0.07)),),
        (2, 5, 10), frozenset(_SHOCK),
    ),
    Family(
        "high_vol_selloff_reversal", "High-volatility selloff reversal",
        "selloffs during volatility spikes carry a fear premium that decays",
        HypothesisType.MEAN_REVERSION,
        (
            (FeatureName.RETURN_5D, LT, (-0.05, -0.10)),
            (FeatureName.VOLATILITY_20D, GT, (0.35, 0.50)),
        ),
        (5, 10), frozenset(_SHOCK),
    ),
    Family(
        "capitulation", "Volume capitulation",
        "heavy-volume down days mark forced selling that exhausts itself",
        HypothesisType.MEAN_REVERSION,
        (
            (FeatureName.VOLUME_ZSCORE_30D, GT, (2.0, 3.0)),
            (FeatureName.RETURN_1D, LT, (-0.02, -0.04)),
        ),
        (3, 5, 10), frozenset(_HIGH_VOL | _SHOCK),
    ),
    Family(
        "stretched_below_average", "Stretched below moving average",
        "prices far below their 20-day average tend to revert toward it",
        HypothesisType.MEAN_REVERSION,
        ((FeatureName.PRICE_VS_SMA_20, LT, (-0.05, -0.08, -0.12)),),
        (5, 10, 20), frozenset(_SHOCK),
    ),
    Family(
        "quiet_pullback", "Quiet pullback",
        "low-volume declines reflect absent sellers rather than new information",
        HypothesisType.MEAN_REVERSION,
        (
            (FeatureName.VOLUME_ZSCORE_30D, LT, (-1.0, -1.5)),
            (FeatureName.RETURN_5D, LT, (-0.03, -0.05)),
        ),
        (5, 10), frozenset(_LOW_VOL),
    ),
    Family(
        "short_term_continuation", "Short-term continuation",
        "strong weekly gains attract follow-on buying",
        HypothesisType.MOMENTUM,
        ((FeatureName.RETURN_5D, GT, (0.05, 0.08)),),
        (5, 10), frozenset(_MOM),
    ),
    Family(
        "trend_following", "Trend following",
        "a month of gains above the moving average signals persistent demand",
        HypothesisType.MOMENTUM,
        (
            (FeatureName.RETURN_20D, GT, (0.08, 0.12, 0.18)),
            (FeatureName.PRICE_VS_SMA_20, GT, (0.0,)),
        ),
        (10, 20), frozenset(_MOM),
    ),
    Family(
        "low_vol_uptrend", "Low-volatility uptrend",
        "steady, calm advances are under-reacted to and persist",
        HypothesisType.MOMENTUM,
        (
            (FeatureName.RETURN_20D, GT, (0.03, 0.06)),
            (FeatureName.VOLATILITY_20D, LT, (0.20, 0.30)),
        ),
        (10, 20), frozenset({AnomalyType.MOMENTUM, *_LOW_VOL}),
    ),
    Family(
        "volume_breakout", "Volume breakout",
        "up days on unusually heavy volume reveal informed buying",
        HypothesisType.VOLUME_CONFIRMED_MOMENTUM,
        (
            (FeatureName.VOLUME_ZSCORE_30D, GT, (2.0, 3.0)),
            (FeatureName.RETURN_1D, GT, (0.02, 0.04)),
        ),
        (5, 10, 20), frozenset(_HIGH_VOL | _MOM),
    ),
    Family(
        "volume_trend_confirmation", "Volume-confirmed trend",
        "monthly uptrends backed by rising volume are more durable",
        HypothesisType.VOLUME_CONFIRMED_MOMENTUM,
        (
            (FeatureName.VOLUME_ZSCORE_30D, GT, (1.5, 2.5)),
            (FeatureName.RETURN_20D, GT, (0.05, 0.10)),
        ),
        (10, 20), frozenset(_HIGH_VOL | _MOM),
    ),
)

CROSS_SECTIONAL = ("sector", "market")

FAMILIES = FAMILIES + (
    Family(
        "near_52w_high", "Near 52-week high",
        "investors anchor on the 52-week high and under-react to news that pushes "
        "a stock toward it",
        HypothesisType.MOMENTUM,
        ((FeatureName.DIST_52W_HIGH, GT, (-0.02, -0.05)),),
        (20, 40, 60), frozenset(_MOM), CROSS_SECTIONAL,
    ),
    Family(
        "52w_high_breakout", "52-week-high breakout on volume",
        "a new high on heavy volume signals information the market is still absorbing",
        HypothesisType.VOLUME_CONFIRMED_MOMENTUM,
        (
            (FeatureName.DIST_52W_HIGH, GT, (-0.005,)),
            (FeatureName.VOLUME_ZSCORE_30D, GT, (1.5, 2.5)),
        ),
        (10, 20), frozenset(_HIGH_VOL | _MOM),
    ),
    Family(
        "sector_leader", "Sector leader",
        "stock-specific strength beyond the sector's move reflects firm news that "
        "is incorporated gradually",
        HypothesisType.MOMENTUM,
        ((FeatureName.SECTOR_REL_RETURN_20D, GT, (0.05, 0.10)),),
        (10, 20), frozenset(_MOM), CROSS_SECTIONAL,
    ),
    Family(
        "sector_laggard_reversal", "Sector laggard reversal",
        "stocks that sharply lag their sector without sector-wide news tend to "
        "catch up",
        HypothesisType.MEAN_REVERSION,
        ((FeatureName.SECTOR_REL_RETURN_20D, LT, (-0.05, -0.10)),),
        (5, 10, 20), frozenset(_SHOCK), CROSS_SECTIONAL,
    ),
    Family(
        "gap_down_reversal", "Gap-down reversal",
        "overnight gaps down often overshoot as orders pile up before the open",
        HypothesisType.MEAN_REVERSION,
        ((FeatureName.GAP_OPEN, LT, (-0.02, -0.04)),),
        (2, 5), frozenset(_SHOCK),
    ),
    Family(
        "gap_up_continuation", "Gap-up continuation on volume",
        "large overnight gaps up on heavy volume usually follow real news and drift further",
        HypothesisType.VOLUME_CONFIRMED_MOMENTUM,
        (
            (FeatureName.GAP_OPEN, GT, (0.02, 0.04)),
            (FeatureName.VOLUME_ZSCORE_30D, GT, (1.0,)),
        ),
        (5, 10), frozenset(_HIGH_VOL | _MOM),
    ),
    # Slow signals: documented, persistent cross-sectional effects, held 20-60
    # days. They trade rarely, so they survive realistic costs.
    Family(
        "momentum_12_1", "12-1 month momentum",
        "investors under-react to gradual news, so last year's winners (skipping "
        "the most recent month, which tends to reverse) keep outperforming",
        HypothesisType.MOMENTUM,
        ((FeatureName.MOMENTUM_12_1, GT, (0.20, 0.40)),),
        (20, 40, 60), frozenset(_MOM), CROSS_SECTIONAL,
    ),
    Family(
        "momentum_near_high", "Momentum near 52-week high",
        "winners still trading near their 52-week high have the strongest "
        "under-reaction: investors anchor on the high and hesitate to buy through it",
        HypothesisType.MOMENTUM,
        (
            (FeatureName.MOMENTUM_12_1, GT, (0.15, 0.30)),
            (FeatureName.DIST_52W_HIGH, GT, (-0.05,)),
        ),
        (20, 40, 60), frozenset(_MOM), CROSS_SECTIONAL,
    ),
    Family(
        "low_volatility", "Low volatility",
        "investors overpay for exciting, volatile stocks, leaving calm ones "
        "under-priced (the low-volatility anomaly)",
        HypothesisType.MOMENTUM,
        ((FeatureName.VOLATILITY_20D, LT, (0.15, 0.20)),),
        (20, 40, 60), frozenset({*_MOM, *_LOW_VOL}), CROSS_SECTIONAL,
    ),
    Family(
        "low_vol_momentum", "Calm winners",
        "steady winners combine two persistent effects and avoid the crash risk "
        "of volatile momentum stocks",
        HypothesisType.MOMENTUM,
        (
            (FeatureName.MOMENTUM_12_1, GT, (0.15, 0.25)),
            (FeatureName.VOLATILITY_20D, LT, (0.20, 0.25)),
        ),
        (20, 40, 60), frozenset(_MOM), CROSS_SECTIONAL,
    ),
    Family(
        "long_term_loser", "Long-term loser",
        "last year's big losers (skipping the last month) keep lagging as bad news "
        "is absorbed slowly; the short side of momentum",
        HypothesisType.MOMENTUM,
        ((FeatureName.MOMENTUM_12_1, LT, (-0.25, -0.40)),),
        (20, 40), frozenset(_SHOCK), CROSS_SECTIONAL, side="SHORT",
    ),
    # Short ideas. Deliberately not mirror images of the long families above at
    # the same thresholds and horizons: a hedged short of the same events is the
    # same test with the sign flipped, not a new experiment.
    Family(
        "overbought_fade", "Overbought fade",
        "very sharp multi-day rallies overshoot and give part of the move back",
        HypothesisType.MEAN_REVERSION,
        ((FeatureName.RETURN_5D, GT, (0.10, 0.15)),),
        (3, 5), frozenset(_MOM), side="SHORT",
    ),
    Family(
        "gap_up_fade", "Gap-up fade",
        "large overnight gaps up without unusual volume are often driven by thin "
        "pre-open orders and partly fill",
        HypothesisType.MEAN_REVERSION,
        (
            (FeatureName.GAP_OPEN, GT, (0.03, 0.05)),
            (FeatureName.VOLUME_ZSCORE_30D, LT, (1.0,)),
        ),
        (2, 5), frozenset(_MOM), side="SHORT",
    ),
)

SCOPES = ("single", "sector", "market")


@dataclass
class Seed:
    """What triggered an idea: one opportunity (or anomaly)."""

    symbol: str
    types: set[AnomalyType]
    metrics: dict[str, float]
    severity: float
    anomaly_ids: list[UUID]
    summary: str
    opportunity: ResearchOpportunity | None = None
    anomalies: list[MarketAnomaly] = field(default_factory=list)

    @classmethod
    def from_opportunity(cls, opp: ResearchOpportunity) -> Seed:
        return cls(
            symbol=opp.symbol.upper(),
            types=set(opp.source_anomaly_types),
            metrics={k: float(v) for k, v in (opp.supporting_metrics or {}).items()},
            severity=opp.opportunity_score / 100.0,
            anomaly_ids=list(opp.anomaly_ids),
            summary=opp.summary,
            opportunity=opp,
        )

    @classmethod
    def from_anomaly(cls, a: MarketAnomaly) -> Seed:
        return cls(
            symbol=a.symbol.upper(),
            types={a.anomaly_type},
            metrics={k: float(v) for k, v in (a.supporting_metrics or {}).items()},
            severity=a.severity,
            anomaly_ids=[a.anomaly_id],
            summary=a.description,
            anomalies=[a],
        )


@dataclass
class Candidate:
    seed: Seed
    family: Family
    thresholds: tuple[float, ...]
    horizon: int
    scope: str
    universe: list[str]
    scope_label: str
    hypothesis: Hypothesis
    vector: np.ndarray
    relevance: float
    novelty: float = 0.0

    @property
    def score(self) -> float:
        return NOVELTY_WEIGHT * self.novelty + RELEVANCE_WEIGHT * self.relevance

    @property
    def tiebreak(self) -> str:
        key = f"{self.seed.symbol}|{self.family.key}|{self.thresholds}|{self.horizon}|{self.scope}"
        return hashlib.sha256(key.encode()).hexdigest()


def _fmt(feature: FeatureName, value: float) -> str:
    if feature in _PCT_FEATURES:
        return f"{value * 100:+.0f}%" if value else "0%"
    return f"{value:+.1f}"


def _describe(conds: list[SignalCondition]) -> str:
    parts = []
    for c in conds:
        word = "above" if c.operator == GT else "below"
        parts.append(f"{_FEATURE_TEXT[c.feature]} {word} {_fmt(c.feature, c.value)}")
    return " and ".join(parts)


def _short(conds: list[SignalCondition]) -> str:
    abbrev = {
        FeatureName.RETURN_1D: "1d",
        FeatureName.RETURN_5D: "5d",
        FeatureName.RETURN_20D: "20d",
        FeatureName.VOLATILITY_20D: "vol",
        FeatureName.VOLUME_ZSCORE_30D: "volume z",
        FeatureName.PRICE_VS_SMA_20: "vs SMA20",
        FeatureName.DIST_52W_HIGH: "vs 52w high",
        FeatureName.GAP_OPEN: "gap",
        FeatureName.SECTOR_REL_RETURN_20D: "20d vs sector",
        FeatureName.MOMENTUM_12_1: "12-1m",
    }
    return ", ".join(
        f"{abbrev[c.feature]} {'>' if c.operator == GT else '<'} {_fmt(c.feature, c.value)}"
        for c in conds
    )


def _relevance(seed: Seed, family: Family, conds: list[SignalCondition]) -> float | None:
    """0..1 fit with the triggering signals; None when the rule contradicts them."""
    known = satisfied = 0
    for c in conds:
        key = _METRIC_KEY.get(c.feature)
        if key is None or key not in seed.metrics:
            continue
        x = seed.metrics[key]
        known += 1
        holds = x > c.value if c.operator == GT else x < c.value
        if holds:
            satisfied += 1
        elif (c.operator == GT and c.value >= 0 and x < 0) or (
            c.operator == LT and c.value <= 0 and x > 0
        ):
            return None  # Opposite sign: the story doesn't match this stock.
    fit = satisfied / known if known else 0.4
    affinity = 1.0 if seed.types & family.affinity else 0.0
    return 0.6 * fit + 0.4 * affinity


def _scopes(
    symbol: str, sectors: dict[str, str]
) -> list[tuple[str, list[str], str]]:
    out: list[tuple[str, list[str], str]] = []
    in_sector = sector_universe(symbol, sectors)
    if in_sector:
        out.append(("sector", *in_sector))
    if len(sectors) >= MIN_SECTOR_SIZE:
        others = sorted(s for s in sectors if s != symbol)
        out.append(("market", [symbol, *others], f"S&P 500 ({len(others) + 1} stocks)"))
    # Single-stock only when there is nothing broader to test on.
    return out or [("single", [symbol], symbol)]


def build_candidates(
    seed: Seed, sectors: dict[str, str], *, min_hold: int | None = None
) -> list[Candidate]:
    from app.agents.memory.agent import bag_of_words_embedding
    from app.config import get_settings
    from app.services.hypothesis_validation import validate_hypothesis_consistency

    if min_hold is None:
        min_hold = get_settings().idea_min_holding_days
    out: list[Candidate] = []
    scopes = _scopes(seed.symbol, sectors)
    for fam in FAMILIES:
        grids = [c[2] for c in fam.conditions]
        for thresholds in product(*grids):
            conds = [
                SignalCondition(feature=f, operator=op, value=float(v))
                for (f, op, _), v in zip(fam.conditions, thresholds)
            ]
            rel = _relevance(seed, fam, conds)
            if rel is None:
                continue
            for horizon, (scope, universe, scope_label) in product(fam.horizons, scopes):
                if scope not in fam.scopes or horizon < min_hold:
                    continue
                where = (
                    f"{seed.symbol}"
                    if scope == "single"
                    else f"stocks in the {scope_label}"
                )
                short = fam.side == "SHORT"
                direction = "underperform" if short else "outperform"
                stance = (
                    "Short the stock, hedged with a long SPY position"
                    if short
                    else "Long-only"
                )
                statement = (
                    f"{fam.label}: when the {_describe(conds)}, {where} may {direction} "
                    f"SPY over the next {horizon} trading days, because {fam.story}. "
                    f"{stance}, {horizon}-day hold, tested on {scope} scope."
                )
                h = Hypothesis(
                    title=f"{fam.label} ({_short(conds)}; {horizon}d) — {scope_label}",
                    hypothesis_statement=statement,
                    rationale=f"Triggered by {seed.symbol}: {seed.summary}",
                    hypothesis_type=fam.htype,
                    asset_universe=universe,
                    signal_conditions=conds,
                    expected_behavior=(
                        f"Positive mean excess return of the {'short' if short else 'long'} "
                        f"position vs SPY over {horizon} trading days after the signal "
                        "(research hypothesis only)."
                    ),
                    side=fam.side,
                    holding_period=horizon,
                    benchmark="SPY",
                    confidence=min(0.85, max(0.4, seed.severity)),
                    source_anomalies=list(seed.anomaly_ids),
                    source_opportunity_id=(
                        seed.opportunity.opportunity_id if seed.opportunity else None
                    ),
                    research_question=(
                        f"Across {where}, does a {_describe(conds)} predict excess "
                        f"returns over {horizon} days?"
                    ),
                )
                ok, _ = validate_hypothesis_consistency(
                    h, opportunity=seed.opportunity, anomalies=seed.anomalies or None
                )
                if not ok:
                    continue
                out.append(
                    Candidate(
                        seed=seed, family=fam, thresholds=tuple(thresholds),
                        horizon=horizon, scope=scope, universe=universe,
                        scope_label=scope_label, hypothesis=h,
                        vector=np.asarray(bag_of_words_embedding(statement), dtype=float),
                        relevance=rel,
                    )
                )
    return out


async def load_memory_vectors(session: AsyncSession) -> np.ndarray:
    """Every stored hash-embedding (same space the memory agent compares in)."""
    from app.agents.memory.agent import FALLBACK_MODEL
    from app.db.models import HypothesisEmbedding

    rows = (
        await session.execute(
            select(HypothesisEmbedding.embedding).where(
                HypothesisEmbedding.model == FALLBACK_MODEL
            )
        )
    ).scalars().all()
    vecs = [list(r) for r in rows if r]
    if not vecs:
        return np.zeros((0, 0))
    dim = min(len(v) for v in vecs)
    return np.asarray([v[:dim] for v in vecs], dtype=float)


def _max_similarity(vec: np.ndarray, bank: np.ndarray) -> float:
    if bank.size == 0:
        return 0.0
    v = vec[: bank.shape[1]]
    return float(np.max(bank @ v))  # vectors are L2-normalised


def select_novel(
    seeds: list[Seed],
    sectors: dict[str, str],
    memory: np.ndarray,
    max_hypotheses: int,
) -> list[Candidate]:
    """One idea per seed, greedily choosing the most novel relevant candidate.

    Each pick joins the comparison bank, so later picks in the same batch also
    avoid repeating it.
    """
    bank = memory
    chosen: list[Candidate] = []
    used_family_scope: set[tuple[str, str]] = set()
    market_wide = 0
    for seed in seeds:
        if len(chosen) >= max_hypotheses:
            break
        cands = build_candidates(seed, sectors)
        best: Candidate | None = None
        for c in cands:
            if (c.family.key, c.scope) in used_family_scope:
                continue
            if c.scope == "market" and market_wide >= MAX_MARKET_WIDE_PER_BATCH:
                continue
            c.novelty = 1.0 - _max_similarity(c.vector, bank)
            if best is None or (c.score, c.tiebreak) > (best.score, best.tiebreak):
                best = c
        if best is None:
            continue
        chosen.append(best)
        used_family_scope.add((best.family.key, best.scope))
        market_wide += best.scope == "market"
        row = best.vector[: bank.shape[1]] if bank.size else best.vector
        bank = np.vstack([bank, row]) if bank.size else row[None, :]
    return chosen


async def generate_novel_hypotheses(
    session: AsyncSession,
    *,
    opportunities: list[ResearchOpportunity],
    anomalies: list[MarketAnomaly],
    max_hypotheses: int,
) -> list[Hypothesis]:
    from app.services.universe import get_sector_map

    seeds = (
        [Seed.from_opportunity(o) for o in opportunities]
        if opportunities
        else [Seed.from_anomaly(a) for a in anomalies]
    )
    sectors = {k.upper(): v for k, v in get_sector_map().items()}
    memory = await load_memory_vectors(session)
    chosen = select_novel(seeds, sectors, memory, max_hypotheses)
    return [c.hypothesis for c in chosen]
