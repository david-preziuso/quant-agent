"""Paper ledger, simulated book and scorecard, on synthetic data only."""

from __future__ import annotations

import asyncio
import importlib.util
import json
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Base, ForwardSignalRecord
from app.services import autopilot
from app.services import forward_tracking as ft
from app.services import paper_ledger as pl
from app.services import paper_portfolio as pp
from app.services.event_study import grouped_mean_test
from app.services.market_data import persist_bars
from app.services.paper_scorecard import build_scorecard

ROOT = Path(__file__).resolve().parents[2]
# 2026-01-05 is a Monday; no NYSE holiday until the 19th.
D = [d.date() for d in pd.bdate_range("2026-01-05", "2026-01-16")]


def night(d: date, hour: int = 23) -> datetime:
    """23:00 UTC is 18:00 in New York."""
    return datetime(d.year, d.month, d.day, hour, tzinfo=timezone.utc)


def _spec(**over) -> ft.ForwardSpec:
    return ft.ForwardSpec.model_validate(
        {
            "name": "r",
            "title": "Rule",
            "conditions": [{"feature": "RETURN_1D", "operator": "GT", "value": 0.05}],
            "holding_period": 3,
            "universe": {"symbols": ["AAA", "BBB", "CCC"]},
            "tracking_start": "2026-01-05",
            "verdict": {"date": "2028-01-03", "min_independent_events": 10, "max_pvalue": 0.05},
            **over,
        }
    )


SPEC = _spec()


def _row(sym="AAA", signal=D[0], status=ft.OPEN, spec=SPEC, **over) -> ForwardSignalRecord:
    return ForwardSignalRecord(
        rule_name=spec.name, rule_fingerprint=spec.fingerprint(), symbol=sym, side=spec.side,
        signal_date=signal, status=status, first_seen_at=night(signal), **over,
    )


def _close(row, *, entry=D[1], exit_=D[3], net=0.018, p0=100.0, p1=102.0):
    row.status = ft.CLOSED
    row.entry_date, row.entry_price, row.exit_date, row.exit_price = entry, p0, exit_, p1
    row.net_return, row.benchmark_return, row.excess_return, row.hedge_beta = net, 0.0, net, 1.0
    return row


def _frame(closes, *, days=D, volume=1e7) -> pd.DataFrame:
    """Prices flat at the first close for 40 earlier days (dollar-volume history)."""
    before = [d.date() for d in pd.bdate_range(end=days[0], periods=41)[:-1]]
    c = np.array([closes[0]] * 40 + list(closes), dtype=float)
    o = np.concatenate(([c[0]], c[:-1]))  # opens at the previous close
    return pd.DataFrame(
        {"open": o, "high": c, "low": c, "close": c, "volume": volume, "adj_close": c},
        index=[*before, *days],
    )


FLAT = [100.0] * len(D)


# --- ledger -------------------------------------------------------------------


def test_exits_and_withdrawals_are_new_entries(tmp_path):
    path = tmp_path / "l.jsonl"
    a, b = _row("AAA"), _row("BBB")
    pl.append_entries(path, [SPEC], [a, b], now=night(D[0]))
    first = path.read_text()
    b.status = ft.WITHDRAWN
    pl.append_entries(path, [SPEC], [_close(a), b], now=night(D[3]))
    text = path.read_text()
    assert text.startswith(first)  # append-only
    led = pl.parse_ledger(text)
    assert [e["type"] for e in led.entries] == ["RULE", "CALL", "CALL", "EXIT", "WITHDRAWAL"]
    assert led.ok and led.calls[("r", "AAA", D[0])].result["net_return"] == 0.018
    # Nothing new: nothing written.
    assert pl.append_entries(path, [SPEC], [a, b], now=night(D[4]))["appended"] == 0
    # Found again: also a new entry.
    b.status = ft.OPEN
    pl.append_entries(path, [SPEC], [a, b], now=night(D[4]))
    led = pl.read_ledger(path)
    assert led.entries[-1]["type"] == "REINSTATEMENT" and led.calls[("r", "BBB", D[0])].status == ft.OPEN


