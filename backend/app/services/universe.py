"""Load configured asset universe."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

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
    data["sectors"] = {
        str(m["symbol"]).upper(): str(m.get("sector") or "") for m in members if m.get("sector")
    }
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
