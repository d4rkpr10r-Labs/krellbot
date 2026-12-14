# Local checks during owner review

The [wave reports](../STATUS.md) track PRs and landing state. The following
experiments use the earlier [integrated application](regression-10f154fd.md)
at 10f154fd plus the identified patches. They do not establish that all
current PR heads have landed together. They use temporary homes and synthetic
data on shared Linux with live access disabled. The suites overlap.

## Rehearsal A · 97e77681

Applied application and test changes from #1118–#1125 with the initial
handoff at d4d3e958 and reporter at 611d7a59. Included the extra first-frame
chart test from #943. The earlier application already includes the pause,
chart timing and SQLite corrections. Snapshot f5c3d3a2 records Git tree
`97e7768124731532d281ee93e39a154a9fd16f75`.

| Workload | Result |
| --- | --- |
| Focused automation, paired simulation and reporting | 266 Python checks passed |
| Original Appendix E selection | 335 Python and seven Chromium cases passed |
| Pairing, Guided Run and paper status | 426 unit checks and the additional pairing journey passed |
| [F-03 before and after R-02](paired-freeze.md) | 83 baseline, 124 protected and 198 integrated checks passed |
| All four wave reports | 107 cited paths present, including 83 Python files, six unit files, nine distinct browser specs and eight benchmark artifacts |
| Wave probes plus the 11 benchmark modules below | 992 Python checks, 38 UI cases and 17 Chromium journeys passed |

V-04 and V-07 use the same comparison spec. Archive checks validate existing
results and do not generate timings. F-03 retained the deliberately failing
behavior on its original revision. Both guarded trees refused both entries.
The same bar at index 10 diverged in all three.

To repeat the wave selection, set WAVE_NOTES to the full path of the
reporter's docs/n1/waves/evidence.json. Start in the snapshot root with
frozen dependencies, browser and frontend build ready. Use Bash 4+ and
an isolated account.

```bash
set -eu
export KRELLBOT_ENABLE_LIVE=0 KRELLBOT_HOME=$(mktemp -d)
paths() {
  python - "$WAVE_NOTES" "$1" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as stream:
    paths = {r["path"] for r in json.load(stream).values()}
for path in sorted(paths):
    if path.startswith(sys.argv[2]):
        print(path.removeprefix("frontend/"))
PY
}
mapfile -t py < <(paths tests/)
mapfile -t ui < <(paths frontend/src/)
mapfile -t browser < <(paths frontend/e2e/)
.venv/bin/python -m pytest -q -ra "${py[@]}" \
  tests/test_{benchmark_output,benchmark_stages,expanded_walk_forward,fixed_host_benchmark,history_navigation,navigation_output,prediction_bench,research_benchmark,tape_conformance,walk_forward_benchmark,walk_forward_publication}.py
cd frontend
npm run test:unit -- --run --maxWorkers=1 --no-cache "${ui[@]}"
npm run test:e2e -- --workers=1 "${browser[@]}"
```

## Rehearsal B · f37b5832

Applied private replay history, the participant interface, native case
staging, same-second arm identity and the missing-dataset refusal view
from #1126–#1130. Added C-11b to C-11c handoff ordering checks.
Snapshot 3b68062d records tree
`f37b5832d4763f173ce34d902a20dcef84641360`.

* 524 focused Python and the original 335 Python checks passed.
* All 643 selected UI checks passed. TypeScript and production build passed.
  Vite still flags a bundle over 500 kB.
* All 17 browser cases passed. They included the seven original cases,
  two mobile and desktop Markets shortcut checks, four comparison journeys,
  missing-dataset refusal, history, large preview and paired study.
* A separate browser exercise on #1129 opened all six native forms in clean
  workstations from ordinary, initially closed entries. These are synthetic
  checks. There are zero human scores and zero competitor observations.

## What to keep during integration

* In MarketsView keep the discovery shortcuts and the existing tool order.
  Insert ReplayHistory directly after the single PredictionRunsPanel.
  Both 390-pixel and desktop shortcut checks passed with that resolution.
* In the root Git attributes preserve the original PLAN byte rule and
  uv.lock LF rule alongside #1119's two JSON and five observer rules.
  Keep benchmark constants and original files byte-identical. All 77
  handoff checks passed after adding the checkout corrections to tree B.
  A clean automatic-CRLF clone also reproduced the original archive report.
