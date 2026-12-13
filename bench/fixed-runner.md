# Measuring an integrated candidate on one fixed workstation

Use a dedicated self-hosted machine with the repository, both revisions,
Python 3.13, uv, Node 24 and the pinned Playwright Chromium available.
Use a trusted clean integration revision containing all the harnesses
below. A single stacked PR may carry only part of the set. Record the
candidate SHA. Keep power, CPU limits, memory, browser and concurrency
unchanged. Stop unrelated jobs. Run serially from Bash 4 or newer, with no credentials,
live home, or production account. All market inputs here are synthetic.

## Prepare detached checkouts and an evidence directory

From the integrated checkout, use the original application at 19cf7ca
as control. Copy only measurement code into its worktree. Prepare frozen
dependencies before the timed commands. Keep the original application,
candidate and the evidence directory separate.

```bash
set -eu
unset PYTHONPATH VIRTUAL_ENV KRELLBOT_HISTORY_PROBES KRELLBOT_BENCH_RESULTS
export KRELLBOT_ENABLE_LIVE=0 PYTHON_KEYRING_BACKEND=tests.fakes.fake_keyring.FakeKeyring
root=$(mktemp -d)
out="$root/evidence"
mkdir "$out" "$root/home"
export KRELLBOT_HOME="$root/home"
git worktree add --detach "$root/control" 19cf7caeca5fe41788a93a7069b1444061490a49
git worktree add --detach "$root/candidate" HEAD
mkdir "$root/control/bench"
cp "$root/candidate"/bench/*.py "$root/control/bench/"
cp "$root/candidate/frontend/e2e/ns20-100k-rows.spec.ts" "$root/control/frontend/e2e/"
for tree in control candidate
do
    (cd "$root/$tree" && uv sync --frozen --group dev --python 3.13 &&
        cd frontend && npm ci --include=dev)
done
git -C "$root/candidate" rev-parse HEAD >"$out/revision.txt"
printf 'Results in %s\n' "$out"
```

## Collect both NS20 populations

Run the copied v2 harness on the original application first. The copied
workstation launcher installs the stage observers in the test subprocess
and the copied NS20 spec supplies browser marks. The original application
needs no code changes. Keep the
original files even when a gate fails. A failed comparison still writes
the two complete JSON files. An interrupted run may have only its log.
Use a new directory for a new attempt. Never combine attempts.

```bash
(cd "$root/control" && .venv/bin/python -m bench.runner "$out/control.json") >"$out/control.log" 2>&1
cd "$root/candidate"
.venv/bin/python -m bench.runner "$out/candidate.json" --against "$out/control.json" >"$out/candidate.log" 2>&1
```

Each side has 30 independent workstation starts and 30 in-session repeats.
Report cold and warm separately. For each, median time through the visible
result must fall by at least 25%, neither median scroll time may increase,
and the 29th sorted detail time must be below 250 ms. Compare only matching
fingerprints, workloads, exact navigation and all four simulation digests.
Retain outliers. The nine stages measure click through first visible
summary and reconcile within 0.01 ms. The outer result timer also includes
Playwright's wait. See [timing definitions](README.md).

On pull requests, the hosted `research-smoke` job instead compares the PR
base and head using one cold and one warm submission each. With valid
evidence, a digest change or a **greater than** 20% visible-result
regression in either state fails smoke. It supplies no fixed-host claim.

## Keep each auxiliary workload separate

Run these in the integrated candidate. Each command produces its own
artifact. Do not compare the different workloads or use auxiliary
measurements to replace NS20.

```bash
cd "$root/candidate"
.venv/bin/python -m bench.spot_report "$out/spot.json"
.venv/bin/python -m bench.navigation "$out/navigation.json"
.venv/bin/python -m bench.prediction "$out/prediction.json"
.venv/bin/python -m bench.prediction_marks "$out/rotations.json"
.venv/bin/python -m bench.large_replay "$out/large-replay.json"
.venv/bin/python -m bench.walk_forward "$out/walk-forward.json"
```

