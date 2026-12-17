# Prediction path measurements

From the repository root, run the following with an unused output path.

```sh
python -m bench.prediction prediction-results.json
```

The input seeds were generated from the synthetic venue fakes in
`tests/test_prediction_market_workflow.py`. No public connection,
credentials or user data are needed. The observation loop respects the
workstation’s offline switch and reports an unavailable service if set.

* **Depth replay** measures the full local call to replay, including
  validation and isolated ledger setup. Each provider gets 100 frames
  one second apart and 20 levels on each of four sides per frame.
  Kalshi's complementary ladders derive from the same quotes. Polymarket
  retains both token identities. The two paper orders use 2 and 5
  contracts respectively to respect the instruments’ minima.
* **Rotation** measures 90 consecutive scheduler steps with 10 synthetic
  watchlist contracts and 10 matched paper runs. The clock advances one
  second between pass starts and one millisecond per logical fixture
  read. Captured books are 250 ms older than the market observation.
  The public budget and simulated ledger are real local implementations.
  Setup and final evidence extraction are outside this interval.
* **Age** uses the earliest timestamp of the market and its book. The
  first nine snapshots are incomplete. All 810 ages after the first
  complete sweep contribute to nearest-rank p95. Mock ages do not
  measure public market freshness. Logical reads do not count individual
  exchange HTTP calls.

The reference binds each row's input workload, ordered events and final
ledger as well as counts, charges and coverage. The rotation includes
every stored paper decision in execution order. Any change requires
investigation before comparing timings. See
[ADR 1105](../../docs/adr/1105-prediction-workloads.md).

[Measured report](report.json) records a shared Cloud run. Kalshi replay took 2,116.3 ms, Polymarket replay took 719.2 ms and the 90-pass synthetic rotation took 2,356.9 ms. These are single elapsed observations. The 15,249 ms age p95 uses the synthetic scheduler clock.

## Verify both holding-book paths

Run the paired rotations with a new output file.

```sh
python -m bench.prediction_marks rotations.json
```

Both use the scheduler, paper engine and local loss checks. Each dispatch
advances the same simulated clock by one millisecond. Both record the full
persisted decisions, ten current marks, twenty comparison traces and final
ledgers. The original depth replay and rotation checks remain required.

* `prediction-depth-and-rotation-v1` consumes 110 requests. Each synthetic
  market frame already contains a simultaneous book. A held position uses
  that book, and its comparison evidence goes to the attached journal.
  The original reference file pins the complete decisions and accounts.
  Supplemental hashes bind the new evidence independently.
* `prediction-rotation-separate-depth-v1` consumes 120 requests. Each of
  ten holding checks requests an additional book. These real dispatches
  advance subsequent observations, including five account timestamps.
  This path uses the ordinary inline comparison journal.

[ADR 1113](../../docs/adr/1113-prediction-comparison-storage.md) describes
both supported representations. Their clocks and receipt shapes differ,
so no speed comparison across them is valid.

[Measured rotations](marks-report.json) at `c6b0491d` took 3,890.6 ms with
the combined frame and 3,184.3 ms with separate depth. Each captured
60 frames, made 10 simulated orders and recorded a p95 age of 15,249 ms
over 810 synthetic ages, with zero gaps. These are individual observations
on shared Cloud hardware.
