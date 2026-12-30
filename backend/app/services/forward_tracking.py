"""Forward tracking: record a frozen rule's signals as they happen.

A backtest, however careful, is measured on data the researcher has seen. A
forward test is not: once a rule is frozen in a spec file under
``docs/forward/``, every signal after its tracking start is recorded in
``forward_signals`` and scored when its holding period ends. The verdict
(date, minimum sample, p-value bar) is fixed in the spec too, so the result
cannot be stopped early when it looks good.

Each night the tracker replays the frozen rule with the same event-study code
the backtests use (next-open entry, close exit after the holding period,
costs, borrow fee, beta hedge), over a window that starts at the tracking
start. Signals whose holding period has ended are CLOSED and never rewritten;
newer ones are OPEN. An OPEN signal a later replay no longer finds is
WITHDRAWN, not deleted. ``first_seen_at`` shows whether a signal was recorded
before its entry (live) or backfilled later.
"""

from __future__ import annotations

import hashlib
import json
from bisect import bisect_left, bisect_right
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yaml
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ForwardSignalRecord
from app.schemas.domain import EntryRules, FeatureName, SignalCondition, TradeRecord

FORWARD_DIR = Path(__file__).resolve().parents[3] / "docs" / "forward"
OPEN, CLOSED = "OPEN", "CLOSED"
# An OPEN signal that a later replay no longer finds (a partial intraday bar,
# a data correction). Kept for the record, never scored.
WITHDRAWN = "WITHDRAWN"
# Calendar days of history before the tracking start: enough for 50-day
# features, 12-1 momentum, the 200-day regime filter and the hedge beta.
WARMUP_CALENDAR_DAYS = 400
# A verdict needs signals in at least this many windows of two holding periods.
MIN_WINDOWS = 4
MARKET = ZoneInfo("America/New_York")


class UniverseSpec(BaseModel):
    index: Literal["sp500"] | None = None
    sectors: list[str] | None = None
    symbols: list[str] | None = None

    @model_validator(mode="after")
    def _one(self) -> "UniverseSpec":
        if sum(x is not None for x in (self.index, self.sectors, self.symbols)) != 1:
            raise ValueError("universe needs exactly one of index, sectors or symbols")
        return self


class VerdictSpec(BaseModel):
    """Decided once, on ``date``: the mean forward excess must be positive with
    a one-sided p-value below ``max_pvalue`` on at least ``min_independent_events``.

    ``overlap_grouped_t``: signals are grouped into windows two holding periods
    long, and only the windows count as independent evidence. Holds that overlap
    in time share market moves; the backtests' p-value groups by signal date
    only and passes rules with no effect too often. The method is a field so
    that it is frozen with the rule.
    """

    date: date
    min_independent_events: int = Field(ge=10)
    max_pvalue: float = Field(gt=0, lt=1)
    method: Literal["overlap_grouped_t"] = "overlap_grouped_t"


class ForwardSpec(BaseModel):
    name: str
    title: str
    document: str | None = None
    conditions: list[SignalCondition] = Field(min_length=1)
    logic: Literal["AND", "OR"] = "AND"
    side: Literal["LONG", "SHORT"] = "LONG"
    holding_period: int = Field(ge=1, le=252)
    transaction_cost_bps: float = 5.0
    cost_model: Literal["FLAT", "REALISTIC"] = "REALISTIC"
    benchmark: str = "SPY"
    universe: UniverseSpec
    tracking_start: date
    verdict: VerdictSpec

    @model_validator(mode="after")
    def _dates(self) -> "ForwardSpec":
        if self.verdict.date <= self.tracking_start:
            raise ValueError("verdict.date must be after tracking_start")
        return self

    @property
    def entry_rules(self) -> EntryRules:
        return EntryRules(conditions=self.conditions, logic=self.logic, side=self.side)

    def fingerprint(self) -> str:
        """Hash of everything that is frozen: changing any of it shows up as an edit."""
        frozen = self.model_dump(mode="json", exclude={"title", "document"})
        return hashlib.sha256(json.dumps(frozen, sort_keys=True).encode()).hexdigest()[:16]


# --- live or backfilled -------------------------------------------------------


@lru_cache(maxsize=64)
def _sessions_from(year: int) -> tuple[date, ...]:
    """NYSE sessions of ``year`` and the start of the next (building a calendar is slow)."""
    from app.services.market_data import _session_closes

    return tuple(d for d, _ in _session_closes(date(year, 1, 1), date(year + 1, 1, 31)))


