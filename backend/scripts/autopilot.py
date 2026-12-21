"""Run one autopilot night from the command line (no API server needed).

Usage:
    python scripts/autopilot.py           # respects trading-day / once-a-day guards
    python scripts/autopilot.py --force   # run now regardless (e.g. to test)

Schedule it nightly with ops/launchd/install_autopilot.sh (macOS).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.autopilot import run_autopilot_cycle  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--force", action="store_true", help="ignore trading-day and once-a-day guards")
    args = ap.parse_args()
    result = asyncio.run(run_autopilot_cycle(force=args.force))
    print(json.dumps(result, indent=2, default=str))
    return 1 if result.get("failed") else 0


if __name__ == "__main__":
    raise SystemExit(main())
