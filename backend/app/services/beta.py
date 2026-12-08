"""Point-in-time market beta for sizing each position's benchmark hedge.

A dollar-for-dollar hedge leaves high-beta stocks exposed to the market: in a
crash they fall more than the SPY they are paired with. Scaling the hedge by
the stock's beta removes that exposure, so the graded return is closer to the
idea's own edge.

Beta for a trade is estimated from daily returns up to and including the
signal day (the close before entry), so it uses no future information.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

BETA_WINDOW = 252  # about one year of daily returns
BETA_MIN_PERIODS = 126  # need at least six months; otherwise use 1.0
# Blume adjustment: raw estimates are noisy and regress toward 1 over time.
BLUME_WEIGHT = 2.0 / 3.0
BETA_FLOOR = 0.25
BETA_CAP = 3.0
DEFAULT_BETA = 1.0
# Optional precomputed column (see add_beta_column) so a backtest computes
# each stock's betas once, not once per simulation pass.
BETA_COLUMN = "hedge_beta_pit"


def _day_index(index) -> pd.DatetimeIndex:
    return pd.DatetimeIndex(pd.to_datetime(index)).normalize()


def hedge_return(side: str, bench_ret: float, beta: float | None) -> float:
    """Return of the benchmark hedge paired with a position, per unit of position.

    Long stock is hedged short the benchmark, short stock long the benchmark,
    each sized by ``beta`` (None = DEFAULT_BETA, dollar for dollar).
    """
    b = DEFAULT_BETA if beta is None else beta
    return -b * bench_ret if side == "LONG" else b * bench_ret


def prepare_benchmark(bench_close: pd.Series) -> pd.Series:
    """Benchmark closes keyed by normalized day, duplicates dropped (do once)."""
    bench = pd.Series(np.asarray(bench_close, dtype=float), index=_day_index(bench_close.index))
    return bench[~bench.index.duplicated(keep="last")]


def rolling_beta(
    stock_close: pd.Series, bench_close: pd.Series, *, prepared: bool = False
) -> np.ndarray:
    """Adjusted beta known at each of the stock's dates (aligned to its index).

    Dates without enough history get DEFAULT_BETA. Pass ``prepared=True`` with
    the output of ``prepare_benchmark`` to skip re-preparing it per stock.
    """
    if stock_close is None or len(stock_close) == 0:
        return np.array([], dtype=float)
    days = _day_index(stock_close.index)
    bench = bench_close if prepared else prepare_benchmark(bench_close)
    sc = np.asarray(stock_close, dtype=float)
    bc = bench.reindex(days).to_numpy(dtype=float)
    rs = np.full(len(sc), np.nan)
    rb = np.full(len(sc), np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        rs[1:] = sc[1:] / sc[:-1] - 1.0
        rb[1:] = bc[1:] / bc[:-1] - 1.0
    # Rolling sums via cumulative sums. Covariance uses days where both
    # returns exist; benchmark variance uses every day it exists (same as
    # pandas' rolling cov / var).
    pair = np.isfinite(rs) & np.isfinite(rb)
    bok = np.isfinite(rb)

    def roll(x: np.ndarray) -> np.ndarray:
        c = np.concatenate(([0.0], np.cumsum(x)))
        lo = np.maximum(np.arange(1, len(x) + 1) - BETA_WINDOW, 0)
        return c[1:] - c[lo]

    xs, ys = np.where(pair, rs, 0.0), np.where(pair, rb, 0.0)
    n_p = roll(pair.astype(float))
    cov = (roll(xs * ys) - roll(xs) * roll(ys) / np.maximum(n_p, 1)) / np.maximum(n_p - 1, 1)
    yb = np.where(bok, rb, 0.0)
    n_b = roll(bok.astype(float))
    var = (roll(yb * yb) - roll(yb) ** 2 / np.maximum(n_b, 1)) / np.maximum(n_b - 1, 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        raw = np.where(
            (n_p >= BETA_MIN_PERIODS) & (n_b >= BETA_MIN_PERIODS) & (var > 0), cov / var, np.nan
        )
    adj = BLUME_WEIGHT * raw + (1.0 - BLUME_WEIGHT) * DEFAULT_BETA
    out = np.clip(adj, BETA_FLOOR, BETA_CAP)
    out[~np.isfinite(out)] = DEFAULT_BETA
    return out


def beta_at_signal(betas: np.ndarray | None, entry_idx: int) -> float:
    """Beta known at the close before ``entry_idx`` (the signal day)."""
    if betas is None or entry_idx < 1 or entry_idx - 1 >= len(betas):
        return DEFAULT_BETA
    v = float(betas[entry_idx - 1])
    return v if np.isfinite(v) else DEFAULT_BETA


def betas_for(frame: pd.DataFrame, bench_close: pd.Series | None) -> np.ndarray | None:
    """Precomputed betas if the frame carries them, else computed now."""
    if BETA_COLUMN in frame.columns:
        return frame[BETA_COLUMN].to_numpy(dtype=float)
    if bench_close is None or len(bench_close) == 0:
        return None
    return rolling_beta(frame["close"], bench_close)


def add_beta_column(
    bars: dict[str, pd.DataFrame], bench_close: pd.Series | None
) -> dict[str, pd.DataFrame]:
    """Add the beta column to each frame in place (frames owned by the caller)."""
    if bench_close is None or len(bench_close) == 0:
        return bars
    bench = prepare_benchmark(bench_close)
    for f in bars.values():
        f[BETA_COLUMN] = rolling_beta(f["close"], bench, prepared=True)
    return bars