def entry_session(signal_date: date) -> date:
    """The NYSE session a signal is entered in: the first one after its signal day."""
    sessions = _sessions_from(signal_date.year)
    return sessions[bisect_right(sessions, signal_date)]


def verdict_window(spec: ForwardSpec, signal_date: date) -> int:
    """Which window of two holding periods, counted from the tracking start."""
    years = range(spec.tracking_start.year, signal_date.year + 1)
    sessions = sorted({d for y in years for d in _sessions_from(y)})
    n = bisect_left(sessions, signal_date) - bisect_left(sessions, spec.tracking_start)
    return n // (2 * spec.holding_period)


def market_date(moment: datetime) -> date:
    """Calendar date in New York (naive datetimes, as SQLite returns, are UTC)."""
    return _market_time(moment).date()


def recorded_before_entry(moment: datetime, signal_date: date) -> bool:
    """True if ``moment`` falls before the signal's entry date.

    The public ledger's test for a live call. It is a little stricter than the
    verdict's own ``_live``, which allows the hours before the opening bell.
    """
    return market_date(moment) < entry_session(signal_date)


def load_specs(folder: Path | None = None) -> list[ForwardSpec]:
    folder = folder or FORWARD_DIR
    if not folder.is_dir():
        return []
    specs = [
        ForwardSpec.model_validate(yaml.safe_load(p.read_text()))
        for p in sorted(folder.glob("*.yaml"))
    ]
    names = [s.name for s in specs]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise ValueError(f"duplicate forward spec names: {sorted(dupes)}")
    return specs


# --- observing signals (pure) -------------------------------------------------


def observe_symbol(
    spec: ForwardSpec,
    symbol: str,
    frame: pd.DataFrame,
    *,
    benchmark_frame: pd.DataFrame | None,
    benchmark_index=None,
) -> list[dict[str, Any]]:
    """Every signal on or after the tracking start, CLOSED or OPEN.

    ``frame`` must already be enriched (features, beta, membership).
    """
    from app.agents.backtesting.engine import _as_date, rules_mask
    from app.services.event_study import generate_event_trades_for_symbol

    if frame is None or frame.empty:
        return []
    frame = frame.sort_index()
    hold = spec.holding_period
    closed = generate_event_trades_for_symbol(
        symbol,
        frame,
        spec.entry_rules,
        horizons=[hold],
        transaction_cost_bps=spec.transaction_cost_bps,
        cost_model=spec.cost_model,
        backtest_start=spec.tracking_start,
        benchmark_frame=benchmark_frame,
        benchmark_index=benchmark_index,
    )
    out = [_closed_obs(spec, t) for t in closed]
    seen = {t.signal_date for t in closed}

    dates = [_as_date(d) for d in frame.index]
    n = len(frame)
    opens = pd.to_numeric(frame["open"], errors="coerce").to_numpy(dtype=float)
    mask = rules_mask(frame, spec.conditions, spec.logic)
    if spec.cost_model == "REALISTIC":
        from app.services.transaction_costs import tradable_mask

        mask &= tradable_mask(frame)
    for i in np.flatnonzero(mask):
        i = int(i)
        d = dates[i]
        if d < spec.tracking_start or d in seen:
            continue
        entry_idx = i + 1
        if entry_idx + hold - 1 < n:
            continue  # its holding period has ended: closed above (or unpriceable)
        has_entry = entry_idx < n and np.isfinite(opens[entry_idx]) and opens[entry_idx] > 0
        out.append(
            {
                "symbol": symbol.upper(),
                "side": spec.side,
                "signal_date": d,
                "status": OPEN,
                "entry_date": dates[entry_idx] if has_entry else None,
                "entry_price": float(opens[entry_idx]) if has_entry else None,
            }
        )
    return out


def _closed_obs(spec: ForwardSpec, t: TradeRecord) -> dict[str, Any]:
    return {
        "symbol": t.symbol.upper(),
        "side": spec.side,
        "signal_date": t.signal_date,
        "status": CLOSED,
        "entry_date": t.entry_date,
        "entry_price": t.entry_price,
        "exit_date": t.exit_date,
        "exit_price": t.exit_price,
        "net_return": t.return_pct,
        "benchmark_return": t.benchmark_return_pct,
        "excess_return": t.excess_return_pct,
        "hedge_beta": t.hedge_beta,
    }


# --- recording ----------------------------------------------------------------


