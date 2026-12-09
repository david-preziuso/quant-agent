"""The multiple-testing ledger counts distinct trials, not re-runs."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import numpy as np
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import BacktestResultRecord, Base
from app.services.multiple_testing import (
    adjusted_pvalues,
    bh_adjust,
    bh_discovery,
    latest_trials,
    load_ledger,
    trial_key,
)

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _config(value=-0.1, hold=20, universe=("AAA", "BBB"), stage="DISCOVERY", side="LONG"):
    return {
        "entry_rules": {
            "side": side,
            "logic": "AND",
            "conditions": [{"feature": "RETURN_5D", "operator": "LT", "value": value, "value_high": None}],
        },
        "holding_period": hold,
        "asset_universe": list(universe),
        "validation_stage": stage,
    }


def test_trial_key_ignores_ticker_order_and_separates_universe_and_holdout():
    assert trial_key(_config(universe=("BBB", "aaa"))) == trial_key(_config())
    assert trial_key(_config(universe=("AAA",))) != trial_key(_config())
    assert trial_key(_config(stage="FINAL_HOLDOUT")) != trial_key(_config())
    assert trial_key(_config(hold=10)) != trial_key(_config())
    assert trial_key(_config(side="SHORT")) != trial_key(_config())
    assert trial_key({}) is None


def test_bh_adjust_matches_bh_discovery():
    ps = [0.001, 0.04, 0.03, 0.2, 0.012]
    adj = bh_adjust(ps)
    for i, p in enumerate(ps):
        assert np.isclose(adj[i], bh_discovery(p, ps[:i] + ps[i + 1 :])[1])
    assert bh_adjust([]) == []


def _ledger_db(results):
    async def go():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        s = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)()
        ids = []
        for k, (config, p) in enumerate(results):
            rec = BacktestResultRecord(
                hypothesis_id=uuid.uuid4(), config_snapshot=config,
                metrics={"independent_event_excess_pvalue": p}, created_at=T0 + timedelta(hours=k),
            )
            s.add(rec)
            ids.append(rec)
        await s.flush()
        new_cfg = _config()
        ledger = await load_ledger(s, exclude_result_id=ids[-1].id, exclude_trial=trial_key(new_cfg))
        trials = await latest_trials(s)
        await engine.dispose()
        return ledger, adjusted_pvalues(trials), ids

    return asyncio.run(go())


def test_reruns_replace_earlier_measurements_and_the_evaluated_trial_is_not_a_competitor():
    ledger, counted, ids = _ledger_db(
        [
            (_config(), 0.30),                      # first measurement of trial A
            (_config(universe=("AAA",)), 0.02),     # same rule, other universe: trial B
            (_config(value=-0.2), 0.50),            # other rule: trial C, measured twice
            (_config(value=-0.2), 0.40),
            (_config(), 0.01),                      # re-test of trial A, being evaluated
        ]
    )
    # Only B and C's latest compete; A's old measurement is superseded.
    assert sorted(ledger.pvalues) == [0.02, 0.40]
    assert ledger.n_experiments == 4
    assert counted["trials"] == 3 and counted["rules"] == 2
    by_h = counted["by_hypothesis"]
    assert str(ids[0].hypothesis_id) not in by_h and str(ids[2].hypothesis_id) not in by_h
    assert np.isclose(by_h[str(ids[4].hypothesis_id)], 0.03)  # 0.01 * 3 / 1
