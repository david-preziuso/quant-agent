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
from app.services.beta import beta_at_signal, betas_for
from app.services.features import enrich_ohlcv
from app.services.metrics import compute_performance_metrics
from app.services.transaction_costs import borrow_cost_frac, daily_borrow_frac


INDEX_MEMBER_COLUMN = "index_member"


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


def rules_mask(frame: pd.DataFrame, conditions: list[SignalCondition], logic: str) -> np.ndarray:
    """Vectorised ``evaluate_rules`` over every row (NaN / missing column = False)."""
    n = len(frame)
    if not conditions:
        return np.zeros(n, dtype=bool)
    masks = []
    for c in conditions:
        col = feature_column(c.feature)
        if col not in frame.columns:
            masks.append(np.zeros(n, dtype=bool))
            continue
        v = pd.to_numeric(frame[col], errors="coerce").to_numpy(dtype=float)
        ok = np.isfinite(v)
        op = c.operator
        with np.errstate(invalid="ignore"):
            if op == ConditionOperator.GT:
                m = v > c.value
            elif op == ConditionOperator.GTE:
                m = v >= c.value
            elif op == ConditionOperator.LT:
                m = v < c.value
            elif op == ConditionOperator.LTE:
                m = v <= c.value
            elif op == ConditionOperator.EQ:
                m = np.isclose(v, c.value)
            elif op == ConditionOperator.BETWEEN and c.value_high is not None:
                m = (v >= c.value) & (v <= c.value_high)
            else:
                m = np.zeros(n, dtype=bool)
        masks.append(m & ok)
    stacked = np.vstack(masks)
    out = stacked.any(axis=0) if logic.upper() == "OR" else stacked.all(axis=0)
    # Point-in-time universe: no signal on dates the asset was outside the index.
    if INDEX_MEMBER_COLUMN in frame.columns:
        out = out & frame[INDEX_MEMBER_COLUMN].fillna(False).to_numpy(dtype=bool)
    return out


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
    benchmark_close: pd.Series | None = None,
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
    signal = rules_mask(enriched, entry_rules.conditions, entry_rules.logic)
    opens = pd.to_numeric(enriched["open"], errors="coerce").to_numpy(dtype=float)
    highs = pd.to_numeric(enriched["high"], errors="coerce").to_numpy(dtype=float)
    lows = pd.to_numeric(enriched["low"], errors="coerce").to_numpy(dtype=float)
    closes = pd.to_numeric(enriched["close"], errors="coerce").to_numpy(dtype=float)
    i = 0
    n = len(enriched)
    hold = max(int(exit_rules.holding_period_days), 1)
    cost_frac = transaction_cost_bps / 10_000.0
    side = entry_rules.side
    betas = betas_for(enriched, benchmark_close) if benchmark_close is not None else None

    while i < n - 1:
        d = dates[i]
        if backtest_start is not None and d < backtest_start:
            i += 1
            continue
        if backtest_end is not None and d > backtest_end:
            break

        if not signal[i]:
            nxt = np.flatnonzero(signal[i:])
            if len(nxt) == 0:
                break
            i += int(nxt[0])
            continue

        entry_idx = i + 1
        if entry_idx >= n:
            break
        entry_d = dates[entry_idx]
        if backtest_end is not None and entry_d > backtest_end:
            break

        o = opens[entry_idx]
        c = closes[entry_idx]
        entry_px = float(o) if np.isfinite(o) else (float(c) if np.isfinite(c) else None)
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

        exit_px = float(closes[exit_idx])
        if exit_px <= 0 or np.isnan(exit_px):
            i = exit_idx + 1
            continue

        # Optional stop / take-profit using high/low after entry. If a later
        # day opens beyond a level (overnight gap), fill at that open: a stop
        # cannot be filled at a price the market never traded.
        if exit_rules.stop_loss_pct is not None or exit_rules.take_profit_pct is not None:
            sl = exit_rules.stop_loss_pct
            tp = exit_rules.take_profit_pct
            if side == "LONG":
                stop_px = entry_px * (1.0 - sl) if sl is not None else None
                tp_px = entry_px * (1.0 + tp) if tp is not None else None
            else:
                stop_px = entry_px * (1.0 + sl) if sl is not None else None
                tp_px = entry_px * (1.0 - tp) if tp is not None else None
            for j in range(entry_idx, exit_idx + 1):
                high = float(highs[j])
                low = float(lows[j])
                fill: float | None = None
                if j > entry_idx:
                    open_j = float(opens[j])
                    if np.isfinite(open_j):
                        if side == "LONG":
                            if stop_px is not None and open_j <= stop_px:
                                fill = open_j
                            elif tp_px is not None and open_j >= tp_px:
                                fill = open_j
                        else:
                            if stop_px is not None and open_j >= stop_px:
                                fill = open_j
                            elif tp_px is not None and open_j <= tp_px:
                                fill = open_j
                if fill is None:
                    # Stop checked before take-profit (conservative when both hit).
                    if side == "LONG":
                        if stop_px is not None and low <= stop_px:
                            fill = stop_px
                        elif tp_px is not None and high >= tp_px:
                            fill = tp_px
                    else:
                        if stop_px is not None and high >= stop_px:
                            fill = stop_px
                        elif tp_px is not None and low <= tp_px:
                            fill = tp_px
                if fill is not None:
                    exit_idx = j
                    exit_d = dates[j]
                    exit_px = fill
                    break

        gross = side_gross_return(side, entry_px, exit_px)
        # Round-trip costs: entry + exit, plus borrow for shorts.
        net = gross - 2.0 * cost_frac - borrow_cost_frac(side, exit_idx - entry_idx + 1)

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
                hedge_beta=beta_at_signal(betas, entry_idx) if betas is not None else None,
            )
        )
        # No overlapping trades for the same symbol
        i = exit_idx + 1

    return trades