@pytest.mark.parametrize(
    "when, live",
    [
        (night(D[0]), True),  # the evening of the signal
        (datetime(2026, 1, 6, 4, 30, tzinfo=timezone.utc), True),  # still D0 in New York
        (datetime(2026, 1, 6, 6, 0, tzinfo=timezone.utc), False),  # entry date, before the open
        (night(D[1]), False),  # entry date, after the close
    ],
)
def test_live_means_exported_before_the_entry_date(tmp_path, when, live):
    path = tmp_path / "l.jsonl"
    pl.append_entries(path, [SPEC], [_row()], now=when)
    led = pl.read_ledger(path)
    assert led.ok and led.entries[1]["live"] is live
    row = _row()
    row.first_seen_at = when
    assert ft.summarize(SPEC, [row], today=D[1])["recorded_live"] == int(live)


def test_entry_session_skips_weekends_and_holidays():
    assert ft.entry_session(date(2026, 1, 16)) == date(2026, 1, 20)  # MLK Day on the 19th


def _tamper(path, fn, *, rehash=False):
    entries = [json.loads(x) for x in path.read_text().splitlines()]
    entries = fn(entries)
    if rehash:
        prev = pl.GENESIS_HASH
        for i, e in enumerate(entries, 1):
            e["seq"], e["prev_hash"] = i, prev
            e["hash"] = prev = pl.entry_hash(e)
    path.write_text("".join(pl._canonical(e) + "\n" for e in entries))


def _ledger(path):
    a, b = _row("AAA"), _row("BBB")
    pl.append_entries(path, [SPEC], [a, b], now=night(D[0]))
    pl.append_entries(path, [SPEC], [_close(a), _close(b, net=-0.05)], now=night(D[3]))


def _edit(entries):
    entries[-1]["net_return"] = 0.5
    return entries


def test_verify_finds_edits_deletions_and_reordering(tmp_path):
    changes = {
        "edit": _edit,
        "delete": lambda es: es[:2] + es[3:],
        "reorder": lambda es: [es[0], es[2], es[1], *es[3:]],
    }
    for name, fn in changes.items():
        path = tmp_path / f"{name}.jsonl"
        _ledger(path)
        assert pl.read_ledger(path).ok
        _tamper(path, fn)
        assert not pl.read_ledger(path).ok, name
        before = path.read_text()
        with pytest.raises(pl.LedgerError):
            pl.append_entries(path, [SPEC], [_row("CCC", D[4])], now=night(D[4]))
        assert path.read_text() == before


def test_rebuilt_or_truncated_chain_is_only_caught_by_an_anchor(tmp_path):
    path, old = tmp_path / "l.jsonl", tmp_path / "old.jsonl"
    _ledger(path)
    old.write_text(path.read_text())
    head = pl.read_ledger(path).head
    for fn in (_edit, lambda es: es[:-1]):
        path.write_text(old.read_text())
        _tamper(path, fn, rehash=True)
        led = pl.read_ledger(path)
        assert led.ok
        assert pl.check_anchor(led, expect_head=head)
        assert pl.check_anchor(led, against=pl.read_ledger(old))


def test_a_backfill_cannot_be_relabelled_live(tmp_path):
    path = tmp_path / "l.jsonl"
    pl.append_entries(path, [SPEC], [_row()], now=night(D[2]))

    def relabel(es):
        es[1]["live"] = True
        return es

    _tamper(path, relabel, rehash=True)
    assert "live mark" in pl.read_ledger(path).errors[0]


def test_verify_command_exit_status(tmp_path, capsys):
    script = ROOT / "backend" / "scripts" / "paper_ledger.py"
    module_spec = importlib.util.spec_from_file_location("paper_ledger_cli", script)
    cli = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(cli)
    path = tmp_path / "l.jsonl"
    assert cli._verify(path, None, None) == 1  # no ledger is not "OK"
    _ledger(path)
    assert cli._verify(path, None, None) == 0
    assert "2 live calls" in capsys.readouterr().out
    assert cli._verify(path, "f" * 64, None) == 1
    _tamper(path, _edit)
    assert cli._verify(path, None, None) == 1
    assert "do not match their hash" in capsys.readouterr().out


# --- book ---------------------------------------------------------------------


