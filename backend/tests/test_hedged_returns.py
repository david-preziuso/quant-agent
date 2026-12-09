"""Hedged grading (methodology 5): positions offset by SPY; short ideas."""

from __future__ import annotations

import asyncio
from datetime import date

import pandas as pd
import pytest

from app.agents.backtesting.agent import _return_distribution
from app.agents.backtesting.engine import build_equity_curves
from app.schemas.domain import (
    ConditionOperator,
    FeatureName,
    Hypothesis,
    HypothesisType,
    SignalCondition,
    TradeRecord,
)
from app.services.event_study import hedged_excess
from app.services.metrics import compute_performance_metrics

DAYS = pd.bdate_range("2024-01-01", periods=8)


def _frame(closes, opens=None):
    opens = opens or closes
    return pd.DataFrame(
        {"open": opens, "high": closes, "low": closes, "close": closes, "volume": 1e6},
        index=DAYS,
    )


def _trade(side, entry_i, exit_i, frame):
    entry = float(frame["open"].iloc[entry_i])
    exit_ = float(frame["close"].iloc[exit_i])
    gross = exit_ / entry - 1.0 if side == "LONG" else 1.0 - exit_ / entry
    return TradeRecord(
        symbol="AAA",
        entry_date=DAYS[entry_i].date(),
        exit_date=DAYS[exit_i].date(),
        side=side,
        entry_price=entry,
        exit_price=exit_,
        return_pct=gross,
        cost_bps=0.0,
    )


SPY = _frame(
    [100, 101, 102, 103, 102, 101, 103, 104],
    [100, 100.5, 101.5, 102.5, 102.5, 101.5, 102, 103.5],
)


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_stock_that_moves_with_spy_is_flat_when_hedged(side, monkeypatch):
    monkeypatch.setattr("app.services.transaction_costs.SHORT_BORROW_BPS_PER_YEAR", 0.0)
    # Stock tracks SPY exactly: unhedged curve moves, hedged curve stays at 1.
    stock = SPY.copy()
    trade = _trade(side, 1, 5, stock)
    curve = build_equity_curves({"AAA": stock}, [trade], [0.0], benchmark_frame=SPY)[0.0]
    assert any(abs(p.equity - 1.0) > 1e-6 for p in curve)
    for p in curve:
        assert p.hedged_equity == pytest.approx(1.0, abs=1e-9)


def test_short_of_a_falling_stock_gains_when_spy_is_flat(monkeypatch):
    monkeypatch.setattr("app.services.transaction_costs.SHORT_BORROW_BPS_PER_YEAR", 0.0)
    flat = _frame([100.0] * 8)
    stock = _frame([100, 100, 95, 90, 90, 90, 90, 90])
    trade = _trade("SHORT", 1, 5, stock)
    curve = build_equity_curves({"AAA": stock}, [trade], [0.0], benchmark_frame=flat)[0.0]
    # Daily-rebalanced short: +5% (100->95), then +5.26% (95->90).
    assert curve[-1].hedged_equity == pytest.approx(1.05 * (1 + 5 / 95), rel=1e-9)


def test_flat_days_do_not_count_as_underperformance():
    # No trades at all while SPY rises: hedged stays at 1 (not -SPY every day).
    curve = build_equity_curves({"AAA": SPY}, [], [0.0], benchmark_frame=SPY)[0.0]
    assert curve[-1].benchmark_equity > 1.0
    assert all(p.hedged_equity == 1.0 for p in curve)
    m = compute_performance_metrics(curve, [])
    assert m.excess_basis == "hedged"
    assert m.excess_return == 0.0


def test_costs_reduce_hedged_curve():
    stock = SPY.copy()
    trade = _trade("LONG", 1, 5, stock)
    curves = build_equity_curves({"AAA": stock}, [trade], [0.0, 10.0], benchmark_frame=SPY)
    assert curves[10.0][-1].hedged_equity == pytest.approx((1 - 0.001) ** 2, rel=1e-6)


def test_metrics_use_hedged_curve_for_excess_drawdown_and_sharpe():
    stock = _frame(
        [100, 103, 106, 109, 108, 107, 110, 111],
        [100, 100.5, 103, 106, 109, 108, 107, 110],
    )
    trade = _trade("LONG", 1, 6, stock)
    curve = build_equity_curves({"AAA": stock}, [trade], [0.0], benchmark_frame=SPY)[0.0]
    m = compute_performance_metrics(curve, [trade])
    assert m.excess_basis == "hedged"
    assert m.excess_return == pytest.approx(curve[-1].hedged_equity - 1.0)
    assert m.hedged_max_drawdown is not None and m.idea_max_drawdown == m.hedged_max_drawdown
    assert m.idea_sharpe == m.hedged_sharpe
    dist = _return_distribution(curve)
    assert dist["sharpe_basis"] == "hedged_vs_benchmark"


def test_curve_without_benchmark_keeps_legacy_basis():
    stock = SPY.copy()
    trade = _trade("LONG", 1, 5, stock)
    curve = build_equity_curves({"AAA": stock}, [trade], [0.0])[0.0]
    assert all(p.hedged_equity is None for p in curve)
    m = compute_performance_metrics(curve, [trade])
    assert m.excess_basis == "total_minus_benchmark"
    assert m.idea_max_drawdown == m.max_drawdown


def test_event_excess_sign_by_side():
    assert hedged_excess("LONG", 0.02, 0.01) == pytest.approx(0.01)
    # Short stock / long SPY: short earned 2%, SPY leg earned 1%.
    assert hedged_excess("SHORT", 0.02, 0.01) == pytest.approx(0.03)
    assert hedged_excess("SHORT", 0.02, None) is None