def _position_daily_parts(
    closes: np.ndarray,
    date_to_idx: dict[date, int],
    trade: TradeRecord,
    day: date,
) -> tuple[float, float] | None:
    """(gross mark-to-market return, cost units) for an open trade on ``day``.

    Cost units count one-way transactions that day (entry=1, exit=1,
    same-day round trip=2); net = gross - units * cost_frac.
    """
    if day < trade.entry_date or day > trade.exit_date:
        return None
    idx = date_to_idx.get(day)
    if idx is None:
        return None
    side_sign = 1.0 if trade.side == "LONG" else -1.0
    if trade.entry_date == trade.exit_date == day:
        return side_gross_return(trade.side, trade.entry_price, trade.exit_price), 2.0
    if day == trade.entry_date:
        return side_sign * (float(closes[idx]) / trade.entry_price - 1.0), 1.0
    prev_close = float(closes[idx - 1])
    if day == trade.exit_date:
        return side_sign * (trade.exit_price / prev_close - 1.0), 1.0
    return side_sign * (float(closes[idx]) / prev_close - 1.0), 0.0


def _position_daily_return(
    closes: np.ndarray,
    date_to_idx: dict[date, int],
    trade: TradeRecord,
    day: date,
    cost_bps: float,
) -> float | None:
    """Mark-to-market daily return (net of costs) for an open trade on ``day``."""
    parts = _position_daily_parts(closes, date_to_idx, trade, day)
    if parts is None:
        return None
    return parts[0] - parts[1] * cost_bps / 10_000.0


