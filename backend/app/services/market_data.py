"""Market data ingestion via yfinance and persistence to market_bars."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Callable

import pandas as pd
import yfinance as yf
from sqlalchemy import delete, func, insert, select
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
    start: date | None = None,
) -> dict[str, pd.DataFrame]:
    """
    Fetch daily OHLCV for symbols (from ``start`` if given, else from a
    calendar window derived from ``lookback_days``).

    Returns mapping ticker -> DataFrame with columns:
    open, high, low, close, volume, adj_close (index: trade_date as date).
    """
    if not symbols:
        return {}

    end = as_of or date.today()
    # Extra calendar days for weekends/holidays + rolling windows
    if start is None:
        start = _window_start(end, lookback_days)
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
    keys = list(dict.fromkeys(t.upper() for t in tickers))
    existing: dict[str, Symbol] = {}
    for i in range(0, len(keys), 500):
        chunk = keys[i : i + 500]
        rows = (await session.execute(select(Symbol).where(Symbol.ticker.in_(chunk)))).scalars()
        existing.update({r.ticker: r for r in rows})
    missing = [k for k in keys if k not in existing]
    for key in missing:
        sym = Symbol(
            ticker=key,
            asset_type="ETF" if key in {"SPY", "QQQ", "IWM", "XLK", "XLF"} else "EQUITY",
        )
        session.add(sym)
        existing[key] = sym
    if missing:
        await session.flush()
    return {k: existing[k] for k in keys}


def _window_start(end: date, lookback_days: int) -> date:
    """Calendar start covering ``lookback_days`` trading days plus slack."""
    return end - timedelta(days=int(lookback_days * 1.7) + 30)


# --------------------------------------------------------------------------
# Trading calendar helpers
# --------------------------------------------------------------------------

# Allow the provider a little time after the close to publish the daily bar.
_PUBLISH_DELAY = timedelta(minutes=20)


def _session_closes(start: date, end: date) -> list[tuple[date, datetime]]:
    """NYSE sessions in [start, end] as (date, close time UTC)."""
    try:
        import pandas_market_calendars as mcal

        sched = mcal.get_calendar("NYSE").schedule(start_date=start, end_date=end)
        return [
            (ts.date(), close.to_pydatetime().astimezone(timezone.utc))
            for ts, close in zip(sched.index, sched["market_close"])
        ]
    except Exception:  # pragma: no cover - calendar lib unavailable/failing
        from zoneinfo import ZoneInfo

        et = ZoneInfo("America/New_York")
        out = []
        for d in pd.bdate_range(start, end):
            close = datetime(d.year, d.month, d.day, 16, 0, tzinfo=et)
            out.append((d.date(), close.astimezone(timezone.utc)))
        return out


def _last_completed_session(end: date, now: datetime) -> tuple[date, datetime] | None:
    """Latest session on or before ``end`` whose bar should be published by ``now``."""
    sessions = _session_closes(end - timedelta(days=14), end)
    done = [(d, c) for d, c in sessions if c + _PUBLISH_DELAY <= now]
    return done[-1] if done else None


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------
# Persistence
# --------------------------------------------------------------------------


def _bar_rows(symbol_id, frame: pd.DataFrame) -> list[dict]:
    rows = []
    for trade_date, row in frame.iterrows():
        td = trade_date if isinstance(trade_date, date) else pd.Timestamp(trade_date).date()
        adj = row.get("adj_close")
        rows.append(
            {
                "symbol_id": symbol_id,
                "trade_date": td,
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row["volume"]),
                "adj_close": float(adj) if adj is not None and pd.notna(adj) else None,
            }
        )
    return rows


async def _replace_bars(
    session: AsyncSession,
    symbol: Symbol,
    frame: pd.DataFrame,
    *,
    from_date: date | None,
) -> int:
    """Delete this symbol's bars on/after ``from_date`` (all if None), insert ``frame``."""
    stmt = delete(MarketBar).where(MarketBar.symbol_id == symbol.id)
    if from_date is not None:
        stmt = stmt.where(MarketBar.trade_date >= from_date)
    await session.execute(stmt)
    rows = _bar_rows(symbol.id, frame)
    if rows:
        await session.execute(insert(MarketBar), rows)
    return len(rows)