async def record_observations(
    session: AsyncSession,
    spec: ForwardSpec,
    observations: list[dict[str, Any]],
    *,
    now: datetime | None = None,
) -> dict[str, int]:
    """Upsert observations. CLOSED rows are final; nothing is ever deleted.

    ``observations`` must be the full replay for ``spec``: OPEN rows missing
    from it are marked WITHDRAWN.
    """
    now = now or datetime.now(timezone.utc)
    existing = {
        (r.symbol, r.signal_date): r
        for r in (
            await session.execute(
                select(ForwardSignalRecord).where(ForwardSignalRecord.rule_name == spec.name)
            )
        ).scalars()
    }
    counts = {"new": 0, "closed": 0, "withdrawn": 0, "unchanged": 0}
    fp = spec.fingerprint()
    if any(row.rule_fingerprint != fp for row in existing.values()):
        raise ValueError("Frozen rule changed. Use a new rule name before recording signals.")
    for obs in observations:
        row = existing.pop((obs["symbol"], obs["signal_date"]), None)
        if row is None:
            session.add(
                ForwardSignalRecord(
                    rule_name=spec.name,
                    rule_fingerprint=fp,
                    first_seen_at=now,
                    closed_at=now if obs["status"] == CLOSED else None,
                    **obs,
                )
            )
            counts["new"] += 1
        elif row.status == CLOSED or obs == _as_obs(row):
            counts["unchanged"] += 1
        else:
            if row.status == WITHDRAWN:
                # A rediscovered signal cannot inherit an earlier observation time.
                row.first_seen_at = now
            for key, value in obs.items():
                setattr(row, key, value)
            if obs["status"] == CLOSED:
                row.closed_at = now
                counts["closed"] += 1
            else:
                counts["unchanged"] += 1
    for row in existing.values():
        if row.status == OPEN:
            row.status = WITHDRAWN
            counts["withdrawn"] += 1
    await session.flush()
    return counts


def _as_obs(row: ForwardSignalRecord) -> dict[str, Any]:
    keys = ("symbol", "side", "signal_date", "status", "entry_date", "entry_price")
    return {k: getattr(row, k) for k in keys}


# --- scoring ------------------------------------------------------------------


def _trade(row: ForwardSignalRecord) -> TradeRecord:
    return TradeRecord(
        symbol=row.symbol,
        entry_date=row.entry_date,
        exit_date=row.exit_date,
        side=row.side,
        entry_price=row.entry_price,
        exit_price=row.exit_price,
        return_pct=row.net_return,
        cost_bps=0.0,
        signal_date=row.signal_date,
        horizon_days=None,
        benchmark_return_pct=row.benchmark_return,
        excess_return_pct=row.excess_return,
        hedge_beta=row.hedge_beta,
    )


def _market_time(stamp: datetime) -> datetime:
    # SQLite drops the offset on UTC timestamps. PostgreSQL preserves it.
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(MARKET)


def _live(row: ForwardSignalRecord) -> bool:
    if row.entry_date is None:
        return row.status == OPEN
    entry = datetime.combine(row.entry_date, time(9, 30), tzinfo=MARKET)
    return _market_time(row.first_seen_at) < entry


def _greater_pvalue(mean: float | None, two_sided: float | None) -> float | None:
    """Upper tail of the symmetric t test in event_study.grouped_mean_test."""
    if mean is None or two_sided is None:
        return None
    return two_sided / 2 if mean >= 0 else 1 - two_sided / 2


