"""Paper portfolio: a simulated book of the ledger's live calls. No real money.

The book is a pure function of the ledger (what was called, when, and how it
ended) and daily prices. The rules are fixed in ``PaperRules`` and below:

- Only live calls are traded: exported before their entry date and not
  withdrawn before it. Backfilled calls never enter the book.
- Each trade gets 1/``max_positions`` of the book's value at the previous
  close, bought (or sold short) at the entry day's open. No leverage: a trade
  is cut to the cash that is left.
- When more calls arrive than there are free slots, a hash of the call decides
  the order, so neither the alphabet nor hindsight does. One position per stock.
- A position is closed at the close of its last holding day and settles at the
  net return recorded in the ledger, which already includes costs. Until then
  it is marked at the daily close less the rule's minimum round-trip cost, so
  past values do not change when the final cost becomes known.
- A call withdrawn on or after its entry date stays in the book to its
  scheduled exit. Withdrawing a call cannot remove a loss.
- Idle cash earns nothing. Positions are not hedged in the book; the verdict
  uses the beta-hedged excess instead.

The control book copies every trade (same day in, same day out, same side,
same cost) but in a stock picked at random from the rule's universe. Picks
use only what was known at entry and a fixed seed.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from app.agents.backtesting.engine import _as_date, side_gross_return
from app.services.event_study import _col, _px
from app.services.forward_tracking import CLOSED, ForwardSpec
from app.services.paper_ledger import Ledger, LedgerCall
from app.services.transaction_costs import borrow_cost_frac, tradable_mask


@dataclass(frozen=True)
class PaperRules:
    starting_capital: float = 100_000.0
    max_positions: int = 20
    idle_cash_rate: float = 0.0
    control_seed: int = 20270104


RULES = PaperRules()


class SymbolPrices:
    """One stock's daily opens and closes, looked up by date."""

    def __init__(self, frame: pd.DataFrame) -> None:
        frame = frame.sort_index()
        self.dates = [_as_date(d) for d in frame.index]
        self.pos = {d: i for i, d in enumerate(self.dates)}
        self.opens = _col(frame, "open")
        self.closes = _col(frame, "close")
        self.tradable = tradable_mask(frame)

    def entry_price(self, day: date) -> float | None:
        i = self.pos.get(day)
        return None if i is None else _px(self.opens, self.closes, i)

    def close(self, day: date) -> float | None:
        i = self.pos.get(day)
        if i is None or not (np.isfinite(self.closes[i]) and self.closes[i] > 0):
            return None
        return float(self.closes[i])

    def tradable_on(self, day: date) -> bool:
        i = self.pos.get(day)
        return i is not None and bool(self.tradable[i])


@dataclass
class Order:
    """A trade the book would like to make, and how it is known to end."""

    call: LedgerCall
    symbol: str
    entry_date: date
    holding_period: int
    interim_cost: float  # round trip, charged while the position is open
    # Set for a finished call (from the ledger) and for a copied trade.
    exit_date: date | None = None
    final_return: float | None = None
    final_cost: float | None = None


@dataclass
class Position:
    order: Order
    notional: float
    entry_price: float
    days_held: int = 0
    value_return: float = 0.0  # net return at the latest close


@dataclass
class Trade:
    order: Order
    notional: float
    entry_price: float
    exit_date: date | None
    net_return: float
    cost: float


@dataclass
class BookResult:
    values: list[float]
    invested: list[float]
    trades: list[Trade]
    skipped: dict[tuple, str]


def _rank(seed: int, *parts: Any) -> str:
    return hashlib.sha256("|".join(map(str, (seed, *parts))).encode()).hexdigest()


