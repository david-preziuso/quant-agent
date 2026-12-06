"""Deterministic backtest executor — no look-ahead, no LLM."""

from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from app.schemas.domain import (
    ConditionOperator,
    EntryRules,
    EquityPoint,
    ExitRules,
    FeatureName,
    ResearchPlan,
    SignalCondition,
    TradeRecord,
)
from app.services.features import enrich_ohlcv
from app.services.metrics import compute_performance_metrics


def feature_column(feature: FeatureName) -> str:
    """Map FeatureName enum to enrich_ohlcv column name."""
    return feature.value.lower()


def evaluate_condition(row: pd.Series, condition: SignalCondition) -> bool:
    col = feature_column(condition.feature)
    if col not in row.index:
        return False
    val = row[col]
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return False
    v = float(val)
    op = condition.operator
    if op == ConditionOperator.GT:
        return v > condition.value
    if op == ConditionOperator.GTE:
        return v >= condition.value
    if op == ConditionOperator.LT:
        return v < condition.value
    if op == ConditionOperator.LTE:
        return v <= condition.value
    if op == ConditionOperator.EQ:
        return np.isclose(v, condition.value)
    if op == ConditionOperator.BETWEEN:
        high = condition.value_high
        if high is None:
            return False
        return condition.value <= v <= high
    return False


def evaluate_rules(row: pd.Series, conditions: list[SignalCondition], logic: str) -> bool:
    if not conditions:
        return False
    results = [evaluate_condition(row, c) for c in conditions]
    if logic.upper() == "OR":
        return any(results)
    return all(results)


def _entry_price(frame: pd.DataFrame, idx: int) -> float | None:
    """Prefer next open; fall back to close if open unavailable."""
    row = frame.iloc[idx]
    open_px = row.get("open")
    if open_px is not None and not (isinstance(open_px, float) and np.isnan(open_px)):
        return float(open_px)
    close_px = row.get("close")
    if close_px is not None and not (isinstance(close_px, float) and np.isnan(close_px)):
        return float(close_px)
    return None


def side_gross_return(side: str, entry_px: float, exit_px: float) -> float:
    """Unlevered gross return for a unit-notional position.

    A short sold at ``entry_px`` and covered at ``exit_px`` earns
    ``1 - exit/entry`` (not ``entry/exit - 1``, which overstates gains and
    understates losses).
    """
    if side == "LONG":
        return exit_px / entry_px - 1.0
    return 1.0 - exit_px / entry_px


def _as_date(value: Any) -> date:
    if isinstance(value, date) and not isinstance(value, pd.Timestamp):
        return value
    return pd.Timestamp(value).date()


