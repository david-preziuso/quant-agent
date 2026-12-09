"""Realistic per-trade costs (methodology v7)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from app.schemas.domain import ConditionOperator, EntryRules, FeatureName, SignalCondition
from app.services.event_study import generate_event_trades_for_symbol
from app.services.transaction_costs import cost_per_side_frac

DAYS = pd.bdate_range("2024-01-01", periods=120)


def _frame(dollar_volume: float, daily_vol: float, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(daily_vol * rng.standard_normal(len(DAYS))))
    volume = dollar_volume / close
    return pd.DataFrame(
        {"open": close, "high": close, "low": close, "close": close, "volume": volume}, index=DAYS
    )


def test_costs_rise_with_volatility_and_fall_with_liquidity_never_below_the_floor():
    liquid = np.nanmedian(cost_per_side_frac(_frame(5e8, 0.012), 0.0))
    thin = np.nanmedian(cost_per_side_frac(_frame(2e7, 0.012), 0.0))
    jumpy = np.nanmedian(cost_per_side_frac(_frame(5e8, 0.04), 0.0))
    assert liquid < thin and liquid < jumpy
    # A liquid, calm S&P name costs a few bps a side; a thin one noticeably more.
    assert 2e-4 < liquid < 6e-4 and thin > 8e-4
    floored = cost_per_side_frac(_frame(5e8, 0.012), 5.0)
    assert (floored >= 5e-4 - 1e-15).all()
    # Before 10 days of history only the floor is known.
    assert np.allclose(floored[:5], 5e-4)


def test_event_trades_pay_the_modelled_cost_known_at_the_signal():
    f = _frame(2e7, 0.02, seed=3)
    rules = EntryRules(
        conditions=[SignalCondition(feature=FeatureName.RETURN_1D, operator=ConditionOperator.GT, value=0.0)]
    )
    flat = generate_event_trades_for_symbol("AAA", f, rules, horizons=[5])
    real = generate_event_trades_for_symbol("AAA", f, rules, horizons=[5], cost_model="REALISTIC")
    assert len(flat) == len(real) > 10
    assert all(t.cost_bps == 10.0 for t in flat)
    per_side = cost_per_side_frac(f, 5.0)
    idx = {d.date(): i for i, d in enumerate(DAYS)}
    for a, b in zip(flat, real):
        expected = per_side[idx[b.signal_date]]
        assert np.isclose(b.cost_bps, 2 * expected * 1e4)
        assert np.isclose(a.return_pct - b.return_pct, 2 * (expected - 5e-4))