def run_book(
    orders: list[Order],
    prices: dict[str, SymbolPrices],
    sessions: list[date],
    rules: PaperRules = RULES,
) -> BookResult:
    """Walk the sessions once, in order. Decisions on a day use only earlier closes."""
    by_day: dict[date, list[Order]] = {}
    for o in orders:
        by_day.setdefault(o.entry_date, []).append(o)
    cash = equity = rules.starting_capital
    held: list[Position] = []
    out = BookResult([], [], [], {})
    for day in sessions:
        slot = equity / rules.max_positions
        todays = by_day.get(day, [])
        for o in sorted(todays, key=lambda o: _rank(rules.control_seed, *o.call.key)):
            px = prices[o.symbol].entry_price(day) if o.symbol in prices else None
            size = min(slot, cash)
            if any(p.order.symbol == o.symbol for p in held):
                out.skipped[o.call.key] = "already holding this stock"
            elif len(held) >= rules.max_positions or size <= 0:
                out.skipped[o.call.key] = "book was full"
            elif px is None:
                out.skipped[o.call.key] = "no price on the entry date"
            else:
                cash -= size
                held.append(Position(o, size, px))
        still: list[Position] = []
        for p in held:
            o = p.order
            close = prices[o.symbol].close(day)
            if close is not None:
                p.days_held += 1
                gross = side_gross_return(o.call.side, p.entry_price, close)
                borrow = borrow_cost_frac(o.call.side, p.days_held)
                p.value_return = gross - o.interim_cost - borrow
            if o.exit_date is not None:
                done = day >= o.exit_date
            else:
                done = p.days_held >= o.holding_period
            if not done:
                still.append(p)
                continue
            cost = o.interim_cost + borrow_cost_frac(o.call.side, max(p.days_held, 1))
            if o.final_return is not None:
                p.value_return = o.final_return
                cost = o.final_cost if o.final_cost is not None else cost
            elif o.final_cost is not None:
                p.value_return += cost - o.final_cost
                cost = o.final_cost
            cash += p.notional * (1.0 + p.value_return)
            out.trades.append(Trade(o, p.notional, p.entry_price, day, p.value_return, cost))
        held = still
        invested = sum(p.notional * (1.0 + p.value_return) for p in held)
        equity = cash + invested
        out.values.append(equity)
        out.invested.append(invested / equity if equity > 0 else 0.0)
    for p in held:
        out.trades.append(
            Trade(p.order, p.notional, p.entry_price, None, p.value_return, p.order.interim_cost)
        )
    out.trades.sort(key=lambda t: (t.order.entry_date, t.order.call.key))
    return out


def orders_from_ledger(
    led: Ledger, specs: dict[tuple[str, str], ForwardSpec]
) -> tuple[list[Order], dict[tuple, str]]:
    """Live calls as orders, plus why each other call is not traded."""
    orders, skipped = [], {}
    for call in led.calls.values():
        spec = specs.get((call.rule, call.fingerprint))
        if not call.live:
            skipped[call.key] = "backfilled"
        elif not call.stood_at_entry:
            skipped[call.key] = "withdrawn before entry"
        elif spec is None:
            skipped[call.key] = "its rule is not in the ledger"
        else:
            o = Order(
                call=call,
                symbol=call.symbol,
                entry_date=call.entry_session,
                holding_period=spec.holding_period,
                interim_cost=2.0 * spec.transaction_cost_bps / 10_000.0,
            )
            r = call.result
            if call.status == CLOSED and r is not None and r["net_return"] is not None:
                o.exit_date = r["exit_date"]
                o.final_return = r["net_return"]
                gross = side_gross_return(call.side, r["entry_price"], r["exit_price"])
                o.final_cost = gross - r["net_return"]
            orders.append(o)
    return orders, skipped


