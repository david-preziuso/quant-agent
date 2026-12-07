"""Regenerate the S&P 500 universe files from Wikipedia.

Writes two files:
* config/sp500.yaml - current constituents (with sector and date added).
* config/sp500_history.yaml - point-in-time membership intervals for every
  ticker that has been in the index, rebuilt from the "Historical components
  of the S&P 500" changes table plus each current member's date added.

Usage:
    python scripts/refresh_sp500.py                         # fetch from Wikipedia
    python scripts/refresh_sp500.py current.wiki history.wiki  # parse saved copies
"""

from __future__ import annotations

import re
import sys
import urllib.request
from datetime import date, datetime
from typing import Any
from pathlib import Path

import yaml

URL = "https://en.wikipedia.org/w/index.php?title=List_of_S%26P_500_companies&action=raw"
HISTORY_URL = (
    "https://en.wikipedia.org/w/index.php?title=Historical_components_of_the_S%26P_500&action=raw"
)
OUT = Path(__file__).resolve().parents[2] / "config" / "sp500.yaml"
HISTORY_OUT = Path(__file__).resolve().parents[2] / "config" / "sp500_history.yaml"
_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]*$")


def _clean(cell: str) -> str:
    cell = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", cell)
    return cell.strip().strip("|").strip()


def parse(wikitext: str) -> list[dict[str, str]]:
    start = wikitext.index('id="constituents"')
    end = wikitext.index("\n|}", start)
    rows = wikitext[start:end].split("\n|-\n")[1:]
    out = []
    for row in rows:
        # Cells are "||"-separated, either one per line or several per line.
        cells: list[str] = []
        for line in row.split("\n"):
            if line.startswith("|"):
                cells.extend(line.lstrip("|").split("||"))
        if not cells:
            continue
        m = re.search(r"\{\{\s*\w*Symbol\s*\|\s*([A-Z.\-]+)", cells[0])
        if not m:
            continue
        vals = [_clean(c) for c in cells]
        out.append(
            {
                # Yahoo uses '-' for share classes (BRK.B -> BRK-B).
                "symbol": m.group(1).replace(".", "-"),
                "name": vals[1] if len(vals) > 1 else "",
                "sector": vals[2] if len(vals) > 2 else "",
                "date_added": vals[5] if len(vals) > 5 else "",
            }
        )
    return out


def _row_cells(row: str) -> list[str]:
    cells: list[str] = []
    for line in row.split("\n"):
        if line.startswith("|") and not line.startswith("|}"):
            cells.extend(c.strip() for c in line[1:].lstrip("|").split("||"))
    return cells


def _ticker(cell: str) -> str | None:
    m = re.search(r"\{\{\s*\w*Symbol\s*\|\s*([A-Z0-9.\-]+)", cell)
    raw = m.group(1) if m else _clean(cell).split(" ")[0] if _clean(cell) else ""
    raw = raw.strip()
    return raw.replace(".", "-") if _TICKER_RE.match(raw) else None


def parse_changes(wikitext: str) -> list[dict[str, Any]]:
    """Rows of the changes table: effective date, ticker added, ticker removed."""
    start = wikitext.index('id="changes"')
    end = wikitext.index("\n|}", start)
    out = []
    for row in wikitext[start:end].split("\n|-\n")[1:]:
        cells = _row_cells(row)
        if len(cells) < 5:
            continue
        try:
            eff = datetime.strptime(_clean(cells[0]), "%B %d, %Y").date()
        except ValueError:
            continue
        added, removed = _ticker(cells[1]), _ticker(cells[3])
        if added or removed:
            out.append({"date": eff, "added": added, "removed": removed})
    return out


