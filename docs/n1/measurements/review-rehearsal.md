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

## Krell highlight on the stream branch

[The frontend failure on #1005](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49198871742/job/151351441082)
showed the answer before highlighting Strategies. On 143ae7b9 a fresh
render also produced a missing attribute at the first commit. On
9552308f the same reply highlights immediately. All 177 Krell checks
and TypeScript passed, including the unchanged failing assertion.
The C-07 correction only changed the highlight hook and added a test.
The 17 heads retained their prior dependencies. The combined observer
build already included the same hook and test bytes.

## Header and journey checks

[The #1090 job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49200653549/job/151357301656)
passed 5,475 unit tests before the browser missed Search's pressed state.
The log does not identify a cause. Delaying the local font reproduced
a miss on Linux at 1440 px. The header needed 1464 px with DejaVu Sans
and 1351 px with Manrope. Search moved from the second row to the first
while a pointer could still be over the old location. Delaying status
alone did not reproduce it.

The desktop tabs on 93aaae15 share the available padding. The added
six-width test failed before this change. All 16 browser and 35 unit
checks passed after it. The network guard, motion preferences, original
two-second assertion and tab visibility requirements are intact.
The correction reached #1090, #1092, #1093, #1094, #1126, #1127 and #1129.

[The #1070 setup log](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49201951542/job/151361468941)
records HTTP 403 from Microsoft's Ubuntu index. The job stopped at
Chromium installation, before any journey started. Both
[#1078](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49201975303/job/151361525380)
and [#1081](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49201988422/job/151361573301)
subsequently installed Chromium successfully.

| Local checkout | What ran | Observed outcome |
| --- | --- | --- |
| db25d942, #1070 | Public journeys with frozen dependencies and two workers | 50 passed. J7.3 has the earlier expected failure for intraday timestamps. It counts as unmet. |
| a45c256f, including #1083 | Same command with the intraday export correction and all integrated scenarios | 52 passed. No skips, unexpected results or expected failures. |
| 23ebf233, a45c256f plus 93aaae15 | Header, motion, forward quotes, 100,000 rows and two opt-in screenshot scenarios | 21 passed, 14 frames. One detail read took 445 ms during other work. This single read is above 250 ms. The formal gate uses p95. |

The two journey checkouts contain byte-identical forward quote component,
unit test and browser test files. The application on #1070 alone lacks
the later timestamp correction. Neither local run substitutes for CI.
The older walkthrough for the retired hotspot coach is disabled on main.
No test exclusions were added and no test was marked as an expected failure.

After independent installations succeeded, the #1070 runner executed the
[previously unstarted journey step](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49201951542/job/151377281195).
That job succeeded on db25d942. The other nine successful jobs stayed
intact. No failed test was rerun to obtain a passing result.

## Scheduled paper compatibility

The #1132 full suites on [Ubuntu](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49202095051/job/151361842202)
and [macOS](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49202095051/job/151361842118)
exposed two regressions missed by the earlier selection. In a local
reproduction 13 tests failed and 53 passed. A wrapper masked the
four-argument signature of a closed-candle reader. The other failure
appeared when a tick lacked a provisional candle. In that case the
stop check after the closed bars disappeared.

Four additional cases produced two failures before the change. On
23d0cac6 the scheduler checks the delegate before I/O, routes through
the public transport and still refuses a failed read or uncertain close
without retrying. The guard reads the resting stop after all closed bars.
All 110 focused cases passed. No original assertion changed.

## Runner isolation

The [incomplete collection](incomplete-control.json) stopped at the
120-second control wait on the 25th pair. It produced no comparison.
Its log showed a child temporary directory on the system volume despite
the scratch volume selected for the collector. A few hundred MiB remained
on the system drive. These observations do not prove why the timeout
occurred. The failed evidence stays separate.

Two additional tests reproduced the lost temporary-directory setting
and a missing identity record. With 6cecf64d both roles use separate
temporary directories on the selected volume. The collector retains
the private log and records its hash on a nonzero subprocess exit.
The suite passed 79 tests. Historical comparison SHA-256 remained
`917e2fde0f7017f3c0cf5d5aa5304ccb85b8d791339124edc72b42b7ebba05a1`.
The control and observer, counts, order and deadlines remain intact.
The integration b25123cc includes the header fix, scheduler and runner
changes. It passed 189 checks and four forced rollover cases.

## Portable pack labels

#1133 closes an export and draft preview leak on #1102. A local path
could follow punctuation inside a valid label. Eleven cases failed at
first. Review found five additional cases involving underscores and
credentials in a URL. They also failed before correction. All 183
focused cases passed after rebasing, including 27 new probes. Verified
public URLs, market pairs and original revision bytes remain intact.
Free prose still needs human review before sharing.

## Stop variants and Windows storage

[The #1005 macOS job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49203216762/job/151365501045)
observed changes to the source SQLite files during a stop-variant read.
The new test keeps handles alive to reproduce the loss of the write-ahead
log on close. The fix uses the tick lifetime from #916. The application
and ADR 0811 match that independent correction. Ninety tests and two
active-writer cases passed. The change reached 17 heads.

Five Windows suites reached the job deadline. Progress below counts
passed cases before interruption. None of these partial jobs counts as a
pass. They do not identify a single slow operation.

| Prior head's PR | Job | Passed before interruption |
| --- | --- | ---: |
| #1079 | [151361522805](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49201976604/job/151361522805) | 9,697 |
| #1082 | [151361572365](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49201991201/job/151361572365) | 9,723 |
| #1099 | [151361715038](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49202031885/job/151361715038) | 8,603 |
| #1102 | [151361690743](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49202029669/job/151361690743) | 9,597 |
| #1110 | [151361745601](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49202044448/job/151361745601) | 10,021 |

The corrective changes bound repeated ledger header reads, avoid creating
existing directories and compare exact bytes under the existing save lock
for recognized paper configurations. The first stack passed 317 targeted
cases on #1079. Each of the final three roots passed 82 cases. The checks
of all 14 affected heads retained original policy gates and writer rules.

## Windows benchmark child

[The #1119 child](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49207301241/job/151378581767)
failed to initialize Python 3.10 hash randomization. The missing setup log
obscured this with FileNotFoundError. Two new tests reproduced the lost OS
root and error masking. The collector now passes SYSTEMROOT without
carrying profiles, seeds or account state. An unreadable log produces a
null digest after a nonzero exit. An absent executable that never starts
still requires checking the terminal error. The runbook requires a Linux
host and installed dependencies.

On f168ec42 the 81 checks passed, including the real child temp-directory
assertion. A separate CRLF clone passed the same 81 checks and reproduced
the archive SHA-256 above. [The second control attempt](isolated-control-failure.json)
with the scratch correction stopped at pair 2. Its private log digest
matched. Neither incomplete run contributes to a timing comparison.

## Focus and disclosure

In the first #1112 trace probe two selections and a fill reply unregistered
four still-visible buttons three times. The correction retains those
targets. After selecting row 1, focusing row 200 and switching between
390 and 960 px, the keyboard target survives and the selected bar remains
1 until the next action. A separate width change occurred before the
observer was attached. Both trace stacks now subscribe before paint.

The earlier #1024 keyboard case also exceeded five seconds locally. A new
ten-row scroll probe caught the focused sixteenth button being unregistered.
The four trace files then passed all 27 cases. #1112 passed 34. No deadline
changed. A separate byte check compared the same viewport implementation
on #1024 and its 46 descendants.

#1131 removed two reads of the selected price before opening collapsed
details and a hidden timestamp in Chromium. All 53 detail cases passed.
[Its hosted frontend job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49209891369/job/151386883565)
also exposed initial focus on the body when the revision question opened.
A layout probe reproduced it. With the focus correction on 415389c7,
44 comparison and keyboard cases passed. Typecheck, lint and build passed.
The large bundle warning remains.

## Navigation diagnostics

The combined 7dcbbea2 build passed 39 frontend checks, typecheck and nine
backend checks. Its timing session was interrupted after the cold sample.
The 6c62f409 checkout passed 210 checks, built and passed the keyboard
and touch scenario. Its [full 30-selection diagnostic](navigation-6c62f409.json)
failed the 250 ms gate with p95 of 1,011 ms.

Two separate diagnostic runs used the same Chromium version on this host.
Both used 30 target positions and 37 mounted buttons. Neither is a gate.

* [Static HTML](static-diagnostic.json) had no React, storage or application
  code. A native click handler set the selected state, timestamp and close.
  The browser driver timed click plus four assertions. Median was 109 ms
  and p95 was 251 ms.
* [ResearchView in isolation](component-diagnostic.json) used a production
  build of the component with 100,000 synthetic flat bars and empty fills.
  A capturing listener started a clock at click dispatch. A mutation
  observer stopped it at the matching detail timestamp, before paint.
  That interval had p95 of 11.5 ms. Including the driver click and four
  verification steps gave p95 of 178 ms.

These figures show substantial variation and measure different workloads.
Do not subtract one from the other or substitute either for the full
workstation. The critical remaining measurement is the complete workload
on the designated idle machine. The [comparison table](local-comparisons.md)
keeps every complete timing population and both failed control records.

## Stopping during a snapshot

[The Windows preview job on #1043](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49210697918/job/151389481528)
received HTTP 500 from paper.disarm during background reads. Its log
contains no backend traceback. A simulation of a Windows reader denying
replacement failed on three authenticated stop paths. In a separate test,
a capital read spanning a valid stop counted an unreadable arm. A third
probe caught a missing file being reported as a healthy empty fleet.

On 0c8d951a a Windows process-local guard separates open config handles
from publication. Capital uses one snapshot. It preserves the distinction
between an absent file and a file lost during reading. A denied write
propagates once, preserves the arm and emits no successful stop. External
processes are outside this guard. The simulation demonstrates the race,
without proving that the hosted failure had that cause.

All 183 focused checks passed, along with lint and formatting. Six
regressions passed on each of 12 source variants. Across 43 heads a
separate byte check verified the two code changes, test file and ADR,
including the conditional writes on later heads. Git history preserved
every prerequisite. The combined candidate also passed the repository
lint and format checks for 1,057 Python files. The release scripts,
signing, qualification gates, deadlines and check definitions are unchanged.

## Clean handoff

The [source audit](combined-coverage.md) checked all 237 heads against
the local integration. On c063d0cf all 2,328 cases in the 228 changed
Python test modules passed. All 718 frontend unit cases across 133 changed files also passed.
Neither suite skipped a case. The handoff includes
the additional #1119 checks below. It has no paired timing result.

An independent checkout without shared Git objects reconstructed both
source trees. Its temporary pack directory became nonempty again during
cleanup. Two new tests reproduced the missing maintenance option on
the archive and direct fetch paths. Collector 609bc744 keeps both private
fetches from launching automatic maintenance. No source repository or
global Git setting changes. Errors still propagate.

All 83 runner checks passed. A separate bare repository starting with
the original control verified the six bundles, fetched their exact
commits and passed a full Git object check. A fresh extraction verified
the entire file manifest and restored both roles with the actual runner.
The timestamps, closes and six observer hashes in the archive
remain independent of the new product snapshot. The archive comparison
matched byte for byte, and both temporary repositories closed cleanly.

* [Collector and runbook](https://github.com/d4rkpr10r-Labs/krellbot/blob/609bc7441f15266d8e5db9506dabe9ffc7122869/bench/fixed-runner.md)
* [Source bundle hashes and timing populations](local-comparisons.md)
* Private handoff ZIP SHA-256 `003283f5d5b2191b3f64164c6e511b316ff124e7fc0e555c72130d8a81b15d1f`
* Unmeasured candidate `9193cbd4aba24e4b7a6c38b0fc86244cd19165b2`
* Application tree `92451de53b496a598077f33f241eea2c7a70ea6f`

For acceptance use the full current reviewed application on the
designated machine. The experimental snapshots have no merge or release
authority.
