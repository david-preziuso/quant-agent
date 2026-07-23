"""CSV exporter unit tests."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Base, HypothesisRecord, ResearchExport, ResearchRun
from app.schemas.domain import ResearchRunState, ResearchTrigger
from app.services.exports.csv_exporter import (
    CSV_COLUMNS,
    build_export_filename,
    export_research_run_csv,
    rows_for_research_run,
)


@pytest_asyncio.fixture
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


def test_build_export_filename():
    rid = uuid4()
    name = build_export_filename(rid, run_date=__import__("datetime").date(2026, 7, 23))
    assert name.startswith("quant-lab-research-2026-07-23-")
    assert name.endswith(".csv")
    assert str(rid).replace("-", "")[:8] in name


@pytest.mark.asyncio
async def test_csv_export_writes_file(tmp_path: Path, db_session: AsyncSession):
    run = ResearchRun(
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.COMPLETED.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
        started_at=datetime.now(timezone.utc),
        completed_at=datetime.now(timezone.utc),
    )
    db_session.add(run)
    await db_session.flush()

    hid = uuid4()
    db_session.add(
        HypothesisRecord(
            id=hid,
            research_run_id=run.id,
            title="Volume momentum",
            status="PROMISING",
            confidence=0.7,
            payload={
                "hypothesis_statement": "test statement",
                "asset_universe": ["AAPL"],
                "source_anomalies": [],
            },
            pipeline_outcome="PROMISING",
            research_generation=0,
            root_hypothesis_id=hid,
        )
    )
    await db_session.flush()

    export = await export_research_run_csv(db_session, run.id, export_dir=tmp_path)
    assert export.status == "SUCCEEDED"
    assert Path(export.file_path).is_file()

    text = Path(export.file_path).read_text(encoding="utf-8")
    header = text.splitlines()[0]
    for col in CSV_COLUMNS:
        assert col in header.split(",")
    assert "Volume momentum" in text
    assert "AAPL" in text

    rows = await rows_for_research_run(db_session, run)
    assert len(rows) == 1
    assert rows[0]["hypothesis_title"] == "Volume momentum"
    # Missing metrics → empty string
    assert rows[0]["sharpe_ratio"] == ""
    assert rows[0]["trade_count"] == ""


@pytest.mark.asyncio
async def test_csv_export_records_failed_status(tmp_path: Path, db_session: AsyncSession, monkeypatch):
    run = ResearchRun(
        trigger=ResearchTrigger.MANUAL.value,
        state=ResearchRunState.COMPLETED.value,
        metadata_={},
        counts={},
        ranked_finding_ids=[],
        started_at=datetime.now(timezone.utc),
    )
    db_session.add(run)
    await db_session.flush()

    async def boom(*_a, **_k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(
        "app.services.exports.csv_exporter.rows_for_research_run",
        boom,
    )
    export = await export_research_run_csv(db_session, run.id, export_dir=tmp_path)
    assert export.status == "FAILED"
    assert "disk full" in (export.error or "")

    stored = (
        await db_session.get(ResearchExport, export.id)
    )
    assert stored is not None
    assert stored.status == "FAILED"
