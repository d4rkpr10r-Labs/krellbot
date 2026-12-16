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

## Freeze review

[R-04a](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075) now binds the displayed reason to the
generation at the start of the Operations read. A failed read or changed
generation hides the previous reason and disables release. On click, the
workstation checks the current generation again and discards a late reply
if its own view changed. The earlier version sent a command in both races.
All seven preflight checks passed after correction.

**Joe's decision.** The read and the command are two transactions.
A loss rule can still engage a fresh freeze between them. The recommendation
is to authorize a change to the shared writer in #1075. Carry the reviewed
generation in the workstation command. Under the existing freeze lock,
refuse a mismatch before writing either file. Verify that generation 1
cannot remove generation 3 even if both reasons match. A refusal must
leave the newer generation and its kill file intact. The alternative is to
leave the shared writer unchanged and retain this documented race.
Neither option changes live qualification. The current patch leaves that
writer untouched. Written authorization would reopen this change and
five dependent reviews on #1079, #1082, #1085, #1091 and #1134.

**Other findings.** A damaged ledger directory reported zero commitments.
Two accounts on the same market could look identical. A short cover
was described as blocked. An account could finish closing while its
expanded details still said active. Negative checks reproduced each
problem. The report now refreshes after five seconds and on focus while
open. It distinguishes public revision and market identifiers and
withholds unverifiable counts. The UI blocks new submissions from both
the raw and structured forms. A raw draft can still be edited. Existing
accounts remain readable and can advance or close.

**Evidence.** On `400cb2bc780d87106002a8c57eadc429fe7c670e`, 45 Python
checks and 131 UI checks passed, then 16 affected form tests passed
after the last form adjustment. Type checking, lint, Ruff and the
production build passed. The bundle size warning remains. The revision
was propagated to #1079, #1082, #1085 and #1091 in dependency order.
The combined checkout passed 45 Python tests and 138 UI tests including
a separate cross-branch probe. These counts overlap.

The [original package failure](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49212571941/job/151395623062)
on `75cfe05f` was an HTTP 403 from Microsoft's Ubuntu index during
Playwright setup. The job did not reach the comparison. No workflow
was edited or rerun. The new commit contains the product changes above.

## Updated runner archive

The next rehearsal adds the freeze work to the preceding runner.
The combination preserves the structured form's technical mode and
raw input argument alongside the pending request state and freeze guard.
Only the strategy form needed a manual resolution in this local tree.
For the additional test, put the following file beside
`frontend/src/features/strategies/StartingFields.test.tsx` in the combined
checkout. It failed on the first combination when a structured cash field
remained enabled after the freeze. The same test passed after the fix.

<details>
<summary>StartingFreeze.test.tsx</summary>

```tsx
import {act,cleanup,fireEvent,render,screen} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {Editor} from "./Editor";
import {EntryFreezeProvider} from "../operations/EntryFreeze";
import {seedOwnedStrategyPack} from "./ownedStrategy";
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
it("a freeze disables an already open structured startup form and retains read access",async()=>{
  const pack={...seedOwnedStrategyPack("Setup"),schema_version:1.1,execution:{grid:{model:"grid_cross"}},markets:[{venue:"kraken",pair:"SUIUSD"}],timeframe:"1h"};
  const client={create:vi.fn(),edit:vi.fn(),validate:vi.fn(),arm:vi.fn()};
  let state={generation:0,engaged:false};
  vi.stubGlobal("fetch",async()=>Response.json(state));
  render(<EntryFreezeProvider sessionReady={Promise.resolve(true)}><Editor client={client} initial={{revision_id:"a".repeat(64),state:"validated",bytes:JSON.stringify(pack)}}/></EntryFreezeProvider>);
  fireEvent.click(screen.getByText("Forward paper account"));
  fireEvent.click(screen.getByRole("button",{name:"Enter starting data"}));
  const field=screen.getByLabelText("Initial cash");
  expect(field.matches(":disabled")).toBe(false);
  state={generation:1,engaged:true};
  await act(async()=>{window.dispatchEvent(new Event("focus"));});
  expect(screen.getByRole("button",{name:"Read account"}).matches(":disabled")).toBe(false);
  expect(field.matches(":disabled")).toBe(true);
  expect(screen.getByRole("button",{name:"Start forward paper"}).matches(":disabled")).toBe(true);
  state={generation:2,engaged:false};
  await act(async()=>{window.dispatchEvent(new Event("focus"));});
  expect(field.matches(":disabled")).toBe(false);
});
```
</details>

A new repository containing only the control verified all seven bundles,
imported the expected refs and passed a full Git object check.
A clean extraction with no shared Git objects passed its manifest checks,
restored both roles and all pinned observers, and reproduced the earlier
comparison byte for byte. The new tree has no paired timing result.
The fixed-machine acceptance run still requires a designated idle host.

