"""Append-only, hash-chained public ledger of forward calls.

``forward_signals`` lives in a private database, so nobody outside can tell
whether a row was changed. The ledger is a JSONL file with one entry per line;
each entry carries the hash of the previous one, so editing, deleting or
reordering any past line breaks every hash after it.

Entry types:

- ``RULE``          a frozen spec, in full, the first time it (or an edit) is seen
- ``CALL``          a new signal; ``live`` is true only if it was exported
                    before its entry date, otherwise it is a backfill
- ``EXIT``          the result, when the holding period ends
- ``WITHDRAWAL``    the nightly replay no longer finds the signal
- ``REINSTATEMENT`` a later replay finds it again

Nothing is ever rewritten. What the chain cannot prove by itself is *when* it
was written: whoever holds the file could rebuild all of it. That needs a copy
of a past head hash somewhere the author does not control (a pushed commit, a
published page), checked with ``verify --expect-head`` or ``--against``.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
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
    entry_session,
    load_specs,
    market_date,
    recorded_before_entry,
)

LEDGER_VERSION = 1
GENESIS_HASH = "0" * 64
RULE, CALL, EXIT = "RULE", "CALL", "EXIT"
WITHDRAWAL, REINSTATEMENT = "WITHDRAWAL", "REINSTATEMENT"
_RESULT_FIELDS = (
    "entry_date",
    "entry_price",
    "exit_date",
    "exit_price",
    "net_return",
    "benchmark_return",
    "excess_return",
    "hedge_beta",
)
# Allowed state before each call entry, and the state after it.
_TRANSITIONS = {
    CALL: (None, OPEN),
    EXIT: (OPEN, CLOSED),
    WITHDRAWAL: (OPEN, WITHDRAWN),
    REINSTATEMENT: (WITHDRAWN, OPEN),
}

Key = tuple[str, str, date]


class LedgerError(RuntimeError):
    """The ledger is broken, or an append would break it."""


def default_ledger_path() -> Path:
    from app.config import get_settings

    return get_settings().export_path / "paper" / "ledger.jsonl"


# --- entries and hashes -------------------------------------------------------


def _canonical(entry: dict[str, Any]) -> str:
    return json.dumps(
        entry, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )


def entry_hash(entry: dict[str, Any]) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(_canonical(body).encode()).hexdigest()


def _plain(value: Any) -> Any:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _call_key(entry: dict[str, Any]) -> Key:
    return entry["rule"], entry["symbol"], date.fromisoformat(entry["signal_date"])


# --- reading ------------------------------------------------------------------


@dataclass
class LedgerCall:
    """One call as the ledger tells it, folded from its entries."""

    rule: str
    fingerprint: str
    symbol: str
    side: str
    signal_date: date
    entry_session: date
    exported_at: datetime
    live: bool  # the CALL was exported before the entry date
    status: str = OPEN
    # Still standing when the entry date began. A live call that was withdrawn
    # beforehand never became a position; one withdrawn later did.
    stood_at_entry: bool = False
    withdrawn_at: datetime | None = None
    result: dict[str, Any] | None = None

    @property
    def key(self) -> Key:
        return self.rule, self.symbol, self.signal_date


@dataclass
class Ledger:
    entries: list[dict[str, Any]] = field(default_factory=list)
    calls: dict[Key, LedgerCall] = field(default_factory=dict)
    # (rule name, fingerprint) -> its RULE entry
    rules: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def head(self) -> str:
        return self.entries[-1]["hash"] if self.entries else GENESIS_HASH


def parse_ledger(text: str, *, now: datetime | None = None) -> Ledger:
    """Read and check a ledger. Problems are listed in ``errors``, not raised."""
    now = now or datetime.now(timezone.utc)
    led = Ledger()
    prev, last_time = GENESIS_HASH, None
    if text and not text.endswith("\n"):
        led.errors.append("the last line is incomplete")
    for n, line in enumerate(text.splitlines(), start=1):
        try:
            e = json.loads(line)
            if _canonical(e) != line:
                led.errors.append(f"line {n}: not in canonical form")
            if e["v"] != LEDGER_VERSION:
                led.errors.append(f"line {n}: unknown ledger version {e['v']!r}")
            if e["seq"] != n:
                led.errors.append(f"line {n}: sequence number is {e['seq']}")
            if e["prev_hash"] != prev:
                led.errors.append(f"line {n}: does not follow from the previous entry")
            if entry_hash(e) != e["hash"]:
                led.errors.append(f"line {n}: contents do not match their hash")
            when = datetime.fromisoformat(e["exported_at"])
            if last_time is not None and when < last_time:
                led.errors.append(f"line {n}: dated before the previous entry")
            if when > now:
                led.errors.append(f"line {n}: dated in the future")
            _fold(led, e, when, n)
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            led.errors.append(f"line {n}: unreadable ({type(exc).__name__}: {exc})")
            break  # nothing after an unreadable line can be checked
        led.entries.append(e)
        prev, last_time = e["hash"], when
    return led


def _fold(led: Ledger, e: dict[str, Any], when: datetime, n: int) -> None:
    if e["type"] == RULE:
        led.rules.setdefault((e["rule"], e["fingerprint"]), e)
        return
    if e["type"] not in _TRANSITIONS:
        raise ValueError(f"unknown entry type {e['type']!r}")
    key = _call_key(e)
    call = led.calls.get(key)
    before, after = _TRANSITIONS[e["type"]]
    if (call.status if call else None) != before:
        led.errors.append(f"line {n}: {e['type']} is out of order for {key[1]} {key[2]}")
        return
    in_time = recorded_before_entry(when, key[2])
    if e["type"] == CALL:
        planned = entry_session(key[2])
        if e["live"] is not in_time or e["planned_entry_date"] != planned.isoformat():
            led.errors.append(f"line {n}: its live mark does not match its own dates")
        led.calls[key] = LedgerCall(
            rule=key[0],
            fingerprint=e["fingerprint"],
            symbol=key[1],
            side=e["side"],
            signal_date=key[2],
            entry_session=planned,
            exported_at=when,
            live=in_time,
            stood_at_entry=in_time,
        )
        return
    assert call is not None
    call.status = after
    if e["type"] == EXIT:
        call.result = {
            k: date.fromisoformat(e[k]) if k.endswith("_date") else e[k] for k in _RESULT_FIELDS
        }
    elif e["type"] == WITHDRAWAL:
        call.withdrawn_at = when
        if in_time:
            call.stood_at_entry = False
    else:
        call.withdrawn_at = None
        if in_time:
            call.stood_at_entry = call.live


def read_ledger(path: Path, *, now: datetime | None = None) -> Ledger:
    return parse_ledger(path.read_text() if path.exists() else "", now=now)


def check_anchor(
    led: Ledger, *, expect_head: str | None = None, against: Ledger | None = None
) -> list[str]:
    """Compare with an earlier hash or copy: this is what exposes a rebuilt chain."""
    problems = []
    hashes = [e["hash"] for e in led.entries]
    if expect_head is not None and expect_head not in (GENESIS_HASH, *hashes):
        problems.append(f"the expected hash {expect_head} is not in this ledger")
    if against is not None:
        old = [e["hash"] for e in against.entries]
        if hashes[: len(old)] != old:
            problems.append("the earlier copy is not a prefix of this ledger: history was changed")
    return problems


# --- exporting ----------------------------------------------------------------


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def pending_entries(
    led: Ledger, specs: Iterable[ForwardSpec], rows: Iterable[ForwardSignalRecord], now: datetime
) -> list[dict[str, Any]]:
    """Entries (without chain fields) that bring the ledger up to date."""
    out: list[dict[str, Any]] = []
    for spec in specs:
        fp = spec.fingerprint()
        if (spec.name, fp) not in led.rules:
            out.append(
                {
                    "type": RULE,
                    "rule": spec.name,
                    "fingerprint": fp,
                    "spec": spec.model_dump(mode="json"),
                    "before_tracking_start": market_date(now) < spec.tracking_start,
                }
            )
    for row in sorted(rows, key=lambda r: (r.signal_date, r.rule_name, r.symbol)):
        base = {
            "rule": row.rule_name,
            "symbol": row.symbol,
            "signal_date": row.signal_date.isoformat(),
        }
        call = led.calls.get((row.rule_name, row.symbol, row.signal_date))
        state = call.status if call else None
        if state is None:
            out.append(
                {
                    **base,
                    "type": CALL,
                    "fingerprint": row.rule_fingerprint,
                    "side": row.side,
                    "planned_entry_date": entry_session(row.signal_date).isoformat(),
                    "live": recorded_before_entry(now, row.signal_date),
                }
            )
            state = OPEN
        elif state == WITHDRAWN and row.status != WITHDRAWN:
            out.append({**base, "type": REINSTATEMENT})
            state = OPEN
        if state == OPEN and row.status == CLOSED:
            out.append(
                {**base, "type": EXIT, **{k: _plain(getattr(row, k)) for k in _RESULT_FIELDS}}
            )
        elif state == OPEN and row.status == WITHDRAWN:
            out.append({**base, "type": WITHDRAWAL})
    return out


def append_entries(
    path: Path,
    specs: Iterable[ForwardSpec],
    rows: Iterable[ForwardSignalRecord],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Append what is new. Refuses to extend a ledger that does not verify."""
    now = now or datetime.now(timezone.utc)
    with _locked(path):
        led = read_ledger(path, now=now)
        if not led.ok:
            raise LedgerError(f"ledger does not verify, nothing appended: {led.errors[0]}")
        prev, lines, counts = led.head, [], {}
        for seq, body in enumerate(pending_entries(led, specs, rows, now), len(led.entries) + 1):
            entry = {
                "v": LEDGER_VERSION,
                "seq": seq,
                "exported_at": now.isoformat(),
                "prev_hash": prev,
                **body,
            }
            entry["hash"] = prev = entry_hash(entry)
            lines.append(_canonical(entry) + "\n")
            counts[body["type"]] = counts.get(body["type"], 0) + 1
        if lines:
            with path.open("a") as f:
                f.write("".join(lines))
                f.flush()
                os.fsync(f.fileno())
    return {"appended": len(lines), "counts": counts, "entries": len(led.entries) + len(lines), "head": prev}


