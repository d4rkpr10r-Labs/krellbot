# Measuring a candidate on one fixed workstation

Use a dedicated self-hosted machine with the repository, Python 3.13, uv,
Node 24 and the pinned Playwright Chromium. Measure a clean checkout of
the candidate revision and record its SHA. Keep power, CPU limits,
memory, browser and concurrency unchanged. Stop unrelated jobs. Run
serially from one Bash 4 or newer session, with no credentials, live home
or production account. All market inputs here are synthetic.

## Run the matched comparison with one command

From a clean checkout containing `bench/fixed_host.py`, use Linux, a complete
local Git history containing the original `19cf7cae` commit, Python 3.13 on
`PATH`, Node 24, Git, uv and npm. Use a fresh account with no credentials.
Choose a quiet designated workstation and keep its power and resource limits
fixed. Allow space for two temporary worktrees, two builds and the raw logs.
Use a Git build that supports `git fetch --no-auto-maintenance`. Both
fetches into the disposable repository use that option so a background
repack cannot race cleanup. This leaves the source repository and normal
Git maintenance settings unchanged. Reserve the host for both sets of
30 pairs. Keep the terminal open.

Supply the **full reviewed application commit**. Main does not contain
the P-02 optimization yet, so the command refuses a candidate without
`bench/candidate.json`. Use the integrated revision under review or the
pinned rehearsal below. The command accepts local Git objects and the
verified bundle only. It checks out both commits into temporary detached
worktrees. From this working copy it reads only `bench/baseline.json`,
which must match its pin, and the five observer files in
`fixed_host.OBSERVERS`, which must match the candidate's byte for byte.
Its private Git repository disappears on exit. Supply only code you trust
to build and run.

Pre-provision both frozen dependency sets and Playwright Chromium. The
measurement installs offline. With your usual trusted build account, prepare
each revision once in its own clean disposable checkout with
`uv sync --frozen --group dev --python 3.13` and
`(cd frontend && npm ci --include=dev && ./node_modules/.bin/playwright install chromium)`.
Provide those caches to the measuring account at `~/.cache/uv`, `~/.npm` and
`~/.cache/ms-playwright` or export `UV_CACHE_DIR`, `NPM_CONFIG_CACHE` and
`PLAYWRIGHT_BROWSERS_PATH` as absolute paths. Each command uses a new
output directory under an existing parent. With `CANDIDATE` set to a full
local integration commit, run the entire comparison with

```bash
python3.13 -m bench.fixed_host ../matched-results --candidate "$CANDIDATE"
```

### Select scratch space and account for failed collections

Before launching Python, set `TMPDIR` to a private writable directory
on a volume with room for both builds, browser profiles, the two databases
and their exports. Create it first. Python ignores a `TMPDIR` that does
not exist or is not writable and uses the system temporary directory.
Verify the volume with `df -h "$TMPDIR"`. Keep the same volume and power
settings for the entire comparison. The command allocates separate homes
and temporary directories for each role under its disposable working
directory. A child cannot put its browser profile on the system drive
while the checkouts use another volume.

When a dependency or population command fails or cannot start, keep the
output directory intact. The original command log stays private.
`failure.json` identifies both commits, the failed log and its SHA-256
and the process return code. The return code is null when the command
never started. If no readable log existed, the digest is null. Treat it
as missing evidence. The record omits private paths and command text.
The error propagates immediately. A failed control never starts a
candidate population. No partial results qualify. Diagnose the failure,
document the correction and keep the failed evidence separate from any
new comparison. Do not replace individual observations.

### Reproduce the reviewed integration before its branches land

