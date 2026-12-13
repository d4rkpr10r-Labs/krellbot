# Combined workstation regression, 13 December 2026

## What was tested together

All 107 items were represented in [the 221-PR checkout](511052f2-inventory.json).
The [four wave reports](../STATUS.md) track delivery against main. The original
control was 19cf7cae. The rehearsal included unmerged code from the stacks and
their integration resolutions. It was run on Linux in isolated homes with
live trading disabled. No study participants or trading accounts were involved.

| Workload at 511052f2 | Result |
| --- | --- |
| Original Appendix E selection | All 335 Python tests in 60.13 seconds and all seven browser cases in 1.1 minutes, including inspection of 100,000 bars |
| Python 3.13, full default run | 11,051 passed, two Windows checks excluded on Linux and two installer setup errors |
| TypeScript unit suite | 5,888 passed in 681 files |
| Chromium | 222 passed including both enabled walkthrough captures. The original retired activation demo remains marked skipped. |
| Public journeys | All 52 passed, including the two-installment paper case and the export journey |
| Static and build checks | Ruff lint and formatting, TypeScript and the production build passed. Vite warned about chunk size. |

The default Python run **did not pass**. The network proxy returned HTTP
403 on both installer downloads after retries. The five installer tests
passed separately with the local fixture. The [Ubuntu job on
#1117](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49160771932/job/151228886612)
at 07b11cad passed all five, including the two real installation-script
downloads, among 10,279 passes. That job used the PR branch. The full
combined tree still needs a run with access to the download host.

## One later code change

[Job 151230150449](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49161128123/job/151230150449)
on #1087 exposed a timing problem even though the integrated unit suite
passed. When a user switched from SUI on Kraken to ETH on Coinbase, the
new heading could paint before the new age request started. A React
Profiler check reproduced the old request on the first frame. The
[correction](https://github.com/d4rkpr10r-Labs/krellbot/commit/ad65fd16b4c1e1bc3a62efef8c826026afff5928)
starts the asynchronous read before paint and discards late replies.

The [updated inventory](10f154fd-inventory.json) differs at #1087 only.
The production change affects the paper status panel. The other changes
are documentation, reporting data and two new tests. The backend,
measurements and existing tests are identical to 511052f2.

| Verification repeated at 10f154fd | Result |
| --- | --- |
| Position age and status panel | 280 unit tests across 48 files and TypeScript passed |
| Watchlists and search, precision and forecasting, parallel research and performance changes | 64 Python and 34 UI tests passed with both prerequisite and dependent revisions present |
| Daily status, coverage, traceability, wave reports and paper-only policy | 37 passed |
| Installer, local fixture | Five passed |

## Preserving the original tests

A separate review compared both trees against the control. At 511052f2,
1,110 of 1,133 original test files were byte-identical. The reviewer
inspected all 23 edited files. No original file was removed and 341 were
added. The later paper handoff regression adds one more file. All 73
original fixture files and the ten Python files in the Appendix E selection
were unchanged. No new exclusions or expected failures were introduced.
The original forecast and research gates still apply.

The [revision and restoration instructions](README.md) identify the
integration commits, trees, branch heads and bundle digests. Rerun
acceptance on the actual integration revision before recording delivery.

## 100,000-bar time to visible result

The [raw observations](10f154fd.json) come from one uninterrupted run
of 30 cold and 30 warm submissions on 10f154fd. The [v2 control](https://github.com/d4rkpr10r-Labs/krellbot/blob/5197a53aec1db6ea4d348ba6f0ef2153fecb31a3/bench/baseline.json)
at 19cf7cae used the same workload, Python, Node and Chromium versions,
CPU limits and machine fingerprint. The host is a shared Cloud instance.
Fixed-runner qualification and acceptance on main remain open.

| Population | Control median | Candidate median | Reduction | Median bottom / middle | Detail p95 | Slowest detail |
| --- | --- | --- | --- | --- | --- | --- |
| Cold | 41.418 s | 15.7215 s | 62.04% | 73 / 27.5 ms | 123 ms | 136 ms |
| Warm | 40.706 s | 18.506 s | 54.54% | 36 / 21 ms | 223 ms | 244 ms |

Both medians improved by at least 25%. Neither scroll median regressed.
The 29th of 30 sorted detail times in each population was below 250 ms.
All samples were included. Every trial selected the same bar and close.
Ordered events, receipts, fills and the final ledger matched the control.
The [measurement instructions](README.md) use the same verification command.
The SHA-256 of this raw file is `e94141299534bf53e05304000e1fbec60d7a98785ea5d11c236c9b574a19bd89`.
