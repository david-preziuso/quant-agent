"""Everything the paper-trading scorecard page shows, from the ledger and prices."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from functools import cache
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ForwardSignalRecord
from app.services.forward_tracking import (
    CLOSED,
    OPEN,
    WITHDRAWN,
    ForwardSpec,
    _universe,
    load_specs,
    market_date,
    summarize,
)
from app.services.paper_ledger import (
    Ledger,
    LedgerCall,
    default_ledger_path,
    read_ledger,
    reconcile,
)
from app.services.paper_portfolio import build_portfolio

BENCHMARK = "SPY"
# Enough earlier bars for the 20-day dollar-volume check on the first signal.
PRICE_WARMUP_DAYS = 60
DISCLAIMER = (
    "Paper only. No real money is invested and no orders are placed. "
    "Research output, not investment advice."
)


def _book_start(led: Ledger) -> date | None:
    """When the first rule was both written down and tracking.

    Using the ledger's own date means a rule added late with an early
    ``tracking_start`` cannot give the book a longer history.
    """
    starts = [
        max(
            date.fromisoformat(e["spec"]["tracking_start"]),
            market_date(datetime.fromisoformat(e["exported_at"])),
        )
        for e in led.rules.values()
    ]
    return min(starts, default=None)


def _universe_lookup(specs: dict[tuple[str, str], ForwardSpec], today: date):
    from app.services.universe import get_membership

    membership = get_membership()

    @cache
    def on(rule_key: tuple[str, str], day: date) -> tuple[str, ...]:
        spec = specs[rule_key]
        names = _universe(spec, today)
        # Same test as the tracker: small hand-picked lists are not index-filtered.
        if membership is None or len(names) < 5:
            return tuple(names)
        return tuple(s for s in names if s not in membership or membership.is_member(s, day))

    return lambda call: on((call.rule, call.fingerprint), call.signal_date)


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _call_row(call: LedgerCall, title: str, portfolio: dict[str, Any] | None) -> dict[str, Any]:
    r = call.result or {}
    trade = portfolio["trades"].get(call.key) if portfolio else None
    return {
        "rule": call.rule,
        "rule_title": title,
        "symbol": call.symbol,
        "side": call.side,
        "status": call.status,
        "live": call.live,
        "signal_date": call.signal_date.isoformat(),
        "exported_at": call.exported_at.isoformat(),
        "entry_date": _iso(r.get("entry_date")) or call.entry_session.isoformat(),
        "entry_price": r.get("entry_price") or (trade.entry_price if trade else None),
        "exit_date": _iso(r.get("exit_date")),
        "exit_price": r.get("exit_price"),
        "net_return": r.get("net_return"),
        "excess_return": r.get("excess_return"),
        "withdrawn_at": call.withdrawn_at.isoformat() if call.withdrawn_at else None,
        "in_book": trade is not None,
        "not_in_book_because": portfolio["skipped"].get(call.key) if portfolio else None,
        # What the book made on it: the running mark while it is still held.
        "book_return": trade.net_return if trade else None,
        "book_exit_date": _iso(trade.exit_date) if trade else None,
    }


def _record(calls: list[LedgerCall]) -> dict[str, Any]:
    rets = [c.result["net_return"] for c in calls if c.result and c.result["net_return"] is not None]
    return {
        "closed": len(rets),
        "wins": sum(r > 0 for r in rets),
        "losses": sum(r < 0 for r in rets),
        "mean_net_return": sum(rets) / len(rets) if rets else None,
        "best": max(rets, default=None),
        "worst": min(rets, default=None),
    }


async def build_scorecard(
    session: AsyncSession,
    *,
    ledger_path: Path | None = None,
    folder: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    from app.services.market_data import load_bars

    now = now or datetime.now(timezone.utc)
    today = market_date(now)
    led = read_ledger(ledger_path or default_ledger_path(), now=now)
    rows = list((await session.execute(select(ForwardSignalRecord))).scalars())
    out: dict[str, Any] = {
        "generated_at": now.isoformat(),
        "disclaimer": DISCLAIMER,
        "error": None,
        "ledger": {
            "ok": led.ok,
            "entries": len(led.entries),
            "head": led.head if led.entries else None,
            "problems": [*led.errors, *(reconcile(led, rows) if led.ok else [])][:20],
            "live_calls": sum(c.live for c in led.calls.values()),
            "backfilled_calls": sum(not c.live for c in led.calls.values()),
            "not_exported": sum(
                (r.rule_name, r.symbol, r.signal_date) not in led.calls for r in rows
            ),
        },
        "rules": [],
        "portfolio": None,
        "record": _record([]),
        "backfilled_record": _record([]),
        "open_calls": [],
        "closed_calls": [],
        "withdrawn_calls": [],
    }
    try:
        on_disk = {s.name: s for s in load_specs(folder)}
        specs = {k: ForwardSpec.model_validate(e["spec"]) for k, e in led.rules.items()}
    except Exception as exc:  # noqa: BLE001 — shown on the page
        out["error"] = f"Could not read the rules: {exc}"
        return out

    # A rule whose file was removed still has a record to answer for.
    frozen: dict[str, ForwardSpec] = {}
    for (name, _), spec in specs.items():
        frozen.setdefault(name, spec)
    for name, spec in {**frozen, **on_disk}.items():
        summary = summarize(spec, [r for r in rows if r.rule_name == name], today=today)
        summary.pop("recent")
        summary["last_signal_date"] = _iso(summary["last_signal_date"])
        out["rules"].append({**summary, "spec_removed": name not in on_disk})

    # Figures computed from a tampered ledger would mean nothing.
    if not led.ok:
        out["error"] = "The ledger does not verify, so no results are shown."
        return out

    start = _book_start(led)
    portfolio = None
    if start is not None and start <= today:
        universe_on = _universe_lookup(specs, today)
        symbols = {BENCHMARK, *(c.symbol for c in led.calls.values())}
        for key in {(c.rule, c.fingerprint) for c in led.calls.values() if c.live} & set(specs):
            symbols.update(_universe(specs[key], today))
        bars = await load_bars(
            session, sorted(symbols), start=start - timedelta(days=PRICE_WARMUP_DAYS), as_of=today
        )
        portfolio = build_portfolio(led, specs, bars, universe_on, start=start, benchmark=BENCHMARK)
        out["portfolio"] = {
            **{k: v for k, v in portfolio.items() if k not in ("trades", "skipped")},
            "not_traded": _count(portfolio["skipped"].values()),
        }
    titles = {name: s.title for name, s in {**frozen, **on_disk}.items()}
    calls = sorted(led.calls.values(), key=lambda c: (c.signal_date, c.symbol), reverse=True)
    for call in calls:
        bucket = {OPEN: "open_calls", CLOSED: "closed_calls", WITHDRAWN: "withdrawn_calls"}
        out[bucket[call.status]].append(
            _call_row(call, titles.get(call.rule, call.rule), portfolio)
        )
    out["record"] = _record([c for c in calls if c.live])
    out["backfilled_record"] = _record([c for c in calls if not c.live])
    return out


def _count(reasons) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in reasons:
        out[r] = out.get(r, 0) + 1
    return dict(sorted(out.items()))
