# Workstation checks

[Appendix A review](acceptance-a58cb493.md) · [36 additions](review-round.md) · [Current runner handoff](review-rehearsal.md#current-workstation-handoff) · [Review order](../reviews/README.md)

## Rehearsals on 13 December 2026

See the [new matched comparisons](local-comparisons.md) and [integration checks](review-rehearsal.md) for later revisions.

See the [combined regression results](regression-10f154fd.md) for the 221-PR checks.

## The original 335 checks and seven browser scenarios

The local integration at `321fc2fc` included the 185 PR heads through #1081.
PR #1080 was at `dd04ec83` in that run and at `23b19b8e` in the later timing run.
All 335 original Python checks passed in 56.42 seconds. All seven browser
checks passed in 51.4 seconds. That includes one guarded inspection of 100,000
bars. Timings here describe test execution only.

From a checkout containing the corresponding commits, use an isolated home
with no live access. Select the original Python files from the original tree
so additions to the prediction suite cannot mask a missing file.

```bash
export KRELLBOT_HOME=$(mktemp -d) KRELLBOT_ENABLE_LIVE=0
files=( $(git ls-tree -r --name-only 19cf7cae tests/ | grep -E '^tests/test_prediction[^/]*\.py$') )
.venv/bin/python -m pytest -q "${files[@]}" tests/test_{paper_vs_replay_attribution,paper_venue_acceptance,research_walk_forward,dca_mode_single_entry}.py
cd frontend
npm run build
npm run test:e2e -- --workers=1 e2e/{first-run-btc-markets,markets-browse,prediction-kalshi-history,prediction-portable-files,ns20-100k-rows}.spec.ts
```

## Matched 100,000-bar measurement

The [inventory](bed95bbb-inventory.json) records the integrated source tree,
187 PR inputs through #1083, dependency locks and harness hashes.
The [60 raw rows](bed95bbb.json) are from a clean, separate checkout on the
same Cloud machine as the [control](https://github.com/d4rkpr10r-Labs/krellbot/blob/5197a53aec1db6ea4d348ba6f0ef2153fecb31a3/bench/baseline.json).
The local integration commit identifies this measurement. It is not a commit on
main. The head list identifies inputs. It does not prescribe conflict resolutions.

| Measure | Cold control | Cold integrated | Warm control | Warm integrated |
| --- | ---: | ---: | ---: | ---: |
| Submissions | 30 | 30 | 30 | 30 |
| Median visible result, seconds | 41.418 | 15.974 | 40.706 | 20.069 |
| Median bottom scroll, ms | 832 | 74.5 | 502.5 | 43.5 |
| Median middle scroll, ms | 419 | 29 | 432 | 30.5 |
| Detail p95, ms | 4,368 | 195 | 4,568 | 235 |

Median visible result time fell 61.4% cold and 50.7% warm. The slowest warm
detail took 495 ms. That sample is included. Each selection opened the exact
expected bar and close, and each submission read its result once. Both
populations have the same workload, machine fingerprint, ordered events,
receipt, fills and final ledger hashes. No submissions were discarded.

The [runner](https://github.com/d4rkpr10r-Labs/krellbot/blob/22710a40400cebcfdf2554f19ecdbac945af207d/bench/runner.py)
checked all thresholds against the existing v2 control. To repeat on the
same integration and machine, choose a new output location.

```bash
export KRELLBOT_HOME=$(mktemp -d) KRELLBOT_ENABLE_LIVE=0
.venv/bin/python -m bench.runner "$KRELLBOT_HOME/result.json" --against bench/baseline.json
```

The designated self-hosted runner still needs a fresh control and candidate
on that runner. This report covers the tested source snapshot only. Keep the
earlier missed cold p95, the warm-history probe and the combined measurement
separate. No provider, competitor, human trial or financial performance claim
follows from this result.

## Reopening a tested tree

The [Appendix A cross-check](acceptance-f74e605b.md) names the checks on a
later 212-PR snapshot. The [221-PR inventory](511052f2-inventory.json)
adds the revisions through #1117. The [corrected tree](10f154fd-inventory.json)
includes the position age change from #1087. All four snapshots include
integration resolutions.
Merging the same set of open PRs in a different order may produce different
source files.

The shared execution workspace retains four local Git bundles under
`n1/verified-checkouts/`. They are outside the tracked source and require
the original control commit. Each was fetched into a separate bare repository
with that control. The resulting commit and tree matched its inventory and
passed strict Git object verification.

| Bundle | SHA-256 | Tree |
| --- | --- | --- |
| `check-bed95bbb.bundle` | `874c415f2ddc1e9eb68fc7e8113dee11569cce56500ebc76da31def81a47a45b` | `ec38b378ee4a843dde11b22254d7fb7fa2a3be40` |
| `check-f74e605b.bundle` | `61bb08d64979dec8115a3d6163af45f3dc43b908a16f8d69f0c3159d0f014511` | `c555012ff8334426a26846d3aefb3eef7611a390` |
| `check-511052f2.bundle` | `97655d3b10ea37b67e1d0d41ecdfaeec11e9c3c203fc32b6e80c4994f886f626` | `8f55c95d2adafb3c846979c4cbcdd5d5f53dfeb6` |
| `check-10f154fd.bundle` | `c086eeeb96923b3533c60118881669ea542b1ffc82916d2472616ffefb49677f` | `e9d58d576dd5df01bc54646c638082e0998a3f2e` |

From a local clone containing the control, point `BUNDLE_DIR` to those
files. Check the SHA-256 against this table before fetching. Use the
corresponding inventory to check the full commit and tree. This example
makes a new detached worktree, leaving the current branch alone.

```bash
name=check-bed95bbb
bundle="$BUNDLE_DIR/$name.bundle"
sha256sum "$bundle"
git bundle verify "$bundle"
git fetch --no-tags "$bundle" "refs/heads/$name"
git show --no-patch --format='%H %T' FETCH_HEAD
git worktree add --detach "../$name" FETCH_HEAD
```

These are historical test inputs. Do not submit the rehearsal merges to
the release queue. Run the release checks against the actual integrated
revision and retain its own source and machine identifiers.
