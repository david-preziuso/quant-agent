"""Forward tracking of frozen rules: observe, record (append-only), score."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Base, ForwardSignalRecord
from app.services import forward_tracking as ft
from app.services.features import enrich_ohlcv

DAYS = pd.bdate_range("2026-01-02", periods=80)
JUMPS = [40, 60, 77]  # +6% days: signals
START = DAYS[30].date()


def _spec(**over) -> ft.ForwardSpec:
    raw = {
        "name": "jump-long-5d",
        "title": "Jump long",
        "conditions": [{"feature": "RETURN_1D", "operator": "GT", "value": 0.05}],
        "side": "LONG",
        "holding_period": 5,
        "universe": {"symbols": ["AAA"]},
        "tracking_start": START.isoformat(),
        "verdict": {"date": "2027-06-01", "min_independent_events": 10, "max_pvalue": 0.05},
        **over,
    }
    return ft.ForwardSpec.model_validate(raw)


def _frame(jumps=JUMPS) -> pd.DataFrame:
    close = np.full(len(DAYS), 100.0)
    for j in jumps:
        close[j:] *= 1.06
    close = close * (1 + 0.001 * np.arange(len(DAYS)))  # small drift after each jump
    return pd.DataFrame(
        {"open": close, "high": close, "low": close, "close": close, "volume": 1e6}, index=DAYS
    )


def _bench() -> pd.DataFrame:
    c = np.full(len(DAYS), 400.0)
    return pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1e6}, index=DAYS)


def _observe(spec=None, frame=None):
    spec = spec or _spec()
    return ft.observe_symbol(spec, "AAA", enrich_ohlcv(frame if frame is not None else _frame()),
                             benchmark_frame=_bench())


def test_signals_before_tracking_start_are_ignored_and_open_ones_flagged():
    obs = {o["signal_date"]: o for o in _observe(_spec(tracking_start=DAYS[10].date().isoformat()))}
    early = _observe(_spec(tracking_start=DAYS[50].date().isoformat()))
    assert DAYS[40].date() not in {o["signal_date"] for o in early}

    closed, still_open = obs[DAYS[40].date()], obs[DAYS[77].date()]
    assert closed["status"] == ft.CLOSED
    assert closed["entry_date"] == DAYS[41].date() and closed["exit_date"] == DAYS[45].date()
    assert closed["excess_return"] is not None
    # Signal two days before the data ends: entered, holding period not over.
    assert still_open["status"] == ft.OPEN and still_open["entry_date"] == DAYS[78].date()
    assert "exit_date" not in still_open


def test_signal_on_the_last_day_is_open_without_an_entry():
    obs = _observe(frame=_frame(jumps=[79]))
    (last,) = [o for o in obs if o["signal_date"] == DAYS[79].date()]
    assert last["status"] == ft.OPEN and last["entry_date"] is None


async def _session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)()


def test_recording_is_append_only_and_closes_open_signals():
    async def go():
        engine, s = await _session()
        spec = _spec()
        night1 = datetime(2026, 4, 1, 22, tzinfo=timezone.utc)
        night2 = datetime(2026, 4, 20, 22, tzinfo=timezone.utc)
        # Night 1: data ends before the day-60 signal's exit.
        first = await ft.record_observations(s, spec, _observe(frame=_frame().iloc[:62]), now=night1)
        # Night 2: full data; the day-60 signal closes. A tampered closed value is ignored.
        obs2 = _observe()
        for o in obs2:
            if o["signal_date"] == DAYS[40].date():
                o["excess_return"] = 9.99
        second = await ft.record_observations(s, spec, obs2, now=night2)
        # Night 3: the replay no longer finds anything; closed rows stay as they
        # are and the open one is withdrawn, not deleted.
        third = await ft.record_observations(s, spec, [], now=night2)
        rows = {r.signal_date: r for r in (await s.execute(select(ForwardSignalRecord))).scalars()}
        await engine.dispose()
        return first, second, third, rows, night1

    first, second, third, rows, night1 = asyncio.run(go())
    assert first == {"new": 2, "closed": 0, "withdrawn": 0, "unchanged": 0}
    assert second == {"new": 1, "closed": 1, "withdrawn": 0, "unchanged": 1}
    assert third["withdrawn"] == 1
    d40, d60, d77 = (rows[DAYS[i].date()] for i in JUMPS)
    assert d40.excess_return != 9.99
    assert d60.status == ft.CLOSED and d60.first_seen_at.replace(tzinfo=timezone.utc) == night1
    assert d60.closed_at is not None and d77.status == ft.WITHDRAWN
    assert len(rows) == 3


def _rows(spec, excesses, *, fingerprint=None, start=0):
    out = []
    for k, x in enumerate(excesses):
        d = pd.bdate_range("2026-03-02", periods=len(excesses) * 6)[k * 6].date()
        out.append(
            ForwardSignalRecord(
                rule_name=spec.name, rule_fingerprint=fingerprint or spec.fingerprint(),
                symbol=f"S{(k + start) % 7}", side="LONG", signal_date=d, status=ft.CLOSED,
                entry_date=d, entry_price=100.0, exit_date=d, exit_price=101.0,
                net_return=x, benchmark_return=0.0, excess_return=x, hedge_beta=1.0,
                first_seen_at=datetime(2026, 1, 1), closed_at=datetime.combine(d, datetime.min.time()),
            )
        )
    return out


def test_verdict_waits_for_its_date_then_applies_the_frozen_rule():
    spec = _spec()
    rng = np.random.default_rng(0)
    good = _rows(spec, list(0.01 + 0.01 * rng.standard_normal(60)))
    bad = _rows(spec, list(-0.01 + 0.01 * rng.standard_normal(60)))
    before, after = date(2027, 5, 31), date(2027, 6, 1)

    assert ft.summarize(spec, good, today=before)["verdict"] == "TRACKING"
    passed = ft.summarize(spec, good, today=after)
    assert passed["verdict"] == "PASSED" and passed["mean_excess"] > 0
    assert passed["recorded_live"] == 60 and passed["days_to_verdict"] == 0
    assert ft.summarize(spec, bad, today=after)["verdict"] == "FAILED"
    assert ft.summarize(spec, good[:5], today=after)["verdict"] == "INCONCLUSIVE"
    assert ft.summarize(spec, [], today=after)["verdict"] == "INCONCLUSIVE"
    gone = _rows(spec, [0.5], start=3)
    gone[0].status = ft.WITHDRAWN
    s = ft.summarize(spec, good + gone, today=after)
    assert s["withdrawn"] == 1 and s["signals"] == 60 and s["mean_excess"] < 0.05


def test_editing_a_spec_after_tracking_started_is_flagged():
    spec = _spec()
    rows = _rows(spec, [0.01, 0.02])
    assert not ft.summarize(spec, rows)["spec_edited"]
    loosened = _spec(conditions=[{"feature": "RETURN_1D", "operator": "GT", "value": 0.04}])
    assert ft.summarize(loosened, rows)["spec_edited"]
    # Title and document are not frozen.
    assert not ft.summarize(_spec(title="Renamed"), rows)["spec_edited"]


def test_specs_are_validated(tmp_path):
    with pytest.raises(ValueError):
        _spec(verdict={"date": START.isoformat(), "min_independent_events": 10, "max_pvalue": 0.05})
    with pytest.raises(ValueError):
        _spec(universe={"index": "sp500", "symbols": ["AAA"]})
    (tmp_path / "a.yaml").write_text(_spec().model_dump_json())
    (tmp_path / "b.yaml").write_text(_spec().model_dump_json())
    (tmp_path / "README.md").write_text("ignored")
    with pytest.raises(ValueError, match="duplicate"):
        ft.load_specs(tmp_path)
    (tmp_path / "b.yaml").unlink()
    assert [s.name for s in ft.load_specs(tmp_path)] == ["jump-long-5d"]


def test_overview_survives_a_broken_spec(tmp_path):
    (tmp_path / "bad.yaml").write_text("name: x\n")

    async def go():
        engine, s = await _session()
        out = await ft.forward_overview(s, folder=tmp_path)
        await engine.dispose()
        return out

    out = asyncio.run(go())
    assert out["rules"] == [] and "Could not read" in out["error"]


def test_backfills_cannot_pass_even_when_profitable():
    spec = _spec()
    rows = _rows(spec, [0.02, 0.01] * 10)
    for row in rows:
        row.first_seen_at = datetime.combine(row.entry_date, datetime.max.time())
    result = ft.summarize(spec, rows, today=spec.verdict.date)
    assert result["recorded_live"] == result["scored"] == result["independent_events"] == 0
    assert result["closed"] == 20 and result["hit_rate"] is None
    assert result["verdict"] == "INCONCLUSIVE"


@pytest.mark.parametrize("month,utc_open", [(3, 14), (7, 13)])
def test_entry_must_be_recorded_strictly_before_new_york_open(month, utc_open):
    row = _rows(_spec(), [0.1])[0]
    row.entry_date = date(2026, month, 2)
    row.first_seen_at = datetime(2026, month, 2, utc_open, 29, tzinfo=timezone.utc)
    assert ft._live(row)
    row.first_seen_at = row.first_seen_at.replace(minute=30)
    assert not ft._live(row)


def test_verdict_ignores_late_closures_and_uses_upper_tail():
    from app.services.event_study import grouped_mean_test

    spec = _spec()
    rows = _rows(spec, [-0.006, -0.006, 0.020, 0.020] * 5)
    two = grouped_mean_test(
        [r.excess_return for r in rows], [ft.verdict_window(spec, r.signal_date) for r in rows]
    )[0]
    assert 0.05 < two < 0.10
    original = ft.summarize(spec, rows, today=spec.verdict.date)
    assert original["verdict"] == "PASSED"
    assert original["pvalue"] == pytest.approx(two / 2)
    assert ft._greater_pvalue(-0.004, two) == pytest.approx(1 - two / 2)
    late = _rows(spec, [-0.99], start=5)[0]
    late.closed_at = datetime(2027, 6, 1, 4, tzinfo=timezone.utc)
    next_day = ft.summarize(spec, rows + [late], today=date(2027, 6, 2))
    for field in ("verdict", "pvalue", "hit_rate", "scored", "mean_excess"):
        assert next_day[field] == original[field]
    assert ft.summarize(_spec(holding_period=6), rows, today=spec.verdict.date)["verdict"] == "INCONCLUSIVE"


@pytest.mark.asyncio
async def test_tracker_stops_before_fetching_bars_on_verdict_date():
    spec = _spec()
    assert "skipped" in await ft.track_spec(None, spec, today=spec.verdict.date)