def summarize(
    spec: ForwardSpec, rows: list[ForwardSignalRecord], *, today: date | None = None
) -> dict[str, Any]:
    from app.services.event_study import (
        aggregate_event_metrics,
        grouped_mean_test,
        inference_available,
        select_non_overlapping_trades,
    )

    today = today or datetime.now(MARKET).date()
    v = spec.verdict
    fp = spec.fingerprint()
    edited = any(r.rule_fingerprint != fp for r in rows)
    withdrawn = sum(r.status == WITHDRAWN for r in rows)
    rows = [r for r in rows if r.status != WITHDRAWN]
    closed = [r for r in rows if r.status == CLOSED]
    # The verdict is available at the start of the declared New York date.
    # A late import cannot add an outcome retroactively, even with an old exit date.
    scored = [
        r for r in closed
        if r.rule_fingerprint == fp and r.signal_date >= spec.tracking_start
        and r.entry_date is not None and _live(r)
        and r.exit_date is not None and r.exit_date < v.date
        and r.closed_at is not None and _market_time(r.closed_at).date() < v.date
        and r.excess_return is not None and np.isfinite(r.excess_return)
    ]
    scored.sort(key=lambda r: (r.signal_date, r.symbol))
    m = aggregate_event_metrics([_trade(r) for r in scored]) if scored else None
    mean = m.independent_event_mean_excess if m else None
    indep = m.independent_event_count if m else 0
    events = select_non_overlapping_trades([_trade(r) for r in scored])
    windows = [verdict_window(spec, t.signal_date) for t in events]
    p = ci_low = ci_high = None
    if inference_available(len(events)):
        two_sided, ci_low, ci_high = grouped_mean_test(
            [t.excess_return_pct for t in events], windows
        )
        p = _greater_pvalue(mean, two_sided)
    n_windows = len(set(windows))
    if edited:
        verdict = "INCONCLUSIVE"
    elif today < v.date:
        verdict = "TRACKING"
    elif indep < v.min_independent_events or n_windows < MIN_WINDOWS or p is None:
        verdict = "INCONCLUSIVE"
    elif mean is not None and mean > 0 and p < v.max_pvalue:
        verdict = "PASSED"
    else:
        verdict = "FAILED"
    recent = sorted(rows, key=lambda r: (r.signal_date, r.symbol), reverse=True)[:12]
    return {
        "name": spec.name,
        "title": spec.title,
        "document": spec.document,
        "side": spec.side,
        "holding_period": spec.holding_period,
        "tracking_start": spec.tracking_start.isoformat(),
        "verdict_date": v.date.isoformat(),
        "days_to_verdict": max((v.date - today).days, 0),
        "verdict_rule": (
            f"On {v.date.isoformat()}: mean forward excess > 0 with one-sided p < "
            f"{v.max_pvalue:g} on at least {v.min_independent_events} non-overlapping events "
            f"in {MIN_WINDOWS} or more separate windows of {2 * spec.holding_period} trading days."
        ),
        "verdict": verdict,
        "spec_edited": edited,
        "signals": len(rows),
        "open": sum(r.status == OPEN for r in rows),
        "closed": len(closed),
        "withdrawn": withdrawn,
        "scored": len(scored),
        "recorded_live": sum(_live(r) for r in rows),
        "independent_events": indep,
        "min_independent_events": v.min_independent_events,
        "windows": n_windows,
        "min_windows": MIN_WINDOWS,
        "mean_excess": mean,
        "all_events_mean_excess": m.event_mean_excess_return if m else None,
        "hit_rate": (
            float(np.mean([(r.excess_return or 0) > 0 for r in scored])) if scored else None
        ),
        "pvalue": p,
        "ci_low": ci_low,
        "ci_high": ci_high,
        "last_signal_date": max((r.signal_date for r in rows), default=None),
        "recent": [
            {
                "symbol": r.symbol,
                "signal_date": r.signal_date.isoformat(),
                "status": r.status,
                "entry_date": r.entry_date.isoformat() if r.entry_date else None,
                "exit_date": r.exit_date.isoformat() if r.exit_date else None,
                "excess_return": r.excess_return,
            }
            for r in recent
        ],
    }


async def forward_overview(
    session: AsyncSession, *, folder: Path | None = None, today: date | None = None
) -> dict[str, Any]:
    """Summaries from the recorded signals only (no market data is loaded)."""
    try:
        specs = load_specs(folder)
    except Exception as exc:  # noqa: BLE001 — a bad spec must not break the overview
        return {"rules": [], "error": f"Could not read forward specs: {exc}"}
    rows = (await session.execute(select(ForwardSignalRecord))).scalars().all()
    by_rule: dict[str, list[ForwardSignalRecord]] = {}
    for r in rows:
        by_rule.setdefault(r.rule_name, []).append(r)
    return {
        "rules": [summarize(s, by_rule.get(s.name, []), today=today) for s in specs],
        "error": None,
    }


# --- nightly tracking ---------------------------------------------------------


def _universe(spec: ForwardSpec, today: date) -> list[str]:
    u = spec.universe
    if u.symbols:
        return [s.upper() for s in u.symbols]
    from app.services.universe import get_membership, get_sector_map

    membership = get_membership()
    if u.index == "sp500":
        if membership is None:
            raise ValueError("sp500 universe needs the membership history")
        tickers = set(membership.members_between(spec.tracking_start, today))
        return sorted(tickers)
    keep = set(u.sectors or [])
    return sorted(t for t, s in get_sector_map().items() if s in keep)