def _book(led, bars, specs=None, **kw):
    specs = specs or {(SPEC.name, SPEC.fingerprint()): SPEC}
    bars = {"SPY": _frame(FLAT), **bars}
    return pp.build_portfolio(led, specs, bars, lambda c: ["AAA", "BBB", "CCC"], start=D[0], **kw)


def _led(path, steps):
    for rows, when in steps:
        pl.append_entries(path, [SPEC], rows, now=when)
    led = pl.read_ledger(path, now=night(D[-1]))
    assert led.ok, led.errors
    return led


def test_book_settles_at_the_recorded_return_and_sizes_equally(tmp_path):
    row = _row()
    led = _led(tmp_path / "l", [([row], night(D[0])), ([_close(row)], night(D[3]))])
    out = _book(led, {"AAA": _frame([100, 100, 101, 102, 150, 150, 150, 150, 150, 150])})
    values = [p["value"] for p in out["series"]]
    # $5,000 position; net +1.8% as recorded, and the later jump to 150 is not ours.
    assert values[0] == 100_000 and values[3] == values[-1] == pytest.approx(100_090)
    # While open: marked at the close less 10 bps round trip.
    assert values[2] == pytest.approx(100_000 + 5_000 * (0.01 - 0.001))
    assert out["book"]["trades"] == 1 and out["book"]["open_positions"] == 0
    assert out["book"]["max_drawdown"] == pytest.approx(-0.00005)


def test_past_values_never_change_as_more_data_arrives(tmp_path):
    a, b = _row("AAA"), _row("BBB", D[3])
    rng = np.random.default_rng(1)
    full = {s: _frame(100 * np.cumprod(1 + 0.02 * rng.standard_normal(len(D)))) for s in
            ("AAA", "BBB", "CCC", "SPY")}
    path = tmp_path / "l"
    px = {s: pp.SymbolPrices(f) for s, f in full.items()}
    seen = []
    for i, d in enumerate(D):
        rows = [a] if i < 3 else [a, b]
        for r, s0 in ((a, 0), (b, 3)):
            if i == s0 + 3:
                e, x = px[r.symbol].entry_price(D[s0 + 1]), px[r.symbol].close(d)
                _close(r, entry=D[s0 + 1], exit_=d, p0=e, p1=x, net=x / e - 1 - 0.004)
        pl.append_entries(path, [SPEC], rows, now=night(d))
        led = pl.read_ledger(path, now=night(d))
        out = _book(led, {s: f.loc[: d] for s, f in full.items()})
        keys = ("value", "control", "spy")
        now = [tuple(p[k] for k in keys) for p in out["series"]]
        assert now[: len(seen)] == seen, d  # nothing already shown has moved
        seen = now
    assert out["book"]["trades"] == out["control"]["trades"] == 2


def test_backfilled_calls_are_not_traded(tmp_path):
    row = _close(_row())
    led = _led(tmp_path / "l", [([row], night(D[4]))])
    out = _book(led, {"AAA": _frame(FLAT)})
    assert out["book"]["trades"] == 0 and list(out["skipped"].values()) == ["backfilled"]


def test_withdrawing_after_entry_does_not_remove_the_loss(tmp_path):
    crash = {"AAA": _frame([100, 100, 90, 80, 80, 80, 80, 80, 80, 80])}

    def go(name, withdrawn_on):
        row = _row()
        gone = _row(status=ft.WITHDRAWN)
        led = _led(tmp_path / name, [([row], night(D[0])), ([gone], withdrawn_on)])
        return _book(led, crash)

    early = go("early", datetime(2026, 1, 6, 4, 0, tzinfo=timezone.utc))
    late = go("late", night(D[2]))
    assert early["book"]["trades"] == 0
    assert list(early["skipped"].values()) == ["withdrawn before entry"]
    assert late["book"]["value"] == pytest.approx(100_000 + 5_000 * (-0.2 - 0.001))
    assert late["book"]["open_positions"] == 0


def test_full_book_and_repeat_signals_are_skipped(tmp_path):
    rows = [_row(s) for s in ("AAA", "BBB", "CCC")]
    again = _row("AAA", D[1])
    led = _led(tmp_path / "l", [(rows, night(D[0])), ([*rows, again], night(D[1]))])
    bars = {s: _frame(FLAT) for s in ("AAA", "BBB", "CCC")}
    out = _book(led, bars, rules=pp.PaperRules(max_positions=2))
    assert out["book"]["trades"] == 2
    assert "book was full" in out["skipped"].values()
    out = _book(led, bars)
    assert out["skipped"] == {again_key(again): "already holding this stock"}


