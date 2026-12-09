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
    assert all(t.cost_bps == 10.0 for t in flat)
    # Realistic costs need 10 days of volume history before a trade is allowed.
    by_date = {t.signal_date: t for t in flat}
    assert real and {t.signal_date for t in real} <= set(by_date)
    assert min(t.signal_date for t in real) >= DAYS[9].date()
    assert len(real) > 10
    per_side = cost_per_side_frac(f, 5.0)
    idx = {d.date(): i for i, d in enumerate(DAYS)}
    for b in real:
        a = by_date[b.signal_date]
        expected = per_side[idx[b.signal_date]]
        assert np.isclose(b.cost_bps, 2 * expected * 1e4)
        assert np.isclose(a.return_pct - b.return_pct, 2 * (expected - 5e-4))


def test_untradably_thin_stocks_are_skipped_under_realistic_costs():
    rules = EntryRules(
        conditions=[SignalCondition(feature=FeatureName.RETURN_1D, operator=ConditionOperator.GT, value=0.0)]
    )
    thin = _frame(1e6, 0.02, seed=3)  # $1M a day: a $1M trade would be the whole day
    assert generate_event_trades_for_symbol("AAA", thin, rules, horizons=[5])
    assert not generate_event_trades_for_symbol("AAA", thin, rules, horizons=[5], cost_model="REALISTIC")


def test_excess_path_ends_at_the_trades_own_excess():
    from app.services.event_study import excess_path, run_event_study, select_non_overlapping_trades
    from app.schemas.domain import ExitRules

    frames = {f"S{i}": _frame(5e8, 0.015, seed=i) for i in range(6)}
    bench = _frame(5e9, 0.01, seed=99)
    rules = EntryRules(
        conditions=[SignalCondition(feature=FeatureName.RETURN_1D, operator=ConditionOperator.GT, value=0.0)]
    )
    trades, metrics = run_event_study(
        asset_universe=list(frames), bars_by_symbol=frames, entry_rules=rules,
        exit_rules=ExitRules(holding_period_days=5), horizons=[5], benchmark_frame=bench,
        cost_model="REALISTIC",
    )
    path = metrics.model_extra["excess_path"]
    assert [p["day"] for p in path] == [1, 2, 3, 4, 5]
    indep = select_non_overlapping_trades(trades)
    assert np.isclose(path[-1]["mean"], np.mean([t.excess_return_pct for t in indep]))
    assert all(p["ci_low"] <= p["mean"] <= p["ci_high"] for p in path)
    assert excess_path(trades, frames, None, 5) is None
