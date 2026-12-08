"""Multiple-testing control across every experiment the system has run.

The agent tests many hypotheses; some will look significant by luck. Two
guards, both computed against a ledger of all prior backtests:

* Benjamini-Hochberg false discovery rate on the independent-event p-values.
  A new result only counts as a discovery if it survives BH at ``FDR_Q``
  together with every p-value tested before it.
* Deflated Sharpe ratio (Bailey & Lopez de Prado, 2014): the probability that
  the portfolio's active (excess-over-benchmark) Sharpe beats the maximum Sharpe expected from N trials of
  pure noise, adjusting for skew, fat tails and sample length.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from statistics import NormalDist
from uuid import UUID

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import BacktestResultRecord

FDR_Q = 0.10
SHARPE_BASIS = "hedged_vs_benchmark"
# Earlier basis (strategy minus benchmark daily return). Used to estimate the
# spread of Sharpes across trials only until enough hedged results exist.
LEGACY_SHARPE_BASES = ("active_vs_benchmark",)
MIN_SAME_BASIS_SHARPES = 10
_EULER_GAMMA = 0.5772156649015329
_N = NormalDist()


@dataclass
class TestingLedger:
    """Prior experiments' statistics (excluding the one being evaluated)."""

    __test__ = False  # not a pytest test class

    pvalues: list[float] = field(default_factory=list)
    sharpes_per_period: list[float] = field(default_factory=list)

    @property
    def n_prior(self) -> int:
        return len(self.pvalues)


async def load_ledger(
    session: AsyncSession, *, exclude_result_id: UUID | None = None
) -> TestingLedger:
    rows = (
        await session.execute(select(BacktestResultRecord.id, BacktestResultRecord.metrics))
    ).all()
    ledger = TestingLedger()
    legacy: list[float] = []
    for rid, metrics in rows:
        if exclude_result_id is not None and rid == exclude_result_id:
            continue
        m = metrics or {}
        p = m.get("independent_event_excess_pvalue")
        if isinstance(p, (int, float)) and math.isfinite(p):
            ledger.pvalues.append(float(p))
        # Only Sharpes on the same basis are comparable. Keyed on the basis,
        # not the methodology version, so a version bump does not empty the
        # comparison set and inflate the deflated Sharpe.
        sr = m.get("sharpe_per_period")
        if not isinstance(sr, (int, float)) or not math.isfinite(sr):
            continue
        if m.get("sharpe_basis") == SHARPE_BASIS:
            ledger.sharpes_per_period.append(float(sr))
        elif m.get("sharpe_basis") in LEGACY_SHARPE_BASES:
            legacy.append(float(sr))
    if len(ledger.sharpes_per_period) < MIN_SAME_BASIS_SHARPES:
        # Too few hedged Sharpes to estimate their spread: include the earlier
        # benchmark-relative ones rather than understate the selection penalty.
        ledger.sharpes_per_period.extend(legacy)
    return ledger


def bh_discovery(p_new: float, prior: list[float], q: float = FDR_Q) -> tuple[bool, float, int]:
    """Is ``p_new`` a Benjamini-Hochberg discovery among prior + new p-values?

    Returns (significant, BH-adjusted p-value of the new test, total tests m).
    """
    ps = np.sort(np.asarray([*prior, p_new], dtype=float))
    m = len(ps)
    ranks = np.arange(1, m + 1)
    # Step-up adjusted p-values: min over k >= i of p_(k) * m / k.
    adj = np.minimum.accumulate((ps * m / ranks)[::-1])[::-1]
    adj = np.minimum(adj, 1.0)
    pos = int(np.searchsorted(ps, p_new, side="left"))
    adj_new = float(adj[pos])
    return adj_new <= q, adj_new, m


def expected_max_sharpe(n_trials: int, var_sharpe: float) -> float:
    """Expected maximum per-period Sharpe among N noise trials."""
    if n_trials < 2 or var_sharpe <= 0:
        return 0.0
    a = _N.inv_cdf(1.0 - 1.0 / n_trials)
    b = _N.inv_cdf(1.0 - 1.0 / (n_trials * math.e))
    return math.sqrt(var_sharpe) * ((1.0 - _EULER_GAMMA) * a + _EULER_GAMMA * b)


def deflated_sharpe(
    sharpe: float,
    n_obs: int,
    skew: float,
    kurtosis: float,
    *,
    n_trials: int,
    var_sharpe: float,
) -> float | None:
    """Probability the true per-period Sharpe exceeds the noise benchmark."""
    if n_obs < 3:
        return None
    sr0 = expected_max_sharpe(n_trials, var_sharpe)
    denom = 1.0 - skew * sharpe + (kurtosis - 1.0) / 4.0 * sharpe**2
    if denom <= 0:
        return None
    z = (sharpe - sr0) * math.sqrt(n_obs - 1) / math.sqrt(denom)
    return float(_N.cdf(z))
