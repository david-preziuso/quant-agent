"""Regression tests for short P&L, Sortino, cost scenarios and holdout isolation."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import numpy as np
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.backtesting.agent import BacktestingAgent
from app.agents.backtesting.engine import (
    backtest_result_metrics,
    build_equity_curve,
    generate_trades_for_symbol,
    run_backtest,
    side_gross_return,
)
from app.schemas.domain import (
    ConditionOperator,
    EntryRules,
    EquityPoint,
    ExitRules,
    ExperimentMode,
    FeatureName,
    ResearchPlan,
    SignalCondition,
    ValidationStage,
)
from app.services.metrics import compute_performance_metrics
from app.services.transaction_costs import apply_transaction_cost_scenarios
from tests.test_backtesting import _make_ohlcv, _synthetic_download, db_session  # noqa: F401


def _always_rules(side: str = "LONG") -> EntryRules:
    return EntryRules(
        side=side,
        conditions=[
            SignalCondition(
                feature=FeatureName.RETURN_1D, operator=ConditionOperator.GT, value=-1.0
            )
        ],
    )


def test_short_return_is_one_minus_exit_over_entry():
    assert side_gross_return("SHORT", 100.0, 50.0) == pytest.approx(0.5)
    assert side_gross_return("SHORT", 100.0, 200.0) == pytest.approx(-1.0)
    assert side_gross_return("LONG", 100.0, 110.0) == pytest.approx(0.10)


def test_engine_short_trade_return_uses_correct_formula(monkeypatch):
    # Price formula only; the borrow fee is tested separately.
    monkeypatch.setattr("app.services.transaction_costs.SHORT_BORROW_BPS_PER_YEAR", 0.0)
    frame = _make_ohlcv(80, seed=3)
    trades = generate_trades_for_symbol(
        "X",
        frame,
        _always_rules("SHORT"),
        ExitRules(holding_period_days=5),
        transaction_cost_bps=0.0,
    )
    assert trades
    for t in trades:
        assert t.return_pct == pytest.approx(1.0 - t.exit_price / t.entry_price)


def test_sortino_uses_downside_deviation_over_all_periods():
    rets = [0.01, -0.02, 0.03, -0.01, 0.0, 0.02]
    eq = np.cumprod([1.0, *[1 + r for r in rets]])
    curve = [
        EquityPoint(date=date(2024, 1, 1) + timedelta(days=i), equity=float(e), benchmark_equity=1.0)
        for i, e in enumerate(eq)
    ]
    m = compute_performance_metrics(curve, [])
    r = np.asarray(rets)
    dd = np.sqrt(np.mean(np.minimum(r, 0.0) ** 2)) * np.sqrt(252)
    assert m.sortino == pytest.approx(r.mean() * 252 / dd)


def _plan(start: date, end: date, cost_bps: float) -> ResearchPlan:
    return ResearchPlan(
        hypothesis_id=uuid4(),
        asset_universe=["AAA"],
        required_features=[FeatureName.RETURN_5D],
        entry_rules=EntryRules(
            conditions=[
                SignalCondition(
                    feature=FeatureName.RETURN_5D, operator=ConditionOperator.GT, value=0.0
                )
            ]
        ),
        exit_rules=ExitRules(holding_period_days=5),
        holding_period=5,
        backtest_start=start,
        backtest_end=end,
        benchmark="SPY",
        transaction_cost_bps=cost_bps,
    )


def test_cost_scenarios_from_curve_do_not_double_count():
    start = date(2024, 1, 2)
    aaa = _make_ohlcv(160, start=start, seed=1, drift=0.002)
    spy = _make_ohlcv(160, start=start, seed=2, drift=0.0005)
    plan = _plan(start + timedelta(days=40), date(2024, 8, 1), cost_bps=5.0)
    trades, curve = run_backtest(plan, {"AAA": aaa}, benchmark_frame=spy)
    assert trades
    net5 = backtest_result_metrics(trades, curve)

    scen = {}
    for bps in (0.0, 1.0, 5.0, 10.0):
        c = build_equity_curve(
            {"AAA": aaa},
            trades,
            benchmark_frame=spy,
            backtest_start=plan.backtest_start,
            backtest_end=plan.backtest_end,
            transaction_cost_bps=bps,
        )
        scen[bps] = backtest_result_metrics(trades, c)

    m = apply_transaction_cost_scenarios(
        net5, trades, scenario_metrics=scen, applied_bps_per_side=5.0
    )
    # Net at the plan's own cost equals the reported (already-net) figure.
    assert m.net_return_5bps == pytest.approx(net5.total_return)
    assert m.gross_return > m.net_return_1bps > m.net_return_5bps > m.net_return_10bps
    assert m.estimated_transaction_cost_5bps == pytest.approx(
        m.gross_return - m.net_return_5bps
    )


def test_cost_fallback_adds_back_applied_cost():
    start = date(2024, 1, 2)
    aaa = _make_ohlcv(160, start=start, seed=1, drift=0.002)
    plan = _plan(start + timedelta(days=40), date(2024, 8, 1), cost_bps=5.0)
    trades, curve = run_backtest(plan, {"AAA": aaa})
    base = backtest_result_metrics(trades, curve)
    m = apply_transaction_cost_scenarios(base, trades, applied_bps_per_side=5.0)
    assert m.net_return_5bps == pytest.approx(base.total_return)
    assert m.gross_return > base.total_return


@pytest.mark.asyncio
async def test_discovery_run_excludes_final_holdout(db_session: AsyncSession):  # noqa: F811
    end = date.today()
    start = end - timedelta(days=365)
    plan = _plan(start, end, cost_bps=5.0).model_copy(
        update={
            "asset_universe": ["AAA", "BBB", "CCC", "DDD", "EEE"],
            "experiment_mode": ExperimentMode.EVENT_STUDY,
        }
    )
    agent = BacktestingAgent(downloader=_synthetic_download)
    result = await agent.run(db_session, plan, persist=False)

    exposure = result.metrics.period_exposure or {}
    assert exposure.get("final_holdout_status") == "UNTOUCHED"
    hold_start = date.fromisoformat(exposure["finalHoldoutStart"])
    assert result.trades
    for t in result.trades:
        assert t.exit_date < hold_start
    for p in result.equity_curve:
        assert p.date < hold_start


@pytest.mark.asyncio
async def test_final_holdout_stage_uses_holdout(db_session: AsyncSession):  # noqa: F811
    end = date.today()
    start = end - timedelta(days=365)
    from app.services.oos_validation import apply_three_period_to_plan

    plan = apply_three_period_to_plan(
        _plan(start, end, cost_bps=5.0).model_copy(
            update={
                "asset_universe": ["AAA", "BBB", "CCC", "DDD", "EEE"],
                "experiment_mode": ExperimentMode.EVENT_STUDY,
            }
        )
    ).model_copy(update={"validation_stage": ValidationStage.FINAL_HOLDOUT})
    agent = BacktestingAgent(downloader=_synthetic_download)
    result = await agent.run(db_session, plan, persist=False)
    assert result.metrics.final_holdout_metrics is not None
    hold_start = date.fromisoformat(plan.period_exposure["finalHoldoutStart"])
    assert any(t.exit_date >= hold_start for t in result.trades)