async def persist_bars(
    session: AsyncSession,
    bars_by_symbol: dict[str, pd.DataFrame],
) -> int:
    """Insert bars for dates not already stored. Returns rows inserted."""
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
        keep = [d not in existing_dates for d in frame.index]
        rows = _bar_rows(symbol.id, frame[keep])
        if rows:
            await session.execute(insert(MarketBar), rows)
        inserted += len(rows)
    await session.flush()
    logger.info("market_bars_persisted", inserted=inserted, symbols=len(bars_by_symbol))
    return inserted


# --------------------------------------------------------------------------
# Incremental sync
# --------------------------------------------------------------------------

# Days re-fetched before the last stored bar to detect restated history.
_OVERLAP_DAYS = 14
# Relative tolerances when comparing re-fetched overlap bars to stored ones.
_CLOSE_TOL = 5e-4
_ADJ_RATIO_TOL = 2e-4
# Symbols per provider request.
_DOWNLOAD_BATCH = 100
# A ticker the provider returned no data for (delisted / acquired) is not
# requested again for this long; nor is one whose bars stopped long ago.
_UNAVAILABLE_RETRY = timedelta(days=30)
_STALE_AFTER = timedelta(days=30)


def _history_restated(stored: pd.DataFrame, fetched: pd.DataFrame) -> bool:
    """True if a split or dividend changed already-stored prices.

    Yahoo's split-adjusted close and dividend-adjusted close are both
    rewritten retroactively, so appending new bars to stale history would
    create a fake price jump at the seam.
    """
    common = stored.index.intersection(fetched.index)
    if len(common) == 0:
        return True
    s = stored.loc[common]
    f = fetched.loc[common]
    close_diff = ((f["close"] - s["close"]).abs() / s["close"].abs()).max()
    s_ratio = s["adj_close"].fillna(s["close"]) / s["close"]
    f_ratio = f["adj_close"].fillna(f["close"]) / f["close"]
    ratio_diff = ((f_ratio - s_ratio).abs() / s_ratio.abs()).max()
    return bool(close_diff > _CLOSE_TOL or ratio_diff > _ADJ_RATIO_TOL)


async def _stored_frame(
    session: AsyncSession, symbol: Symbol, start: date, end: date
) -> pd.DataFrame:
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
    return pd.DataFrame(
        {
            "close": [r.close for r in rows],
            "adj_close": [r.adj_close for r in rows],
        },
        index=[r.trade_date for r in rows],
        dtype=float,
    )


