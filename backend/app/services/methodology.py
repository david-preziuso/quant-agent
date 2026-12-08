"""Backtest methodology versioning.

Bump METHODOLOGY_VERSION whenever a change makes earlier backtest results
non-comparable (data, universe, benchmark alignment, gates). Research Memory
treats evidence from an older version as stale: a matching idea is re-tested
under the current methodology instead of being rejected as a duplicate.

History:
  1 (implicit, unstamped) - <= 3-year single-asset backtests, unadjusted prices.
  2 - 15-year dividend-adjusted data, S&P 500 universe, open-aligned benchmark,
      robustness + multiple-testing gates, excess-return deflated Sharpe.
  3 - Point-in-time S&P 500 membership: multi-stock tests trade a stock only
      while it was in the index, and index-wide tests include former members
      (where price data exists).
  4 - Sector-level tests include former members (sectors from Yahoo profiles);
      52-week-high, overnight-gap and sector-relative features available.
  5 - Hedged grading: every position is paired with an equal and opposite SPY
      position, so portfolio excess, drawdown and the deflated Sharpe measure
      the idea rather than the market (flat days count as 0, not -SPY).
      Short ideas are supported and graded as short stock / long SPY.
"""

from __future__ import annotations

from typing import Any

METHODOLOGY_VERSION = 5


def methodology_version(metrics: dict[str, Any] | None) -> int:
    """Version a stored backtest was computed under (unstamped = 1)."""
    try:
        return int((metrics or {}).get("methodology_version") or 1)
    except (TypeError, ValueError):
        return 1


def is_current(metrics: dict[str, Any] | None) -> bool:
    return methodology_version(metrics) >= METHODOLOGY_VERSION
