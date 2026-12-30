# Draft specs: not enrolled

**Nothing in this folder is tracked.** The tracker loads only `docs/forward/*.yaml`.
These are candidates to choose from. **All of them are unproven**: none has passed the
evidence gates, and both already failed a pre-registered test.
(`momentum-near-high-long-60d` was a third draft; it was enrolled on 2026-12-29.)

| Draft | Hold | What is known | Rough chance of PASSED by the verdict date |
|---|---|---|---|
| `sector-laggard-long-20d` | 20d | Pre-registered replication **failed** (+0.47% per event, p = 0.163, about 15 years) | about 7% |
| `volume-breakout-short-10d` | 10d | **Stopped** at Stage A (discovery window −0.06%; both windows +0.14%, p = 0.399, about 11 years) | about 5% |

The chances assume the effect continues at exactly its past size and that evidence grows
with the square root of time: z = z_past × √(2 years / years tested), and a pass needs
z > 1.96. The past tests charged a flat 5 bps a side; the drafts use the REALISTIC cost
model, which is never cheaper, so the true chances are a little lower. They also assume the p-value is accurate, which it is not when stocks
move together (see "Known weakness" in `../README.md`). The expected outcome of
enrolling either is FAILED, and the point would be to show the process.

Both of those pre-registrations said that work on the rule stops. Enrolling one is a new
test on data nobody has seen, not a reversal of that decision, and it should be described
that way in public.

To enrol one: check the values, set `tracking_start` to a future trading day, move the file
up to `docs/forward/`, and commit it **before** that day. After that it must not be edited.
