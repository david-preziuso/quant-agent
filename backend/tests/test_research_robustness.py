"""Steps B-D: robustness gates, regimes, S&P 500 universe, multiple testing."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.backtesting.agent import BacktestingAgent
from app.agents.backtesting.engine import (
    build_equity_curve,
    build_equity_curves,
    evaluate_rules,
    generate_trades_for_symbol,
    rules_mask,
)
from app.schemas.domain import (
    ConditionOperator,
    EntryRules,
    EvaluationStatus,
    ExitRules,
    FeatureName,
    PerformanceMetrics,
    ResearchPlan,
    SignalCondition,
    TradeRecord,
)
from app.services.event_study import run_event_study
from app.services.evidence_gates import GateState, evaluate_evidence_gates
from app.services.features import enrich_ohlcv
from app.services.multiple_testing import (
    TestingLedger,
    bh_discovery,
    deflated_sharpe,
    expected_max_sharpe,
)
from app.services.robustness import analyze_robustness, label_regimes
from tests.test_backtesting import _make_ohlcv, _synthetic_download, db_session  # noqa: F401

# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _strong_metrics(**over) -> PerformanceMetrics:
    """Metrics that pass every gate except those under test."""
    base = dict(
        total_return=0.4,
        cagr=0.05,
        sharpe=1.0,
        sortino=1.2,
        max_drawdown=-0.1,
        win_rate=0.55,
        n_trades=500,
        average_trade_return=0.004,
        volatility=0.15,
        benchmark_return=0.2,
        excess_return=0.2,
        event_count=500,
        independent_event_count=300,
        unique_assets=30,
        event_mean_excess_return=0.004,
        event_excess_ci_low=0.002,
        event_excess_ci_high=0.006,
        statistical_inference_available=True,
        in_sample_metrics={"event_count": 250.0, "event_mean_excess_return": 0.004},
        out_of_sample_metrics={
            "event_count": 120.0,
            "event_mean_excess_return": 0.003,
            "event_excess_ci_low": 0.001,
            "event_excess_ci_high": 0.005,
        },
        net_excess_return_5bps=0.15,
        robustness_summary={
            "windows_tested": 10.0,
            "windows_positive": 8.0,
            "window_positive_fraction": 0.8,
        },
        regime_breakdown={
            r: {"independent_event_count": 60.0, "mean_excess_return": 0.003}
            for r in ("BULL", "BEAR", "HIGH_VOL", "LOW_VOL")
        },
        independent_event_excess_pvalue=0.0005,
        sharpe_per_period=0.06,
        returns_skew=0.0,
        returns_kurtosis=3.0,
        n_return_periods=2500,
    )
    base.update(over)
    return PerformanceMetrics(**base)


def _gates(m: PerformanceMetrics, ledger: TestingLedger | None = None):
    r = evaluate_evidence_gates(m, ledger=ledger)
    return r, {g.name: g for g in r.gates}


# --------------------------------------------------------------------------
# B: robustness gate and classification
# --------------------------------------------------------------------------


def test_strong_result_is_promising():
    r, by = _gates(_strong_metrics())
    assert by["ROBUSTNESS"].state == GateState.PASS
    assert by["MULTIPLE_TESTING"].state == GateState.PASS
    assert r.classification == EvaluationStatus.PROMISING


def test_regime_dependent_effect_fails_robustness_and_is_not_promising():
    regimes = {
        "BULL": {"independent_event_count": 80.0, "mean_excess_return": 0.006},
        "BEAR": {"independent_event_count": 40.0, "mean_excess_return": -0.004},
    }
    r, by = _gates(_strong_metrics(regime_breakdown=regimes))
    assert by["ROBUSTNESS"].state == GateState.FAIL
    assert "REGIME_DEPENDENT" in r.risk_flags
    assert r.classification != EvaluationStatus.PROMISING


def test_unstable_across_years_fails_robustness():
    r, by = _gates(
        _strong_metrics(
            robustness_summary={"windows_tested": 10.0, "window_positive_fraction": 0.3}
        )
    )
    assert by["ROBUSTNESS"].state == GateState.FAIL
    assert "UNSTABLE_ACROSS_TIME" in r.risk_flags


def test_untested_bear_market_is_partial():
    regimes = {"BULL": {"independent_event_count": 80.0, "mean_excess_return": 0.005}}
    r, by = _gates(_strong_metrics(regime_breakdown=regimes))
    assert by["ROBUSTNESS"].state == GateState.PARTIAL
    assert "BEAR" in by["ROBUSTNESS"].detail
    assert r.classification != EvaluationStatus.PROMISING


def test_regime_labels_use_only_past_data():
    spy = _make_ohlcv(400, seed=5)
    base = label_regimes(spy)
    shocked = spy.copy()
    shocked.iloc[300:, shocked.columns.get_loc("close")] *= 0.5  # crash after day 300
    after = label_regimes(shocked)
    cutoff = spy.index[299]
    assert {d: v for d, v in base.items() if d <= cutoff} == {
        d: v for d, v in after.items() if d <= cutoff
    }


def test_analyze_robustness_windows_and_regimes():
    spy = _make_ohlcv(800, seed=9)
    days = list(spy.index[250:780:3])
    trades = [
        TradeRecord(
            symbol=f"S{i % 7}",
            entry_date=d,
            exit_date=d,
            side="LONG",
            entry_price=1.0,
            exit_price=1.01,
            return_pct=0.01,
            cost_bps=0,
            signal_date=d,
            excess_return_pct=0.002,
        )
        for i, d in enumerate(days)
    ]
    out = analyze_robustness(
        trades, spy, start=days[0], end=days[-1], sectors={"S0": "Energy", "S1": "Utilities"}
    )
    assert out["robustness_summary"]["windows_tested"] >= 2
    assert out["robustness_summary"]["window_positive_fraction"] == pytest.approx(1.0)
    assert sum(m["event_count"] for k, m in out["regime_breakdown"].items() if k in ("BULL", "BEAR")) > 0
    assert set(out["sector_breakdown"]) == {"Energy", "Utilities"}


@pytest.mark.asyncio
async def test_single_asset_plan_gets_holdout_split(db_session: AsyncSession):  # noqa: F811
    end = date.today()
    plan = ResearchPlan(
        hypothesis_id=uuid4(),
        asset_universe=["AAA"],
        required_features=[FeatureName.RETURN_5D],
        entry_rules=EntryRules(
            conditions=[
                SignalCondition(feature=FeatureName.RETURN_5D, operator=ConditionOperator.GT, value=0.0)
            ]
        ),
        exit_rules=ExitRules(holding_period_days=5),
        holding_period=5,
        backtest_start=end - timedelta(days=365),
        backtest_end=end,
        benchmark="SPY",
    )
    result = await BacktestingAgent(downloader=_synthetic_download).run(
        db_session, plan, persist=False
    )
    exposure = result.metrics.period_exposure or {}
    assert exposure.get("final_holdout_status") == "UNTOUCHED"
    hold_start = date.fromisoformat(exposure["finalHoldoutStart"])
    assert all(t.exit_date < hold_start for t in result.trades)
    assert result.metrics.out_of_sample_metrics is not None
    assert result.metrics.robustness_summary is not None


def test_event_study_reports_horizons_separately():
    bars = {f"S{i}": _make_ohlcv(300, seed=i) for i in range(3)}
    spy = _make_ohlcv(300, seed=99)
    rules = EntryRules(
        conditions=[
            SignalCondition(feature=FeatureName.RETURN_1D, operator=ConditionOperator.LT, value=-0.01)
        ]
    )
    trades, m = run_event_study(
        asset_universe=list(bars),
        bars_by_symbol=bars,
        entry_rules=rules,
        exit_rules=ExitRules(holding_period_days=5),
        benchmark_frame=spy,
    )
    assert trades and {t.horizon_days for t in trades} == {5}
    assert m.primary_horizon_days == 5
    assert {"1d", "3d", "5d", "10d"} <= set(m.horizon_breakdown or {})
    assert m.event_count == len(trades)


def test_stop_fills_at_gap_open():
    idx = [d.date() for d in pd.bdate_range("2024-01-01", periods=40)]
    close = np.full(40, 100.0)
    frame = pd.DataFrame(
        {"open": close.copy(), "high": close * 1.001, "low": close * 0.999, "close": close,
         "volume": np.full(40, 1e6)},
        index=idx,
    )
    # Signal on day 30 (big 1-day jump), enter day 31 at 110, gap down day 32.
    frame.loc[idx[30], ["open", "high", "low", "close"]] = [100.0, 110.0, 100.0, 110.0]
    frame.loc[idx[31], ["open", "high", "low", "close"]] = [110.0, 110.5, 109.5, 110.0]
    frame.loc[idx[32], ["open", "high", "low", "close"]] = [90.0, 91.0, 89.0, 90.5]
    for d in idx[33:]:  # stay flat afterwards so no new signal fires
        frame.loc[d, ["open", "high", "low", "close"]] = [90.5, 90.6, 90.4, 90.5]
    rules = EntryRules(
        conditions=[
            SignalCondition(feature=FeatureName.RETURN_1D, operator=ConditionOperator.GT, value=0.05)
        ]
    )
    trades = generate_trades_for_symbol(
        "X", frame, rules, ExitRules(holding_period_days=5, stop_loss_pct=0.05),
        transaction_cost_bps=0.0,
    )
    assert len(trades) == 1
    t = trades[0]
    assert t.entry_price == pytest.approx(110.0)
    assert t.exit_date == idx[32]
    assert t.exit_price == pytest.approx(90.0)  # the gap open, not the 104.5 stop level


# --------------------------------------------------------------------------
# C: universe and scaling
# --------------------------------------------------------------------------


def test_universe_merges_members_file(tmp_path):
    from app.services.universe import get_sector_map, load_universe

    (tmp_path / "members.yaml").write_text(
        "survivorship_biased: true\nas_of: '2026-01-01'\nmembers:\n"
        "  - {symbol: AAA, sector: Energy}\n  - {symbol: BRK-B, sector: Financials}\n"
    )
    cfg = tmp_path / "universe.yaml"
    cfg.write_text("name: t\nbenchmark: SPY\nmembers_file: members.yaml\nsymbols: [SPY, AAA]\n")
    u = load_universe(cfg)
    assert u["symbols"] == ["AAA", "BRK-B", "SPY"]
    assert u["survivorship_biased"] is True
    assert get_sector_map(cfg) == {"AAA": "Energy", "BRK-B": "Financials"}


def test_sp500_parser_handles_inline_cells():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "refresh_sp500.py"
    spec = importlib.util.spec_from_file_location("refresh_sp500", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    wiki = (
        '{| class="wikitable" id="constituents"\n|-\n! Symbol !! Security\n|-\n'
        "|| {{NyseSymbol|BRK.B}}\n|| [[Berkshire Hathaway]]\n|| Financials\n"
        "|| Insurance\n|| [[Omaha, Nebraska]]\n|| 2010-02-16\n|| 1\n|| 1839\n|-\n"
        "|| {{NyseSymbol|EME}}\n||  [[Emcor]]|| Industrials\n|| Construction\n"
        "|| [[Norwalk, Connecticut]]\n|| 2025-09-22\n|| 2\n|| 1994\n|}\n"
    )
    members = mod.parse(wiki)
    assert [m["symbol"] for m in members] == ["BRK-B", "EME"]
    assert members[1]["sector"] == "Industrials"
    assert members[1]["date_added"] == "2025-09-22"


def test_rules_mask_matches_rowwise_evaluation():
    frame = enrich_ohlcv(_make_ohlcv(200, seed=4))
    conds = [
        SignalCondition(feature=FeatureName.RETURN_1D, operator=ConditionOperator.LT, value=0.0),
        SignalCondition(
            feature=FeatureName.VOLUME_ZSCORE_30D,
            operator=ConditionOperator.BETWEEN,
            value=-1.0,
            value_high=1.0,
        ),
    ]
    for logic in ("AND", "OR"):
        mask = rules_mask(frame, conds, logic)
        rowwise = [evaluate_rules(frame.iloc[i], conds, logic) for i in range(len(frame))]
        assert mask.tolist() == rowwise


def test_equity_curve_not_truncated_by_late_listing():
    early = _make_ohlcv(300, start=date(2020, 1, 1), seed=1)
    late = _make_ohlcv(50, start=date(2021, 1, 4), seed=2)
    curve = build_equity_curve({"EARLY": early, "LATE": late}, [])
    assert curve[0].date == early.index[0]
    assert len(curve) == len(early.index.union(late.index))


def test_multi_cost_curves_match_single_cost_curves():
    start = date(2024, 1, 2)
    aaa = _make_ohlcv(160, start=start, seed=1, drift=0.002)
    spy = _make_ohlcv(160, start=start, seed=2)
    trades = generate_trades_for_symbol(
        "AAA",
        aaa,
        EntryRules(
            conditions=[
                SignalCondition(feature=FeatureName.RETURN_5D, operator=ConditionOperator.GT, value=0.0)
            ]
        ),
        ExitRules(holding_period_days=5),
    )
    multi = build_equity_curves({"AAA": aaa}, trades, (0.0, 5.0, 10.0), benchmark_frame=spy)
    for bps in (0.0, 5.0, 10.0):
        single = build_equity_curve(
            {"AAA": aaa}, trades, benchmark_frame=spy, transaction_cost_bps=bps
        )
        assert [p.equity for p in multi[bps]] == pytest.approx([p.equity for p in single])


# --------------------------------------------------------------------------
# D: multiple testing
# --------------------------------------------------------------------------


def test_bh_adjusted_pvalue_matches_hand_calculation():
    # Sorted p: 0.001, 0.01, 0.03, 0.2 (m=4). Adjusted for 0.03: min(0.03*4/3, 0.2*4/4) = 0.04
    sig, adj, m = bh_discovery(0.03, [0.2, 0.001, 0.01])
    assert m == 4
    assert adj == pytest.approx(0.04)
    assert sig  # 0.04 <= 0.10


def test_same_pvalue_stops_being_a_discovery_as_tests_accumulate():
    p = 0.01
    assert bh_discovery(p, [])[0]
    many_nulls = list(np.linspace(0.05, 1.0, 200))
    assert not bh_discovery(p, many_nulls)[0]


def test_deflated_sharpe_falls_with_more_trials():
    one = deflated_sharpe(0.05, 2500, 0.0, 3.0, n_trials=1, var_sharpe=0.001)
    many = deflated_sharpe(0.05, 2500, 0.0, 3.0, n_trials=500, var_sharpe=0.001)
    assert one is not None and many is not None
    assert many < one
    assert expected_max_sharpe(500, 0.001) > expected_max_sharpe(10, 0.001) > 0


def test_multiple_testing_gate_blocks_promising_after_many_trials():
    ledger = TestingLedger(pvalues=list(np.linspace(0.05, 1.0, 300)), sharpes_per_period=[0.0] * 300)
    r, by = _gates(_strong_metrics(independent_event_excess_pvalue=0.004), ledger)
    assert by["MULTIPLE_TESTING"].state == GateState.PARTIAL
    assert "NOT_SIGNIFICANT_AFTER_MULTIPLE_TESTING" in r.risk_flags
    assert r.classification != EvaluationStatus.PROMISING
    assert by["MULTIPLE_TESTING"].metrics["experiments_tested"] == 301.0


def test_multiple_testing_not_tested_without_pvalue():
    _, by = _gates(_strong_metrics(independent_event_excess_pvalue=None))
    assert by["MULTIPLE_TESTING"].state == GateState.NOT_TESTED


@pytest.mark.asyncio
async def test_backtest_requests_only_its_window_and_reuses_cache(db_session: AsyncSession):  # noqa: F811
    calls: list[tuple[str, str]] = []

    def counting(tickers, start, end):
        calls.append((start, end))
        return _synthetic_download(tickers, start, end)

    end = date.today()
    plan = ResearchPlan(
        hypothesis_id=uuid4(),
        asset_universe=["AAA"],
        required_features=[FeatureName.RETURN_5D],
        entry_rules=EntryRules(
            conditions=[
                SignalCondition(feature=FeatureName.RETURN_5D, operator=ConditionOperator.GT, value=0.0)
            ]
        ),
        exit_rules=ExitRules(holding_period_days=5),
        holding_period=5,
        backtest_start=end - timedelta(days=3 * 365),
        backtest_end=end,
        benchmark="SPY",
    )
    agent = BacktestingAgent(downloader=counting)
    await agent.run(db_session, plan, persist=False)
    assert len(calls) == 1
    requested_start = date.fromisoformat(calls[0][0])
    # Warm-up only: not the 1.7x trading-day inflation that requested decades.
    assert plan.backtest_start - timedelta(days=400) <= requested_start < plan.backtest_start
    await agent.run(db_session, plan, persist=False)
    assert len(calls) == 1  # second run served entirely from the DB


def test_leave_one_year_out_finds_an_edge_from_one_year():
    from app.services.robustness import leave_one_year_out

    def windows(means, n=10):
        return [
            {"start": f"{2015 + k}-01-01", "independent_event_count": n,
             "independent_mean_excess_return": m}
            for k, m in enumerate(means)
        ]

    steady = leave_one_year_out(windows([0.01, 0.02, 0.01, 0.015]))
    assert steady["survives_without_best_year"] == 1.0
    assert steady["best_year"] == 2016.0
    assert abs(steady["mean_without_best_year"] - 0.035 / 3) < 1e-12

    spike = leave_one_year_out(windows([0.10, -0.01, -0.01, 0.0]))
    assert spike["survives_without_best_year"] == 0.0 and spike["best_year"] == 2015.0
    assert spike["best_year_share"] > 1.0  # the other years net to a loss

    # Years without events are ignored; fewer than three years is untestable.
    assert leave_one_year_out(windows([0.01, 0.02]) + windows([0.0], n=0)) is None
    assert leave_one_year_out(None) is None
