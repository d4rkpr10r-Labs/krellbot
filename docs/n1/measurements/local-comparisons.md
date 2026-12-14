# Additional local comparisons on shared Linux

Each row covers all 30 paired cold and warm runs of the same 100,000-bar
workload, with a fresh population on the original 19cf7cae control.
Control ran first. The machine also ran other work during collection.
These samples cannot certify a dedicated workstation or establish a
causal speedup. Joe still needs to designate the fixed machine. The
[measurement instructions](https://github.com/d4rkpr10r-Labs/krellbot/blob/609bc7441f15266d8e5db9506dabe9ffc7122869/bench/fixed-runner.md)
require a fresh complete run on the trusted integration.

| Snapshot | State | Control median, ms | Candidate median, ms | Reduction | Detail p95, ms | Worst detail, ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| [49225970](local-49225970.json) | cold | 32,300.5 | 15,238.5 | 52.82% | 175 | 229 |
| [49225970](local-49225970.json) | warm | 35,497.0 | 18,439.0 | 48.05% | 196 | 229 |

The timing gate requires at least 25% lower medians for **each** state,
detail p95 strictly below 250 ms, and unchanged ordered events, receipts,
fills and final cash. The 29th sorted detail time is p95. A slower maximum
remains part of the population. No samples were removed. The two roles in
each pair use matching browser, hardware and workload fingerprints.
The Python lock of the original application predates WebSocket support.
These experiments do not alter the checked-in baseline.

## Two incomplete control trials

The [failed collection](incomplete-control.json) stopped on control pair
25 with the fixed 120-second visibility check. There was no candidate
measurement. The runner lost the selected scratch volume for subprocesses.
The log cannot establish whether this caused the timeout. No partial
pair was reused.

The [isolated runner](isolated-control-failure.json) on 6cecf64d used
a fresh control and the intended scratch volume. Its control stopped
on pair 2 at the same 120-second limit. It produced no candidate
population and no comparison. The private control log matches the
failure record. Isolation alone did not resolve the observed timeout.
The completed 49225970 rehearsal below used the earlier b6da33ae
collector. It cannot certify these later revisions.
For any new trial use dedicated resources and the full reviewed checkout.

## 49225970

Includes the spot fill inspector and the exact reference checkouts. Predates the #1024 keyboard and client corrections, the #1005 stop handoff, the #946 clock fixtures and #1132.

- Candidate commit `49225970ff59e035a184bc8155e7bef3a5597fcd`
- Application tree `0d41c6a7d911d0974b80274518e15784448b949d`
- Comparison SHA-256 `787ce5cc2bbbca6db2d0744fd9fddab7d0ee0f1d2f8f87c2413b8707784864f9`
- Local package file `local-candidate.bundle` has SHA-256 `2f84fbd694672863b914866d162af9c65a614722fccfc75da7c887eda7ae4e25`
- [Summary and raw file identities](local-49225970.json)


## Separate warm-history diagnostic

The browser selected 30 bars in one open 100,000-row result. Each sample
begins before the click and ends after the selected state, timestamp and
formatted close match. The observer and expected closes are unchanged.
All four simulation digests match the paired rehearsal above. The shared
machine was active during these measurements. Neither row certifies the
fixed host. The release decision requires a fresh trial on that machine.

| Snapshot | Selections | Median ms | p95 ms | Max ms | Strictly under 250 ms |
| --- | ---: | ---: | ---: | ---: | --- |
| [b25123cc](navigation-b25123cc.json) | 30 | 217.5 | 1,661 | 1,679 | Miss |
| [6c62f409](navigation-6c62f409.json) | 30 | 266.5 | 1,011 | 1,290 | Miss |

The separate 7dcbbea2 session ended during a workspace interruption.
Only the cold observation was written. It recorded 399 ms for one
detail click. No navigation record or paired population was produced.
No sample from it appears in either result. The newer 6c62f409 includes
the Windows startup and portable metadata changes.

The b25123cc folder in the handoff also contains five auxiliary outputs.
The spot conformance tape matched the independent calculations. It
does not compare engine speeds. Depth ran 100 events per venue. In the
synthetic rotation, 810 measured ages had p95 of 15,249 ms with zero
shortfall. Actual provider freshness is unknown. The large replay took
96.668 seconds for 10,000 frames at 50 levels per side. Walk-forward
ran 4,096 trials, 16 out-of-sample rows and 41,024 fills per worker
configuration. Two workers took 45.58 seconds versus 42.06 seconds with
one. No parallel speedup is claimed on this host.

## Extra local bundle identities

These incremental bundles require 19cf7cae. They preserve experimental
trees for inspection. The first two document the failed control and
interrupted session. The third binds the 1,011 ms warm navigation result.
The fourth includes #1043's config reader fix. It has the product
code from c063d0cf, #1123's verification instructions and the collector
cleanup correction from #1119. It has no paired result.

| Bundle | Commit | SHA-256 |
| --- | --- | --- |
| isolated-host.bundle | `b25123ccbb01a35cb6dd68e868e255fb3fdea281` | `a1a08d9bd8e40a9d3dce29008feba4ec0b6b3c1edd0471c9599a297a32516833` |
| trace-layout.bundle | `7dcbbea239a96c88715d0a5b436eb2df7af2c74a` | `46291f1e2339b61049069e58a7ec63ce2f905c7f62ac32f7ca19b69f8481227c` |
| navigation-check.bundle | `6c62f4092ac7bf35b240327b0c88e4e0e592a5f9` | `ddca79320a0b8ad4b605522a9b525417cd0ca135edeaf069aca1edeb8028b5f7` |
| combined-verified.bundle | `9193cbd4aba24e4b7a6c38b0fc86244cd19165b2` | `339289f1375d3ecf385c0773c0fc7d40e883b13f2eb5d58ac6100b9c76da3a86` |
