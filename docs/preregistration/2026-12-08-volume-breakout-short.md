# Pre-registration: volume-breakout short, final holdout

**Written:** 2026-12-08, before either stage below was run.

## Background

Run `7f3e06f1` (methodology 3) tested this rule long across the S&P 500:

> When a stock's volume is more than 2 standard deviations above its 30-day
> average **and** it rose more than 2% that day, buy at the next open and hold
> 10 trading days.

It lost to SPY: −0.30% mean excess per event, independent-event p = 0.011
(13,457 events, 11,447 independent). The effect was negative in both the
discovery window (−0.10%) and the validation window (−0.60%).

That points to a **short**: sell such stocks and hold SPY instead. Running
the short on the same years would only flip the sign of a test already done.
A real test needs data the idea was not found on, which is the plan's final
holdout. It has never been evaluated for this rule, and it will be evaluated
exactly once.

The original measurement had a dollar-for-dollar hedge and no borrow fee.
Methodology 6 sizes hedges by each stock's beta and charges shorts a borrow
fee. Before spending the holdout, Stage A checks that the effect still shows
up on the data already seen under the corrected measurement.

## Fixed design (identical in both stages)

| Item | Value |
|---|---|
| Entry | `VOLUME_ZSCORE_30D > 2.0` and `RETURN_1D > 0.02`, signal at close |
| Side | **SHORT** the stock at the next open |
| Exit | close of the 10th trading day (no stop, no target) |
| Hedge | long SPY over the same days, sized by the stock's beta (one year of daily returns up to the signal day, Blume-adjusted, clipped to 0.25–3) |
| Costs | 5 bps per side on the stock; short borrow 0.5% a year per day held |
| Universe | point-in-time S&P 500 members, including former members with price data |
| Methodology | version 6 |

No parameter (thresholds, holding period, costs, filters) will be changed in
response to these results.

## Stage A: re-measure on data already seen (2011-12-10 to 2023-03-07)

This is the original plan's discovery and validation windows, run the normal
way. The backtester stops at the holdout start, 2023-03-08.

**Proceed to Stage B only if** the mean hedged short excess per event is
**> 0** in the discovery window (to 2019-06-08) **and** in the validation
window (2019-06-09 to 2023-03-07). Otherwise stop: the effect was an artefact
of the old measurement, and the holdout stays untouched.

## Stage B: final holdout (2023-03-08 to 2026-12-06), one evaluation

**The short passes** if all three hold:

1. Mean hedged short excess per event > 0.
2. Independent-event p < 0.05.
3. Hedged portfolio excess return net of 5 bps per side > 0, so the effect
   survives being traded as a portfolio.

Otherwise it **fails**, and work on this rule stops.

The automated evidence gates are reported as usual, but the decision is made
on the rules written here.

## Disclosure

Other rules have been run with data that overlaps the holdout period. This
rule (in either direction) has not.

---

## Results

*(added after running; design above unchanged)*

### Stage A

Research run `6b1cb814-4842-44c2-ae93-1857570fcc11`, 2026-12-08, methodology 6
(beta-sized hedges, mean hedge beta 1.06; borrow 0.5% a year). Recorded in
the multiple-testing ledger.

| Window | Events | Mean hedged short excess / event | 95% CI |
|---|---|---|---|
| Discovery (2011-12-10 to 2019-06-08) | 8,064 | **−0.06%** | −0.19% .. +0.08% |
| Validation (2019-06-09 to 2023-03-07) | 5,393 | +0.44% | +0.01% .. +0.86% |
| Both (11,447 independent) | 13,457 | +0.14% | −0.04% .. +0.32%; independent-event p = 0.399 |

For comparison, the original measurement (long, dollar hedge, no borrow) had
−0.30% per event, p = 0.011. As a short, that is roughly +0.30%.

### Decision: **stop; Stage B is not run**

Stage A required the mean to be positive in **both** windows. In the
discovery window it is negative (−0.06%), so the criterion fails. The final
holdout (2023-03-08 to 2026-12-06) stays untouched, and work on this rule stops.

### Notes for the record

- Most of the original effect was market beta. Stocks that break out on
  heavy volume have above-market beta, and the market mostly rose over
  2011–2019. A dollar-for-dollar hedge therefore made the long look worse
  than SPY, and the short look better, without any stock-specific effect.
  Sized by beta, the discovery-window effect disappears.
- What remains is concentrated in 2019–2023. One window is the kind of
  pattern the pre-registration exists to avoid chasing, so it does not
  justify spending the holdout.
