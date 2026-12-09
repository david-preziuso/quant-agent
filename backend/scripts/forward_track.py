"""Run forward tracking by hand.

Usage:
    python scripts/forward_track.py                      # every spec in docs/forward
    python scripts/forward_track.py --spec x.yaml        # one spec file
    python scripts/forward_track.py --dry-run            # roll back instead of saving
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.models import ForwardSignalRecord  # noqa: E402
from app.db.session import AsyncSessionLocal  # noqa: E402
from app.services.forward_tracking import (  # noqa: E402
    ForwardSpec,
    load_specs,
    summarize,
    track_spec,
)


async def main(spec_path: Path | None, dry_run: bool) -> None:
    specs = (
        [ForwardSpec.model_validate(yaml.safe_load(spec_path.read_text()))]
        if spec_path
        else load_specs()
    )
    if not specs:
        print("No forward specs found.")
        return
    async with AsyncSessionLocal() as session:
        for spec in specs:
            result = await track_spec(session, spec)
            rows = (
                await session.execute(
                    select(ForwardSignalRecord).where(ForwardSignalRecord.rule_name == spec.name)
                )
            ).scalars().all()
            s = summarize(spec, list(rows))
            print(result)
            print({k: v for k, v in s.items() if k != "recent"})
            for r in s["recent"]:
                print("  ", r)
        if dry_run:
            await session.rollback()
            print("dry run: rolled back")
        else:
            await session.commit()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    asyncio.run(main(args.spec.resolve() if args.spec else None, args.dry_run))
