"""DB-first bar sync: coverage, incremental updates, restatement, adjustment."""

from __future__ import annotations

import time
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Base, MarketBar, Symbol
from app.services.event_study import block_bootstrap_mean_ci, bootstrap_mean_ci
from app.services.market_data import adjust_for_dividends, load_bars, sync_bars


class FakeProvider:
    """Deterministic daily bars; records every download call."""

    def __init__(self) -> None:
        self.dates = pd.bdate_range("2023-01-02", "2024-12-31")
        rng = np.random.default_rng(3)
        self.close = {
            t: 100 * np.cumprod(1 + rng.normal(0.0005, 0.01, len(self.dates)))
            for t in ("AAA", "BBB")
        }
        # adj_close / close factor per date (1.0 = no dividends yet)
        self.adj = {t: np.ones(len(self.dates)) for t in self.close}
        self.calls: list[tuple[tuple[str, ...], str, str]] = []
        self.fail = False

    def pay_dividend(self, ticker: str, ex_date: date, pct: float) -> None:
        """Retroactively scale adj_close before the ex-date, as Yahoo does."""
        mask = np.array([d.date() < ex_date for d in self.dates])
        self.adj[ticker][mask] *= 1.0 - pct

    def __call__(self, tickers: list[str], start: str, end: str) -> pd.DataFrame:
        self.calls.append((tuple(tickers), start, end))
        if self.fail:
            raise RuntimeError("provider down")
        sel = (self.dates >= pd.Timestamp(start)) & (self.dates < pd.Timestamp(end))
        idx = self.dates[sel]
        frames = {}
        for t in tickers:
            c = self.close[t][sel]
            frames[t] = pd.DataFrame(
                {
                    "Open": c * 0.999,
                    "High": c * 1.01,
                    "Low": c * 0.99,
                    "Close": c,
                    "Adj Close": c * self.adj[t][sel],
                    "Volume": np.full(len(c), 1e6),
                },
                index=idx,
            )
        return pd.concat(frames, axis=1)


