# Fixed-runner handoff

This directory carries the historical rehearsal and a later integrated
snapshot. Use a trusted integration that includes #1119 and the current
benchmark PRs for formal measurements. The historical snapshots identify
the code behind earlier evidence. [Current review order](../reviews/README.md)

## Build the portable folder

From the checkout containing this directory, run the following with Bash
and GNU coreutils. Give the script a new destination under an existing
directory.

```sh
bash docs/n1/fixed-runner/build-package.sh ../Krellbot-fixed-runner
```

Copy that folder to the measuring machine. Run `sha256sum -c SHA256SUMS`
from inside it, using the expected hashes in the versioned manifest.
There are no installers, live data, or operator logs in this folder.

## Check the archived comparison

Use a full clean checkout containing the reviewed #1119 collector and
the baseline below. The dry run restores the historical Git trees in a
disposable repository and validates the archived populations. It runs
without application execution, dependency installation or new timing.
Set `PACKET` to the absolute portable folder path and run from the
collector checkout with Python 3.13.

```sh
python3.13 -m bench.fixed_host ../archive-check \
  --candidate 10f154fdf435b0b5e7affb352845fe6a3058d8ff \
  --bundle "$PACKET/check-10f154fd.bundle" \
  --dry-run "$PACKET/10f154fd.json"
cmp ../archive-check/comparison.json "$PACKET/historical-dry-run.json"
```

The comparison SHA-256 is
`917e2fde0f7017f3c0cf5d5aa5304ccb85b8d791339124edc72b42b7ebba05a1`.
The archived comparison retains all 30 cold and 30 warm observations at
each revision. It records a rehearsal on shared hardware.
[Collector and full runbook](https://github.com/d4rkpr10r-Labs/krellbot/pull/1119)

## Restore the later research snapshot

Use a disposable full clone with the original control in its history.
Verify `SHA256SUMS` first. This Git bundle contains the combined application
used for the 76-check workstation exercise. Restore the commit to inspect
that evidence. Use the current reviewed revision for qualification.

```sh
baseline=19cf7caeca5fe41788a93a7069b1444061490a49
git cat-file -e "$baseline^{commit}"
git bundle verify "$PACKET/draft-setup.bundle"
git fetch --no-auto-maintenance --no-tags "$PACKET/draft-setup.bundle" \
  refs/n1-experiments/draft-setup
candidate=$(git rev-parse FETCH_HEAD)
test "$candidate" = 45e0c930837e1a0a5b22ea90af2820054cc5dadb
test "$(git rev-parse "$candidate^{tree}")" = 4dda954eca049d7c1f0503487799f659093a6013
git merge-base --is-ancestor "$baseline" "$candidate"
```

[Workstation evidence](../measurements/review-rehearsal.md#additional-workstation-checks)

## Measure on the designated machine

Follow `bench/fixed-runner.md` from #1119 to provision both frozen
dependency sets, a dedicated Linux workstation and private scratch space.
Use the approved integrated application commit as `CANDIDATE` and ensure
both that commit and `19cf7cae` exist in the local Git store. Run the
collector from the reviewed tree with matching observer code.

```sh
python3.13 -m bench.fixed_host ../matched-results --candidate "$CANDIDATE"
```

Keep control and candidate populations, comparison output, and any failed
collection intact. Bench acceptance requires both medians at least 25%
lower, detail p95 strictly below 250 ms, no scroll-median regression and
matching correctness digests. Use the separate 16-fold × 256-trial
walk-forward command in that runbook for X-07. Record the machine,
candidate, dependency locks, workload and artifact identifiers. Share
only reviewed evidence and keep raw logs private.

[Matched comparison procedure](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-02b-bench-handoff/bench/fixed-runner.md)