def generate_trades_for_symbol(
    symbol: str,
    frame: pd.DataFrame,
    entry_rules: EntryRules,
    exit_rules: ExitRules,
    *,
    transaction_cost_bps: float = 5.0,
    backtest_start: date | None = None,
    backtest_end: date | None = None,
) -> list[TradeRecord]:
    """
    Generate trades for one symbol.

    Signal on day T uses features known at close T; enter at next open
    (or next close if open unavailable). Exit after holding_period_days
    at the exit day's close (inclusive hold length).
    """
    if frame is None or frame.empty:
        return []

    enriched = enrich_ohlcv(frame)
    enriched = enriched.sort_index()
    dates = [_as_date(d) for d in enriched.index]

    trades: list[TradeRecord] = []
    i = 0
    n = len(enriched)
    hold = max(int(exit_rules.holding_period_days), 1)
    cost_frac = transaction_cost_bps / 10_000.0
    side = entry_rules.side

    while i < n - 1:
        d = dates[i]
        if backtest_start is not None and d < backtest_start:
            i += 1
            continue
        if backtest_end is not None and d > backtest_end:
            break

        row = enriched.iloc[i]
        if not evaluate_rules(row, entry_rules.conditions, entry_rules.logic):
            i += 1
            continue

        entry_idx = i + 1
        if entry_idx >= n:
            break
        entry_d = dates[entry_idx]
        if backtest_end is not None and entry_d > backtest_end:
            break

        entry_px = _entry_price(enriched, entry_idx)
        if entry_px is None or entry_px <= 0:
            i += 1
            continue

        # Inclusive holding: enter day 0, exit close of day hold-1
        exit_idx = entry_idx + hold - 1
        if exit_idx >= n:
            break
        exit_d = dates[exit_idx]
        if backtest_end is not None and exit_d > backtest_end:
            # Clamp exit to last day within window if possible
            while exit_idx > entry_idx and dates[exit_idx] > backtest_end:
                exit_idx -= 1
            if dates[exit_idx] > backtest_end:
                break
            exit_d = dates[exit_idx]

        exit_px = float(enriched.iloc[exit_idx]["close"])
        if exit_px <= 0 or np.isnan(exit_px):
            i = exit_idx + 1
            continue

        # Optional stop / take-profit using high/low after entry (no look-ahead on entry day open)
        if exit_rules.stop_loss_pct is not None or exit_rules.take_profit_pct is not None:
            for j in range(entry_idx, exit_idx + 1):
                high = float(enriched.iloc[j]["high"])
                low = float(enriched.iloc[j]["low"])
                if side == "LONG":
                    if (
                        exit_rules.stop_loss_pct is not None
                        and low <= entry_px * (1.0 - exit_rules.stop_loss_pct)
                    ):
                        exit_idx = j
                        exit_d = dates[j]
                        exit_px = entry_px * (1.0 - exit_rules.stop_loss_pct)
                        break
                    if (
                        exit_rules.take_profit_pct is not None
                        and high >= entry_px * (1.0 + exit_rules.take_profit_pct)
                    ):
                        exit_idx = j
                        exit_d = dates[j]
                        exit_px = entry_px * (1.0 + exit_rules.take_profit_pct)
                        break
                else:  # SHORT
                    if (
                        exit_rules.stop_loss_pct is not None
                        and high >= entry_px * (1.0 + exit_rules.stop_loss_pct)
                    ):
                        exit_idx = j
                        exit_d = dates[j]
                        exit_px = entry_px * (1.0 + exit_rules.stop_loss_pct)
                        break
                    if (
                        exit_rules.take_profit_pct is not None
                        and low <= entry_px * (1.0 - exit_rules.take_profit_pct)
                    ):
                        exit_idx = j
                        exit_d = dates[j]
                        exit_px = entry_px * (1.0 - exit_rules.take_profit_pct)
                        break

        gross = side_gross_return(side, entry_px, exit_px)
        # Round-trip costs: entry + exit
        net = gross - 2.0 * cost_frac

        trades.append(
            TradeRecord(
                symbol=symbol.upper(),
                entry_date=entry_d,
                exit_date=exit_d,
                side=side,
                entry_price=entry_px,
                exit_price=exit_px,
                return_pct=net,
                cost_bps=transaction_cost_bps * 2.0,
            )
        )
        # No overlapping trades for the same symbol
        i = exit_idx + 1

    return trades


def _position_daily_return(
    frame: pd.DataFrame,
    date_to_idx: dict[date, int],
    trade: TradeRecord,
    day: date,
    cost_bps: float,
) -> float | None:
    """Mark-to-market daily return for an open trade on `day`."""
    if day < trade.entry_date or day > trade.exit_date:
        return None
    if day not in date_to_idx:
        return None
    idx = date_to_idx[day]
    cost_frac = cost_bps / 10_000.0
    close = float(frame.iloc[idx]["close"])
    side_sign = 1.0 if trade.side == "LONG" else -1.0

    if trade.entry_date == trade.exit_date == day:
        # Single-day hold: entry price to exit price, both sides' costs.
        # Computed from prices so cost scenarios can re-mark the curve.
        return side_gross_return(trade.side, trade.entry_price, trade.exit_price) - 2.0 * cost_frac

    if day == trade.entry_date:
        # From entry price (open) to close; deduct entry cost
        ret = side_sign * (close / trade.entry_price - 1.0) - cost_frac
        return ret

    prev_close = float(frame.iloc[idx - 1]["close"])
    if day == trade.exit_date:
        # From prior close to exit price; deduct exit cost
        ret = side_sign * (trade.exit_price / prev_close - 1.0) - cost_frac
        return ret

    ret = side_sign * (close / prev_close - 1.0)
    return ret


