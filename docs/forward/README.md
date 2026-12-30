# Forward tracking

A rule frozen here is tracked forward: every signal after `tracking_start` is
recorded nightly by the autopilot (table `forward_signals`) and scored when its
holding period ends, with the same event-study code as the backtests (next-open
entry, close exit, costs, borrow fee, beta hedge to the benchmark).

Rules for a spec:

- Write it **before** `tracking_start`, and commit it. Signals recorded before
  their entry date (New York time) count as *live*; the Overview shows how many were backfilled.
- Do not edit a spec once tracking has started. Every recorded signal carries a
  hash of the frozen fields; an edit is flagged on the Overview and in the digest.
  To change a rule, write a new spec with a new `name`.
- The verdict is decided once, on `verdict.date`, never earlier: PASSED needs a
  positive mean excess on non-overlapping events, a one-sided p-value below
  `max_pvalue`, at least `min_independent_events` of them, and signals in at
  least 4 separate windows. Results after that date change nothing.
- The p-value (`verdict.method: overlap_grouped_t`) groups signals into windows
  two holding periods long and treats only the windows as independent, using a
  Student t test. The backtests' own p-value groups by signal date only.
  Simulated with 80 stocks, two years and a 60-day hold, a rule with **no
  effect** passes a one-sided `max_pvalue: 0.025` this often:

  | Shared daily movement left after the hedge | Grouped by date (backtests) | This test |
  |---|---|---|
  | none | 3% | 2% |
  | 0.3% | 16% | 4% |
  | 0.6% | 24% | 3% |

  The price is power: a real effect of +3% per 60-day trade is confirmed 63% of
  the time at 0.3% shared movement and 27% at 0.6%.
  Otherwise FAILED, or INCONCLUSIVE when the sample is too small.

Only `*.yaml` files in this folder are tracked; `drafts/` holds unproven
candidates that are not. Example:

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
  max_pvalue: 0.025                     # one-sided
```

Run the tracker by hand (`--dry-run` rolls back):

    cd backend && .venv/bin/python scripts/forward_track.py [--spec path.yaml] [--dry-run]

## Paper ledger

After tracking, the autopilot appends every new call and result to
`EXPORT_DIR/paper/ledger.jsonl` (`backend/app/services/paper_ledger.py`). Each
line carries the hash of the line before it. Exits and withdrawals are new
lines; nothing is rewritten. A call is `live` only if it was exported before
its entry date, slightly stricter than the verdict, which allows the hours before
the opening bell. A night that is missed leaves a backfilled call, for good.

    cd backend && .venv/bin/python scripts/paper_ledger.py export
    cd backend && .venv/bin/python scripts/paper_ledger.py verify [--expect-head HASH] [--against old.jsonl]

`verify` finds any edited, deleted or reordered line. The chain alone cannot show
that the whole file was not rebuilt later: that needs an earlier head hash or copy
kept somewhere public. Until the ledger is published, its dates are only our word.

## Paper portfolio

The scorecard page (`/scorecard`) turns the ledger's live calls into a simulated
book (`backend/app/services/paper_portfolio.py`). No real money, no orders.

| Rule | Value |
|---|---|
| Starting capital | $100,000 on the first session a rule is both in the ledger and tracking |
| Position size | 1/20 of the book's value at the previous close, cut to the cash left; no leverage |
| Maximum positions | 20, one per stock; when full, a hash of the call decides who gets in |
| Trades | live calls only; in at the entry day's open, out at the close of the last holding day |
| Costs | those recorded with the signal; while open, the rule's minimum round trip |
| Idle cash | earns nothing |
| Withdrawn calls | before entry: never traded. On or after entry: held to the scheduled exit |
| Hedging | none in the book; the verdict uses the beta-hedged excess |
| SPY | bought at the open of the book's first session and held |
| Random control | every trade copied in a random stock from the same universe (fixed seed); one draw, so it is noisy |

### Scoring boundary

The window closes at midnight in New York at the **start** of the verdict date. For an inclusive last trading day, choose the following calendar day as the verdict date. The tracker stops fetching bars at that cutoff.

The audit counts include backfills. Only closed signals first recorded strictly before the regular 09:30 New York entry open, with a finite excess return and both exit and recorded closure before the cutoff, enter the score. A missing closure timestamp excludes the result. Changing the frozen rule blocks recording and makes its verdict inconclusive. Use a new name to start a different experiment.

Forward tests use the positive upper tail of the window-grouped t statistic described above. Historical tests keep the date-block bootstrap and remain two-sided. The displayed 95% interval remains two-sided.
