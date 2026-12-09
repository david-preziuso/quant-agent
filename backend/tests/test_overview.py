"""Program overview: pre-registration parsing and candidate selection."""

from __future__ import annotations

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Base, HypothesisRecord, ResearchRun
from app.services import overview

LAGGARD = [{"feature": "SECTOR_REL_RETURN_20D", "operator": "LT", "value": -0.1}]
OTHER = [{"feature": "RETURN_5D", "operator": "LT", "value": -0.12}]


def test_preregistration_decisions_are_parsed(tmp_path, monkeypatch):
    (tmp_path / "2026-12-07-a.md").write_text(
        "# Pre-registration: rule A\n\n**Written:** 2026-12-07\n\n### Decision: **does not replicate**\n"
    )
    (tmp_path / "2026-12-09-b.md").write_text("# Pre-registration: rule B\n\nno results yet\n")
    monkeypatch.setattr(overview, "PREREG_DIR", tmp_path)
    items = overview._preregistrations()
    assert [(p["title"], p["written"], p["decision"]) for p in items] == [
        ("rule B", "2026-12-09", None),
        ("rule A", "2026-12-07", "does not replicate"),
    ]


def _row(h, *, universe=86, is_mean=0.01, oos=0.01, p=0.01, adj=0.05, status="NEEDS_MORE_RESEARCH"):
    return {
        "hypothesis_id": str(h.id),
        "title": h.title,
        "is_current_methodology": True,
        "universe_size": universe,
        "status": status,
        "research_type": (h.payload or {}).get("research_type", "NEW"),
        "pvalue": p,
        "bh_adjusted_p": adj,
        "in_sample_mean_excess": is_mean,
        "oos_mean_excess": oos,
    }


def test_candidates_exclude_closed_rules_and_flag_the_bar():
    async def go():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        s = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)()
        run = ResearchRun(trigger="MANUAL", state="COMPLETED", metadata_={}, counts={}, ranked_finding_ids=[])
        s.add(run)
        await s.flush()

        def hyp(title, conds, **extra):
            h = HypothesisRecord(
                research_run_id=run.id, title=title, status="NEEDS_MORE_RESEARCH", confidence=0.5,
                payload={"signal_conditions": conds, "holding_period": 20, **extra},
            )
            s.add(h)
            return h

        prereg = hyp("Laggard pre-registered", LAGGARD, research_type="PREREGISTERED")
        closed = hyp("Laggard IT", LAGGARD)
        good = hyp("Oversold", OTHER)
        flips = hyp("Oversold 10d", OTHER, holding_period=10)
        single = hyp("Oversold NVDA", OTHER, holding_period=5)
        await s.flush()
        rows = [
            _row(prereg),
            _row(closed, adj=0.01),
            _row(good, adj=0.08),
            _row(flips, is_mean=-0.002, adj=0.02),
            _row(single, universe=1, adj=0.001),
        ]
        out = await overview._candidates(s, rows)
        await engine.dispose()
        return [(c["title"], c["meets_bar"], c["consistent"]) for c in out]

    # Pre-registered rows, rules a pre-registration decided, and single stocks are
    # excluded; a result that meets the bar ranks above a stronger one that doesn't.
    assert asyncio.run(go()) == [("Oversold", True, True), ("Oversold 10d", False, False)]
