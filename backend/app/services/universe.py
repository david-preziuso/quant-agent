"""Load configured asset universe."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from app.config import get_settings


def _resolve(path: Path | None) -> Path:
    settings = get_settings()
    config_path = path or settings.universe_path
    if not config_path.exists():
        # Fallback relative to repo root when running from backend/
        alt = Path(__file__).resolve().parents[3] / "config" / "universe.yaml"
        if alt.exists():
            return alt
        raise FileNotFoundError(f"Universe config not found: {config_path}")
    return config_path


@lru_cache(maxsize=8)
def _load(config_path: Path, mtime: float) -> dict[str, Any]:
    with config_path.open() as f:
        data = yaml.safe_load(f) or {}
    members: list[dict[str, Any]] = []
    if data.get("members_file"):
        members_path = config_path.parent / str(data["members_file"])
        with members_path.open() as f:
            mdoc = yaml.safe_load(f) or {}
        members = list(mdoc.get("members") or [])
        data["survivorship_biased"] = bool(mdoc.get("survivorship_biased", True))
        data["members_as_of"] = mdoc.get("as_of")
    extra = [str(s).upper() for s in (data.get("symbols") or [])]
    symbols = list(dict.fromkeys([*(str(m["symbol"]).upper() for m in members), *extra]))
    if not symbols:
        raise ValueError("universe config must contain 'symbols' and/or a 'members_file'")
    data["symbols"] = symbols
    sectors: dict[str, str] = {}
    if data.get("former_sectors_file"):
        fpath = config_path.parent / str(data["former_sectors_file"])
        if fpath.exists():
            with fpath.open() as f:
                fdoc = yaml.safe_load(f) or {}
            sectors.update({str(k).upper(): str(v) for k, v in (fdoc.get("sectors") or {}).items()})
    # Current members' GICS sectors take precedence.
    sectors.update(
        {str(m["symbol"]).upper(): str(m.get("sector") or "") for m in members if m.get("sector")}
    )
    data["sectors"] = sectors
    return data


def load_universe(path: Path | None = None) -> dict[str, Any]:
    config_path = _resolve(path)
    return dict(_load(config_path, config_path.stat().st_mtime))


def get_universe_symbols(path: Path | None = None) -> list[str]:
    return list(load_universe(path)["symbols"])


def get_sector_map(path: Path | None = None) -> dict[str, str]:
    """Ticker -> GICS sector (empty for ETFs / universes without sector data)."""
    try:
        return dict(load_universe(path).get("sectors") or {})
    except (FileNotFoundError, ValueError):
        return {}


# Smallest sector worth testing a rule across.
MIN_SECTOR_SIZE = 5


def sector_universe(
    symbol: str, sectors: dict[str, str] | None = None
) -> tuple[list[str], str] | None:
    """The stock's GICS sector as a test universe (stock first) and its label.

    None when the stock has no sector data or the sector is too small. Used so
    a rule is tested across a sector instead of on one stock, where there are
    too few independent events for the result to mean much.
    """
    if sectors is None:
        sectors = get_sector_map()
    sectors = {k.upper(): v for k, v in sectors.items()}
    sym = symbol.upper()
    sector = sectors.get(sym)
    if not sector:
        return None
    peers = sorted(s for s, sec in sectors.items() if sec == sector and s != sym)
    if len(peers) + 1 < MIN_SECTOR_SIZE:
        return None
    return [sym, *peers], f"{sector} sector ({len(peers) + 1} stocks)"


# --------------------------------------------------------------------------
# Point-in-time index membership (survivorship-bias control)
# --------------------------------------------------------------------------


class Membership:
    """Which tickers were in the index on which dates.

    Intervals are [start, end): ``None`` start = before the earliest recorded
    change, ``None`` end = still a member.
    """

    def __init__(self, intervals: dict[str, list[tuple[date | None, date | None]]]):
        self.intervals = {k.upper(): v for k, v in intervals.items()}

    def __contains__(self, ticker: str) -> bool:
        return ticker.upper() in self.intervals

    def is_member(self, ticker: str, d: date) -> bool:
        return any(
            (s is None or s <= d) and (e is None or d < e)
            for s, e in self.intervals.get(ticker.upper(), [])
        )

    def members_between(self, start: date, end: date) -> list[str]:
        """Every ticker that was a member at any point in [start, end]."""
        return sorted(
            t
            for t, spans in self.intervals.items()
            if any((s is None or s <= end) and (e is None or e > start) for s, e in spans)
        )

    def mask(self, ticker: str, index) -> np.ndarray:
        """Boolean membership for each date in a DatetimeIndex / date index."""
        ns = _day_ns(index)
        out = np.zeros(len(ns), dtype=bool)
        for s, e in self.intervals.get(ticker.upper(), []):
            m = np.ones(len(ns), dtype=bool)
            if s is not None:
                m &= ns >= pd.Timestamp(s).value
            if e is not None:
                m &= ns < pd.Timestamp(e).value
            out |= m
        return out


def _day_ns(index) -> np.ndarray:
    """Midnight-normalised int64 nanoseconds for any date-like index."""
    idx = index if isinstance(index, pd.DatetimeIndex) else pd.to_datetime(index)
    # Force ns: pandas may store dates at s/us resolution, so asi8 alone is
    # not comparable with Timestamp.value.
    return np.asarray(idx.normalize(), dtype="datetime64[ns]").view("i8")


@lru_cache(maxsize=4)
def _load_membership(history_path: Path, mtime: float) -> Membership:
    with history_path.open() as f:
        doc = yaml.safe_load(f) or {}

    def _d(v):
        return None if v in (None, "") else date.fromisoformat(str(v)[:10])

    return Membership(
        {t: [(_d(s), _d(e)) for s, e in spans] for t, spans in (doc.get("intervals") or {}).items()}
    )


def get_membership(path: Path | None = None) -> Membership | None:
    """Point-in-time membership for the configured universe, if it has a history file."""
    try:
        config_path = _resolve(path)
        data = load_universe(path)
    except (FileNotFoundError, ValueError):
        return None
    name = data.get("history_file")
    if not name:
        return None
    hp = config_path.parent / str(name)
    if not hp.exists():
        return None
    return _load_membership(hp, hp.stat().st_mtime)