async def export_ledger(
    session: AsyncSession,
    *,
    path: Path | None = None,
    folder: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Export new calls and results. None when there is nothing to keep a ledger of."""
    path = path or default_ledger_path()
    specs = load_specs(folder)
    rows = (await session.execute(select(ForwardSignalRecord))).scalars().all()
    if not specs and not rows and not path.exists():
        return None
    return append_entries(path, specs, rows, now=now)


def reconcile(led: Ledger, rows: Iterable[ForwardSignalRecord]) -> list[str]:
    """Where the database contradicts what was already published in the ledger."""
    problems = []
    by_key = {(r.rule_name, r.symbol, r.signal_date): r for r in rows}
    for key, call in led.calls.items():
        label = f"{call.symbol} {call.signal_date} ({call.rule})"
        row = by_key.get(key)
        if row is None:
            problems.append(f"{label} is in the ledger but gone from the database")
        elif call.status == CLOSED and (
            row.status != CLOSED
            or any(not _same(getattr(row, k), call.result[k]) for k in _RESULT_FIELDS)
        ):
            problems.append(f"{label}: the database result differs from the exported one")
    return problems


def _same(a: Any, b: Any) -> bool:
    a = _plain(a) if isinstance(a, float) else a
    if isinstance(a, float) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
    return a == b


def digest_line(result: dict[str, Any]) -> str:
    c = result["counts"]
    return (
        f"- Paper ledger: {c.get(CALL, 0)} calls, {c.get(EXIT, 0)} exits and "
        f"{c.get(WITHDRAWAL, 0)} withdrawals added; {result['entries']} entries, "
        f"head `{result['head'][:16]}`."
    )
