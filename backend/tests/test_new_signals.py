"""52-week-high distance, overnight gap and sector-relative return features."""

from __future__ import annotations

import numpy as np
import pandas as pd

from app.schemas.domain import (
    AnomalyType,
    FeatureName,
    OpportunityPriority,
    ResearchOpportunity,
)
from app.services.features import (
    MIN_PERIODS_52W,
    SECTOR_REL_COLUMN,
    add_sector_relative_returns,
    enrich_ohlcv,
)
from app.services.idea_generator import Seed, build_candidates


def _frame(close, open_=None, n=None):
    close = np.asarray(close, dtype=float)
    idx = pd.bdate_range("2020-01-01", periods=len(close))
    return pd.DataFrame(
        {
            "open": close if open_ is None else np.asarray(open_, dtype=float),
            "high": close,
            "low": close,
            "close": close,
            "volume": np.full(len(close), 1e6),
        },
        index=idx,
    )


def test_dist_52w_high():
    close = np.r_[np.linspace(100, 200, 260), np.full(20, 150.0)]
    f = enrich_ohlcv(_frame(close))
    d = f["dist_52w_high"]
    assert d.iloc[: MIN_PERIODS_52W - 1].isna().all()
    assert d.iloc[259] == 0.0  # at the high
    assert abs(d.iloc[-1] - (150 / 200 - 1)) < 1e-12
    assert (d.dropna() <= 0).all()


def test_gap_open():
    close = [100.0, 100.0, 110.0]
    opens = [100.0, 97.0, 104.0]
    f = enrich_ohlcv(_frame(close, opens))
    assert np.isnan(f["gap_open"].iloc[0])
    assert abs(f["gap_open"].iloc[1] - (-0.03)) < 1e-12
    assert abs(f["gap_open"].iloc[2] - 0.04) < 1e-12


def test_new_features_do_not_look_ahead():
    rng = np.random.default_rng(1)
    close = 100 * np.cumprod(1 + rng.normal(0, 0.01, 400))
    base = enrich_ohlcv(_frame(close))
    changed = close.copy()
    changed[300:] *= 3.0
    alt = enrich_ohlcv(_frame(changed))
    for col in ("dist_52w_high", "gap_open"):
        pd.testing.assert_series_equal(base[col].iloc[:300], alt[col].iloc[:300])


def _enriched_with_r20(values_by_sym, member=None):
    frames = {}
    idx = pd.bdate_range("2021-01-01", periods=3)
    for sym, vals in values_by_sym.items():
        f = pd.DataFrame({"return_20d": vals}, index=idx)
        if member is not None:
            f["index_member"] = member.get(sym, [True] * 3)
        frames[sym] = f
    return frames


def test_sector_relative_return_subtracts_peer_median():
    tech = {f"T{i}": [0.01 * i] * 3 for i in range(6)}  # 0.00 .. 0.05, median 0.025
    sectors = {s: "Tech" for s in tech} | {"LONE": "Utilities"}
    frames = _enriched_with_r20({**tech, "LONE": [0.2] * 3, "NOSEC": [0.1] * 3})
    out = add_sector_relative_returns(frames, sectors)
    assert abs(out["T5"][SECTOR_REL_COLUMN].iloc[0] - (0.05 - 0.025)) < 1e-12
    assert out["LONE"][SECTOR_REL_COLUMN].isna().all()  # fewer than 5 peers
    assert out["NOSEC"][SECTOR_REL_COLUMN].isna().all()  # unknown sector


def test_sector_relative_peers_are_point_in_time():
    tech = {f"T{i}": [0.01 * i] * 3 for i in range(7)}
    sectors = {s: "Tech" for s in tech}
    # T6 (the biggest mover) only joined the index on day 3.
    member = {"T6": [False, False, True]}
    out = add_sector_relative_returns(_enriched_with_r20(tech, member), sectors)
    # Day 1 peers T0..T5 -> median 0.025; day 3 peers T0..T6 -> median 0.03.
    assert abs(out["T0"][SECTOR_REL_COLUMN].iloc[0] - (0.0 - 0.025)) < 1e-12
    assert abs(out["T0"][SECTOR_REL_COLUMN].iloc[2] - (0.0 - 0.03)) < 1e-12


def test_sector_relative_ideas_never_single_stock():
    sectors = {f"T{i}": "Tech" for i in range(8)}
    opp = ResearchOpportunity(
        symbol="T1",
        opportunity_score=70,
        priority=OpportunityPriority.MEDIUM,
        summary="x",
        supporting_metrics={},
        source_anomaly_types=[AnomalyType.MOMENTUM],
    )
    cands = build_candidates(Seed.from_opportunity(opp), sectors, min_hold=1)
    rel = [
        c
        for c in cands
        if any(k.feature == FeatureName.SECTOR_REL_RETURN_20D for k in c.hypothesis.signal_conditions)
    ]
    assert rel and all(c.scope in {"sector", "market"} for c in rel)
    families = {c.family.key for c in cands}
    assert {"near_52w_high", "gap_down_reversal", "sector_leader"} <= families


def test_dsr_ledger_keeps_same_basis_across_version_bumps():
    import asyncio

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from app.db.models import Base, BacktestResultRecord, HypothesisRecord, ResearchRun
    from app.services.multiple_testing import load_ledger

    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, class_=AsyncSession)() as s:
            run_ = ResearchRun(trigger="MANUAL", state="COMPLETED", metadata_={}, counts={}, ranked_finding_ids=[])
            s.add(run_)
            await s.flush()
            for i, metrics in enumerate(
                [
                    {"sharpe_per_period": 0.05, "sharpe_basis": "active_vs_benchmark", "methodology_version": 2},
                    {"sharpe_per_period": 0.02, "sharpe_basis": "active_vs_benchmark", "methodology_version": 3},
                    {"sharpe_per_period": 0.09},  # raw basis (v1): not comparable
                ]
            ):
                h = HypothesisRecord(research_run_id=run_.id, title=f"h{i}", status="X", confidence=0.5, payload={})
                s.add(h)
                await s.flush()
                s.add(BacktestResultRecord(hypothesis_id=h.id, metrics=metrics))
            await s.flush()
            ledger = await load_ledger(s)
        await engine.dispose()
        return ledger

    ledger = asyncio.run(run())
    assert sorted(ledger.sharpes_per_period) == [0.02, 0.05]


def test_momentum_12_1_skips_the_last_month_and_needs_a_year():
    import numpy as np
    import pandas as pd

    from app.services.features import enrich_ohlcv

    days = pd.bdate_range("2020-01-01", periods=300)
    close = pd.Series(np.linspace(100, 199.0, 300), index=days)
    f = enrich_ohlcv(pd.DataFrame({"open": close, "high": close, "low": close, "close": close, "volume": 1e6}))
    assert f["momentum_12_1"].iloc[:252].isna().all()
    i = 299
    assert np.isclose(f["momentum_12_1"].iloc[i], close.iloc[i - 21] / close.iloc[i - 252] - 1)