The `10f154fd` snapshot was measured on a shared Cloud instance. Its local
Git bundle is incremental over the original control. Obtain
`check-10f154fd.bundle` and the archived [10f154fd.json](https://github.com/d4rkpr10r-Labs/krellbot/blob/f663772a881c974e4a7c3ceb6e200c30b9557156/docs/n1/measurements/10f154fd.json) from the verified
checkout handoff and [PR #1087](https://github.com/d4rkpr10r-Labs/krellbot/pull/1087)
respectively. Set `BUNDLE_DIR` and `MEASUREMENTS` to their directories.
The following rehearsal works with only the original application history
in the local Git database. It checks file hashes and the Git prerequisite,
restores both trees and revalidates the two archived populations without
executing either application or invoking the installers.

```bash
snapshot=10f154fdf435b0b5e7affb352845fe6a3058d8ff
bundle="$BUNDLE_DIR/check-10f154fd.bundle"
python3.13 -m bench.fixed_host ../archive-check --candidate "$snapshot" \
    --bundle "$bundle" --dry-run "$MEASUREMENTS/10f154fd.json"
```

| Object | Expected identity |
| --- | --- |
| Bundle SHA-256 | `c086eeeb96923b3533c60118881669ea542b1ffc82916d2472616ffefb49677f` |
| Application tree | `e9d58d576dd5df01bc54646c638082e0998a3f2e` |
| Archived candidate SHA-256 | `e94141299534bf53e05304000e1fbec60d7a98785ea5d11c236c9b574a19bd89` |
| Archived control SHA-256 | `0a07e2fa6dc05d067d1cf6392619d087d8e73bb3d03bfaf7019fe0e37eb003a7` |

Expect `historical-dry-run`, cold and warm reductions of 62.04% and 54.54%
and detail p95 of 123 and 223 ms. The observer hashes describe the
restored driver. The rehearsal requires the snapshot's five observer files
to match this checkout byte for byte. An edit to any of them makes it
refuse with `Different observer`. The original control predates stage
collection. This
rehearsal cannot qualify a machine. To collect **fresh** timings on the
dedicated host for that exact snapshot, keep the bundle and omit the archive.

```bash
python3.13 -m bench.fixed_host ../snapshot-results --candidate "$snapshot" --bundle "$bundle"
```

### Read and report the outcome

Check exit status first. On success keep `control.json`, `candidate.json`
and `comparison.json` together. Run `sha256sum *.json` in the new directory
and match the files with the summary and the console digest. Both fresh
measurements use the same observer and the original full gate below.
The archived control supplies correctness hashes only in fresh mode.
Record the reviewed commit and tree, the designated runner and its
fingerprint, concurrency, both medians and reductions, scroll medians,
detail p95, four simulation hashes and raw file hashes in the PR.
A `fresh` result still needs confirmation that the runner was dedicated.

A nonzero exit leaves all emitted files in place. Inspect the role's
`-uv.log`, `-npm.log` or `.log` locally. Keep private logs off the PR.
A gate failure retains both populations. Never pool attempts or reuse
the directory. The manual procedure below remains available for separate
diagnostics and the other Appendix E workloads.

## Prepare detached checkouts and an evidence directory

Start in the candidate checkout. The original application at 19cf7ca is
the control. It has no `bench` directory, so copy only the measurement
code into its worktree. Prepare frozen dependencies before the timed
commands. Keep the original application, the candidate and the evidence
directory separate.

```bash
set -eu
unset PYTHONPATH VIRTUAL_ENV KRELLBOT_BENCH_RESULTS
export KRELLBOT_ENABLE_LIVE=0 PYTHON_KEYRING_BACKEND=tests.fakes.fake_keyring.FakeKeyring
repo=$(git rev-parse --show-toplevel)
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
needs no code changes. Keep the original files even when a gate fails. A
failed comparison still writes the two complete JSON files. An
interrupted run may have only its log. Use a new directory for a new
attempt. Never combine attempts.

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

Run these in the candidate. Each command writes its own artifact to an
unused path. Do not compare the different workloads. Never use them in
place of NS20.

```bash
cd "$root/candidate"
.venv/bin/python -m bench.spot_report "$out/spot.json"
.venv/bin/python -m bench.prediction "$out/prediction.json"
```

* **Spot** runs both interpreters before timing the native engine.
  `krellbot.spot-execution.v1` binds the revision and machine digest to
  the unchanged portable `conformance` comparison and the full
  `timing` report with the machine description and 30 samples. Check
  event, decision, fill, cash history and final ledger hashes plus the
  workload and counts. Every timing also carries the native receipt.
  There is no independent-engine timing or ranking.
* **Prediction** measures a 100-frame, 20-level depth replay for each of
  the two providers and a 10-market rotation. Synthetic observation ages
  do not represent provider freshness.

## Check the original scenarios and the full suites

Run the original ten Python files and five browser files first. They
cover 335 Python checks and seven browser cases. Then run the index-10
ETH comparison and the zero-arm, zero-fill checks for both frozen
prediction providers. Finish with the complete Python and frontend
suites.

```bash
cd "$root/candidate"
mapfile -t original < <(git ls-tree -r --name-only 19cf7cae tests/ | grep -E '^tests/test_prediction[^/]*\.py$')
test "${#original[@]}" -eq 6
.venv/bin/python -m pytest -q "${original[@]}" tests/test_{paper_vs_replay_attribution,paper_venue_acceptance,research_walk_forward,dca_mode_single_entry}.py
(cd frontend && npm run build && npm run test:e2e -- --workers=1 e2e/{first-run-btc-markets,markets-browse,prediction-kalshi-history,prediction-portable-files,ns20-100k-rows}.spec.ts)
.venv/bin/python -m pytest -q tests/test_n1_runs_sheet.py tests/test_prediction_entry_freeze.py
.venv/bin/python -m pytest -q
(cd frontend && npm run typecheck && npm run test:unit -- --run && npm run build && npm run test:e2e && npm run test:journeys)
```

Record each outcome and attach the raw JSON files to the PR evidence.
Keep logs local and check them for paths or private data before sharing.
Keep the evidence directory. Remove the copied harness, restore the
control's browser spec, then remove both temporary worktrees from the
original checkout. The journey suite leaves an untracked
`frontend/playwright-journey-report` folder in the candidate. Keep or
delete it first. Git refuses to remove a worktree with other changes.
Inspect those before deleting anything.

```bash
cd "$repo"
rm -r "$root/control/bench"
git -C "$root/control" checkout -- frontend/e2e/ns20-100k-rows.spec.ts
git worktree remove "$root/control"
git worktree remove "$root/candidate"
```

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

### Checkouts with automatic line ending conversion

Both pinned JSON files must have their original Git blob bytes.
`.gitattributes` keeps those bytes for `bench/baseline.json` and the five
Python observers compared with the restored candidate. Take the archived
`10f154fd.json` from the handoff or extract its Git blob directly. Never
copy it from a checkout that converts line endings. An edited file, even
with only a new line ending, fails SHA-256 verification. Never normalize
a failed input or replace its expected digest. The designated timing
environment remains Linux.
