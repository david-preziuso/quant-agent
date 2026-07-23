"""Load configured asset universe."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from app.config import get_settings


def load_universe(path: Path | None = None) -> dict[str, Any]:
    settings = get_settings()
    config_path = path or settings.universe_path
    if not config_path.exists():
        # Fallback relative to repo root when running from backend/
        alt = Path(__file__).resolve().parents[3] / "config" / "universe.yaml"
        if alt.exists():
            config_path = alt
        else:
            raise FileNotFoundError(f"Universe config not found: {config_path}")
    with config_path.open() as f:
        data = yaml.safe_load(f)
    if not data or "symbols" not in data:
        raise ValueError("universe.yaml must contain a 'symbols' list")
    return data


def get_universe_symbols(path: Path | None = None) -> list[str]:
    return list(load_universe(path)["symbols"])