def again_key(row):
    return row.rule_name, row.symbol, row.signal_date


def test_short_loses_when_the_stock_rises(tmp_path):
    spec = _spec(side="SHORT", name="s")
    path = tmp_path / "l"
    pl.append_entries(path, [spec], [_row(spec=spec)], now=night(D[0]))
    led = pl.read_ledger(path, now=night(D[-1]))
    out = _book(led, {"AAA": _frame([100, 100, 110, 110, 110, 110, 110, 110, 110, 110])},
                specs={("s", spec.fingerprint()): spec})
    assert out["book"]["value"] < 100_000 - 5_000 * 0.1


def test_control_copies_dates_and_ignores_untradable_stocks(tmp_path):
    rows = [_row("AAA", D[0]), _row("BBB", D[1])]
    led = _led(tmp_path / "l", [([rows[0]], night(D[0])), (rows, night(D[1]))])
    bars = {"AAA": _frame(FLAT), "BBB": _frame(FLAT), "CCC": _frame(FLAT, volume=10)}
    prices = {s: pp.SymbolPrices(f) for s, f in {**bars, "SPY": _frame(FLAT)}.items()}
    specs = {(SPEC.name, SPEC.fingerprint()): SPEC}
    orders, _ = pp.orders_from_ledger(led, specs)
    book = pp.run_book(orders, prices, D)
    picks = pp.control_orders(book.trades, prices, lambda c: ["AAA", "BBB", "CCC"])
    assert picks == pp.control_orders(book.trades, prices, lambda c: ["CCC", "BBB", "AAA"])
    assert {p.symbol for p in picks} == {"AAA", "BBB"}  # CCC trades too little
    assert [(p.entry_date, p.exit_date) for p in picks] == [
        (t.order.entry_date, t.exit_date) for t in book.trades
    ]
    ctl = pp.run_book(picks, prices, D)
    assert ctl.values == pytest.approx(book.values)  # flat prices: same costs, same value


# --- scorecard, endpoint inputs and the nightly hook ---------------------------


async def _db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)()


def test_scorecard_is_empty_without_rules_and_full_with_them(tmp_path):
    specs, path = tmp_path / "specs", tmp_path / "ledger.jsonl"
    specs.mkdir()

    async def go():
        engine, s = await _db()
        kw = {"ledger_path": path, "folder": specs, "now": night(D[5])}
        empty = await build_scorecard(s, **kw)
        assert await pl.export_ledger(s, path=path, folder=specs, now=night(D[0])) is None
        assert not path.exists()

        (specs / "r.yaml").write_text(SPEC.model_dump_json())
        win, loss, late = _row("AAA"), _row("BBB"), _row("CCC", D[1])
        s.add_all([win, loss])
        await persist_bars(s, {x: _frame(FLAT) for x in ("AAA", "BBB", "CCC", "SPY")})
        await s.commit()
        await pl.export_ledger(s, path=path, folder=specs, now=night(D[0]))
        _close(win)
        _close(loss, net=-0.03, p1=97.0)
        s.add(late)
        await s.commit()
        await pl.export_ledger(s, path=path, folder=specs, now=night(D[3]))
        full = await build_scorecard(s, **kw)
        (specs / "r.yaml").unlink()
        removed = await build_scorecard(s, **kw)
        loss.net_return = 0.03
        await s.commit()
        edited = await build_scorecard(s, **kw)
        _tamper(path, _edit)
        broken = await build_scorecard(s, **kw)
        await engine.dispose()
        return empty, full, removed, edited, broken

    empty, full, removed, edited, broken = asyncio.run(go())
    assert empty["rules"] == [] and empty["portfolio"] is None and empty["error"] is None
    json.dumps(full)
    assert (full["record"]["wins"], full["record"]["losses"]) == (1, 1)
    assert [c["symbol"] for c in full["open_calls"]] == ["CCC"]
    assert full["open_calls"][0]["not_in_book_because"] == "backfilled"
    assert full["portfolio"]["book"]["value"] == pytest.approx(100_000 + 5_000 * (0.018 - 0.03))
    assert full["ledger"]["ok"] and full["ledger"]["problems"] == []
    assert removed["rules"][0]["spec_removed"] and len(removed["closed_calls"]) == 2
    # A database edit shows up, and the book keeps the exported result.
    assert "differs" in edited["ledger"]["problems"][0]
    assert edited["portfolio"]["book"] == full["portfolio"]["book"]
    assert broken["portfolio"] is None and "does not verify" in broken["error"]


