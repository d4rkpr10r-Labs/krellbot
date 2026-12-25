# Large recording replay

This command replays the synthetic 10,000-frame Kalshi recording once and
writes a receipt that names the commit and the computer that ran it. It
checks correctness and carries a timer. It is not a speed result.

Run it from the repository root of a clean checkout with the frozen
Python 3.13 development environment. Nothing tracked may be modified and
nothing untracked may be present. Ignored files do not count. Name an
unused output path outside the checkout, so the receipt cannot make the
next run's checkout unclean. Do not run Python with `-O`: the workload
checks its replay with assertions.

```bash
uv run --no-sync python -m bench.large_replay "$(mktemp -d)/large-replay.json"
```

The command runs the workload of `tests/test_prediction_large_recording.py`
exactly as `python -m tests.test_prediction_large_recording` does. It
starts a workstation in a new empty temporary home and points
`KRELLBOT_HOME` there for the run, so it reads nothing from your own home
and the replay leaves no ledger. It uploads 87,090,762 bytes: a strategy
line, then 10,000 frames with 50 levels on each side of each outcome,
through the authenticated `POST /api/v1/prediction-replay/import` route
with a session, CSRF, host and origin headers. The upload goes to the
application in the same process, without a network socket. Allow at
least 1 GB of free space in the temporary directory for the upload and
its working copy. The timer covers the request, from the start of the
upload until the whole result has arrived. The workload asserts the
first two and the last decisions, the single order, the final cash and
the observation count.

The command refuses before the replay if the checkout is not clean or the
output path exists. It refuses after the replay if the commit, the
checkout or the machine changed. It then requires all ten reference values
in `REFERENCE` in `bench/large_replay.py`. A refusal names the first field
that differs, with the value it got and the one expected. Nothing is
written unless every check passes.

| Receipt field | Meaning |
| --- | --- |
| `revision` | The full commit of the clean checkout |
| `machine`, `machine_sha256` | `bench.runner.fingerprint`, as for the walk-forward pair, and its digest. No browser runs, so `node` and `chromium` read `unused` |
| `workload_sha256` | Digest of the eight input values: frames, levels, bytes and the recording, pack, effective pack, metadata and scenario hashes |
| `ordered_event_sha256` | The replay's `ordered_decisions_sha256`, its events in order |
| `final_ledger_sha256` | The replay's `cash_sha256`, the final simulated account |
| `run` | The line the workload printed, with its seconds |

Every digest is SHA-256 over sorted-key compact JSON. Check a saved
receipt again with `bench.large_replay.validate`.

## Where the reference comes from

The reference values are the line `python -m tests.test_prediction_large_recording`
printed at `54b07ffb`, less its seconds. This command then reproduced all
ten in a clean checkout of that commit with this change applied. No
Krellbot version enters them. They hash the synthetic recording, the
strategy pack, the observation metadata, the fill and fee models
(`prediction-paper-ioc-v1`, `kalshi-fees-2026-11-30`), the replay's reason
codes and the simulated account. A release that changes only the version
leaves them alone. A change to any of those inputs, to a fee or fill model
or to a decision changes them. The command then refuses until a reviewed
change updates `REFERENCE`.

CI runs the same route with 250 frames and checks that it prints every
reference field and the two strategy hashes. It also checks that the
10,000-frame upload still has the reference size. It does not run the
10,000-frame replay, so the other hashes are checked only when someone
runs this command.

## Limits

A receipt is one observation of the standard execution model on one
computer. It does not establish a percentile or a speed ranking. Compare
timings only between receipts with the same workload and machine digests,
and use the fixed self-hosted runner for any speed claim. A queue
experiment changes the scenario and needs its own evidence. The 250-frame
test checks the route and cannot count as this run. The recording and its
prices are invented, so the result is not market performance. See
[ADR 1115](../docs/adr/1115-large-replay-evidence.md).