def build_equity_curve(
    bars_by_symbol: dict[str, pd.DataFrame],
    trades: list[TradeRecord],
    *,
    benchmark_frame: pd.DataFrame | None = None,
    backtest_start: date | None = None,
    backtest_end: date | None = None,
    transaction_cost_bps: float = 5.0,
) -> list[EquityPoint]:
    """Equal-weight portfolio of open positions; cash (0 return) when flat."""
    if not bars_by_symbol and benchmark_frame is None:
        return []

    calendars: list[pd.DatetimeIndex] = []
    normalized: dict[str, pd.DataFrame] = {}
    for sym, frame in bars_by_symbol.items():
        if frame is None or frame.empty:
            continue
        f = frame.sort_index().copy()
        f.index = pd.to_datetime(f.index)
        normalized[sym.upper()] = f
        calendars.append(f.index)

    if benchmark_frame is not None and not benchmark_frame.empty:
        bf = benchmark_frame.sort_index().copy()
        bf.index = pd.to_datetime(bf.index)
        calendars.append(bf.index)
    else:
        bf = None

    if not calendars:
        return []

    # Prefer intersection of asset calendars when multiple; else use available
    if len(normalized) >= 1:
        common = calendars[0]
        for cal in calendars[1 : len(normalized)]:
            common = common.intersection(cal)
        calendar = common
    else:
        calendar = calendars[0]

    calendar = calendar.sort_values()
    dates = [ts.date() for ts in calendar]
    if backtest_start is not None:
        dates = [d for d in dates if d >= backtest_start]
    if backtest_end is not None:
        dates = [d for d in dates if d <= backtest_end]
    if not dates:
        return []

    # Precompute date lists per symbol
    sym_dates: dict[str, dict[date, int]] = {
        sym: {ts.date(): i for i, ts in enumerate(frame.index)}
        for sym, frame in normalized.items()
    }

    equity = 1.0
    bench_equity = 1.0
    curve: list[EquityPoint] = []
    prev_bench_close: float | None = None

    # Index trades by the curve days they are open, so each day only visits
    # its open positions (O(total holding days), not O(days x trades)).
    active: dict[date, list[TradeRecord]] = {}
    if trades:
        import bisect

        for trade in trades:
            lo = bisect.bisect_left(dates, trade.entry_date)
            hi = bisect.bisect_right(dates, trade.exit_date)
            for k in range(lo, hi):
                active.setdefault(dates[k], []).append(trade)

    for d in dates:
        pos_returns: list[float] = []
        for trade in active.get(d, ()):
            sym = trade.symbol.upper()
            frame = normalized.get(sym)
            if frame is None:
                continue
            ret = _position_daily_return(
                frame,
                sym_dates[sym],
                trade,
                d,
                transaction_cost_bps,
            )
            if ret is not None:
                pos_returns.append(ret)

        day_ret = float(np.mean(pos_returns)) if pos_returns else 0.0
        equity *= 1.0 + day_ret

        # Benchmark buy-and-hold close-to-close
        if bf is not None:
            ts = pd.Timestamp(d)
            if ts in bf.index:
                bclose = float(bf.loc[ts, "close"])
                if prev_bench_close is not None and prev_bench_close > 0:
                    bench_equity *= bclose / prev_bench_close
                prev_bench_close = bclose

        curve.append(
            EquityPoint(date=d, equity=equity, benchmark_equity=bench_equity)
        )

    return curve


def run_backtest(
    plan: ResearchPlan,
    bars_by_symbol: dict[str, pd.DataFrame],
    *,
    benchmark_frame: pd.DataFrame | None = None,
) -> tuple[list[TradeRecord], list[EquityPoint]]:
    """Execute a research plan against provided OHLCV frames."""
    all_trades: list[TradeRecord] = []
    for symbol in plan.asset_universe:
        key = symbol.upper()
        frame = bars_by_symbol.get(key)
        if frame is None or frame.empty:
            continue
        # Restrict frame to end date but keep warmup history before start
        f = frame.sort_index().copy()
        if plan.backtest_end is not None:
            f = f[pd.to_datetime(f.index).date <= plan.backtest_end]
        trades = generate_trades_for_symbol(
            key,
            f,
            plan.entry_rules,
            plan.exit_rules,
            transaction_cost_bps=plan.transaction_cost_bps,
            backtest_start=plan.backtest_start,
            backtest_end=plan.backtest_end,
        )
        all_trades.extend(trades)

    all_trades.sort(key=lambda t: (t.entry_date, t.symbol))

    # Bars for equity MTM: include only symbols we traded / planned
    equity_bars = {
        s.upper(): bars_by_symbol[s.upper()]
        for s in plan.asset_universe
        if s.upper() in bars_by_symbol
    }
    curve = build_equity_curve(
        equity_bars,
        all_trades,
        benchmark_frame=benchmark_frame,
        backtest_start=plan.backtest_start,
        backtest_end=plan.backtest_end,
        transaction_cost_bps=plan.transaction_cost_bps,
    )
    return all_trades, curve


def backtest_result_metrics(
    trades: list[TradeRecord],
    equity_curve: list[EquityPoint],
):
    return compute_performance_metrics(equity_curve, trades)
