# Forward tracking

A rule frozen here is tracked forward: every signal after `tracking_start` is
recorded nightly by the autopilot (table `forward_signals`) and scored when its
holding period ends, with the same event-study code as the backtests (next-open
entry, close exit, costs, borrow fee, beta hedge to the benchmark).

Rules for a spec:

- Write it **before** `tracking_start`, and commit it. Signals recorded before
  their entry date count as *live*; the Overview shows how many were backfilled.
- Do not edit a spec once tracking has started. Every recorded signal carries a
  hash of the frozen fields; an edit is flagged on the Overview and in the digest.
  To change a rule, write a new spec with a new `name`.
- The verdict is decided once, on `verdict.date`, never earlier: PASSED needs a
  positive mean excess on non-overlapping events, a one-sided block-bootstrap
  p-value below `max_pvalue`, and at least `min_independent_events` of them.
  Otherwise FAILED, or INCONCLUSIVE when the sample is too small.

Only `*.yaml` files in this folder are tracked. Example:

```yaml
name: sector-laggard-long-20d          # unique, never reused
title: Sector laggard long (20d rel. return < -10%; 20d)
document: docs/preregistration/<file>.md
conditions:
  - {feature: SECTOR_REL_RETURN_20D, operator: LT, value: -0.10}
logic: AND
side: LONG
holding_period: 20
transaction_cost_bps: 5.0
benchmark: SPY
universe: {index: sp500}                # or {sectors: [...]} or {symbols: [...]}
tracking_start: 2027-01-04
verdict:
  date: 2028-01-03
  min_independent_events: 100
  max_pvalue: 0.05
```

Run the tracker by hand (`--dry-run` rolls back):

    cd backend && .venv/bin/python scripts/forward_track.py [--spec path.yaml] [--dry-run]

### Scoring boundary

The window closes at midnight in New York at the **start** of the verdict date. For an inclusive last trading day, choose the following calendar day as the verdict date. The tracker stops fetching bars at that cutoff.

The audit counts include backfills. Only closed signals first recorded strictly before the regular 09:30 New York entry open, with a finite excess return and both exit and recorded closure before the cutoff, enter the score. A missing closure timestamp excludes the result. Changing the frozen rule blocks recording and makes its verdict inconclusive. Use a new name to start a different experiment.

Forward tests use the positive upper tail of the same normal statistic with date-block bootstrap standard error used by historical studies. Historical tests remain two-sided. The displayed 95% interval remains two-sided.