async def sync_bars(
    session: AsyncSession,
    tickers: list[str],
    *,
    start: date,
    end: date,
    downloader: Downloader | None = None,
    now: datetime | None = None,
) -> dict[str, str]:
    """Make the DB cover [start, end] for each ticker, downloading only what is missing.

    - Not covered back to ``start`` (or never synced): full download from start.
    - Covered and synced after the latest completed session: no download.
    - Otherwise: re-fetch from shortly before the last stored bar; if the
      overlap no longer matches (split/dividend restated history), re-download
      that symbol's full history.

    Returns ticker -> action ("full", "incremental", "restated", "fresh", "failed").
    """
    now = _as_utc(now) or datetime.now(timezone.utc)
    symbols = await ensure_symbols(session, tickers)
    last_session = _last_completed_session(end, now)

    actions: dict[str, str] = {}
    full: dict[str, date] = {}
    incremental: dict[str, tuple[date, date]] = {}
    spans: dict = {}
    ids = [sym.id for sym in symbols.values()]
    for i in range(0, len(ids), 500):
        rows = await session.execute(
            select(
                MarketBar.symbol_id,
                func.min(MarketBar.trade_date),
                func.max(MarketBar.trade_date),
            )
            .where(MarketBar.symbol_id.in_(ids[i : i + 500]))
            .group_by(MarketBar.symbol_id)
        )
        spans.update({sid: (lo, hi) for sid, lo, hi in rows})
    for key, sym in symbols.items():
        first, last = spans.get(sym.id, (None, None))
        covered_from = sym.bars_synced_from or first
        synced_at = _as_utc(sym.bars_synced_at)
        recently_checked = synced_at is not None and now - synced_at < _UNAVAILABLE_RETRY
        if last is None and recently_checked and covered_from is not None and covered_from <= start:
            actions[key] = "unavailable"  # provider had nothing last time
            continue
        if (
            last is not None
            and recently_checked
            and synced_at.date() - last > _STALE_AFTER
            and covered_from is not None
            and covered_from <= start
        ):
            actions[key] = "inactive"  # stopped trading; nothing new to fetch
            continue
        if last is None or covered_from is None or covered_from > start:
            full[key] = min(start, covered_from) if covered_from else start
            continue
        if last_session is None or (
            synced_at is not None and synced_at >= last_session[1] + _PUBLISH_DELAY
        ) or last >= end:
            actions[key] = "fresh"
            continue
        incremental[key] = (last, covered_from)

    errored: set[str] = set()

    async def _download(keys: list[str], from_date: date) -> dict[str, pd.DataFrame]:
        # Batches keep each provider request a manageable size.
        got: dict[str, pd.DataFrame] = {}
        for i in range(0, len(keys), _DOWNLOAD_BATCH):
            batch = keys[i : i + _DOWNLOAD_BATCH]
            try:
                fetched = fetch_ohlcv(batch, as_of=end, downloader=downloader, start=from_date)
                if not any(f is not None and not f.empty for f in fetched.values()):
                    # Nothing at all for the batch: likely a provider outage or
                    # rate limit, so don't conclude any ticker is gone.
                    errored.update(batch)
                got.update(fetched)
            except Exception as exc:  # network/provider failure: keep what we have
                errored.update(batch)
                logger.warning("market_data_fetch_failed", symbols=batch, error=str(exc))
        return got

    def _mark_checked(key: str, from_date: date | None) -> None:
        """Provider answered but had no bars: remember, unless it was an error."""
        if key in errored:
            return
        sym = symbols[key]
        if from_date is not None and (sym.bars_synced_from is None or from_date < sym.bars_synced_from):
            sym.bars_synced_from = from_date
        sym.bars_synced_at = now

    if incremental:
        overlap_from = min(v[0] for v in incremental.values()) - timedelta(days=_OVERLAP_DAYS)
        fetched = await _download(list(incremental), overlap_from)
        for key, (last, covered_from) in incremental.items():
            frame = fetched.get(key)
            if frame is None or frame.empty:
                actions[key] = "failed"
                _mark_checked(key, None)
                continue
            sym = symbols[key]
            seam_from = last - timedelta(days=_OVERLAP_DAYS)
            # Exclude the last stored bar: it may have been a partial intraday bar.
            stored = await _stored_frame(session, sym, seam_from, last - timedelta(days=1))
            if _history_restated(stored, frame[frame.index < last]):
                full[key] = min(covered_from, start)
                actions[key] = "restated"
                continue
            await _replace_bars(session, sym, frame[frame.index >= seam_from], from_date=seam_from)
            sym.bars_synced_at = now
            actions[key] = "incremental"

    # One download per distinct start date keeps provider calls batched.
    by_start: dict[date, list[str]] = {}
    for key, from_date in full.items():
        by_start.setdefault(from_date, []).append(key)
    for from_date, keys in by_start.items():
        fetched = await _download(keys, from_date)
        for key in keys:
            frame = fetched.get(key)
            if frame is None or frame.empty:
                actions[key] = "failed"
                _mark_checked(key, from_date)
                continue
            sym = symbols[key]
            await _replace_bars(session, sym, frame, from_date=None)
            sym.bars_synced_from = from_date
            sym.bars_synced_at = now
            actions.setdefault(key, "full")

    await session.flush()
    logger.info("market_bars_synced", start=str(start), end=str(end), actions=actions)
    return actions


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------


def adjust_for_dividends(df: pd.DataFrame) -> pd.DataFrame:
    """Scale OHLC by adj_close/close so returns include dividends.

    Volume is left as-is (Yahoo volume is already split-adjusted). The raw
    close is kept as ``raw_close``.
    """
    out = df.copy()
    factor = (out["adj_close"] / out["close"]).where(out["close"] > 0)
    factor = factor.fillna(1.0)
    out["raw_close"] = out["close"]
    for col in ("open", "high", "low", "close"):
        out[col] = out[col] * factor
    out["adj_close"] = out["close"]
    return out


_BAR_COLUMNS = ["ticker", "trade_date", "open", "high", "low", "close", "volume", "adj_close"]


