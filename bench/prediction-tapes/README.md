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
  retains both token identities. The Polymarket fixture's minimum order
  is 5 contracts, so its paper order buys 5. Kalshi's minimum is 0.01
  contracts. Its paper order buys 2.
* **Rotation** measures 90 consecutive scheduler steps with 10 synthetic
  watchlist contracts and 10 matched paper runs. The clock advances one
  second between pass starts and one millisecond per logical fixture
  read. Captured books are 250 ms older than the market observation.
  The public budget and simulated ledger are real local implementations.
  Setup and final evidence extraction are outside this interval.
* **Counts** follow the scheduler's own rules
  ([ADR 0404](../../docs/adr/0404-provider-request-budgets.md)). A pass
  checks at most two runs. Each run buys at its first check, so the first
  five passes store 10 decisions and 10 orders. A run that holds a
  position cannot buy, so its next check is due 240 seconds later. That
  is outside these 90 seconds, so there are 10 checks in all. A pass
  captures one contract. A contract is due again 15 seconds after its
  capture, so six sweeps of 10 start at passes 0, 16, 32, 48, 64 and 80.
  That makes 60 captures. A buying check reads the market, the fees and
  the book twice. The fixture's capture reads once. The real capture
  makes several reads. That makes 100 logical reads. Each read reserves
  one request window slot, so there are 100 reservations.
* **Completeness** means every contract has a capture under 30 seconds
  old in every snapshot after the first sweep, so the shortfall is 0.
  Each run stores exactly one decision, and it filled. A refused check
  refuses the whole rotation. So does a pass that names a failed run, a
  paused provider, or a failed listing or capture. This holds even when
  the run recovers in the next minute. The loop never sleeps. A wait
  raises instead.
* **Age** uses the earliest timestamp of the market and its book. The
  first nine snapshots are incomplete. All 810 ages after the first
  complete sweep contribute to nearest-rank p95. The p95 of 15,250 ms is
  the 15 second capture interval plus the 250 ms book offset. Mock ages
  do not measure public market freshness. Logical reads do not count
  individual exchange HTTP calls.

The reference binds each row's input workload, ordered events and final
ledger as well as counts, charges and coverage. The digests cover only
the fields these claims rest on: fills, cash, fees, positions,
decisions, captures, ages, reads and reservations. A field added
elsewhere does not change them. The rotation includes every stored
paper decision in execution order. A changed fact names its row and
key. Any change requires investigation before comparing timings. See
[ADR 1105](../../docs/adr/1105-prediction-workloads.md).

To update the reference after an intended change:

1. Print the facts with `python -m bench.prediction --facts`. This
   does not compare them with the reference.
2. Compare them with `reference.json`. Explain each changed value in
   the pull request.
3. Write them with
   `python -m bench.prediction --facts > bench/prediction-tapes/reference.json`.
4. Measure a new report into an unused path and replace `report.json`
   with it.

[Measured report](report.json) records one run on a single shared
cloud machine with 4 CPUs. Other work ran on the same machine at the
time, with a one-minute load average of about 3.3. Kalshi replay took
2,111.8 ms, Polymarket replay took 2,055.5 ms and the 90-pass synthetic
rotation took 2,766.5 ms. An earlier run on the same machine took 933.7,
975.8 and 1,627.0 ms, so other work can more than double these times.
They are single elapsed observations, not a public performance claim.
The counts, ages and digests do not depend on elapsed time or the
machine.

A report's revision is the commit its source started from. Its
`uncommitted` list names the files under `src` and `bench` that
differed from that commit when it was measured.
