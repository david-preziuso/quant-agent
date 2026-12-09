"""Multiple-testing control across every experiment the system has run.

The agent tests many hypotheses; some will look significant by luck. Two
guards, both computed against a ledger of all prior backtests:

* Benjamini-Hochberg false discovery rate on the independent-event p-values.
  A new result only counts as a discovery if it survives BH at ``FDR_Q``
  together with every p-value tested before it.

A *trial* is one rule (entry conditions, side, holding period) tested on one
universe, in-sample or on the final holdout. Re-running a trial (a re-test
under a newer methodology, a duplicate idea) replaces its earlier
measurement instead of adding a test: the same rule on the same stocks is the
same question, and counting it twice would make every other result look less
significant while letting the re-tested rule pick its best draw.
* Deflated Sharpe ratio (Bailey & Lopez de Prado, 2014): the probability that
  the portfolio's active (excess-over-benchmark) Sharpe beats the maximum Sharpe expected from N trials of
  pure noise, adjusting for skew, fat tails and sample length.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from datetime import datetime
from statistics import NormalDist
from typing import Any
from uuid import UUID

import numpy as np
from sqlalchemy import func, select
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
    # Backtests run before this one, re-runs of a trial included.
    n_experiments: int = 0

    @property
    def n_prior(self) -> int:
        """Distinct prior trials with a p-value."""
        return len(self.pvalues)


def trial_key(config: dict[str, Any] | None) -> tuple | None:
    """(side, holding period, logic, conditions, universe, holdout?) of a backtest config."""
    c = config or {}
    entry = c.get("entry_rules") or {}
    conditions = frozenset(
        (x.get("feature"), x.get("operator"), x.get("value"), x.get("value_high"))
        for x in entry.get("conditions") or []
    )
    if not conditions:
        return None
    hold = c.get("holding_period") or (c.get("exit_rules") or {}).get("holding_period_days")
    tickers = ",".join(sorted({str(t).upper() for t in c.get("asset_universe") or []}))
    universe = hashlib.sha1(tickers.encode()).hexdigest()[:12]
    holdout = c.get("validation_stage") == "FINAL_HOLDOUT"
    return (entry.get("side") or "LONG", hold, entry.get("logic") or "AND", conditions, universe, holdout)


def rule_of(key: tuple) -> tuple:
    """The rule part of a trial key (universe and stage dropped)."""
    return key[:4]


async def latest_trials(session: AsyncSession) -> dict[tuple, tuple[UUID, UUID, dict]]:
    """Latest backtest of each trial: key -> (result id, hypothesis id, metrics)."""
    rows = (
        await session.execute(
            select(
                BacktestResultRecord.id,
                BacktestResultRecord.hypothesis_id,
                BacktestResultRecord.config_snapshot,
                BacktestResultRecord.metrics,
                BacktestResultRecord.created_at,
            )
        )
    ).all()
    out: dict[tuple, tuple[UUID, UUID, dict]] = {}
    for rid, hid, config, metrics, _created in sorted(
        rows, key=lambda r: (r[4] or datetime.min, str(r[0]))
    ):
        key = trial_key(config) or ("result", str(rid))
        out[key] = (rid, hid, metrics or {})
    return out


async def load_ledger(
    session: AsyncSession,
    *,
    exclude_result_id: UUID | None = None,
    exclude_trial: tuple | None = None,
) -> TestingLedger:
    """Prior trials, one measurement each. ``exclude_trial`` is the trial being
    evaluated: its earlier measurements are superseded, not competitors."""
    trials = await latest_trials(session)
    ledger = TestingLedger()
    ledger.n_experiments = (
        await session.execute(select(func.count(BacktestResultRecord.id)))
    ).scalar_one() - (1 if exclude_result_id is not None else 0)
    legacy: list[float] = []
    for key, (rid, _hid, m) in trials.items():
        if (exclude_result_id is not None and rid == exclude_result_id) or key == exclude_trial:
            continue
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


def bh_adjust(pvalues: list[float]) -> list[float]:
    """Benjamini-Hochberg adjusted p-values, in the input order."""
    if not pvalues:
        return []
    p = np.asarray(pvalues, dtype=float)
    order = np.argsort(p)
    m = len(p)
    ranked = p[order] * m / np.arange(1, m + 1)
    adj_sorted = np.minimum(np.minimum.accumulate(ranked[::-1])[::-1], 1.0)
    adj = np.empty(m)
    adj[order] = adj_sorted
    return [float(x) for x in adj]


def adjusted_pvalues(trials: dict[tuple, tuple[UUID, UUID, dict]]) -> dict[str, Any]:
    """BH over the latest measurement of every trial (from ``latest_trials``).

    Returns {"by_hypothesis": {hypothesis id: adjusted p}, "trials": n,
    "rules": n}. Superseded measurements get no entry.
    """
    with_p = []
    for key, (_rid, hid, m) in trials.items():
        p = m.get("independent_event_excess_pvalue")
        if isinstance(p, (int, float)) and math.isfinite(p):
            with_p.append((key, hid, float(p)))
    adj = bh_adjust([p for _k, _h, p in with_p])
    return {
        "by_hypothesis": {str(h): a for (_k, h, _p), a in zip(with_p, adj)},
        "trials": len(with_p),
        "rules": len({rule_of(k) if k[0] != "result" else k for k, _h, _p in with_p}),
    }
