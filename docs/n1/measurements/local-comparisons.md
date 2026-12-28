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
cleanup correction from #1119. The fifth adds the #1075 receipt checks,
including the raw and structured startup forms. The sixth includes
the freeze subscriber and navigation updates. The seventh changes
when the trace reads the viewport on selection. The eighth limits
the wide tour layout rule to the portal. The ninth adds the
paper ledger reader. The tenth adds the maker, research, observation
and replay corrections through #1145. The eleventh adds the Discovery
expiry fix and paper directory checks. The twelfth includes the final
recording, valuation, arithmetic and inspection corrections of this
review round. The thirteenth adds the P-04c navigation changes and
restores the three-field mark format. The fourteenth includes the
depth simulator correction. The fifteenth includes the batch and
strategy editor corrections. None of the last twelve snapshots
has a matched control population.

| Bundle | Commit | SHA-256 |
| --- | --- | --- |
| isolated-host.bundle | `b25123ccbb01a35cb6dd68e868e255fb3fdea281` | `a1a08d9bd8e40a9d3dce29008feba4ec0b6b3c1edd0471c9599a297a32516833` |
| trace-layout.bundle | `7dcbbea239a96c88715d0a5b436eb2df7af2c74a` | `46291f1e2339b61049069e58a7ec63ce2f905c7f62ac32f7ca19b69f8481227c` |
| navigation-check.bundle | `6c62f4092ac7bf35b240327b0c88e4e0e592a5f9` | `ddca79320a0b8ad4b605522a9b525417cd0ca135edeaf069aca1edeb8028b5f7` |
| combined-verified.bundle | `9193cbd4aba24e4b7a6c38b0fc86244cd19165b2` | `339289f1375d3ecf385c0773c0fc7d40e883b13f2eb5d58ac6100b9c76da3a86` |
| combined-current.bundle | `a58cb493d42b862df81f17ac56f85a1302c211ef` | `764de63daafb71b80657e1d2c812efec14c018987a680d7dca1fc5484d0ce1d2` |
| workstation-final.bundle | `3041ed58b576268bd0b6d67c1a036e2163429212` | `1ac83c9bfaa95c6cb636c37477e8d1a320563c4298d5ead211faf2b9834cead7` |
| selection-layout.bundle | `7db4584473a1ab006e4ba977ccf37ebfd3d82c12` | `69916c6bf0061dfd7dcd79a2ab6353c022d523fdff5fdf09e5a7e66760739bcb` |
| tour-layout.bundle | `2bfc903ec4a06168e7aad057861900fc8e5fa9af` | `df5350861cac4adda0e0229350584bb0a744ff037f208252ff33f7132d427eb9` |
| paper-reads.bundle | `fb7c2eb5cb4e5eba1d21a7acabcb3316a89f8825` | `8c7790ae0874d9833855123523d762e38e902132b7d2396bbf1e9f609d1c9272` |
| workstation-checks.bundle | `73b140ea065dc737691d07843b65e7de7b97bdf0` | `defdef49a07eb23af6ee80ea44e4ebc14c7776ba1ab96197f85b63b7d1f1044f` |
| observation-clock.bundle | `331dbe9d3a4388fe2022f7a8f3438b1abb8ba1a3` | `ac1f50adb7aa10a14b9e580285f56b67221ba31ae2944c5bc95ee1ad92541ea2` |
| review-stack.bundle | `e8dd7090a9dbd2be612f4d7a9c2befa5bf0146a3` | `cee2974968bf7a171d9e21eebcc9f4b01b65feb71b007631ead514eb1c0a75a2` |
| trace-work.bundle | `ab2b099eebe4c7dfcc98a10a256dd7356eba1aa5` | `22cf463b5893181a729b518b81b9447a5b47179c900887b0eb857c1bd82b4c95` |
| book-form.bundle | `f3ad0bdcfd6ac049299ccacdf2e2a4e41900d345` | `3c87463120cd3703c838ce10c349ed0bb1e41da0ece719ba6780924be999e304` |
| draft-setup.bundle | `45e0c930837e1a0a5b22ea90af2820054cc5dadb` | `e9c8fcb6d6b2a9c862ceae692ca356e7766825e6b8d8d830d38bda6e2fff6438` |

## Later warm navigation observations

These were shared Linux checks. The fixed machine still needs its own runs.

* navigation-73b140ea.json measured 100 ms p95 (pass).
* navigation-331dbe9d.json measured 539 ms p95 (fail).
* navigation-e8dd7090.json measured 865 ms p95 (fail).
* navigation-ab2b099e.json measured 741 ms p95 (fail).

The 865 and 741 ms navigation misses are retained. There is no new timing observation for the order form, editor or batch changes. Separate trace-e8dd7090.json and static-e8dd7090.json are nonqualifying diagnostics. The latter uses the driver in diagnostics/README.md with navigation-e8dd7090.json.