async def _prepared_bars(
    session: AsyncSession, spec: ForwardSpec, today: date, downloader=None
) -> tuple[dict[str, pd.DataFrame], pd.DataFrame | None]:
    from app.agents.backtesting.agent import _apply_point_in_time
    from app.services.beta import add_beta_column
    from app.services.features import add_sector_relative_returns, enrich_ohlcv
    from app.services.market_data import ingest_universe
    from app.services.universe import get_membership, get_sector_map

    universe = _universe(spec, today)
    bench = spec.benchmark.upper()
    bars = await ingest_universe(
        session,
        list(dict.fromkeys([*universe, bench])),
        start=spec.tracking_start - timedelta(days=WARMUP_CALENDAR_DAYS),
        as_of=today,
        downloader=downloader,
    )
    asset_bars = {s: bars[s] for s in universe if s in bars}
    membership = get_membership() if len(universe) >= 5 else None
    if membership is not None:
        asset_bars, _ = _apply_point_in_time(
            asset_bars, universe, membership, spec.tracking_start, today
        )
    asset_bars = {s: enrich_ohlcv(f.sort_index()) for s, f in asset_bars.items()}
    if any(c.feature == FeatureName.SECTOR_REL_RETURN_20D for c in spec.conditions):
        asset_bars = add_sector_relative_returns(asset_bars, get_sector_map())
    benchmark_frame = bars.get(bench)
    if benchmark_frame is not None and not benchmark_frame.empty:
        asset_bars = add_beta_column(asset_bars, benchmark_frame["close"])
    return asset_bars, benchmark_frame


async def track_spec(
    session: AsyncSession, spec: ForwardSpec, *, today: date | None = None, downloader=None
) -> dict[str, Any]:
    from app.services.event_study import BenchmarkIndex

    today = today or datetime.now(MARKET).date()
    if today < spec.tracking_start:
        return {"name": spec.name, "skipped": "tracking has not started"}
    if today >= spec.verdict.date:
        return {"name": spec.name, "skipped": "verdict window closed"}
    bars, benchmark_frame = await _prepared_bars(session, spec, today, downloader)
    bench_index = (
        BenchmarkIndex(benchmark_frame)
        if benchmark_frame is not None and not benchmark_frame.empty
        else None
    )
    observations: list[dict[str, Any]] = []
    for symbol, frame in bars.items():
        observations.extend(
            observe_symbol(
                spec, symbol, frame, benchmark_frame=benchmark_frame, benchmark_index=bench_index
            )
        )
    counts = await record_observations(session, spec, observations)
    return {"name": spec.name, "symbols": len(bars), **counts}


async def track_all(
    session: AsyncSession, *, folder: Path | None = None, today: date | None = None, downloader=None
) -> list[dict[str, Any]]:
    """Track every spec; one failing spec does not stop the others."""
    results = []
    for spec in load_specs(folder):
        try:
            results.append(await track_spec(session, spec, today=today, downloader=downloader))
            await session.commit()
        except Exception as exc:  # noqa: BLE001
            await session.rollback()
            results.append({"name": spec.name, "error": f"{type(exc).__name__}: {exc}"})
    return results


def digest_lines(results: list[dict[str, Any]], summaries: list[dict[str, Any]]) -> list[str]:
    """Markdown section for the nightly autopilot digest."""
    if not results and not summaries:
        return []
    lines = ["", "## Forward tracking", ""]
    done = {r["name"]: r for r in results}
    for s in summaries:
        r = done.get(s["name"], {})
        if r.get("error"):
            night = f"tracking failed: {r['error']}"
        elif r.get("skipped"):
            night = r["skipped"]
        else:
            night = f"{r.get('new', 0)} new, {r.get('closed', 0)} closed tonight"
        mean = "n/a" if s["mean_excess"] is None else f"{s['mean_excess']:+.2%}"
        p = "n/a" if s["pvalue"] is None else f"{s['pvalue']:.3f}"
        lines.append(
            f"- **{s['title']}** ({s['verdict'].lower()}, verdict {s['verdict_date']}): "
            f"{night}; {s['closed']} closed / {s['open']} open, "
            f"{s['independent_events']} of {s['min_independent_events']} independent events, "
            f"mean excess {mean}, p {p}."
            + (" **Spec edited after tracking started.**" if s["spec_edited"] else "")
        )
    return lines