def _utc(y: int, m: int, d: int, h: int = 12) -> datetime:
    return datetime(y, m, d, h, tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        yield s
    await engine.dispose()


async def _count(session: AsyncSession, ticker: str) -> int:
    sym = await session.scalar(select(Symbol).where(Symbol.ticker == ticker))
    return int(
        await session.scalar(
            select(func.count()).select_from(MarketBar).where(MarketBar.symbol_id == sym.id)
        )
    )


@pytest.mark.asyncio
async def test_second_sync_is_served_from_db(session: AsyncSession):
    p = FakeProvider()
    kw = dict(start=date(2023, 6, 1), end=date(2024, 6, 28), downloader=p)
    a1 = await sync_bars(session, ["AAA", "BBB"], now=_utc(2024, 7, 1), **kw)
    assert a1 == {"AAA": "full", "BBB": "full"}
    assert len(p.calls) == 1  # both symbols batched in one download
    a2 = await sync_bars(session, ["AAA", "BBB"], now=_utc(2024, 7, 1, 18), **kw)
    assert a2 == {"AAA": "fresh", "BBB": "fresh"}
    assert len(p.calls) == 1


@pytest.mark.asyncio
async def test_incremental_update_fetches_only_recent_window(session: AsyncSession):
    p = FakeProvider()
    await sync_bars(
        session, ["AAA"], start=date(2023, 6, 1), end=date(2024, 6, 14),
        downloader=p, now=_utc(2024, 6, 15),
    )
    n1 = await _count(session, "AAA")
    actions = await sync_bars(
        session, ["AAA"], start=date(2023, 6, 1), end=date(2024, 6, 28),
        downloader=p, now=_utc(2024, 7, 1),
    )
    assert actions == {"AAA": "incremental"}
    _, start, _ = p.calls[-1]
    assert date.fromisoformat(start) >= date(2024, 5, 31)  # overlap only
    assert await _count(session, "AAA") == n1 + 10  # 06-17..06-28


@pytest.mark.asyncio
async def test_dividend_restatement_triggers_full_refresh(session: AsyncSession):
    p = FakeProvider()
    await sync_bars(
        session, ["AAA"], start=date(2023, 6, 1), end=date(2024, 6, 14),
        downloader=p, now=_utc(2024, 6, 15),
    )
    p.pay_dividend("AAA", date(2024, 6, 20), 0.01)
    actions = await sync_bars(
        session, ["AAA"], start=date(2023, 6, 1), end=date(2024, 6, 28),
        downloader=p, now=_utc(2024, 7, 1),
    )
    assert actions == {"AAA": "restated"}
    # Re-downloaded from the covered start, and old rows now carry the new factor.
    assert date.fromisoformat(p.calls[-1][1]) == date(2023, 6, 1)
    bars = await load_bars(
        session, ["AAA"], start=date(2023, 6, 1), as_of=date(2024, 6, 28), adjusted=False
    )
    old = bars["AAA"].loc[date(2024, 1, 2)]
    assert old["adj_close"] / old["close"] == pytest.approx(0.99)


@pytest.mark.asyncio
async def test_earlier_start_triggers_backfill(session: AsyncSession):
    p = FakeProvider()
    await sync_bars(
        session, ["AAA"], start=date(2024, 1, 2), end=date(2024, 6, 28),
        downloader=p, now=_utc(2024, 7, 1),
    )
    actions = await sync_bars(
        session, ["AAA"], start=date(2023, 3, 1), end=date(2024, 6, 28),
        downloader=p, now=_utc(2024, 7, 1, 18),
    )
    assert actions == {"AAA": "full"}
    sym = await session.scalar(select(Symbol).where(Symbol.ticker == "AAA"))
    assert sym.bars_synced_from == date(2023, 3, 1)


@pytest.mark.asyncio
async def test_provider_failure_keeps_existing_bars(session: AsyncSession):
    p = FakeProvider()
    await sync_bars(
        session, ["AAA"], start=date(2023, 6, 1), end=date(2024, 6, 14),
        downloader=p, now=_utc(2024, 6, 15),
    )
    n1 = await _count(session, "AAA")
    p.fail = True
    actions = await sync_bars(
        session, ["AAA"], start=date(2023, 6, 1), end=date(2024, 6, 28),
        downloader=p, now=_utc(2024, 7, 1),
    )
    assert actions == {"AAA": "failed"}
    assert await _count(session, "AAA") == n1


def test_adjust_for_dividends_scales_ohlc_and_keeps_raw():
    df = pd.DataFrame(
        {
            "open": [10.0, 10.0],
            "high": [11.0, 11.0],
            "low": [9.0, 9.0],
            "close": [10.0, 10.0],
            "volume": [1.0, 1.0],
            "adj_close": [9.8, 10.0],  # 2% dividend paid between the days
        }
    )
    out = adjust_for_dividends(df)
    assert out["close"].tolist() == pytest.approx([9.8, 10.0])
    assert out["open"].iloc[0] == pytest.approx(9.8)
    assert out["raw_close"].tolist() == [10.0, 10.0]
    # Flat raw price + dividend => positive total return
    assert out["close"].pct_change().iloc[1] == pytest.approx(10.0 / 9.8 - 1)


def test_block_bootstrap_matches_concatenation_and_is_fast():
    rng = np.random.default_rng(0)
    vals = rng.normal(0.001, 0.02, 50_000).tolist()
    blocks = [str(i // 5) for i in range(len(vals))]
    t0 = time.perf_counter()
    lo, hi = block_bootstrap_mean_ci(vals, blocks)
    assert time.perf_counter() - t0 < 5.0
    assert lo < float(np.mean(vals)) < hi
    # Singleton blocks behave like an IID bootstrap.
    small = rng.normal(0.0, 1.0, 400).tolist()
    b_lo, b_hi = block_bootstrap_mean_ci(small, [str(i) for i in range(400)])
    i_lo, i_hi = bootstrap_mean_ci(small)
    assert b_hi - b_lo == pytest.approx(i_hi - i_lo, rel=0.15)


def test_planning_default_lookback_is_fifteen_years():
    from app.schemas.agents import PlanningRequest

    field = PlanningRequest.model_fields["default_lookback_years"]
    assert field.default_factory() == 15

