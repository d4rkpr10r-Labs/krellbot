# Authenticated recording measurement

Run this from a trusted checkout with the frozen Python 3.13 development
environment. Use an unused result path on the self-hosted runner.

```bash
KRELLBOT_ENABLE_LIVE=0 .venv/bin/python -m bench.large_replay replay-report.json
```

This calls the original recording test in a private temporary workstation.
The synthetic Kalshi upload contains 10,000 frames with 50 levels on each
of four sides. Its 86,870,762 bytes include the strategy header. The
existing timer covers streaming through receipt of the local replay result.
The original assertion checks that the replay leaves no workstation ledger.

The [reference](large-replay-reference.json) contains the identical
non-clock fields from the full E-07 and E-07b runs at `2b932a8a` and
`3f895f3f`. The new file keeps the original row, including seconds. It
binds the input byte count, dimensions and recording, strategy, metadata
and scenario hashes into one workload ID. It includes machine details,
their fingerprint, and the source commit. The ordered events and final
account hashes must also match. [ADR 1115](../docs/adr/1115-large-replay-evidence.md)
explains the field names.

Use this for one observation of the standard execution model. A queue
experiment changes the scenario and requires its own evidence. The
250-frame regression verifies the route and cannot count as this run.
A single observation does not establish a percentile or speed ranking.
