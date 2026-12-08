# Pre-registration: sector-laggard reversal, cross-sector replication

**Written:** 2026-12-07, before any of the experiments below were run.

## Background

The idea generator proposed, and run `c2857fb6` tested, this rule in the
**Information Technology** sector:

> Buy a stock when its 20-day return is more than 10 percentage points below the
> median 20-day return of its sector's index members that day; hold 20 trading
> days; measure the return against SPY over the same days.

With former members included (point-in-time membership), the result was:
+0.44% mean excess per event, independent-event p = 0.039, BH-adjusted 0.102
(just above the 0.10 cutoff), out-of-sample +1.53%.

One sector chosen because it looked good is weak evidence. If the effect is
real, it should also appear in sectors it was not discovered in.

## Fixed design (identical for every experiment)

| Item | Value |
|---|---|
| Entry | `SECTOR_REL_RETURN_20D < -0.10`, long only |
| Exit | 20 trading days after entry (no stop, no target) |
| Entry timing | signal at close, enter next open |
| Costs | 5 bps per side |
| Benchmark | SPY, same entry-open to exit-close window |
| Period | discovery + validation windows of the original plan; the **final holdout is not touched** |
| Universe | point-in-time S&P 500 members of the sector, including former members with sector and price data |
| Sector peers | point-in-time index members of the same sector, at least 5 |

No parameter (threshold, holding period, filters) will be changed in response
to these results.

## Experiments (12, all recorded in the multiple-testing ledger)

1. **Primary:** pooled test across the 10 sectors *other than* Information
   Technology (one universe, sector-relative returns computed within each
   sector). Excluding IT makes this a genuine replication on data the idea was
   not found in.
2. **Descriptive:** each of the 11 sectors separately (IT included, re-run for
   completeness).

## Decision rules (set now)

- **Replicates** if the primary pooled test has mean excess per event **> 0**
  with independent-event **p < 0.05**, and at least **6 of the 10** non-IT
  sectors have a positive mean excess. Then: the S&P 500-wide version of the
  rule earns a single final-holdout evaluation.
- **Does not replicate** otherwise. Then: record the IT result as most likely
  a chance finding and stop working on this rule.
- Per-sector results are descriptive only; no sector will be singled out for
  further work on the basis of these runs (that would repeat the selection
  problem this test exists to avoid).

The automated evidence gates (including Benjamini-Hochberg across all
experiments to date) are reported as usual, but the decision above is made on
the rules written here.

---

## Results (added after running; design above unchanged)

Research run `af38403c-4cbd-4032-a002-88f31aa34c52`, 2026-12-07. All 12
experiments recorded in the multiple-testing ledger.

| Universe | Events (independent) | Mean excess / event | 95% CI (all events) | Independent-event p | Out-of-sample mean |
|---|---|---|---|---|---|
| **PRIMARY: pooled, all sectors except IT** | 48,689 (6,035) | **+0.47%** | +0.22% .. +0.72% | **0.163** | +1.02% |
| Communication Services | 3,234 (403) | +0.49% | −0.52% .. +1.94% | 0.286 | +1.18% |
| Consumer Discretionary | 12,172 (1,416) | +0.33% | −0.05% .. +0.71% | 0.474 | +1.19% |
| Consumer Staples | 3,044 (385) | +1.22% | +0.86% .. +1.58% | 0.340 | +1.55% |
| Energy | 3,209 (439) | +0.85% | +0.04% .. +1.67% | 0.490 | +4.53% |
| Financials | 6,823 (842) | +0.86% | +0.54% .. +1.21% | 0.361 | +1.60% |
| Health Care | 7,007 (863) | −0.06% | −0.39% .. +0.25% | 0.794 | +0.03% |
| Industrials | 7,110 (907) | +0.57% | +0.18% .. +1.02% | 0.231 | +0.42% |
| Information Technology (discovery sector) | 7,637 (929) | +0.44% | +0.15% .. +0.74% | 0.039 | +1.53% |
| Materials | 3,360 (413) | +0.14% | −0.36% .. +0.64% | 0.262 | +0.65% |
| Real Estate | 1,801 (248) | +0.21% | −0.41% .. +0.86% | 0.818 | −0.09% |
| Utilities | 929 (119) | +0.27% | −0.62% .. +1.31% | 0.467 | +1.14% |

### Decision: **does not replicate**

- Primary pooled test: mean excess +0.47% > 0, but independent-event
  p = 0.163, not < 0.05. **Criterion failed.**
- Sign: 9 of 10 non-IT sectors positive (only Health Care negative).
  Criterion met.

Both criteria were required, so per the rules above the rule does not
replicate and work on it stops. The final holdout is left untouched.

### Notes for the record

- The all-event confidence intervals exclude zero in several sectors while
  the independent-event p-values do not. Overlapping events are strongly
  correlated (laggards cluster in the same sell-offs), so the all-event
  interval overstates certainty; the independent-event test, the one
  pre-registered, is the appropriate one.
- The direction is consistently positive. That is consistent with the
  well-documented one-month short-term reversal effect, which is known to be
  weak among large-cap stocks after costs. This test does not show that the
  sector-relative version adds anything beyond it, and it does not justify
  further tuning of this rule.
