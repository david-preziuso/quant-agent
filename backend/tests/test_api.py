"""API endpoint tests with in-memory SQLite."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import date

import numpy as np
import pandas as pd
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Base
from app.db.session import get_db
from app.main import create_app


def _synthetic_download(tickers: list[str], start: str, end: str) -> pd.DataFrame:
    start_d = date.fromisoformat(start)
    dates = pd.bdate_range(start=start_d, periods=90)
    frames = {}
    rng = np.random.default_rng(7)
    for i, t in enumerate(tickers):
        close = 100 + i * 10 + np.cumsum(rng.normal(0, 1, size=len(dates)))
        volume = rng.integers(1_000_000, 3_000_000, size=len(dates)).astype(float)
        if i == 0:
            volume[-1] = volume[-30:-1].mean() * 6
            close[-1] = close[-2] * 1.07
        frames[t] = pd.DataFrame(
            {
                "Open": close * 0.99,
                "High": close * 1.01,
                "Low": close * 0.98,
                "Close": close,
                "Adj Close": close,
                "Volume": volume,
            },
            index=dates,
        )
    if len(tickers) == 1:
        return frames[tickers[0]]
    return pd.concat(frames, axis=1)


@pytest_asyncio.fixture
async def client(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[AsyncClient, None]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    monkeypatch.setattr("app.services.market_data._default_download", _synthetic_download)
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

    import asyncio

    for _ in range(80):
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

    anomalies = await client.get(f"/api/v1/anomalies?runId={run_id}")
    assert anomalies.status_code == 200
    assert isinstance(anomalies.json(), list)

    opportunities = await client.get(f"/api/v1/opportunities?runId={run_id}")
    assert opportunities.status_code == 200
    assert "opportunities" in opportunities.json()

    hypotheses = await client.get(f"/api/v1/hypotheses?runId={run_id}")
    assert hypotheses.status_code == 200
    hyp_body = hypotheses.json()
    assert "artifacts" in hyp_body

    listing = await client.get("/api/v1/research-runs")
    assert listing.status_code == 200
    assert any(r["research_run_id"] == run_id for r in listing.json())