def _hyp(side="LONG"):
    return Hypothesis(
        title="t",
        hypothesis_statement="s",
        rationale="r",
        hypothesis_type=HypothesisType.MEAN_REVERSION,
        asset_universe=["AAPL"],
        signal_conditions=[
            SignalCondition(
                feature=FeatureName.RETURN_5D, operator=ConditionOperator.GT, value=0.1
            )
        ],
        expected_behavior="e",
        holding_period=5,
        confidence=0.5,
        side=side,
    )


def test_side_flows_to_plan():
    from app.agents.planning.agent import hypothesis_to_plan

    assert hypothesis_to_plan(_hyp("SHORT"), as_of=date(2025, 1, 1)).entry_rules.side == "SHORT"
    assert hypothesis_to_plan(_hyp(), as_of=date(2025, 1, 1)).entry_rules.side == "LONG"


def test_fingerprint_distinguishes_shorts_and_keeps_longs_stable():
    from app.services.experiment_equivalence import (
        experiment_fingerprint,
        fingerprint_from_hypothesis,
    )

    long_h, short_h = _hyp("LONG"), _hyp("SHORT")
    legacy = experiment_fingerprint(
        follow_up_kind=None,
        hypothesis_family=long_h.hypothesis_type,
        signal_conditions=[c.model_dump(mode="json") for c in long_h.signal_conditions],
        holding_period=5,
        horizons=None,
        expand_universe=False,
        validation_stage=None,
        prior_hypothesis_id=None,
    )
    assert fingerprint_from_hypothesis(long_h) == legacy
    assert fingerprint_from_hypothesis(short_h) != legacy


def test_generator_offers_short_families():
    from app.services.idea_generator import FAMILIES

    shorts = [f for f in FAMILIES if f.side == "SHORT"]
    assert {f.key for f in shorts} == {"overbought_fade", "gap_up_fade", "long_term_loser"}
    # No short family is the volume-breakout rule awaiting a pre-registered test.
    for f in shorts:
        assert FeatureName.VOLUME_ZSCORE_30D not in {
            c[0] for c in f.conditions if c[1] == ConditionOperator.GT
        }


def test_ledger_prefers_hedged_sharpes_but_falls_back_to_legacy():
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from app.db.models import BacktestResultRecord, Base, HypothesisRecord, ResearchRun
    from app.services.multiple_testing import MIN_SAME_BASIS_SHARPES, load_ledger

    async def run(rows):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, class_=AsyncSession)() as s:
            run_ = ResearchRun(
                trigger="MANUAL", state="COMPLETED", metadata_={}, counts={}, ranked_finding_ids=[]
            )
            s.add(run_)
            await s.flush()
            for i, metrics in enumerate(rows):
                h = HypothesisRecord(
                    research_run_id=run_.id, title=f"h{i}", status="X", confidence=0.5, payload={}
                )
                s.add(h)
                await s.flush()
                s.add(BacktestResultRecord(hypothesis_id=h.id, metrics=metrics))
            await s.flush()
            ledger = await load_ledger(s)
        await engine.dispose()
        return ledger

    legacy = {"sharpe_per_period": 0.5, "sharpe_basis": "active_vs_benchmark"}
    few = asyncio.run(run([legacy, {"sharpe_per_period": 0.1, "sharpe_basis": "hedged_vs_benchmark"}]))
    assert sorted(few.sharpes_per_period) == [0.1, 0.5]

    many = [
        {"sharpe_per_period": 0.01 * i, "sharpe_basis": "hedged_vs_benchmark"}
        for i in range(MIN_SAME_BASIS_SHARPES)
    ]
    full = asyncio.run(run([legacy, *many]))
    assert 0.5 not in full.sharpes_per_period
    assert len(full.sharpes_per_period) == MIN_SAME_BASIS_SHARPES


def test_short_borrow_fee_charged_per_day_held():
    from app.agents.backtesting.engine import generate_trades_for_symbol
    from app.schemas.domain import EntryRules, ExitRules
    from app.services.transaction_costs import (
        SHORT_BORROW_BPS_PER_YEAR,
        borrow_cost_frac,
        daily_borrow_frac,
    )

    assert borrow_cost_frac("LONG", 20) == 0.0
    assert borrow_cost_frac("SHORT", 252) == pytest.approx(SHORT_BORROW_BPS_PER_YEAR / 10_000)

    # Flat stock, flat SPY: a 4-day short loses exactly 4 days of borrow.
    flat = _frame([100.0] * 8)
    trade = _trade("SHORT", 1, 4, flat)
    curve = build_equity_curves({"AAA": flat}, [trade], [0.0], benchmark_frame=flat)[0.0]
    assert curve[-1].hedged_equity == pytest.approx((1 - daily_borrow_frac("SHORT")) ** 4)
    assert curve[-1].equity == pytest.approx((1 - daily_borrow_frac("SHORT")) ** 4)

    rules = EntryRules(
        conditions=[
            SignalCondition(feature=FeatureName.RETURN_1D, operator=ConditionOperator.GT, value=-1.0)
        ],
        side="SHORT",
    )
    long_idx = pd.bdate_range("2024-01-01", periods=60)
    flat60 = pd.DataFrame(
        {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 1e6},
        index=long_idx,
    )
    trades = generate_trades_for_symbol(
        "AAA",
        flat60,
        rules,
        ExitRules(holding_period_days=5),
        transaction_cost_bps=0.0,
    )
    assert trades
    assert trades[0].return_pct == pytest.approx(-borrow_cost_frac("SHORT", 5))