* The superseded seven-bundle ZIP had SHA-256 `4834f02ab646e93094e48466d745643d00da8acc3640e96a4a493fa1e5494d48`.
* The [bundle manifest](local-comparisons.md#extra-local-bundle-identities) identifies `combined-current.bundle`.
* The integrated candidate is `a58cb493d42b862df81f17ac56f85a1302c211ef`.
* The application tree is `a53f194b6c7bc0280b26161471ed443e372fa287`.

## Timing and check history

The [complete test inventory](acceptance-a58cb493.md) links all 13 Appendix A
rows to examples in the combined checkout. All 75 Chromium tests in the 41
selected browser files passed on c063d0cf, including the 100,000-row case.

The old #1075 Ubuntu setup failure did not exercise the product. The same
workload was therefore run locally with the installed browser and its
libraries, on the exact original base and head. Both cold and warm runs
matched the selected timestamp, closing price, and four simulation hashes.
The warm comparison **failed** the unchanged 20% smoke threshold.

| Shared machine | Cold ms | Warm ms | Warm detail ms |
| --- | ---: | ---: | ---: |
| [f86bf474 control](smoke-f86bf474.json) | 25,038 | 31,430 | 357 |
| [75cfe05f candidate](smoke-75cfe05f.json) | 26,310 | 38,906 | 396 |

Warm time grew by 7,476 ms (23.79%). Compute added 3,674 ms, storage
added 2,268 ms and serialization added 1,159 ms. The application did
not change those paths. Load fell by 1,646 ms. One observation per
temperature cannot establish a cause. Reading freeze state never
loads the commitment ledger unless the user expands the banner.

On the separate [hosted check for 400cb2bc](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49215254369/job/151404190778),
the new receipt, recovery and generation tests were present. That job
passed with cold times of 11,114 and 11,437 ms and warm times of
13,540 and 13,399 ms. Each comparison used its own parent and candidate
on one machine. Do not mix those timings with the failed local pair.

## Current workstation handoff

The current private **Krellbot-fixed-runner.zip** supersedes the previous
archives. Its SHA-256 is `ebb39d76fd24ce5868fb5676f01d6be87fbfbd33487dbacfea5b8badcce6e461`.
Use [draft-setup.bundle](local-comparisons.md#extra-local-bundle-identities)
with candidate `45e0c930837e1a0a5b22ea90af2820054cc5dadb` and application tree
`4dda954eca049d7c1f0503487799f659093a6013`. The fresh control repository verified all seventeen bundles
and passed the full Git object check. The isolated extraction matched
the file manifest, both application trees, six observer hashes and the
historical result. These checks establish reproducibility of the handoff.
This tree still needs its own fixed-host trial.

Two corrections reached 3041ed58 after a58cb493. The latest build also
includes the [trace selection correction](#trace-selections-in-chromium)
and the [tour layout change](#tour-layout-during-research). It also includes
the [paper ledger reader](#fresh-ledger-reads-during-paper-ticks) and the
[workstation and evidence checks](#workstation-and-evidence-checks-through-1145),
[Discovery timing](#discovery-timing-and-windows-file-checks),
[review corrections](#recording-account-and-inspection-corrections),
[mark and trace changes](#mark-compatibility-and-trace-work),
[depth form changes](#recorded-book-choices) and
[editor and batch setup](#editor-and-batch-setup).

* [#1075](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075) at `a29e8fd6` sent ten unchanged reads
  to the provider. A render counter recorded 12 consumer renders before
  the change and two after it. Both versions checked on focus, after
  five seconds and on request. Stale and recovery transitions and changes
  in the generation or engagement flag still reach consumers. The expanded
  report continues to refresh independently. All 79 focused cases passed.
  This removes measurable duplicate rendering. It does not establish a
  cause for the backend variance above.
* [#1103](https://github.com/d4rkpr10r-Labs/krellbot/pull/1103) at `538b33b3` addresses a
  [phone navigation failure](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49212652114/job/151395856213).
  Late font layout moved the strip from 142 px back to the active tab at
  59 px instead of following the end to 167 px. Four new probes caught
  lost end and middle positions, tab-only resizing and one-pixel drags.
  Tracking the active tab now stops on manual movement and resumes on
  navigation. All 56 navigation checks passed. Both revisions passed
  type checking, production builds and independent static review. No
  existing test, time limit or workflow changed in either correction.

The two fixes reached nine PRs, including the roots. The freeze correction
continues through #1079, #1082, #1085 and #1091. The navigation correction
continues through #1106, #1108 and #1114. The replay preserved all prior
dependencies and both navigation notes in the design guide.

The a58cb493 checkout also passed all 24 Chromium cases in the seven
affected suites, covering freeze, setup, closure, balances and the
workstation's existing paper-only display. The 3041ed58 integration
passed 99 navigation, freeze and forward-account unit cases plus type
checking and the production build. These focused checks overlap the
original combined suite.

## New smoke pair and full-workstation diagnostic

The stable snapshot change on a29e8fd6 was measured in a fresh comparison
against its parent branch. The cold and warm 100,000-row smoke checks both
passed the unchanged 20% limit. The selected timestamp, close and four
simulation hashes match across both comparisons, including the old failure.

| Separate shared pair | Cold ms | Warm ms |
| --- | ---: | ---: |
| [f86bf474 control](smoke-f86bf474-paired-with-a29e8fd6.json) | 39,671 | 35,133 |
| [a29e8fd6 candidate](smoke-a29e8fd6.json) | 34,412 | 37,441 |
| Change | −13.26% | +6.57% |

These are single observations for a smoke test. They establish neither
the 25% improvement target nor a speedup attributable to the UI correction.

A [separate browser diagnostic](navigation-diagnostic-a58cb493.json)
instrumented the full a58cb493 workstation after a cold and warm run.
An auxiliary copy of the existing scenario retained its assertions and
recorded when the browser dispatched the click, when the selected bar
appeared in the DOM, and two animation callbacks. All 30 timestamps
and prices matched, with 37 buttons mounted throughout. The end-to-end
p95 **missed** the 250 ms target. Neither DOM updates nor animation
callbacks are a substitute for the measured user journey.

| Interval | Median ms | p95 ms | Maximum ms |
| --- | ---: | ---: | ---: |
| Playwright click and result checks | 216 | 1,106 | 1,232 |
| Playwright click alone | 137 | 998 | 1,127 |
| Browser click dispatch to matching DOM | 26.35 | 53.3 | 73.5 |
| Browser click dispatch to second animation callback | 38.35 | 64 | 95.3 |

The two longest clicks were at bars 10,900 and 63,700. The events
arrived late relative to the driver calls. These observations do not
isolate the cause or measure physical paint time. Keep the original
benchmark unchanged. Capture the same intervals and a browser trace
on the designated idle workstation if the full journey is still slow.

The combined build 3041ed58 also passed all 14 Chromium cases in
`entry-freeze.spec.ts` and `shell-header-fit.spec.ts`, including the original
390 px scroll-to-end assertion and a deep link to the last tab.

## Windows paper workloads

The following Windows jobs stopped at the time limit. The numbers below
count passing test lines before interruption. They are incomplete runs.

| PR | Job | Python | Passed before interruption |
| --- | --- | --- | ---: |
| [#1062](https://github.com/d4rkpr10r-Labs/krellbot/pull/1062) | [151395448563](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49212529920/job/151395448563) | 3.10 | 9,622 |
| [#1100](https://github.com/d4rkpr10r-Labs/krellbot/pull/1100) | [151395350304](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49212498257/job/151395350304) | 3.10 | 9,503 |
| [#1081](https://github.com/d4rkpr10r-Labs/krellbot/pull/1081) | [151395715034](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49212602973/job/151395715034) | 3.10 | 9,998 |
| [#1070](https://github.com/d4rkpr10r-Labs/krellbot/pull/1070) | [151395543188](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49212557848/job/151395543188) | 3.13 | 9,354 |

Repeatedly opening a workstation and saving unchanged paper state are
common in these workloads. The earlier correction on #1079 bounds the
SQLite signature read, avoids unnecessary directory creation and preserves
a private, byte-identical configuration only under the existing save lock.
The same three changes, tests and decisions now start at the two upstream
branches #1062 and #1100. Both roots passed 271 focused tests each and
both Ruff checks. No timeout, job, release control or baseline changed.

The replay updated 31 heads. Sixteen received the eight previously
reviewed files. Fifteen already had the correction and changed ancestry
only. The audit verified all four configuration variants, including
paper rule checks, Windows read coordination and the stop lock handoff.
The combined handoff already contained these changes along with its
separate database migration fix. Replaying the earlier work does not
change that local build or qualify a new measurement.

| Branch | Previous commit | Updated commit | Change |
| --- | --- | --- | --- |
| [#1062](https://github.com/d4rkpr10r-Labs/krellbot/pull/1062) | `6739d1a002ad` | `fc4f70766c4c` | File access and tests |
| [#1064](https://github.com/d4rkpr10r-Labs/krellbot/pull/1064) | `8657966da667` | `5f94d20e1077` | File access and tests |
| [#1070](https://github.com/d4rkpr10r-Labs/krellbot/pull/1070) | `f86bf4746887` | `8611b2bf9cee` | File access and tests |
| [#1073](https://github.com/d4rkpr10r-Labs/krellbot/pull/1073) | `f0228fc7b6f3` | `6daba4badf71` | File access and tests |
| [#1075](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075) | `a29e8fd68d77` | `cd3a0a7c0103` | File access and tests |
| [#1078](https://github.com/d4rkpr10r-Labs/krellbot/pull/1078) | `fdbffa1e46b2` | `0bc344caef03` | File access and tests |
| [#1079](https://github.com/d4rkpr10r-Labs/krellbot/pull/1079) | `d3943c02afda` | `ccab7b2618fb` | Ancestry only |
| [#1081](https://github.com/d4rkpr10r-Labs/krellbot/pull/1081) | `34d13aaa9a5e` | `1e0865ad8dcd` | File access and tests |
| [#1082](https://github.com/d4rkpr10r-Labs/krellbot/pull/1082) | `c15008df64a6` | `e0168563655e` | Ancestry only |
| [#1085](https://github.com/d4rkpr10r-Labs/krellbot/pull/1085) | `778bb6c0295f` | `d510aab93caa` | Ancestry only |
| [#1089](https://github.com/d4rkpr10r-Labs/krellbot/pull/1089) | `15cdc8a0e643` | `82b091dbf66d` | File access and tests |
| [#1091](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091) | `41311a284737` | `559d71cf6291` | Ancestry only |
| [#1095](https://github.com/d4rkpr10r-Labs/krellbot/pull/1095) | `cdbc103275fe` | `a19982657355` | File access and tests |
| [#1097](https://github.com/d4rkpr10r-Labs/krellbot/pull/1097) | `36e3d07d9a25` | `dcf01f40d2fb` | File access and tests |
| [#1099](https://github.com/d4rkpr10r-Labs/krellbot/pull/1099) | `661a99e75950` | `92d7793f9465` | Ancestry only |
| [#1100](https://github.com/d4rkpr10r-Labs/krellbot/pull/1100) | `ede3d23c3bf4` | `26eeb4c324fc` | File access and tests |
| [#1102](https://github.com/d4rkpr10r-Labs/krellbot/pull/1102) | `6c11c0229bc4` | `908dd29f92c5` | Ancestry only |
| [#1103](https://github.com/d4rkpr10r-Labs/krellbot/pull/1103) | `538b33b317d2` | `0be4136edd72` | File access and tests |
| [#1105](https://github.com/d4rkpr10r-Labs/krellbot/pull/1105) | `a2624e061e89` | `911ae7eddc3d` | File access and tests |
| [#1106](https://github.com/d4rkpr10r-Labs/krellbot/pull/1106) | `661c86a86e42` | `705d38a9fede` | File access and tests |
| [#1107](https://github.com/d4rkpr10r-Labs/krellbot/pull/1107) | `170cb04b5ce4` | `191b29c68e1d` | File access and tests |
| [#1108](https://github.com/d4rkpr10r-Labs/krellbot/pull/1108) | `cccf16948590` | `f1b04ca85374` | Ancestry only |
| [#1110](https://github.com/d4rkpr10r-Labs/krellbot/pull/1110) | `8edf7b87d1b9` | `814c5a8b29bd` | Ancestry only |
| [#1113](https://github.com/d4rkpr10r-Labs/krellbot/pull/1113) | `43ca0ea0f271` | `cb5b576f9c1f` | Ancestry only |
| [#1114](https://github.com/d4rkpr10r-Labs/krellbot/pull/1114) | `188cc21af266` | `2043fc975b3d` | Ancestry only |
| [#1116](https://github.com/d4rkpr10r-Labs/krellbot/pull/1116) | `b022f6e4a044` | `b6f1ba8ccb28` | File access and tests |
| [#1117](https://github.com/d4rkpr10r-Labs/krellbot/pull/1117) | `39ab2b01ca2a` | `356a6efd0200` | Ancestry only |
| [#1128](https://github.com/d4rkpr10r-Labs/krellbot/pull/1128) | `064d6230adea` | `47de4408d98b` | Ancestry only |
| [#1130](https://github.com/d4rkpr10r-Labs/krellbot/pull/1130) | `8eb825c0f3ea` | `fcbf82e912f2` | Ancestry only |
| [#1132](https://github.com/d4rkpr10r-Labs/krellbot/pull/1132) | `217b4ab8d1d9` | `d88857425385` | Ancestry only |
| [#1133](https://github.com/d4rkpr10r-Labs/krellbot/pull/1133) | `d15d26ee3d82` | `eb334f0b5fe5` | Ancestry only |

## Trace selections in Chromium

The [3041ed58 recording](trace-3041ed58.json) links a synchronous layout
read to a specific selection handler. The 30 selections followed a cold
and warm 100,000-bar run. All 30 clicks caused style or layout work
inside that handler. At bar 53,800 the trace shows 221 ms of style work
and 66 ms of layout. The top frame points at the trace list reading
the scroll offset just after the new bar details appeared. Across all
selections the total p95 was 657 ms. The two slowest full journeys also
spent time locating the button and sending pointer events.
The driver accepted all 30 targets on the first attempt.

[#1112](https://github.com/d4rkpr10r-Labs/krellbot/pull/1112) at [246fa214](https://github.com/d4rkpr10r-Labs/krellbot/blob/246fa21424abe0a0e3ec54c4be28b2b9eab638e2/docs/adr/1155-visible-trace-selection.md)
checks whether a row is fully visible before selection. The view can
still scroll for clipped rows, charts and keyboard navigation. A regression
recorded six post-selection reads across three visible rows before the
change and zero afterward. All 54 focused tests passed. On the combined
build 413 related unit tests and 2 visual and restart browser
tests passed. The suites overlap.

The [7db45844 recording](trace-7db45844.json) used the same Playwright
script and Chromium tracing settings. The trace counted 30 of 30 clicks
with synchronous style or layout work from an application frame between
click capture and the end of the event. Here the top frame reads the offset
**before** selection. Each probe recorded one style update and one layout
in both versions. Summing those two intervals per click gave p95 times of
55.118 ms on 3041ed58 and 9.314 ms on 7db45844. Rendering can still occur
after the click. For example, the 27,400 selection in the newer session
included a 319 ms pre-paint task. The 7,600 selection included 221 ms of
document painting before dispatch. These costs vary by sample.
Both recordings matched the 30 selected timestamps, closes, 37 mounted
buttons and all four simulation hashes. The newer diagnostic **missed**
the 250 ms threshold. The fixed-host requirement remains open.

| 7db45844 interval | Median ms | p95 ms | Maximum ms |
| --- | ---: | ---: | ---: |
| Click and result checks | 341.0 | 835 | 963 |
| Playwright click | 204.0 | 735 | 756 |
| Dispatch to matching DOM | 5.6 | 23.3 | 35.3 |
| Dispatch to second animation callback | 41.1 | 120.7 | 443.1 |

The timing includes the existing checks for the selected state, detail
visibility, timestamp and formatted close. A capture listener and a DOM
observer record the browser intervals. The second animation callback is
not a paint measurement. The additional developer tracing and shared
machine can both affect timing. No speedup is inferred from these runs.
Keep all timing populations separate for fixed-host verification.

## Tour layout during research

At desktop widths a setup tour rule checked every descendant of the
document body. Inserting a row could make Chromium recalculate the entire
page, even when the tour was closed. The tour always opens in a portal
directly under the body. [#1112](https://github.com/d4rkpr10r-Labs/krellbot/pull/1112) now tests that relationship
in [61c5aef6](https://github.com/d4rkpr10r-Labs/krellbot/blob/61c5aef60eae94c69991f70c096da8256d0e05af/docs/adr/1155-visible-trace-selection.md).
The new test first reproduced a 384 px reservation for an unrelated nested
element. All 15 Chromium cases then passed on the branch, including the
actual tour on desktop and mobile. The combined 2bfc903e build passed
the same 15 and two research cases for charts and restart.

[Chromium style counts](layout-counts.json) distinguish two experiments.

* Five synthetic selections in a chart with 100,000 bars triggered 14
  invalidations of the entire body with the original style and zero
  with the new selector. The largest recalculation covered 1,003 and
  39 elements respectively. This probe changed only the selector.
* During 30 selections in the full workstation, Chromium recorded 90
  style updates affecting at least 900 elements on 7db45844 and zero
  on 2bfc903e. The largest update went from 1,178 to 39 elements.
  A count is the number of elements in one style pass, so later passes
  may count the same element again.

The [full diagnostic](trace-2bfc903e.json) retained every timing,
selected timestamp and close. All 30 selections matched with 37 buttons
mounted, and all four simulation hashes matched the earlier comparisons.
The complete p95 still **missed** the 250 ms target. These measurements
use additional tracing on a shared machine. The desktop layout changes
remove a source of work. They do not establish a fixed-machine speedup.

| 2bfc903e interval | Median ms | p95 ms | Maximum ms |
| --- | ---: | ---: | ---: |
| Click and result checks | 376.0 | 756 | 1228 |
| Playwright click | 198.5 | 636 | 859 |
| Dispatch to matching DOM | 5.45 | 23.9 | 159.9 |
| Dispatch to second animation callback | 29.7 | 115.7 | 262.8 |

## Fresh ledger reads during paper ticks

The 35-minute Windows 3.10 jobs reached the limit on
[#1075](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49217831378/job/151412440493) after 9,086
passing tests and [#1116](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49217815838/job/151412245539)
after 9,471. Neither count represents a finished run. On each branch
three of five first-open tests exposed separate schema and version
commits, rollback and writer acquisition issues. Both rebased branches
now carry the transactional initialization from #1083. All 276 focused
tests passed on each after that change.

[ADR 1156](https://github.com/d4rkpr10r-Labs/krellbot/blob/ed602f24f9bafd960470c3da08ca065a85d540b0/docs/adr/1156-paper-tick-ledger-reads.md)
describes an additional paper-only change. The tick uses its preflight
connection for new queries on an unchanged store. Writes remain independent.
An initial local implementation let a raw file close release a different
connection’s POSIX lock. A subprocess now verifies both the database and
WAL locks through borrowed reads, fallback and teardown. The revised
POSIX reader asks SQLite to inspect the file header. This test covers
the new readers. Ordinary writers retain their earlier header handling.

| Controlled fixture | Full opens before → after | Added POSIX probes | All POSIX opens after | Ledger reads | Commits |
| --- | ---: | ---: | ---: | ---: | ---: |
| ETH, 24 ticks | 102 → 39 | 95 | 134 | 106 | 12 |
| Invariants, seed 0, 108 ticks | 450 → 147 | 431 | 578 | 461 | 36 |

These fixed-clock Linux probes isolate the reader against `cd3a0a7c`.
All four groups of hashes matched for ledger rows, wallets, journals
and model records. Read and commit counts were unchanged. Total connections
rose on POSIX. Selecting the Windows header path on Linux produced 39 and
147 connections. These results do not establish native Windows latency.

The final checks passed 488 cases on #1075, 501 on #1116 and 501 in
`fb7c2eb5`. The #1116 run included the unchanged spot tick test from
#1075 as an additional case. The combined checkout already contained
the migration. The timing populations above belong to earlier trees.

| PR | Previous | Updated | Current checks |
| --- | --- | --- | --- |
| [#1075](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075) | `cd3a0a7c0103` | `ed602f24f9ba` | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075/checks) |
| [#1079](https://github.com/d4rkpr10r-Labs/krellbot/pull/1079) | `ccab7b2618fb` | `e79948884edb` | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1079/checks) |
| [#1082](https://github.com/d4rkpr10r-Labs/krellbot/pull/1082) | `e0168563655e` | `160310fed299` | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1082/checks) |
| [#1085](https://github.com/d4rkpr10r-Labs/krellbot/pull/1085) | `d510aab93caa` | `171a5720e47b` | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1085/checks) |
| [#1091](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091) | `559d71cf6291` | `44d4117d8eff` | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091/checks) |
| [#1116](https://github.com/d4rkpr10r-Labs/krellbot/pull/1116) | `b6f1ba8ccb28` | `ee4af22052c7` | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1116/checks) |
| [#1117](https://github.com/d4rkpr10r-Labs/krellbot/pull/1117) | `356a6efd0200` | `478378540ce0` | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1117/checks) |

## Workstation and evidence checks through 1145

[The first 28 additions](review-round.md) remain in flight.
The 73b140ea [handoff](#current-workstation-handoff) layers these twelve
corrections on `fb7c2eb5`. The integration covers 69 paths.
The review pages and reports live on the reporting branch. They are
separate from the local product snapshot.

| PR | Tested branch | What changed | Local evidence |
| --- | --- | --- | --- |
| [#1134](https://github.com/d4rkpr10r-Labs/krellbot/pull/1134) | [5d8db27b](https://github.com/d4rkpr10r-Labs/krellbot/commit/5d8db27b1daadd20a800e60f9673ccc2bc0ba573) | Retain valid maker exits when a stream falls back to REST | 165 checks including legacy close-only cases |
| [#1135](https://github.com/d4rkpr10r-Labs/krellbot/pull/1135) | [669ec8db](https://github.com/d4rkpr10r-Labs/krellbot/commit/669ec8dbc1b09a3b14801e4c581541fb0140987e) | Validate the decision and next book before a BTC comparison | 212 cases including two false fills reproduced |
| [#1136](https://github.com/d4rkpr10r-Labs/krellbot/pull/1136) | [31256340](https://github.com/d4rkpr10r-Labs/krellbot/commit/312563400e65dfd141dc85fdc7bd2e8b75f0a441) | Score independent sweep trials concurrently and record in order | 173 tests, 27 serial and parallel trial rows matched |
| [#1137](https://github.com/d4rkpr10r-Labs/krellbot/pull/1137) | [b3258bc0](https://github.com/d4rkpr10r-Labs/krellbot/commit/b3258bc0c04d2e3ebf68fa8a116c04193bca2fcf) | Isolate grid, basket and margin arithmetic from caller rounding | 6 failures reproduced, then 102 cases passed |
| [#1138](https://github.com/d4rkpr10r-Labs/krellbot/pull/1138) | [ac60328c](https://github.com/d4rkpr10r-Labs/krellbot/commit/ac60328cfb6b30a84b5886b7b625e3af6a39bb77) | Age Discovery terms and match Polymarket IDs in search previews | 83 Python and 39 UI checks including clock rollback |
| [#1139](https://github.com/d4rkpr10r-Labs/krellbot/pull/1139) | [85115d19](https://github.com/d4rkpr10r-Labs/krellbot/commit/85115d196a408add1425b8e3cc6e2c4a78961885) | Label unverified paper evidence in comparison details | 1,071 UI tests including unreadable ticks and null rows |
| [#1140](https://github.com/d4rkpr10r-Labs/krellbot/pull/1140) | [32287026](https://github.com/d4rkpr10r-Labs/krellbot/commit/32287026475a46f7cf34fe550ea6eae8c603b695) | Validate quote clocks on both sides of a paired simulation | 12 failures reproduced, then 204 checks passed |
| [#1141](https://github.com/d4rkpr10r-Labs/krellbot/pull/1141) | [42d1eb9f](https://github.com/d4rkpr10r-Labs/krellbot/commit/42d1eb9f7b1c9f4349bf5c06c938ad60a18b6dea) | Check both venue clocks and native currencies before replay | 42 new cases, 416 checks across 27 suites |
| [#1142](https://github.com/d4rkpr10r-Labs/krellbot/pull/1142) | [31299c2e](https://github.com/d4rkpr10r-Labs/krellbot/commit/31299c2ee01b1280363b5476b3e256440aad0e1f) | Use the same arithmetic to record and recheck an experiment | 7 failures then 118 passing, reference hashes matched |
| [#1143](https://github.com/d4rkpr10r-Labs/krellbot/pull/1143) | [abdf24dc](https://github.com/d4rkpr10r-Labs/krellbot/commit/abdf24dc5262a2b1312ebb87e19cdfcc19f442cb) | Check stored trades and trace before computing seeded statistics | 805 Python and 14 UI checks including altered inputs |
| [#1144](https://github.com/d4rkpr10r-Labs/krellbot/pull/1144) | [6289ba6f](https://github.com/d4rkpr10r-Labs/krellbot/commit/6289ba6fb124021e328bee1a61c8e352d07b9946) | Use eligible books for Discovery and wallet-copy studies | 121 tests and 48 combined cases across both data paths |
| [#1145](https://github.com/d4rkpr10r-Labs/krellbot/pull/1145) | [04761c85](https://github.com/d4rkpr10r-Labs/krellbot/commit/04761c8590fa2ecc43287becb7bb076ffceb5617) | Check market terms and book times before a paper reservation | 18 failing cases reproduced, then 506 tests passed |

The [patch manifest](patches-73b140ea.json) records the input base,
tested head, resulting Git tree and files of each correction. #1141 and
#1144 each include a second Git parent. The manifest starts those changes
after the prerequisite was combined because the local product already
included that prerequisite. No workflows, required checks, baseline
files, signing, release policy or live qualification changed.

* Two independent worker modes agreed on all 27 grid trials and three
  hashes. Cancelling at teardown and losing a worker at startup both
  prevented publication. The final worker correction and the independent
  statistics change passed 111 combined checks on `f0855b6a`.
* Editing a saved trade without changing its recorded identity changed
  reported losses. #1143 verifies original trades and traces before sampling.
  Older jobs remain readable. A missing independent commitment makes the
  statistic unavailable. The check detects inconsistent files. A local
  writer replacing every file could replace the commitment as well.
  The additional digest took about 0.79 seconds on a synthetic 100,000-row
  repeated trace. That estimate is separate from the workstation workload.
* A synthetic Polymarket NO pricing test used a Kalshi USD payoff. #1145
  keeps that input as an explicit rejection and runs the original native
  price, fee, balance and ownership assertions with pUSD. A changed
  opening time also invalidates a pending decision based on earlier reads.

### Navigation on 73b140ea

The unchanged `python -m bench.navigation` run on `73b140ea`
**passed** on shared Linux. [All 30 observations](navigation-73b140ea.json) matched the pinned
timestamps and closes, with 37 mounted bars and a **100 ms p95** against
the strict 250 ms limit. The ordered event, final ledger, receipt and fill
hashes matched the reference. The measurement includes the new statistics
commitment. One cold and one warm result took 17,600 and 23,597 ms to open.
Those single observations cannot establish the two 30-run medians.
The earlier 756 ms traced run used a different revision and instrumentation.
Both records remain available. Do not compute a speedup between them.

## Discovery timing and Windows file checks

[Patch manifest](patches-331dbe9d.json) · `331dbe9d3a4388fe2022f7a8f3438b1abb8ba1a3` · local application tree `07cb87bcce45826bb0d16f7cd82ca1d8183697dd`

### Discovery expiry

The 73b140ea rehearsal passed 335 original Python checks and seven original
Chromium checks. Its wider selection passed 2,806 Python and 76 Chromium
checks. The independent UI run passed 777 cases and **failed one**.
The existing ten-second Discovery test could still select an expired trial.

[#1138](https://github.com/d4rkpr10r-Labs/krellbot/pull/1138) now starts the clock at request dispatch and
installs the timer before paint. A slow response can use the whole window.
Three delayed response and mounting cases failed before the fix. The
corrected UI passed 781 tests across all 143 original files plus the new
delay spec. The original tests retained their Git blob hashes. Both
dependent PRs inherited the same fix.

### Paper directory checks

[Windows 3.10 on #1075](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49225199824/job/151435808135)
timed out after 10,067 passed tests. [Windows 3.13 on #1134](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49226310841/job/151439585874)
reached the same 35-minute cap after 9,873 passes. We kept the original
commands and limits. ADRs 1170 and 1171 cover these changes.

* A fresh Windows directory listing can supply six ordinary sibling
  checks. It examines at most 64 entries. An inconclusive result falls
  back to the full check. The simulated 108-tick case removed 1,308
  direct lookups with 219 scans. This was a Linux call-count probe.
* Two local invariant seeds ran 216 paper ticks. Creation attempts at
  five sites dropped from 1,091 to four. Journal, wallet, daily loss,
  observed mark and fill model hashes stayed identical. Every original
  replacement, lock open and SQLite operation remained.
* The parent-directory change passed 1,254 tests. Both changes together
  passed 220 focused tests including seeded invariants. These are separate
  selections. No shared kill command, gate or permission rule changed.
* GitHub initially kept the old pull request revision on #1082 despite
  the updated branch. The checked 360 cash example made the effect of a
  cancelled bid explicit. The five balance cases passed. GitHub registered
  the new revision and the three descendants received it in order.

| PR | Before | Current change | Hosted evidence |
| --- | --- | --- | --- |
| [#1075](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075) | `ed602f24` | [dd856027](https://github.com/d4rkpr10r-Labs/krellbot/compare/ed602f24f9bafd960470c3da08ca065a85d540b0..dd856027346c925e3bfc0f805b9888ba5a8c4d33) | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075/checks) |
| [#1079](https://github.com/d4rkpr10r-Labs/krellbot/pull/1079) | `e7994888` | [688ab727](https://github.com/d4rkpr10r-Labs/krellbot/compare/e79948884edb7673105d9ad4b83eb6c2507bc303..688ab72719477fa5a3e38239744c96593d8da74f) | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1079/checks) |
| [#1082](https://github.com/d4rkpr10r-Labs/krellbot/pull/1082) | `160310fe` | [f75ae319](https://github.com/d4rkpr10r-Labs/krellbot/compare/160310fed2996c1a6f0712831a48d2bfcec99188..f75ae319a912aa8b77b20aa514a2b0b0be0e3d4b) | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1082/checks) |
| [#1085](https://github.com/d4rkpr10r-Labs/krellbot/pull/1085) | `171a5720` | [cf23d59f](https://github.com/d4rkpr10r-Labs/krellbot/compare/171a5720e47b2fd53547562d992e0212bfe49337..cf23d59f350e658093f5cf002d408e58514fb9eb) | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1085/checks) |
| [#1091](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091) | `44d4117d` | [f348c41d](https://github.com/d4rkpr10r-Labs/krellbot/compare/44d4117d8eff13852e9429fedf1126dc4d55635e..f348c41d7354b264bb664502d135ed57d3d3b7c7) | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091/checks) |
| [#1134](https://github.com/d4rkpr10r-Labs/krellbot/pull/1134) | `5d8db27b` | [afd2cc54](https://github.com/d4rkpr10r-Labs/krellbot/compare/5d8db27b1daadd20a800e60f9673ccc2bc0ba573..afd2cc54ee0d76bb5f1c3d2d392c8fb651667a68) | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1134/checks) |
| [#1138](https://github.com/d4rkpr10r-Labs/krellbot/pull/1138) | `ac60328c` | [bb27679a](https://github.com/d4rkpr10r-Labs/krellbot/compare/ac60328cfb6b30a84b5886b7b625e3af6a39bb77..bb27679ac76b18fdafa9649c74b14dbf69aa1843) | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1138/checks) |
| [#1142](https://github.com/d4rkpr10r-Labs/krellbot/pull/1142) | `31299c2e` | [2fbd925f](https://github.com/d4rkpr10r-Labs/krellbot/compare/31299c2ee01b1280363b5476b3e256440aad0e1f..2fbd925ff716316f62a2881e908cdfbc61697fd3) | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1142/checks) |
| [#1144](https://github.com/d4rkpr10r-Labs/krellbot/pull/1144) | `6289ba6f` | [b3b992e7](https://github.com/d4rkpr10r-Labs/krellbot/compare/6289ba6fb124021e328bee1a61c8e352d07b9946..b3b992e7db1db30c13c7ca63fc5a1dfb3c9575f7) | [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1144/checks) |

### Navigation on 331dbe9d

The unchanged 100,000-row [navigation check](navigation-331dbe9d.json)
**failed** at 539 ms p95. Two of 30 observations took 539 and 543 ms.
All matched their timestamp and close, mounted 37 bars and retained the
four reference hashes. One cold and one warm opening took 38,932 and
43,057 ms. These single observations on a shared machine cannot establish
fixed-host speed or isolate the cause of the two long selections.


## Recording, account and inspection corrections

**Local rehearsal** · `e8dd7090a9dbd2be612f4d7a9c2befa5bf0146a3` · tree `75d6c2709dc4b0ee07447ae76ac8b187499b0cb6`

[All 36 PRs from this round](review-round.md) · [Input commits and output trees](patches-e8dd7090.json)

These deltas apply to 331dbe9d. The #1082 balance example changes
documentation only. Each product row has a stand-alone branch and a
one-page batch digest with current CI links.

| PR | Tested revision | Correction | Branch evidence |
| --- | --- | --- | --- |
| [#1146](https://github.com/d4rkpr10r-Labs/krellbot/pull/1146) | [c5467c69](https://github.com/d4rkpr10r-Labs/krellbot/commit/c5467c69c69e939ba475d65f396d318637e0b37b) | Validate recording identity before counting watch coverage | 21 failures reproduced, 237 tests passed |
| [#1147](https://github.com/d4rkpr10r-Labs/krellbot/pull/1147) | [fd57f5e0](https://github.com/d4rkpr10r-Labs/krellbot/commit/fd57f5e036f0a33baee48420d083d4422bca81ed) | Withhold paper payouts if final evidence uses the wrong unit | 11 failures reproduced, 572 tests passed |
| [#1148](https://github.com/d4rkpr10r-Labs/krellbot/pull/1148) | [25c871ee](https://github.com/d4rkpr10r-Labs/krellbot/commit/25c871ee447be1dee30fa0ac483f627f8761c3ab) | Explain entry locks and preserve checked draft fields | 10 failures reproduced, 76 UI tests and typecheck |
| [#1149](https://github.com/d4rkpr10r-Labs/krellbot/pull/1149) | [cb08b816](https://github.com/d4rkpr10r-Labs/krellbot/commit/cb08b81601c0fb27964a347ff32aef4adc6bfd00) | Keep three verified refusal codes in detached experiments | 4 refusals reproduced, 118 tests passed |
| [#1150](https://github.com/d4rkpr10r-Labs/krellbot/pull/1150) | [9023f1cc](https://github.com/d4rkpr10r-Labs/krellbot/commit/9023f1cca5ec9daa13bdcae29dd9a105e585c845) | Pin depth and queue arithmetic and reuse book labels | 5 failures then 45 passes, 3 digest pairs matched |
| [#1151](https://github.com/d4rkpr10r-Labs/krellbot/pull/1151) | [e8045560](https://github.com/d4rkpr10r-Labs/krellbot/commit/e8045560e180261e09b76aa1a70bae0fb10c60a0) | Invalidate held bids outside current trading hours | 81 branch checks, 146 integrated with settlement. See mark failures below. |
| [#1152](https://github.com/d4rkpr10r-Labs/krellbot/pull/1152) | [75ffa626](https://github.com/d4rkpr10r-Labs/krellbot/commit/75ffa62671f03241432996407fcfd6d40ffc9ac8) | Reuse trace details and show the selected batch market | 65 UI cases including 100k keyboard and zoom. See navigation miss below. |
| [#1153](https://github.com/d4rkpr10r-Labs/krellbot/pull/1153) | [05cd366b](https://github.com/d4rkpr10r-Labs/krellbot/commit/05cd366b41893483dd1ad5a49f8d6f4ffeabc826) | Distinguish a next-open order from a recorded fill | 513 UI tests with 40 decision cases and keyboard |

The first five product patches passed 96 combined checks covering both
missing and mismatched observations, settlement recovery, private draft
text, clock boundaries and recorded depth. Review these interactions when
rebasing the individual branches.

* Keep #1146's envelope check at the start of the shared recording reader.
  The capture path accepts one frame. Preserve preview and replay minima,
  the enlarged frame limit, lazy frame reader, digest and trading-hour
  checks from the event evidence work. A valid historical observation
  can still be ineligible for trading.
* A finalized contract in the wrong venue unit cannot pay or reverse cash.
  A newer valid final can recover exactly once. Separately, a stale or
  invalid bid cannot keep a held position priced outside trading hours.
  Do not invent a sale, suppress a valid settlement or reuse an old cutoff.
* Preserve the entry protection check before the entry decision. The
  scheduled next-open note and receipt status refer to different evidence.
  The original research suite had 498 passes and a 5,793 ms keyboard
  timeout with a 5,000 ms limit. #1153 carries the two existing P-04b
  focus and geometry commits. [Both stable patch IDs](v05b-inherited.json)
  matched the originals already in #1112. The integration applied #1153
  only through 05cd366b, retaining the newer trace and its tests once.
  The table names the last unique commit. Review the whole PR at 56ddba9c.
* All three replay refusal reasons are closed enumeration entries. The
  recipient still needs the exact local inputs. Depth arithmetic preserves
  the pinned default receipt and sensitivity hashes for a fill, an unfilled
  limit and a partial FIFO order.

### Navigation on e8dd7090

The unmodified [100,000-row navigation run](navigation-e8dd7090.json)
failed at **865 ms p95** on shared Linux. All 30 selections matched the
expected close and timestamp with 37 mounted bars. Ordered events, final
ledger, receipts and fills retained their reference digests. The cold and warm single
observations took 19,926 and 33,214 ms. The failure remains recorded.

A separate [instrumented trace](trace-e8dd7090.json) measured 8.6 ms p95
from click capture to the matching detail in the DOM. The same diagnostic
measured 155 ms p95 from the driver requesting the click to finishing the
checks. All 30 handlers forced a style or layout read. A separate
[static control](static-e8dd7090.json) used the same target labels,
37 buttons and driver checks with no application code. It measured 841 ms
p95. The archive contains the source under diagnostics/README.md. These
measurements have different start and end points or run conditions.
They cannot be subtracted, replace the failed test or establish how much
delay the app caused.


## Mark compatibility and trace work

[Patch manifest](patches-ab2b099e.json) · `ab2b099eebe4c7dfcc98a10a256dd7356eba1aa5` · tree `331c81c3b2468e4301ae2a2bca24d923dd57cf00`

| PR | Tested change | Evidence |
| --- | --- | --- |
| [#1152](https://github.com/d4rkpr10r-Labs/krellbot/pull/1152) | [75ffa626 → ebcf8c9b](https://github.com/d4rkpr10r-Labs/krellbot/compare/75ffa62671f03241432996407fcfd6d40ffc9ac8..ebcf8c9b3a0bc753177725b346a9f9252a74183c) | 98 UI and two Chromium checks, build and lint · [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1152/checks) |
| [#1151](https://github.com/d4rkpr10r-Labs/krellbot/pull/1151) | [e8045560 → fab6eb75](https://github.com/d4rkpr10r-Labs/krellbot/compare/e8045560e180261e09b76aa1a70bae0fb10c60a0..fab6eb752e5dc5947adb9740fab00113abed2f8d) | 99 branch and 139 combined checks, both rotations match · [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1151/checks) |

### Holding marks

[Ubuntu on #1151](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49233629815/job/151463164906)
caught three evidence failures on two Ubuntu and two macOS jobs.
The local e8dd7090 Python run had those three failures and 2,912 passes.
The push superseded both Windows jobs before they finished. The earlier implementation added trading
hours to the mark JSON. The ten-market and rotation checks hash those
records, so even a valid quote with unchanged cash failed the comparison.
The corrected writer keeps the existing record format and stores its
clock information separately. Missing or mismatched evidence withholds
valuation. The decision to admit new paper orders waits for the mark writer
when the policy covers a held event position. Status reads stay read-only.
All 99 branch and 139 combined cases passed. Both ten-market rotations
reproduced the original mark digests. No reference, gate or comparison
test changed.

When integrating, retain the candidate position projection before taking
the observation lock. Sample the admission clock inside it. This preserves
the forward paper loss check and prevents an incomplete publication from
causing a false stop.

### Trace inspection

#1152 derives exact and displayed stop text from one decision. The
nine synthetic post-load selections read 438 timestamps instead of 675.
A trace button displays a left border. Chromium recorded another three
border-color transitions at invisible edges. The revised style keeps
the visible transition, timing, focus and reduced-motion behavior.
The 30-click diagnostic on e8dd7090 recorded 186 invisible transitions.
In two successive local selections of UI tests, the original End/Home
case took 6,659 ms and 5,316 ms against its unchanged 5,000 ms limit.
The other 72 and 76 checks respectively passed. The first correction
removed three redundant reads and one write when moving between visible
rows. It also avoids refocusing the active button and reads back the real
offset after a jump.

A separate 200-bar diagnostic saw two initial setup commits and nine
renders of the same history form. The second correction avoids replacing
an already empty market list and isolates the history form. Revision,
market index, venue and result changes still work. The combined test
ran all 98 cases in 17 files including the original keyboard test, then
both Chromium transition checks. TypeScript, lint and build passed.
These operation counts do not establish a latency improvement.

The unchanged [navigation benchmark](navigation-ab2b099e.json)
failed at **741 ms p95** against the strict 250 ms limit. The cold and
warm single observations took 30,322 and 42,182 ms. Neither is a median
over 30 trials. All 30 expected timestamps and closes matched
with 37 mounted bars. The four simulation hashes matched the reference.
The earlier [539 ms](navigation-331dbe9d.json) and
[865 ms](navigation-e8dd7090.json) misses remain recorded. A shared Linux
host cannot establish the fixed-host result. Measure both 30-run populations
and navigation on Joe's machine before signing off speed.


## Recorded book choices

[Patch manifest](patches-f3ad0bdc.json) · `f3ad0bdcfd6ac049299ccacdf2e2a4e41900d345` · tree `6e91b1b188274f97e2c408a37590f8207d590562`

On ab2b099e, 2,925 Python cases and all 78 Chromium cases passed. The
wider UI selection had 827 passes and one failure. An existing
test that enters a partial order and checks for a stale fill after a
quantity edit took 5,203 ms against its 5,000 ms limit.

[The #1150 correction](https://github.com/d4rkpr10r-Labs/krellbot/compare/9023f1cca5ec9daa13bdcae29dd9a105e585c845..8a18c49215c3c9245ebbf5051aa3fa24af6d955a)
keeps the snapshot choices and the pinned opening time stable across
order edits. A new observation list or local year refreshes the labels.
A missing book stays unavailable and an edit still clears the result.
The test, its timeout and the receipt rules are unchanged.

The 741 ms miss belongs to ab2b099e. There is no new navigation
measurement for a change to this separate paper order form. Both
median targets and navigation remain open on the fixed host.


## Editor and batch setup

[Patch manifest](patches-45e0c930.json) · `45e0c930837e1a0a5b22ea90af2820054cc5dadb` · tree `4dda954eca049d7c1f0503487799f659093a6013`

| PR | Delta from f3ad0bdc | Evidence |
| --- | --- | --- |
| [#1152](https://github.com/d4rkpr10r-Labs/krellbot/pull/1152) | [ebcf8c9b → 2bb384ed](https://github.com/d4rkpr10r-Labs/krellbot/compare/ebcf8c9b3a0bc753177725b346a9f9252a74183c..2bb384ed8cca396f38a59b856a6ec19443f97f5f) | 98 UI, two Chromium and 18 batch cases, build and lint · [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1152/checks) |
| [#1148](https://github.com/d4rkpr10r-Labs/krellbot/pull/1148) | [25c871ee → ce73421a](https://github.com/d4rkpr10r-Labs/krellbot/compare/25c871ee447be1dee30fa0ac483f627f8761c3ab..ce73421a8818198b5e1269353de17f633e79fb31) | 76 protection checks and 169 editor cases, typecheck · [CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1148/checks) |

The first setup change on #1152 reduced date formatting calls from 22 to
six during a three-window exercise. Editing another input stopped reading
18 metrics from an unchanged result. The existing batch setup test still
timed out at 5,635 ms on the intermediate combined revision f3f1134e
after 5,902 ms on f3ad0bdc. The other 65 checks on f3f1134e passed.

Two new Profiler tests then caught a separate issue. Choosing Coinbase
ETH-USD could show Kraken SUIUSD for one commit. A manual BTC-USD pair
could appear under the newly loaded pack. The current revision applies
new defaults before those controls commit. It preserves manual changes
while the market stays the same and leaves added windows untouched.

#1148 builds the checked editor document and its readable form from the
same bytes. Three exercises that previously parsed their input six, three
and three times now read it once per draft construction. Invalid input
cannot reuse a previous pack. Save receives a private copy. The editor
branch passed 169 cases in 20 files. These operation counts do not
establish the cause of a timeout.

### Supplementary Python checks

The remaining 478 Python files on f3ad0bdc collected 8,702 cases. The run
had **8,698 passes, two Windows-only cases and two setup errors**. The
existing installer tests requested the public Linux wrapper. The local
proxy returned HTTP 403. No alternate wrapper was substituted. The test
file is identical to the one in the [Ubuntu run for #1150](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49240865522/job/151486781228)
and the [Ubuntu run for #1152 at ebcf8c9b](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49237426436/job/151475549148).
Both ran and passed the fetched-wrapper and served-index tests.
The two original platform conditions on Linux apply to archive permissions
and the missing-home diagnostic. Both cases passed on [Windows](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49240865522/job/151486781222).
These jobs do not turn the local run into a pass. The navigation miss on
ab2b099e also stands. No timing run was repeated for these form changes.

## Combined verification through 1153

The integrated `f3ad0bdc` checkout passed the original Appendix E
selection. The [wider selection](workstation-suites-f3ad0bdc.json) records the tested revision
for each suite. The Python run used its predecessor ab2b099e. The
complete Python source and test trees match byte for byte. All UI tests
in this selection ran on f3ad0bdc. The wider set retains the earlier
selection and includes every changed Python test module, Vitest file
and Chromium specification compared with main. The two
selections overlap.

| Selection | Python | UI unit tests | Chromium |
| --- | ---: | ---: | ---: |
| Original Appendix E | 335 | — | 7 |
| Wider product checks | 2,925 in 255 files | 832 in 151 files | 78 in 43 files |

Each suite ran in a separate local home with live access disabled.
The browser checks used one worker. No failures or skipped cases were
reported. The [navigation miss](navigation-ab2b099e.json) remains
recorded on ab2b099e. None of these automated checks counts as a participant.

## Additional workstation checks

The [selections and outcomes](additional-suites-f3ad0bdc.json) cover the files outside the wider
selection above. The additional run on f3ad0bdc **did not pass**. The
[Python results](#supplementary-python-checks) include two network errors.

| Suite | Result on f3ad0bdc |
| --- | --- |
| Vitest, 553 files | 5,138 passed and 3 failed |
| Chromium, 53 files | 149 passed and three demo captures were inactive |
| Separate opt-in captures | Two passed and produced 14 desktop and phone frames |

The third capture describes the retired hotspot coach. Its unconditional
skip is unchanged from main. No new exclusions or retries were configured.

| UI check | First failure | Follow-up |
| --- | --- | --- |
| Batch fixed windows | 5,902 ms, test timed out | Also timed out on f3f1134e. #1152 removed repeated work and fixed a stale market selection. |
| Editor late Save after import | At 1,469 ms the raw field still showed the parent when the import wait expired, before the Save promise was rejected. | #1148 reduced duplicate parsing and isolated the Save request. |
| Krell mode choice | 5,259 ms, test timed out | The test uses mocked requests. Neither highlighting nor added tool labels runs in this case. No mode behavior changed. |

The original three files passed in both individual frontend jobs.
The [#1148 job at ce73421a](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49249016080/job/151514070898)
passed 5,604 tests in 626 files. The [#1152 job at 2bb384ed](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49250061840/job/151517782275)
passed 5,422 tests in 595 files. Their base branches differ. Neither
job exercises the entire combined checkout.

Eight later host samples showed 36–48% CPU steal while workloads overlapped.
That observation cannot establish why a given check failed.

On 45e0c930 after the editor and market corrections, type checking, lint
and production build passed. A single focused run with one worker and no
other local suite running passed 76 checks in 12 files. It included
all three original cases unchanged, plus the new regressions. The manifest
records the command. This verifies the selected cases on the corrected
revision. It cannot establish the cause of every earlier failure or
certify the full combined suite or the fixed-machine timing gate.

## Risk stack before landing on 16 December

On [#1030](https://github.com/d4rkpr10r-Labs/krellbot/pull/1030) at
`e243d123139c679b3ca853b793aaf46d92851f2e`, the second parent remained
`de8c8a2d1d9bd2dc6fdbef5d11efcc24a332ece8`. Two threads entered the
same service on the protected CSV, synchronized before nominal scoring.
Fee and slippage inputs were 40 and 10 basis points in one request and
12 and 25 in the other. The reuse objects were distinct. Each full result
equaled its serial control, costs differed, and both contexts cleared.
The separate changed-input test retained the nominal result, withheld both
cost estimates and evaluated the shortened tape again. Repeat after landing.
These three local checks provide no speed measurement.

On [#1043](https://github.com/d4rkpr10r-Labs/krellbot/pull/1043) at
`5badab6329d6be97b13daa13a62c27386d048274`, a separate Linux process
loaded the isolated paper config while an authenticated stop ran. The
reader saw 102 armed observations before seeing disarm. A new process
also read disarmed and the journal recorded one disarm receipt. The probe
and six snapshot cases passed. Windows file sharing semantics still need
the installed preview with active status reads.