async def _copy_bars_postgres(
    session: AsyncSession, keys: list[str], start: date, end: date
) -> pd.DataFrame | None:
    """Stream bars with COPY (no per-row Python objects): ~10x faster than a SELECT
    for millions of rows. Returns None if the raw asyncpg connection is unavailable."""
    import io

    conn = await session.connection()
    raw = await conn.get_raw_connection()
    apg = getattr(raw, "driver_connection", None)
    if apg is None or not hasattr(apg, "copy_from_query"):
        return None
    buf = io.BytesIO()
    await apg.copy_from_query(
        "SELECT s.ticker, b.trade_date, b.open, b.high, b.low, b.close, b.volume, b.adj_close "
        "FROM market_bars b JOIN symbols s ON s.id = b.symbol_id "
        "WHERE s.ticker = ANY($1::text[]) AND b.trade_date >= $2 AND b.trade_date <= $3 "
        "ORDER BY s.ticker, b.trade_date",
        keys,
        start,
        end,
        output=buf,
        format="csv",
    )
    buf.seek(0)
    df = pd.read_csv(buf, names=_BAR_COLUMNS, header=None, keep_default_na=False, na_values=[""])
    # Same python-date index the ORM path produces.
    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.date
    return df


def _frames_from_rows(df: pd.DataFrame, keys: list[str], adjusted: bool) -> dict[str, pd.DataFrame]:
    out: dict[str, pd.DataFrame] = {}
    if df.empty:
        return out
    df["adj_close"] = df["adj_close"].fillna(df["close"])
    for ticker, g in df.groupby("ticker", sort=False):
        frame = g.drop(columns="ticker").set_index("trade_date").astype(float)
        out[str(ticker)] = adjust_for_dividends(frame) if adjusted else frame
    return {k: out[k] for k in keys if k in out}


async def load_bars(
    session: AsyncSession,
    tickers: list[str],
    *,
    lookback_days: int = 252,
    as_of: date | None = None,
    start: date | None = None,
    adjusted: bool = True,
) -> dict[str, pd.DataFrame]:
    """Load OHLCV from DB into DataFrames (dividend-adjusted by default).

    One column-level query for all tickers (no ORM objects), so loading
    hundreds of symbols x 15 years stays fast.
    """
    end = as_of or date.today()
    if start is None:
        start = _window_start(end, lookback_days)
    keys = list(dict.fromkeys(t.upper() for t in tickers))
    out: dict[str, pd.DataFrame] = {}
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        df = await _copy_bars_postgres(session, keys, start, end)
        if df is not None:
            return _frames_from_rows(df, keys, adjusted)
    for i in range(0, len(keys), 200):
        chunk = keys[i : i + 200]
        result = await session.execute(
            select(
                Symbol.ticker,
                MarketBar.trade_date,
                MarketBar.open,
                MarketBar.high,
                MarketBar.low,
                MarketBar.close,
                MarketBar.volume,
                MarketBar.adj_close,
            )
            .join(Symbol, Symbol.id == MarketBar.symbol_id)
            .where(
                Symbol.ticker.in_(chunk),
                MarketBar.trade_date >= start,
                MarketBar.trade_date <= end,
            )
            .order_by(Symbol.ticker, MarketBar.trade_date)
        )
        rows = result.all()
        if not rows:
            continue
        df = pd.DataFrame(
            rows,
            columns=["ticker", "trade_date", "open", "high", "low", "close", "volume", "adj_close"],
        )
        df["adj_close"] = df["adj_close"].fillna(df["close"])
        for ticker, g in df.groupby("ticker", sort=False):
            frame = g.drop(columns="ticker").set_index("trade_date").astype(float)
            out[str(ticker)] = adjust_for_dividends(frame) if adjusted else frame
    return {k: out[k] for k in keys if k in out}


async def ingest_universe(
    session: AsyncSession,
    symbols: list[str],
    *,
    lookback_days: int = 252,
    as_of: date | None = None,
    downloader: Downloader | None = None,
    now: datetime | None = None,
    start: date | None = None,
) -> dict[str, pd.DataFrame]:
    """Sync the DB for the requested window, then load (dividend-adjusted) frames.

    Pass ``start`` (a calendar date) to request an exact window; otherwise it
    is derived from ``lookback_days`` (trading days).
    """
    end = as_of or date.today()
    if start is None:
        start = _window_start(end, lookback_days)
    await sync_bars(session, symbols, start=start, end=end, downloader=downloader, now=now)
    return await load_bars(session, symbols, start=start, as_of=end)
