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
