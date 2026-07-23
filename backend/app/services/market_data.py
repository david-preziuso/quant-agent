"""Market data ingestion via yfinance and persistence to market_bars."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Callable

import pandas as pd
import yfinance as yf
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import MarketBar, Symbol
from app.logging_config import get_logger

logger = get_logger(__name__)

# Injectible for tests
Downloader = Callable[[list[str], str, str], pd.DataFrame]


def _default_download(tickers: list[str], start: str, end: str) -> pd.DataFrame:
    return yf.download(
        tickers=tickers,
        start=start,
        end=end,
        group_by="ticker",
        auto_adjust=False,
        threads=True,
        progress=False,
    )


def fetch_ohlcv(
    symbols: list[str],
    *,
    lookback_days: int = 252,
    as_of: date | None = None,
    downloader: Downloader | None = None,
) -> dict[str, pd.DataFrame]:
    """
    Fetch daily OHLCV for symbols.

    Returns mapping ticker -> DataFrame with columns:
    open, high, low, close, volume, adj_close (index: trade_date as date).
    """
    if not symbols:
        return {}

    end = as_of or date.today()
    # Extra calendar days for weekends/holidays + rolling windows
    start = end - timedelta(days=int(lookback_days * 1.7) + 30)
    download = downloader or _default_download

    raw = download([s.upper() for s in symbols], start.isoformat(), (end + timedelta(days=1)).isoformat())
    if raw is None or raw.empty:
        logger.warning("market_data_empty", symbols=symbols)
        return {}

    result: dict[str, pd.DataFrame] = {}
    # yfinance multi-ticker: columns MultiIndex (ticker, field) or single ticker flat
    if isinstance(raw.columns, pd.MultiIndex):
        tickers_in_data = {c[0] for c in raw.columns}
        for symbol in symbols:
            key = symbol.upper()
            if key not in tickers_in_data:
                logger.warning("symbol_missing_from_download", symbol=key)
                continue
            frame = raw[key].copy()
            normalized = _normalize_frame(frame, as_of=end)
            if not normalized.empty:
                result[key] = normalized
    else:
        # Single ticker download
        key = symbols[0].upper()
        normalized = _normalize_frame(raw, as_of=end)
        if not normalized.empty:
            result[key] = normalized

    return result


def _normalize_frame(frame: pd.DataFrame, as_of: date | None = None) -> pd.DataFrame:
    cols = {c.lower().replace(" ", "_"): c for c in frame.columns}
    rename = {}
    for want in ("open", "high", "low", "close", "volume", "adj_close"):
        candidates = [want, want.replace("_", " "), "adj close" if want == "adj_close" else want]
        for cand in candidates:
            for lower, original in cols.items():
                if lower == cand.replace(" ", "_") or lower == cand:
                    rename[original] = want
                    break
    out = frame.rename(columns=rename)
    needed = ["open", "high", "low", "close", "volume"]
    missing = [c for c in needed if c not in out.columns]
    if missing:
        return pd.DataFrame()
    if "adj_close" not in out.columns:
        out["adj_close"] = out["close"]
    out = out[needed + ["adj_close"]].dropna(subset=["close", "volume"])
    out.index = pd.to_datetime(out.index).date
    out.index.name = "trade_date"
    out = out.sort_index()
    if as_of is not None:
        out = out[out.index <= as_of]
    return out


async def ensure_symbols(session: AsyncSession, tickers: list[str]) -> dict[str, Symbol]:
    result: dict[str, Symbol] = {}
    for ticker in tickers:
        key = ticker.upper()
        existing = await session.scalar(select(Symbol).where(Symbol.ticker == key))
        if existing is None:
            existing = Symbol(ticker=key, asset_type="ETF" if key in {"SPY", "QQQ", "IWM", "XLK", "XLF"} else "EQUITY")
            session.add(existing)
            await session.flush()
        result[key] = existing
    return result


async def persist_bars(
    session: AsyncSession,
    bars_by_symbol: dict[str, pd.DataFrame],
) -> int:
    """Upsert-ish: skip existing (symbol_id, trade_date) pairs. Returns rows inserted."""
    symbols = await ensure_symbols(session, list(bars_by_symbol.keys()))
    inserted = 0
    for ticker, frame in bars_by_symbol.items():
        symbol = symbols[ticker.upper()]
        existing_dates = set(
            (
                await session.execute(
                    select(MarketBar.trade_date).where(MarketBar.symbol_id == symbol.id)
                )
            ).scalars().all()
        )
        for trade_date, row in frame.iterrows():
            td = trade_date if isinstance(trade_date, date) else pd.Timestamp(trade_date).date()
            if td in existing_dates:
                continue
            session.add(
                MarketBar(
                    symbol_id=symbol.id,
                    trade_date=td,
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row["volume"]),
                    adj_close=float(row["adj_close"]) if pd.notna(row.get("adj_close")) else None,
                )
            )
            inserted += 1
    await session.flush()
    logger.info("market_bars_persisted", inserted=inserted, symbols=len(bars_by_symbol))
    return inserted


async def load_bars(
    session: AsyncSession,
    tickers: list[str],
    *,
    lookback_days: int = 252,
    as_of: date | None = None,
) -> dict[str, pd.DataFrame]:
    """Load OHLCV from DB into DataFrames."""
    end = as_of or date.today()
    start = end - timedelta(days=int(lookback_days * 1.7) + 30)
    out: dict[str, pd.DataFrame] = {}
    for ticker in tickers:
        key = ticker.upper()
        symbol = await session.scalar(select(Symbol).where(Symbol.ticker == key))
        if symbol is None:
            continue
        rows = (
            await session.execute(
                select(MarketBar)
                .where(
                    MarketBar.symbol_id == symbol.id,
                    MarketBar.trade_date >= start,
                    MarketBar.trade_date <= end,
                )
                .order_by(MarketBar.trade_date.asc())
            )
        ).scalars().all()
        if not rows:
            continue
        data = {
            "trade_date": [r.trade_date for r in rows],
            "open": [r.open for r in rows],
            "high": [r.high for r in rows],
            "low": [r.low for r in rows],
            "close": [r.close for r in rows],
            "volume": [r.volume for r in rows],
            "adj_close": [r.adj_close if r.adj_close is not None else r.close for r in rows],
        }
        df = pd.DataFrame(data).set_index("trade_date")
        out[key] = df
    return out


async def ingest_universe(
    session: AsyncSession,
    symbols: list[str],
    *,
    lookback_days: int = 252,
    as_of: date | None = None,
    downloader: Downloader | None = None,
) -> dict[str, pd.DataFrame]:
    """Fetch from yfinance (or injected downloader), persist, return frames."""
    bars = fetch_ohlcv(symbols, lookback_days=lookback_days, as_of=as_of, downloader=downloader)
    if bars:
        await persist_bars(session, bars)
    # Prefer DB as source of truth after ingest
    loaded = await load_bars(session, symbols, lookback_days=lookback_days, as_of=as_of)
    return loaded or bars
