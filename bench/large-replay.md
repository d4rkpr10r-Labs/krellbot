# Large recording replay

This command replays the synthetic 10,000-frame Kalshi recording once and
writes a receipt that names the commit and the computer that ran it. It
checks correctness and carries a timer. It is not a speed result.

Run it from the repository root of a clean checkout, with that checkout's
own frozen Python 3.13 development environment. Name an unused output path
in an existing folder outside the checkout, so the receipt cannot make the
next run's checkout unclean. Do not run Python with `-O`: the workload
checks its replay with assertions.

```bash
uv run --no-sync python -m bench.large_replay "$(mktemp -d)/large-replay.json"
```

The command calls the workload of `tests/test_prediction_large_recording.py`
with the same arguments as `python -m tests.test_prediction_large_recording`.
Unlike that command, it also points `KRELLBOT_HOME` at the run's new empty
temporary home and keeps the printed line instead of showing it. It reads
nothing from your own home, and the replay leaves no ledger.

The workload starts a workstation in that home and uploads 87,090,762
bytes: a strategy line, then the recording, whose format, provider,
market and source fields come before 10,000 frames with 50 levels on
each side of each outcome. The upload goes through the authenticated
`POST /api/v1/prediction-replay/import` route with session, CSRF, host
and origin headers, to the application in the same process, without a
network socket. Allow at least 1 GB of free space in the temporary
directory for the upload and its working copy. The timer covers the
request, from the start of the upload until the whole result has arrived
and been parsed. The workload asserts the first two and the last
decisions, the single order, the final cash and the observation count.

## What it refuses

Before the replay, the command refuses:

- an output path that exists, or one whose folder does not;
- a folder that is not the top of its own Git checkout, such as an
  exported copy inside another repository, or one where `GIT_DIR` or
  `GIT_WORK_TREE` points Git elsewhere;
- a checkout where Git sees any difference from the commit: a modified,
  staged or untracked file, including untracked files that
  `status.showUntrackedFiles=no` would hide, and any file marked
  assume-unchanged or skip-worktree, because Git stops comparing those.
  Ignored files do not count here, including those your global excludes
  file ignores, but an ignored file that holds loaded code fails the next
  check;
- any loaded `krellbot`, `bench`, `tests` or `scripts` module, this
  command's own file included, that is not a file Git tracks in this
  checkout, with `krellbot` under its `src`. An ignored `.pyc` or `.so`
  beside the tracked source is refused. Links count where they lead. A
  shared environment whose editable install points at another checkout is
  refused.

After the replay it refuses the same code check, and a changed commit,
checkout or machine. It then requires all ten reference values in
`REFERENCE` in `bench/large_replay.py`. A refusal names the first field
that differs, with the value it got and the one expected. Nothing is
written unless every check passes.

## The receipt

| Receipt field | Meaning |
| --- | --- |
| `revision` | The full commit of the clean checkout |
| `machine`, `machine_sha256` | `bench.runner.fingerprint`, as for the walk-forward pair, and its digest. No browser runs, so `node` and `chromium` read `unused` |
| `workload_sha256` | Digest of the eight input values: frames, levels, bytes and the recording, pack, effective pack, metadata and scenario hashes |
| `ordered_event_sha256` | The replay's `ordered_decisions_sha256`, its events in order |
| `final_ledger_sha256` | The replay's `cash_sha256`, the final simulated account |
| `run` | The line the workload printed, with its seconds |

Every digest is SHA-256 over sorted-key compact JSON. Check a saved
receipt again with `bench.large_replay.validate`. It checks the fields,
the reference values, the links and the machine digest.

A receipt cannot prove more than that. It is not signed, so `validate`
does not authenticate a file: anyone can write a matching receipt by hand.
It cannot show which computer ran the replay or when. An edited revision
or time still validates, and so does an edited machine whose digest is
recomputed. The receipt records Python's version but not the versions of
other dependencies. Those come from the frozen lockfile of the named
commit only if the run used that checkout's own environment.

## Where the reference comes from

The reference values are the line `python -m tests.test_prediction_large_recording`
printed at `54b07ffb`, less its seconds. This command then reproduced all
ten in a clean checkout of that commit with this change applied. No
Krellbot version enters them. They hash the synthetic recording, the
strategy pack, the observation metadata, the fill and fee models
(`prediction-paper-ioc-v1`, `kalshi-fees-2026-11-30`), the replay's events
in full (`at_ms`, status, reason code, pack revision and any order) and the
simulated account. A release that changes only the version leaves them
alone. A change to any of those inputs, to a fee or fill model or to a
decision changes them. The command then refuses until a reviewed change
updates `REFERENCE`.

CI runs the same route with 250 frames and compares every value of its
line with values pinned in the test, so a changed decision, account or
model fails there too. It also checks that the 10,000-frame upload still
has the reference size. It does not run the 10,000-frame replay, so the
10,000-frame hashes are checked only when someone runs this command.

## Limits

A receipt is one observation of the standard execution model on one
computer. It does not establish a percentile or a speed ranking. Compare
timings only between receipts with the same workload and machine digests,
and use the fixed self-hosted runner for any speed claim. A queue
experiment changes the scenario and needs its own evidence. The 250-frame
test checks the route and cannot count as this run. The recording and its
prices are invented, so the result is not market performance. See
[ADR 1115](../docs/adr/1115-large-replay-evidence.md).