* An extra formatting run over every script identified pre-existing
  formatting in scripts/release_archive.py and scripts/restore_roundtrip.py.
  Both match main. The required lint and formatting scope and changed
  scripts passed. No release or workflow file was edited.

The fixed-host comparison, third-party data permissions, real participant
trials, written owner scopes and independent review remain separate.

## Spot detail and depth together

Integrating #1131 with recorded depth in ResearchView requires passing the
job ID, selection and receipt to the selected detail. Keep one RecordedDepth
and one BarAndFills control. A local integration passed typecheck, 48 unit
checks, the production build and all three Chromium cases for restored ETH,
revision comparison and the 100,000-row trace. The large chunk warning
remains. These checks measure neither human performance nor the fixed host.

## Keyboard, Start and highlight regressions

The [original #1024 job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49188573511/job/151318059203)
ran into the 25-minute limit during unit tests. The log names two failed
tests. It lacks final assertion traces. Neither the exact cancellation nor
the Start test failure reproduced locally. The following issues did.

- A new Profiler case observed 181 commits over 180 rows of movement.
  After the trace began reusing mounted rows, the same test measured 44.
  Width-only and touch changes also exposed lost rows and focus. The
  [correction](https://github.com/d4rkpr10r-Labs/krellbot/commit/eadb59c7e470ee0df84327c396263ce4662f8120)
  passed all 24 checks including the unchanged 398-key walk.
- The first unarmed read exposed unnecessary loading and retained a
  submittable selection during client replacement. Three new tests failed
  before [session isolation](https://github.com/d4rkpr10r-Labs/krellbot/commit/7530179e0b3366570871226ff5a5858ce6a80554).
  All 41 focused checks passed after the change, including pending replies
  and returning to the first client.
- Across the 46 affected PRs, all 12 combinations of the two UI files passed
  the focused regression suite. The 509 passes include repeated coverage.
  The extended venue predicate and all check timestamps survived the rebase.
- [The #1006 job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49190617858/job/151324664819)
  exposed a late highlight. The regression on #992 reproduced a null marker
  before the layout effect. The original frontend-only local export lacked
  Python sources for ten completeness checks. In the full export at
  [9c7e7264](https://github.com/d4rkpr10r-Labs/krellbot/commit/9c7e7264756bb7339acf435f68e6f3ecb28190f6),
  all 177 Krell tests and typecheck passed. Six heads received that patch.

The groups overlap on four PRs. The rebase preserved the ordered parents of
680 existing commits and added three fixes. Its 48 published revisions
changed only three UI files and added three test files. The test and clock
limits are unchanged. Consult the linked PRs for hosted results.

The earlier local timing checkout 49225970 already had the highlight patch
but predates the client and trace corrections. A separate checkout at
88c7f7bd combined all three and passed 27 fixed-host and checkout-byte tests.

## Candle and lock boundaries

[Windows 3.13 on #946](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49190598125/job/151324659637)
expected one BitMart fill and saw none. Its result arrived 202 ms past the
hour. Advancing from one millisecond before close to 202 ms after close
between generating the packet and starting the tick reproduced the result.
At that point the final price had joined the closed bars. The strategy no
longer crossed. A four-hour boundary reproduced failures on Phemex,
Binance US and a Coinbase history load too.

The four fixtures now use one timestamp per packet and consumer, as in
#842. Before and after, the same 56 test functions, parameter sets and
192 assertions are present. All four forced rollover cases and 264
related checks passed. Both fixed instants passed all twelve fresh,
stale and wrong-market combinations. In the fresh BitMart case the buy
was 19.21155 BTC at 13.25 with a 0.25 USDT fee and 745.1969625 cash left.

A separate production defect affected a request already **in progress**
at the rollover. An unfinished OKX candle could enter signal history and
a synthetic BitMart response could cause a buy. [#1132](https://github.com/d4rkpr10r-Labs/krellbot/pull/1132)
now withholds the signal on an uncertain close, records a fetch error and
allows a fresh check. The stop cursor preserves eligibility for a corrected
final low, including after a restart. All 686 checks passed on parent
4f3efe67 with both corrections. Public responses were synthetic.

[Ubuntu 3.10 on #1005](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49190658309/job/151324858878)
reported a lock timeout while resume and stop commands overlapped.
The hosted log cannot establish the precise schedule. A local case used
real lock contention and delayed the response to a denial until after the
other command had finished. Only paper stop raises now check for that
handoff on the same descriptor without another wait. A held lock still
refuses. The timeout, general locks and close path are unchanged. The 125
checks on Python 3.13 included competing writers and a zero wait budget.

The time fixture patch reached 50 heads. Seventeen of those also inherited
the lock correction. Every resulting tree matched independent application
of the relevant patches. No CI job or gate was changed.

## Workstation I/O and highlight timing

[Windows 3.10 on #1014](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49190658293/job/151324783221)
stopped at the original 35-minute limit after 9,016 passes. The incomplete
run is a failure. The corrected head keeps the deadline and all test cases.
The table reports work removed on Linux. It does not attribute the full
Windows delay to those operations.

| Operation | J10 ETH, 24 ticks | Invariants, 108 ticks |
| --- | ---: | ---: |
| SQLite signature bytes | 1,216,512 → 1,616 | 6,615,040 → 7,184 |
| Store directory creation calls | 102 → 1 | 450 → 1 |
| Config replacements | 25 → 6 | 114 → 21 |

Each optimization was measured independently. The config change applies
only under the save lock to recognized paper configurations with identical
bytes and acceptable file attributes. All 153 config probe hashes matched.
Real changes still use durable replacement. The combined correction passed
325 tests including all four expensive modules. See [#1014](https://github.com/d4rkpr10r-Labs/krellbot/pull/1014)
for the study and the distinct performance evidence.

[The first-writer case on #1083](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49190742612/job/151325050075)
missed its two-second start. The log cannot isolate thread scheduling from
disk latency. A new trace exposed three separate schema writes. A failed
version insert could leave both tables committed. The same schema now
commits once or rolls back together. Current readers remain independent of
the writer. The 59-file Linux sweep passed 1,430 checks and the 16-file
supplement passed 483. The final 17 focused cases include the original
two-second check, contention, mixed-case schema detection and rollback.

[The #1053 job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49190763070/job/151325207464)
also missed the highlight on the first reply. A fresh export reproduced
the failure before applying the C-07 correction. All 177 Krell tests and
typecheck passed after it. Ten PR heads inherited identical hook and
regression bytes. No test or workflow edits were needed for that check
other than adding the regression itself.

## Guided Run on the trace branch

[The second #1024 frontend job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49195260832/job/151339592478)
found the Pause button disabled in a run with 5,355 other tests passing. The added Profiler case on the same application revision
observed a stale On label before an immediately available paused reply.
The #933 change applies to this independent root as well. On 55022e76
all 198 Guided Run tests passed and TypeScript found no errors.
The test for the enabled button remains intact. Replaying the 46 descendants
preserved every prior parent, including the stacks with a later status
check. The original 692 commits plus this correction account for 693
commits in the inventory before the next reporting update.

## Observer rehearsal · a45c256f

The application and tests include changes through #1132. This integration
already included the #933 correction before it was applied separately on
#1024. The independent path audit checked all 777 changed paths outside
the reporting, instructions and workflow directories, including 230 test
paths. It matched all 57 additional source and test hunks against the
eight latest changes. The tree is
`cc9a61bda4d5b17b59d6517da55d2a21c66f1c66`. This local commit preserves
the control as an ancestor. It is separate from the PR branches.

| Check on this integration | Result |
| --- | --- |
| Research and Status unit tests, unchanged frontend from 88c7f7bd | 833 passed across 105 files |
| TypeScript and production build | Passed with a large chunk warning |
| First BTC decision on two venues, scrolling through 100,000 rows, charts and revision comparison | Five Chromium cases passed |
| 100,000 rows, single inspection | Bottom 67 ms, middle 21 ms, detail 134 ms, one result request and zero bad responses |
| Spot feeds and stops, wallet, locking, config, storage, benchmark and study tooling | 1,050 Python tests passed |
| Four forced rollover cases | All four passed |
| Ruff checks and formatting on the changed Python files since 88c7f7bd | Passed, 18 files |

The UI test runner also logged jsdom's unsupported document navigation.
A fresh bare repository containing only the control fetched all three
bundles. Git verified the bundle prerequisites, reconstructed the exact
observer commit and passed a full object check. The initial check raced
Git’s background repack. The repacked copy passed, and the separate clean
checkout completed validation with maintenance outside the fetch step.

The browser results and the [paired timings](local-comparisons.md) are
separate observations. No observations here count as study participants
or as a fixed-machine measurement.