def control_orders(
    trades: list[Trade],
    prices: dict[str, SymbolPrices],
    universe_on: Any,
    rules: PaperRules = RULES,
) -> list[Order]:
    """The same trades in randomly picked stocks.

    ``universe_on(call)`` lists the rule's possible stocks on the signal date.
    Each candidate gets a seeded hash and the lowest wins, so a pick does not
    move when later trades or stocks are added. Stocks the control already
    holds are passed over.
    """
    out: list[Order] = []
    for t in sorted(
        trades, key=lambda t: (t.order.entry_date, _rank(rules.control_seed, *t.order.call.key))
    ):
        o, call = t.order, t.order.call
        busy = {
            c.symbol for c in out if c.exit_date is None or c.exit_date >= o.entry_date
        }
        pool = [
            s
            for s in universe_on(call)
            if s in prices
            and s not in busy
            and prices[s].tradable_on(call.signal_date)
            and prices[s].entry_price(o.entry_date) is not None
        ]
        if not pool:
            continue
        pick = min(pool, key=lambda s: _rank(rules.control_seed, *call.key, s))
        out.append(
            Order(
                call=call,
                symbol=pick,
                entry_date=o.entry_date,
                holding_period=10**9 if t.exit_date is None else o.holding_period,
                interim_cost=o.interim_cost,
                exit_date=t.exit_date,
                final_cost=None if t.exit_date is None else t.cost,
            )
        )
    return out


def drawdowns(values: list[float], start: float) -> list[float]:
    peak, out = start, []
    for v in values:
        peak = max(peak, v)
        out.append(v / peak - 1.0)
    return out


def _stats(values: list[float], rules: PaperRules) -> dict[str, Any]:
    if not values:
        return {"value": rules.starting_capital, "total_return": 0.0, "max_drawdown": 0.0}
    return {
        "value": values[-1],
        "total_return": values[-1] / rules.starting_capital - 1.0,
        "max_drawdown": min(drawdowns(values, rules.starting_capital)),
    }


def build_portfolio(
    led: Ledger,
    specs: dict[tuple[str, str], ForwardSpec],
    bars: dict[str, pd.DataFrame],
    universe_on: Any,
    *,
    start: date,
    benchmark: str = "SPY",
    rules: PaperRules = RULES,
) -> dict[str, Any]:
    """Book, control and benchmark over every session from ``start``."""
    prices = {s: SymbolPrices(f) for s, f in bars.items() if f is not None and not f.empty}
    bench = prices.get(benchmark)
    sessions = [d for d in bench.dates if d >= start] if bench else []
    orders, skipped = orders_from_ledger(led, specs)
    book = run_book(orders, prices, sessions, rules)
    skipped.update(book.skipped)
    control = run_book(control_orders(book.trades, prices, universe_on, rules), prices, sessions, rules)

    # SPY is bought at the first session's open, when the book could first trade.
    spy: list[float] = []
    base = bench.entry_price(sessions[0]) if bench and sessions else None
    for d in sessions:
        c = bench.close(d) if bench else None
        prev = spy[-1] if spy else rules.starting_capital
        spy.append(rules.starting_capital * c / base if c and base else prev)

    dd = drawdowns(book.values, rules.starting_capital)
    series, prev = [], rules.starting_capital
    for i, d in enumerate(sessions):
        v = book.values[i]
        series.append(
            {
                "date": d.isoformat(),
                "value": round(v, 2),
                "daily_return": v / prev - 1.0,
                "drawdown": dd[i],
                "invested": book.invested[i],
                "spy": round(spy[i], 2),
                "control": round(control.values[i], 2),
            }
        )
        prev = v
    return {
        "rules": asdict(rules),
        "start": sessions[0].isoformat() if sessions else None,
        "as_of": sessions[-1].isoformat() if sessions else None,
        "series": series,
        "book": {
            **_stats(book.values, rules),
            "trades": len(book.trades),
            "open_positions": sum(t.exit_date is None for t in book.trades),
            "average_invested": float(np.mean(book.invested)) if book.invested else 0.0,
        },
        "spy": _stats(spy, rules),
        "control": {**_stats(control.values, rules), "trades": len(control.trades)},
        "trades": {t.order.call.key: t for t in book.trades},
        "skipped": skipped,
    }
