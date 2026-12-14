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