def build_equity_curves(
    bars_by_symbol: dict[str, pd.DataFrame],
    trades: list[TradeRecord],
    cost_bps_list: list[float] | tuple[float, ...],
    *,
    benchmark_frame: pd.DataFrame | None = None,
    backtest_start: date | None = None,
    backtest_end: date | None = None,
) -> dict[float, list[EquityPoint]]:
    """Equal-weight curves at several cost levels from one mark-to-market pass.

    Daily portfolio return = mean over open positions of (gross - units*cost),
    which is linear in cost, so every cost level shares the same pass.

    With a benchmark, each point also carries ``hedged_equity``: the same
    portfolio with every position paired with an opposite benchmark position
    of ``hedge_beta`` units (long stock / short SPY, or short stock / long
    SPY). Its daily return is the mean over open positions of
    (gross - side * beta * benchmark return over the same interval - units*cost),
    and 0 when flat, so it measures the idea's own edge without the market's
    moves. Costs of the benchmark leg are not charged.
    """
    out: dict[float, list[EquityPoint]] = {float(b): [] for b in cost_bps_list}
    if not bars_by_symbol and benchmark_frame is None:
        return out

    calendars: list[pd.DatetimeIndex] = []
    normalized: dict[str, pd.DataFrame] = {}
    traded = {t.symbol.upper() for t in trades}
    has_benchmark = benchmark_frame is not None and not benchmark_frame.empty
    for sym, frame in bars_by_symbol.items():
        if frame is None or frame.empty:
            continue
        # With a benchmark calendar, only traded symbols are ever marked.
        if has_benchmark and sym.upper() not in traded:
            continue
        f = frame[["close"]].sort_index()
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
        return out

    # Trading calendar: the benchmark's when available, else the union of
    # asset calendars. (An intersection would truncate a large universe to
    # its most recently listed member.)
    if bf is not None:
        calendar = bf.index
    else:
        calendar = calendars[0]
        for cal in calendars[1:]:
            calendar = calendar.union(cal)
    dates = list(calendar.sort_values().date)
    if backtest_start is not None:
        dates = [d for d in dates if d >= backtest_start]
    if backtest_end is not None:
        dates = [d for d in dates if d <= backtest_end]
    if not dates:
        return out

    sym_dates = {
        sym: dict(zip(frame.index.date, range(len(frame)))) for sym, frame in normalized.items()
    }
    sym_closes = {sym: frame["close"].to_numpy(dtype=float) for sym, frame in normalized.items()}
    bench_close = (
        dict(zip(bf.index.date, bf["close"].astype(float))) if bf is not None else {}
    )
    bench_open = (
        dict(zip(bf.index.date, bf["open"].astype(float)))
        if bf is not None and "open" in bf.columns
        else {}
    )

    # Index trades by the curve days they are open (O(total holding days)).
    import bisect

    active: dict[date, list[TradeRecord]] = {}
    for trade in trades:
        lo = bisect.bisect_left(dates, trade.entry_date)
        hi = bisect.bisect_right(dates, trade.exit_date)
        for k in range(lo, hi):
            active.setdefault(dates[k], []).append(trade)

    costs = [(float(b), float(b) / 10_000.0) for b in cost_bps_list]
    equity = {b: 1.0 for b, _ in costs}
    hedged = {b: 1.0 for b, _ in costs}
    bench_equity = 1.0
    prev_bench_close: float | None = None
    for d in dates:
        bclose = bench_close.get(d) if bf is not None else None
        # Benchmark return close-to-close (held overnight) and open-to-close
        # (a position entered at today's open).
        b_cc = (
            bclose / prev_bench_close - 1.0
            if bclose is not None and prev_bench_close
            else 0.0
        )
        bopen = bench_open.get(d)
        b_oc = (
            bclose / bopen - 1.0
            if bclose is not None and bopen is not None and np.isfinite(bopen) and bopen > 0
            else b_cc
        )
        g_sum = 0.0
        h_sum = 0.0
        u_sum = 0.0
        k = 0
        for trade in active.get(d, ()):
            sym = trade.symbol.upper()
            closes = sym_closes.get(sym)
            if closes is None:
                continue
            parts = _position_daily_parts(closes, sym_dates[sym], trade, d)
            if parts is None:
                continue
            side_sign = 1.0 if trade.side == "LONG" else -1.0
            beta = trade.hedge_beta if trade.hedge_beta is not None else 1.0
            b_ret = beta * (b_oc if d == trade.entry_date else b_cc)
            borrow = daily_borrow_frac(trade.side)
            g_sum += parts[0] - borrow
            h_sum += parts[0] - borrow - side_sign * b_ret
            u_sum += parts[1]
            k += 1

        if bclose is not None:
            if prev_bench_close is not None and prev_bench_close > 0:
                bench_equity *= bclose / prev_bench_close
            prev_bench_close = bclose

        for b, frac in costs:
            day_ret = (g_sum - u_sum * frac) / k if k else 0.0
            equity[b] *= 1.0 + day_ret
            if bf is not None:
                hedged[b] *= 1.0 + ((h_sum - u_sum * frac) / k if k else 0.0)
            out[b].append(
                EquityPoint(
                    date=d,
                    equity=equity[b],
                    benchmark_equity=bench_equity,
                    hedged_equity=hedged[b] if bf is not None else None,
                )
            )
    return out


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
    return build_equity_curves(
        bars_by_symbol,
        trades,
        [transaction_cost_bps],
        benchmark_frame=benchmark_frame,
        backtest_start=backtest_start,
        backtest_end=backtest_end,
    )[float(transaction_cost_bps)]


def run_backtest(
    plan: ResearchPlan,
    bars_by_symbol: dict[str, pd.DataFrame],
    *,
    benchmark_frame: pd.DataFrame | None = None,
) -> tuple[list[TradeRecord], list[EquityPoint]]:
    """Execute a research plan against provided OHLCV frames."""
    all_trades: list[TradeRecord] = []
    bench_close = (
        benchmark_frame["close"]
        if benchmark_frame is not None and not benchmark_frame.empty
        else None
    )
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
            benchmark_close=bench_close,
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
