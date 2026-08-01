"""Market OHLCV bars for research charting."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import MarketBar, Symbol
from app.db.session import get_db

router = APIRouter(prefix="/market-bars", tags=["market-bars"])


class MarketBarPoint(BaseModel):
    date: date
    open: float
    high: float
    low: float
    close: float
    volume: float


class MarketBarSeries(BaseModel):
    symbol: str
    bars: list[MarketBarPoint] = Field(default_factory=list)


@router.get("", response_model=MarketBarSeries)
async def list_market_bars(
    symbol: str = Query(..., min_length=1, max_length=32),
    start: date | None = Query(None, description="Inclusive start (YYYY-MM-DD)"),
    end: date | None = Query(None, description="Inclusive end (YYYY-MM-DD)"),
    limit: int = Query(1500, ge=1, le=5000),
    db: AsyncSession = Depends(get_db),
) -> MarketBarSeries:
    ticker = symbol.strip().upper()
    sym = (
        await db.execute(select(Symbol).where(Symbol.ticker == ticker))
    ).scalar_one_or_none()
    if sym is None:
        raise HTTPException(status_code=404, detail=f"Symbol not found: {ticker}")

    stmt = select(MarketBar).where(MarketBar.symbol_id == sym.id)
    if start is not None:
        stmt = stmt.where(MarketBar.trade_date >= start)
    if end is not None:
        stmt = stmt.where(MarketBar.trade_date <= end)
    stmt = stmt.order_by(MarketBar.trade_date.asc()).limit(limit)

    rows = (await db.execute(stmt)).scalars().all()
    return MarketBarSeries(
        symbol=ticker,
        bars=[
            MarketBarPoint(
                date=r.trade_date,
                open=float(r.open),
                high=float(r.high),
                low=float(r.low),
                close=float(r.close),
                volume=float(r.volume),
            )
            for r in rows
        ],
    )