def build_intervals(
    members: list[dict[str, str]], changes: list[dict[str, Any]]
) -> tuple[dict[str, list[list[str | None]]], list[str]]:
    """Membership intervals [start, end) per ticker; None = open-ended.

    Current members' latest interval starts at their constituents-table date
    added (the authority for current members). Tickers that were added but
    never removed and are not current members are almost always renames (the
    company is still in the index under a new ticker, covered by that ticker's
    own date added); they are dropped and returned as ``unresolved``.
    """
    current: dict[str, date | None] = {}
    for m in members:
        try:
            current[m["symbol"]] = date.fromisoformat(str(m.get("date_added"))[:10])
        except ValueError:
            current[m["symbol"]] = None
    events: dict[str, list[tuple[date, str]]] = {}
    for c in changes:
        if c["removed"]:
            events.setdefault(c["removed"], []).append((c["date"], "remove"))
        if c["added"]:
            events.setdefault(c["added"], []).append((c["date"], "add"))

    intervals: dict[str, list[list[str | None]]] = {}
    unresolved: list[str] = []
    for ticker in sorted(set(events) | set(current)):
        spans: list[list[str | None]] = []
        open_from: date | None = None
        is_open = False
        for d, kind in sorted(events.get(ticker, []), key=lambda e: (e[0], e[1] == "add")):
            if kind == "add":
                if not is_open:
                    open_from, is_open = d, True
            else:
                spans.append([open_from.isoformat() if is_open and open_from else None, d.isoformat()])
                open_from, is_open = None, False
        if ticker in current:
            start = current[ticker] or open_from
            last_end = spans[-1][1] if spans else None
            if start is not None and last_end is not None and start.isoformat() < last_end:
                start = open_from
            spans.append([start.isoformat() if start else None, None])
        elif is_open:
            unresolved.append(ticker)
        if spans:
            intervals[ticker] = spans
    return intervals, unresolved


def _fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "quant-agent-universe/1.0"})
    return urllib.request.urlopen(req, timeout=30).read().decode()


def main() -> None:
    if len(sys.argv) > 2:
        text, history = Path(sys.argv[1]).read_text(), Path(sys.argv[2]).read_text()
    else:
        text, history = _fetch(URL), _fetch(HISTORY_URL)
    members = parse(text)
    if len(members) < 450:
        raise SystemExit(f"Parsed only {len(members)} members; table format may have changed")
    members.sort(key=lambda m: m["symbol"])
    doc = {
        "name": "sp500_current",
        "as_of": date.today().isoformat(),
        "source": "Wikipedia: List of S&P 500 companies",
        "survivorship_biased": True,
        "members": members,
    }
    OUT.write_text(
        "# Generated by backend/scripts/refresh_sp500.py - do not edit by hand.\n"
        + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)
    )
    print(f"wrote {len(members)} members to {OUT}")

    changes = parse_changes(history)
    if len(changes) < 200:
        raise SystemExit(f"Parsed only {len(changes)} index changes; table format may have changed")
    intervals, unresolved = build_intervals(members, changes)
    hist = {
        "name": "sp500_point_in_time",
        "as_of": date.today().isoformat(),
        "source": "Wikipedia: Historical components of the S&P 500 + List of S&P 500 companies",
        "note": (
            "Intervals are [start, end): a ticker is a member from start (inclusive) to "
            "end (exclusive, the effective date of its removal). null start = before "
            "the earliest recorded change; null end = current member."
        ),
        "changes_parsed": len(changes),
        "earliest_change": min(c["date"] for c in changes).isoformat(),
        "unresolved_tickers": unresolved,
        "intervals": intervals,
    }
    HISTORY_OUT.write_text(
        "# Generated by backend/scripts/refresh_sp500.py - do not edit by hand.\n"
        + yaml.safe_dump(hist, sort_keys=False, allow_unicode=True, default_flow_style=None)
    )
    removed = sum(1 for t in intervals if t not in {m["symbol"] for m in members})
    print(
        f"wrote {len(intervals)} tickers ({removed} former members) from {len(changes)} "
        f"changes to {HISTORY_OUT}; {len(unresolved)} unresolved (likely renames)"
    )


if __name__ == "__main__":
    main()
