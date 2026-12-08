"""Beta-sized hedges (methodology 6)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.services.beta import (
    BETA_MIN_PERIODS,
    BLUME_WEIGHT,
    DEFAULT_BETA,
    beta_at_signal,
    rolling_beta,
)
from app.services.event_study import hedged_excess

IDX = pd.bdate_range("2020-01-01", periods=400)


def _bench(seed=0):
    rng = np.random.default_rng(seed)
    return pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.01, len(IDX))), index=IDX)


def test_recovers_blume_adjusted_beta_of_a_levered_stock():
    spy = _bench()
    stock = 100 * (1 + 2.0 * spy.pct_change().fillna(0)).cumprod()
    betas = rolling_beta(stock, spy)
    expected = BLUME_WEIGHT * 2.0 + (1 - BLUME_WEIGHT) * 1.0
    assert betas[-1] == pytest.approx(expected, rel=1e-6)


def test_short_history_defaults_to_one():
    spy = _bench()
    betas = rolling_beta(spy * 1.0, spy)
    assert np.all(betas[: BETA_MIN_PERIODS - 1] == DEFAULT_BETA)


def test_beta_uses_no_future_data():
    spy = _bench()
    stock = 100 * (1 + 0.5 * spy.pct_change().fillna(0)).cumprod()
    full = rolling_beta(stock, spy)
    # Change everything after day 300: betas up to day 300 must not move.
    shocked = stock.copy()
    shocked.iloc[301:] *= np.linspace(1, 3, len(shocked) - 301)
    part = rolling_beta(shocked, spy)
    np.testing.assert_allclose(full[:301], part[:301])
    assert beta_at_signal(full, 301) == full[300]


def test_beta_aligns_on_dates_not_positions():
    spy = _bench()
    stock = 100 * (1 + 2.0 * spy.pct_change().fillna(0)).cumprod()
    # Stock starts later than SPY: alignment must be by date.
    betas = rolling_beta(stock.iloc[50:], spy)
    assert len(betas) == len(stock) - 50
    assert betas[-1] == pytest.approx(BLUME_WEIGHT * 2.0 + (1 - BLUME_WEIGHT), rel=1e-6)


def test_hedged_excess_scales_by_beta():
    assert hedged_excess("LONG", 0.03, 0.02, beta=1.5) == pytest.approx(0.0)
    assert hedged_excess("SHORT", 0.03, 0.02, beta=1.5) == pytest.approx(0.06)


def test_engine_trades_carry_beta_and_curve_uses_it():
    from app.agents.backtesting.engine import build_equity_curves, generate_trades_for_symbol
    from app.schemas.domain import (
        ConditionOperator,
        EntryRules,
        ExitRules,
        FeatureName,
        SignalCondition,
    )

    spy = _bench(1)
    stock_close = 100 * (1 + 2.0 * spy.pct_change().fillna(0)).cumprod()
    frame = pd.DataFrame(
        {"open": stock_close, "high": stock_close, "low": stock_close,
         "close": stock_close, "volume": 1e6},
        index=IDX,
    )
    spy_frame = pd.DataFrame(
        {"open": spy, "high": spy, "low": spy, "close": spy, "volume": 1e6}, index=IDX
    )
    rules = EntryRules(
        conditions=[
            SignalCondition(feature=FeatureName.RETURN_1D, operator=ConditionOperator.GT, value=-1.0)
        ]
    )
    trades = generate_trades_for_symbol(
        "AAA", frame, rules, ExitRules(holding_period_days=5),
        transaction_cost_bps=0.0, benchmark_close=spy,
    )
    late = [t for t in trades if t.entry_date > IDX[BETA_MIN_PERIODS + 5].date()]
    assert late and all(t.hedge_beta > 1.5 for t in late)
    curve = build_equity_curves({"AAA": frame}, late, [0.0], benchmark_frame=spy_frame)[0.0]
    # A 2x-levered stock hedged at ~1.67 beta keeps ~1/3 of SPY's moves:
    # far less than a dollar hedge (which would keep all of the extra 1x).
    h = pd.Series([p.hedged_equity for p in curve]).pct_change().dropna()
    r = spy.reindex(pd.to_datetime([p.date for p in curve])).pct_change().dropna().to_numpy()
    k = min(len(h), len(r))
    slope = np.polyfit(r[-k:], h.to_numpy()[-k:], 1)[0]
    # (Entry days are flat in this synthetic data, diluting the slope; a dollar
    # hedge would leave about 0.8.)
    assert 0.1 < slope < 0.45