def test_nightly_hook_reports_a_ledger_failure_without_failing(monkeypatch):
    async def boom(session):
        raise pl.LedgerError("broken")

    monkeypatch.setattr(pl, "export_ledger", boom)

    async def go():
        engine, s = await _db()
        notes: list[str] = []
        lines = await autopilot._track_forward(s, notes)
        await engine.dispose()
        return lines, notes

    lines, notes = asyncio.run(go())
    assert lines == [] and "Paper ledger export failed: broken" in notes[0]


def test_drafts_are_valid_unproven_and_not_loaded():
    drafts = ft.load_specs(ROOT / "docs" / "forward" / "drafts")
    enrolled = ft.load_specs(ROOT / "docs" / "forward")
    assert {s.name for s in enrolled} == {"momentum-near-high-long-60d"}
    # Changing this hash means the frozen rule was edited.
    assert enrolled[0].fingerprint() == "a2c69c18d219d6a4"
    assert len(drafts) == 2
    for s in [*drafts, *enrolled]:
        assert s.title.startswith("Unproven:")
    assert not {s.name for s in drafts} & {s.name for s in enrolled}


def test_grouped_mean_test_matches_known_values():
    # One value per group is the ordinary t test: t = 3 / (sqrt(2.5) / sqrt(5)) = 4.2426, df 4.
    p, lo, hi = grouped_mean_test([1, 2, 3, 4, 5], [0, 1, 2, 3, 4])
    assert p == pytest.approx(0.013236, abs=1e-5)
    assert (lo, hi) == pytest.approx((3 - 1.96324, 3 + 1.96324), abs=1e-3)
    assert grouped_mean_test([-1, -2, -3, -4, -5], [0, 1, 2, 3, 4])[0] == pytest.approx(p)
    assert grouped_mean_test([1, 2], [0, 0]) == (None, None, None)


def test_verdict_does_not_pass_noise_that_stocks_share():
    """No effect, but overlapping holds share market moves: about 2.5% may pass."""
    rng = np.random.default_rng(3)
    hold, n, days, runs = 20, 40, 504, 400
    by_date = grouped = 0
    for _ in range(runs):
        shared = rng.normal(0, 0.006, (days + hold, 1))
        path = np.vstack([np.zeros((1, n)), (shared + rng.normal(0, 0.015, (days + hold, n))).cumsum(0)])
        start = np.add.outer(np.arange(0, days - 2 * hold, hold + 5), rng.integers(0, hold, n))
        x = (path[start + hold, np.arange(n)] - path[start, np.arange(n)]).ravel()
        up = x.mean() > 0
        by_date += up and grouped_mean_test(x, start.ravel())[0] < 0.05
        grouped += up and grouped_mean_test(x, start.ravel() // (2 * hold))[0] < 0.05
    assert grouped / runs < 0.06 < 0.1 < by_date / runs


def test_results_after_the_verdict_date_change_nothing():
    spec = _spec(verdict={"date": "2026-01-14", "min_independent_events": 10, "max_pvalue": 0.05})
    late = _close(_row("AAA", D[6]), entry=D[7], exit_=D[9], net=0.5)
    s = ft.summarize(spec, [_close(_row("BBB")), late], today=date(2026, 2, 1))
    assert s["mean_excess"] == 0.018 and s["closed"] == 2 and s["verdict"] == "INCONCLUSIVE"


def test_windows_are_two_holding_periods_of_sessions():
    assert [ft.verdict_window(SPEC, d) for d in D] == [0] * 6 + [1] * 4
    assert ft.verdict_window(SPEC, date(2027, 1, 4)) == 250 // 6  # across a year end
    assert "windows of 6 trading days" in ft.summarize(SPEC, [])["verdict_rule"]