* **Spot** runs both interpreters before timing the native engine.
  `krellbot.spot-execution.v1` binds the revision and machine digest to
  the unchanged portable `conformance` comparison and the full
  `timing` report with the machine description and 30 samples. Check
  event, decision, fill, cash history and final ledger hashes plus the
  workload and counts. Every timing also carries the native receipt.
  There is no independent-engine timing or ranking.
* **Navigation** measures 30 exact selections on one warm result.
* **Prediction** measures both 100-frame, 20-level replays and a 10-market
  rotation. The second command for rotations captures both holding-book
  paths. Synthetic observation ages do not represent provider freshness.
* **Large replay** captures the authenticated 10,000-frame Kalshi upload
  with 50 levels on each side. The original seven digests and coverage
  must agree. The 250-frame test exercises the route separately.
* **Walk-forward** compares 16 folds of 256 trials with one worker and
  two workers, including 16 held-out scores on each side.

## Check the original scenarios and new gates

Use the original ten Python files and five browser files first. They
cover 335 Python checks and seven browser cases. Then check the index-10
ETH panel and the zero-arm, zero-fill tests for both frozen providers.
Run the complete regression sets for the remaining acceptance tests.

```bash
cd "$root/candidate"
mapfile -t original < <(git ls-tree -r --name-only 19cf7cae tests/ | grep -E '^tests/test_prediction[^/]*\.py$')
test "${#original[@]}" -eq 6
.venv/bin/python -m pytest -q "${original[@]}" tests/test_{paper_vs_replay_attribution,paper_venue_acceptance,research_walk_forward,dca_mode_single_entry}.py
(cd frontend && npm run build && npm run test:e2e -- --workers=1 e2e/{first-run-btc-markets,markets-browse,prediction-kalshi-history,prediction-portable-files,ns20-100k-rows}.spec.ts)
.venv/bin/python -m pytest -q tests/test_n1_runs_sheet.py tests/test_prediction_entry_freeze.py
(cd frontend && npm run test:e2e -- --workers=1 e2e/paper-comparison.spec.ts)
.venv/bin/python -m pytest -q
(cd frontend && npm run typecheck && npm run test:unit -- --run && npm run build && npm run test:e2e && npm run test:journeys)
```

Record each outcome and attach the raw JSON files to the PR evidence.
Keep logs local and check them for paths or private data before sharing.
Retain the evidence directory. Remove only the copied harness from the
temporary control, restore its browser spec, and remove each temporary
worktree with `git worktree remove` from the original checkout.

## Check a log against a saved measurement

Choose a new output path for each run. The NS20 runner refuses an existing
path before building and writes exclusively at the end. A different
process cannot lose its result by choosing the same filename.

Look for `[bench-evidence]` in the log. The JSON after that prefix records
the source revision, workload, row count, machine fingerprint, ordered
events, fills, receipt, final ledger and the SHA-256 of the complete
result file. For the public spot tape, the workload value is the public
specification digest. The original summary is still the last line of a
successful runner command. A comparison can fail after evidence is saved.
Check the command's exit status before reporting a pass.

For NS20 smoke the one cold and one warm row also appear in `document`.
The two smoke commands in CI have distinct evidence lines. Keep each
line with its step and revision. To recover a smoke file, copy only the
JSON after the prefix for that run into `line.json`, then use a fresh path.

```bash
.venv/bin/python - <<'PY'
import hashlib
import json
from pathlib import Path

link = json.loads(Path("line.json").read_bytes())
data = (json.dumps(link["document"], indent=2) + "\n").encode()
if hashlib.sha256(data).hexdigest() != link["artifact_sha256"]:
    raise ValueError("Smoke file differs from the recorded hash")
with Path("recovered-smoke.json").open("xb") as stream:
    stream.write(data)
PY
```

This recovers the reported bytes. It cannot authenticate someone else's
log or establish a full performance result. Preserve the original JSON
files for all other measurements.
