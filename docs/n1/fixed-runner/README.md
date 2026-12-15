# Fixed-runner handoff

This directory carries the historical rehearsal and a later integrated
snapshot. Use a trusted integration that includes #1119 and the current
benchmark PRs for formal measurements. The historical snapshots identify
the code behind earlier evidence. [Current review order](../reviews/README.md)

## One Linux machine for both runs

Joe supplies these three things. The hardware floor is a provisioning
estimate for the browser and parallel workers. The performance gates
remain those in Appendix E.

- [ ] Name one idle Ubuntu 24.04 LTS x86-64 host by its exact `hostname`.
  Export `JOE_NAMED_HOST` with that exact name before both runs.
  Reserve at least four dedicated CPU cores, 16 GiB RAM and 20 GiB free
  local scratch. Keep power mode and resource limits fixed.
- [ ] Provide a private local account without credentials, a reviewed
  integration checkout, the offline dependencies below and a private
  output volume. Supply the active public market identifiers in the
  [trial runbook](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/D-10a-recorded-trial/docs/book-age-trial.md).
- [ ] Keep external access disabled until designation and during benchmarks.
  For the separate private book trial only, allow outbound TCP 443 to the
  public book hosts below. Keep recordings, results and logs private.

| Venue | HTTPS | WSS |
| --- | --- | --- |
| Kalshi | `external-api.kalshi.com` | `external-api-ws.kalshi.com` |
| Polymarket | `clob.polymarket.com` | `ws-subscriptions-clob.polymarket.com` |
| Coinbase | `api.exchange.coinbase.com` | `ws-feed.exchange.coinbase.com` |
| Kraken | `api.kraken.com` | `ws.kraken.com` |

Restrict access to public book paths. No credentials, signed requests,
orders or uploads. Keep an unavailable public feed marked unavailable.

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

## Restore a runnable rehearsal before the stacks land

After fetching the draft above, restore the exact integrated rehearsal
that includes both GuidedWatch regressions and all three benchmark
commands. This incremental bundle adds one test file change. The
recorded measurements identify this revision. Joe selects the reviewed
integration for qualification. Record the exact revision used.

```sh
git bundle verify "$PACKET/bench-inverse.bundle"
git fetch --no-auto-maintenance --no-tags "$PACKET/bench-inverse.bundle" \
  refs/n1-experiments/bench-inverse
test "$(git rev-parse FETCH_HEAD)" = 1f24d99e215e50ac29dd4de1a3e7240b1253a668
git worktree add --detach ../bench-integration 1f24d99e215e50ac29dd4de1a3e7240b1253a668
```

[Rehearsal evidence](../measurements/owner-choice-workstation-bench.md)

## Measure on the designated machine

Provision Bash, GNU coreutils, Git, Python 3.13, uv, Node 24, npm and
Chromium system libraries. Use the [collector runbook](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-02b-bench-handoff/bench/fixed-runner.md)
to prefill the uv, npm and Playwright caches for both the original control
and the reviewed integration. Populate the integration's `.venv` and
`frontend/node_modules` from the frozen locks. Keep both revisions in
the local Git history. The integrated checkout must include the #1119
collector, P-02 optimization, P-04 navigation and X-07 walk-forward
harness. The reporting branch alone contains only the handoff.

From that clean integration checkout with the portable package next to
it, launch F-02, P-02, P-04 and X-07 with one command. Use a new output
directory outside the checkout on the private scratch volume.

```bash
bash ../Krellbot-fixed-runner/run-bench.sh ../bench-results
```

The launcher records HEAD and checks for changes between workloads.
It runs 30 cold and 30 warm observations per revision, 30 warm history
selections, then 16 folds × 256 trials with one and two workers. It
keeps every failure, runs the independent workloads serially and exits
nonzero if any fail. Inspect `status.txt`, the individual logs,
`matched/comparison.json`, `navigation.json`, `walk-forward.json` and
`SHA256SUMS`. Interrupted or incomplete collections cannot qualify.
Require both medians at least 25% lower, detail p95 strictly below 250 ms,
no scroll-median regression and matching correctness digests.

After the benchmark finishes, switch to the pre-provisioned #1120
clean checkout on the same named host with proxy variables unset. Set
`JOE_NAMED_HOST` to the exact hostname Joe designated. Keep the market
file and output outside the checkout. Follow the trial runbook for the
private market file. Launch D-06 and D-10 together with one command.

```bash
uv run --offline --no-sync python -m bench.private_book_trial --machine "${JOE_NAMED_HOST:?Joe must name the host}" --markets /private/markets.json --output /private/trial
```

Here `--offline` limits uv dependency access. The trial itself needs the
book endpoint permissions above. Until Joe names the host, use only
the synthetic rehearsal in the runbook.
