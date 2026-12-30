"""Does an idea beat its own sector, or only the market?

Headline results are hedged against SPY, so a rule tested in a sector that
outperformed looks good even if it picks stocks no better than chance within
it. Here every trade is also compared with the average stock of its sector
over exactly the same days.

The sector average is the equal-weighted, buy-and-hold return (entry-day open
to exit-day close) of the trade's sector peers:

- the traded stock itself is left out;
- a peer counts only if it was an index member on the entry day (when the
  frames carry point-in-time membership);
- a peer that stops trading during the window is held at its last price, not
  dropped, so failed companies stay in the average;
- each peer is hedged with its own beta, like the trade, so a low-beta rule is
  not penalised just for holding calmer stocks than its sector.

Like SPY, the sector average is a yardstick, not a trade: it pays no costs.

Reported, not graded: verdicts do not depend on it (see methodology.py).
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from app.schemas.domain import TradeRecord
from app.services.beta import BETA_COLUMN, DEFAULT_BETA
from app.services.features import MIN_SECTOR_PEERS

MEMBER_COLUMN = "index_member"
# Below this share of trades with a usable sector average, the comparison
# describes too different a sample to set beside the headline number.
MIN_COVERAGE = 0.8


class _SectorPanel:
    """Open, close, beta and membership of one sector's stocks, dates x stocks."""

    def __init__(self, frames: dict[str, pd.DataFrame]):
        self.symbols = {s: i for i, s in enumerate(frames)}
        indexed = {}
        for s, f in frames.items():
            g = f.set_axis(pd.DatetimeIndex(pd.to_datetime(f.index)).normalize())
            indexed[s] = g[~g.index.duplicated(keep="last")].sort_index()

        def panel(col: str, default: float) -> pd.DataFrame:
            return pd.DataFrame(
                {
                    s: pd.to_numeric(g[col], errors="coerce")
                    if col in g.columns
                    else pd.Series(default, index=g.index)
                    for s, g in indexed.items()
                }
            ).sort_index()

        opens = panel("open", np.nan)
        self.rows = {d.date(): i for i, d in enumerate(opens.index)}
        self.opens = opens.to_numpy(dtype=float)
        self.closes = panel("close", np.nan).ffill().to_numpy(dtype=float)
        self.betas = panel(BETA_COLUMN, DEFAULT_BETA).ffill().to_numpy(dtype=float)
        self.members = np.column_stack(
            [
                (
                    g[MEMBER_COLUMN].astype("boolean").fillna(False).astype(bool)
                    if MEMBER_COLUMN in g.columns
                    else pd.Series(True, index=g.index)
                )
                .reindex(opens.index, fill_value=False)
                .to_numpy(dtype=bool)
                for g in indexed.values()
            ]
        )

    def hedged_returns(self, entry: date, exit_: date, bench_ret: float) -> np.ndarray | None:
        """Each stock's beta-hedged long return over the window (NaN = not a peer)."""
        e, x = self.rows.get(entry), self.rows.get(exit_)
        if e is None or x is None:
            return None
        o = self.opens[e]
        # Beta known at the close before entry, as for the trade itself.
        beta = self.betas[max(e - 1, 0)]
        beta = np.where(np.isfinite(beta), beta, DEFAULT_BETA)
        with np.errstate(divide="ignore", invalid="ignore"):
            r = self.closes[x] / o - 1.0 - beta * bench_ret
        return np.where(self.members[e] & (o > 0), r, np.nan)


def sector_excess_returns(
    trades: list[TradeRecord],
    bars_by_symbol: dict[str, pd.DataFrame],
    sectors: dict[str, str],
) -> list[float | None]:
    """Each trade's excess over the average of its sector peers (None = no yardstick)."""
    sectors = {k.upper(): v for k, v in sectors.items() if v}
    wanted = {sectors.get(t.symbol.upper()) for t in trades} - {None}
    groups: dict[str, dict[str, pd.DataFrame]] = {}
    for sym, f in bars_by_symbol.items():
        sec = sectors.get(sym.upper())
        if sec in wanted and f is not None and not f.empty:
            groups.setdefault(sec, {})[sym.upper()] = f
    panels = {
        sec: _SectorPanel(frames)
        for sec, frames in groups.items()
        if len(frames) > MIN_SECTOR_PEERS
    }
    cache: dict[tuple, tuple[np.ndarray, float, int] | None] = {}
    out: list[float | None] = []
    for t in trades:
        sec = sectors.get(t.symbol.upper())
        panel = panels.get(sec) if sec else None
        if panel is None or t.excess_return_pct is None or t.benchmark_return_pct is None:
            out.append(None)
            continue
        key = (sec, t.entry_date, t.exit_date)
        if key not in cache:
            r = panel.hedged_returns(t.entry_date, t.exit_date, t.benchmark_return_pct)
            ok = None if r is None else np.isfinite(r)
            cache[key] = None if r is None else (r, float(r[ok].sum()), int(ok.sum()))
        window = cache[key]
        if window is None:
            out.append(None)
            continue
        r, total, n = window
        i = panel.symbols.get(t.symbol.upper())
        if i is not None and np.isfinite(r[i]):
            total, n = total - float(r[i]), n - 1
        if n < MIN_SECTOR_PEERS:
            out.append(None)
            continue
        peers = total / n
        # A short is compared with shorting the average peer.
        out.append(float(t.excess_return_pct) - (peers if t.side == "LONG" else -peers))
    return out


def compare_with_sector(
    trades: list[TradeRecord],
    bars_by_symbol: dict[str, pd.DataFrame],
    sectors: dict[str, str],
) -> dict[str, float] | None:
    """Summary for a result's metrics, on the same bases as the headline numbers.

    ``mean_excess`` averages every event and ``pvalue`` uses the non-overlapping
    ones. ``market_mean_excess`` is the ordinary excess over SPY on the trades
    compared, so the two can be set side by side. None when the test does not
    include enough of the traded stocks' sectors.
    """
    from app.services.event_study import (
        block_bootstrap_mean_ci,
        block_bootstrap_pvalue,
        inference_available,
        select_non_overlapping_trades,
    )

    values = sector_excess_returns(trades, bars_by_symbol, sectors)
    pairs = [(t, v) for t, v in zip(trades, values) if v is not None and np.isfinite(v)]
    if not pairs or len(pairs) < MIN_COVERAGE * len(trades):
        return None
    scored = [t.model_copy(update={"excess_return_pct": v}) for t, v in pairs]
    indep = select_non_overlapping_trades(scored)
    ex = [t.excess_return_pct for t in scored]
    out = {
        "mean_excess": float(np.mean(ex)),
        "market_mean_excess": float(np.mean([t.excess_return_pct for t, _ in pairs])),
        "positive_rate": float(np.mean([v > 0 for v in ex])),
        "event_count": float(len(pairs)),
        "independent_event_count": float(len(indep)),
        "coverage": len(pairs) / len(trades),
    }
    if inference_available(len(indep)):
        lo, hi = block_bootstrap_mean_ci(ex, [t.signal_date or t.entry_date for t in scored])
        p = block_bootstrap_pvalue(
            [t.excess_return_pct for t in indep], [t.signal_date or t.entry_date for t in indep]
        )
        for k, v in (("ci_low", lo), ("ci_high", hi), ("pvalue", p)):
            if v is not None:
                out[k] = float(v)
    return out
