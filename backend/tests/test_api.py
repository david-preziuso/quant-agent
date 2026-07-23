"""API endpoint tests with in-memory SQLite."""

from __future__ import annotations

from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Base
from app.db.session import get_db
from app.main import create_app


@pytest_asyncio.fixture
async def client(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[AsyncClient, None]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    monkeypatch.setattr(
        "app.services.research_runs.load_universe",
        lambda path=None: {
            "name": "test",
            "benchmark": "SPY",
            "lookback_days": 60,
            "symbols": ["AAPL", "MSFT", "NVDA"],
        },
    )
    monkeypatch.setattr(
        "app.api.routes.research_runs.AsyncSessionLocal",
        session_factory,
    )

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app = create_app()
    app.dependency_overrides[get_db] = override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    await engine.dispose()


@pytest.mark.asyncio
async def test_health(client: AsyncClient):
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"


@pytest.mark.asyncio
async def test_create_and_list_research_run(client: AsyncClient):
    resp = await client.post(
        "/api/v1/research-runs",
        json={"trigger": "MANUAL", "universe": ["AAPL", "MSFT", "NVDA"], "max_hypotheses": 2},
    )
    assert resp.status_code == 202
    body = resp.json()
    run_id = body["research_run_id"]
    assert body["state"] == "PENDING"

    # Allow background task to finish
    import asyncio

    for _ in range(50):
        detail = await client.get(f"/api/v1/research-runs/{run_id}")
        assert detail.status_code == 200
        if detail.json()["state"] in ("COMPLETED", "FAILED"):
            break
        await asyncio.sleep(0.05)

    detail = await client.get(f"/api/v1/research-runs/{run_id}")
    assert detail.json()["state"] == "COMPLETED"

    activity = await client.get(f"/api/v1/research-runs/{run_id}/activity")
    assert activity.status_code == 200
    acts = activity.json()["activities"]
    assert len(acts) >= 5

    listing = await client.get("/api/v1/research-runs")
    assert listing.status_code == 200
    assert any(r["research_run_id"] == run_id for r in listing.json())
