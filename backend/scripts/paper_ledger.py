"""Export or verify the append-only paper-trading ledger.

Usage:
    python scripts/paper_ledger.py export                    # append new calls and results
    python scripts/paper_ledger.py verify                    # check the hash chain
    python scripts/paper_ledger.py verify --expect-head HASH # ... and that HASH is still in it
    python scripts/paper_ledger.py verify --against old.jsonl # ... and that history is unchanged

``verify`` needs no database. It exits with status 1 if anything is wrong.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import paper_ledger as pl  # noqa: E402


async def _export(path: Path) -> int:
    from app.db.session import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        result = await pl.export_ledger(session, path=path)
    print("No rule is enrolled and nothing is recorded." if result is None else result)
    return 0


def _verify(path: Path, expect_head: str | None, against: Path | None) -> int:
    for p in (path, against):
        if p is not None and not p.exists():
            print(f"No ledger at {p}")
            return 1
    led = pl.read_ledger(path)
    problems = list(led.errors)
    old = None
    if against is not None:
        old = pl.read_ledger(against)
        problems += [f"earlier copy: {e}" for e in old.errors]
    problems += pl.check_anchor(led, expect_head=expect_head, against=old)
    calls = led.calls.values()
    live = sum(c.live for c in calls)
    print(f"{len(led.entries)} entries, {live} live calls, {len(calls) - live} backfilled")
    print(f"head {led.head}")
    for p in problems:
        print(f"PROBLEM {p}")
    print("FAILED" if problems else "OK")
    return 1 if problems else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("command", choices=["export", "verify"])
    ap.add_argument("--ledger", type=Path, help="default: EXPORT_DIR/paper/ledger.jsonl")
    ap.add_argument("--expect-head")
    ap.add_argument("--against", type=Path)
    args = ap.parse_args()
    ledger = args.ledger or pl.default_ledger_path()
    if args.command == "export":
        sys.exit(asyncio.run(_export(ledger)))
    sys.exit(_verify(ledger, args.expect_head, args.against))
