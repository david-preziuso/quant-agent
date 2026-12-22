"""Each trade against its own sector: is the edge the rule's, or the sector's?"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.schemas.domain import PerformanceMetrics, TradeRecord
from app.services.beta import BETA_COLUMN
from app.services.evidence_gates import evaluate_evidence_gates
from app.services.sector_comparison import compare_with_sector, sector_excess_returns

DAYS = pd.bdate_range("2024-01-01", periods=300)
PEERS = [f"T{i}" for i in range(8)]
SECTORS = {**{s: "Tech" for s in PEERS}, "OIL": "Energy"}


def _frame(total: float, *, entry: int = 10, hold: int = 5, **cols) -> pd.DataFrame:
    """Flat at 100, then ``total`` higher from the exit day of the window on."""
    close = np.full(len(DAYS), 100.0)
    close[entry + hold - 1 :] = 100.0 * (1 + total)
    return pd.DataFrame({"open": 100.0, "close": close, **cols}, index=DAYS)


def _trade(symbol="T0", *, net=0.10, bench=0.02, beta=1.0, side="LONG", entry=10, hold=5):
    sign = 1 if side == "LONG" else -1
    return TradeRecord(
        symbol=symbol, side=side, entry_price=100.0, exit_price=100.0 * (1 + net), cost_bps=0,
        signal_date=DAYS[entry - 1].date(), entry_date=DAYS[entry].date(),
        exit_date=DAYS[entry + hold - 1].date(), horizon_days=hold, return_pct=sign * net,
        benchmark_return_pct=bench, hedge_beta=beta,
        excess_return_pct=sign * (net - beta * bench),
    )


def test_excess_is_over_the_other_stocks_in_the_sector():
    bars = {s: _frame(0.06) for s in PEERS} | {"T0": _frame(0.10), "OIL": _frame(0.50)}
    # Peers gained 6%: the stock's own 10% and the oil stock are not in the average.
    assert sector_excess_returns([_trade()], bars, SECTORS) == [pytest.approx(0.04)]


def test_a_short_is_compared_with_shorting_the_sector():
    bars = {s: _frame(-0.06) for s in PEERS} | {"T0": _frame(-0.10)}
    t = _trade(net=-0.10, side="SHORT")
    assert sector_excess_returns([t], bars, SECTORS) == [pytest.approx(0.04)]


def test_peers_are_hedged_with_their_own_beta():
    # A calm stock (beta 0.5) and wild peers (beta 1.5) that all move exactly
    # with the market have no edge over each other.
    bars = {s: _frame(0.15, **{BETA_COLUMN: 1.5}) for s in PEERS}
    bars["T0"] = _frame(0.05, **{BETA_COLUMN: 0.5})
    t = _trade(net=0.05, bench=0.10, beta=0.5)
    assert sector_excess_returns([t], bars, SECTORS) == [pytest.approx(0.0)]


def test_only_index_members_on_the_entry_day_are_peers():
    member = np.ones(len(DAYS), dtype=bool)
    later = member.copy()
    later[:50] = False  # joined the index after the trade, having soared
    bars = {s: _frame(0.06, index_member=member) for s in PEERS}
    bars["T7"] = _frame(2.0, index_member=later)
    assert sector_excess_returns([_trade()], bars, SECTORS) == [pytest.approx(0.04)]


def test_a_peer_that_stops_trading_stays_in_the_average():
    bars = {s: _frame(0.0) for s in PEERS}
    failed = _frame(0.0).iloc[:13].copy()  # last bar inside the window
    failed.iloc[-1, failed.columns.get_loc("close")] = 30.0
    bars["T7"] = failed
    # Seven peers: six flat, one down 70% -> average -10%, or -12% after the hedge.
    assert sector_excess_returns([_trade()], bars, SECTORS) == [pytest.approx(0.08 + 0.12)]


def test_no_yardstick_without_enough_peers_or_a_sector():
    few = {s: _frame(0.0) for s in PEERS[:4]}
    assert sector_excess_returns([_trade()], few, SECTORS) == [None]
    assert compare_with_sector([_trade()], few, SECTORS) is None
    assert compare_with_sector([_trade("ZZZ")], {"ZZZ": _frame(0.1)}, SECTORS) is None
    assert compare_with_sector([], {}, SECTORS) is None


def _sector_that_beats_the_market(edge: float):
    """Every stock drifts +0.1%/day with noise; the market is flat; T0 adds ``edge``."""
    rng = np.random.default_rng(3)
    bars = {}
    for s in PEERS:
        r = 0.001 + rng.normal(0, 0.002, len(DAYS)) + (edge if s == "T0" else 0.0)
        close = 100 * np.cumprod(1 + r)
        bars[s] = pd.DataFrame({"open": np.r_[100.0, close[:-1]], "close": close}, index=DAYS)
    trades = []
    for e in range(5, 290, 6):
        f = bars["T0"]
        net = float(f["close"].iloc[e + 4] / f["open"].iloc[e] - 1)
        trades.append(_trade(net=net, bench=0.0, entry=e))
    return trades, bars


def test_summary_separates_a_sector_effect_from_a_real_edge():
    ride = compare_with_sector(*_sector_that_beats_the_market(0.0), SECTORS)
    assert ride["market_mean_excess"] > 0.003  # looks like an edge over the market ...
    assert abs(ride["mean_excess"]) < 0.002 and ride["pvalue"] > 0.05  # ... but is the sector
    assert ride["coverage"] == 1.0 and ride["ci_low"] < 0 < ride["ci_high"]

    real = compare_with_sector(*_sector_that_beats_the_market(0.002), SECTORS)
    assert real["mean_excess"] == pytest.approx(0.01, abs=0.003)
    assert real["pvalue"] < 0.01


# --- reported, not graded --------------------------------------------------------


def _metrics(sector: dict | None) -> PerformanceMetrics:
    return PerformanceMetrics(
        total_return=0.2, cagr=0.1, sharpe=1, sortino=1, max_drawdown=-0.05, win_rate=0.5,
        n_trades=100, average_trade_return=0.01, volatility=0.1, benchmark_return=0.1,
        excess_return=0.1, event_count=100, unique_assets=20, event_mean_excess_return=0.01,
        event_excess_ci_low=0.002, event_excess_ci_high=0.018, independent_event_count=60,
        statistical_inference_available=True, sector_comparison=sector,
    )


def test_sector_effect_is_flagged_without_changing_the_verdict():
    plain = evaluate_evidence_gates(_metrics(None))
    flagged = evaluate_evidence_gates(
        _metrics({"mean_excess": -0.001, "market_mean_excess": 0.01, "pvalue": 0.7})
    )
    beats = evaluate_evidence_gates(_metrics({"mean_excess": 0.005, "market_mean_excess": 0.01}))
    assert "EDGE_IS_SECTOR_EFFECT" in flagged.risk_flags
    assert "EDGE_IS_SECTOR_EFFECT" not in beats.risk_flags
    for r in (flagged, beats):
        assert (r.classification, r.score) == (plain.classification, plain.score)
        assert [g.state for g in r.gates] == [g.state for g in plain.gates]
    stat = next(g for g in flagged.gates if g.name == "STATISTICAL_EVIDENCE")
    assert "own sector" in stat.detail
