# Check book ages offline

This check reads a recording or generates synthetic data. Both modes run
without credentials or network access. They never start a paper run or
change the workstation's transport choice. Use the repository root and
the project's frozen Python environment.

## Rehearse selection and fallback

```sh
uv run --offline --no-sync python -m bench.book_age --synthetic
```

The trial takes 30 paired readings on each of four invented markets.
It sends full snapshots through the worker's stream decoder and records
REST observations first. It then disconnects each stream once in automatic
mode. The simulated ages below check the policy. They cannot establish
provider speed, exchange availability or the ten-market cadence gate.

| Synthetic provider | Age clock | REST p95 | Stream p95 | After disconnect |
| --- | --- | --- | --- | --- |
| Kalshi | Local receipt | 120 ms | 10 ms | REST |
| Polymarket | Older outcome timestamp | 120 ms | 40 ms | REST |
| Coinbase | Local receipt | 120 ms | 10 ms | REST |
| Kraken | Local receipt | 120 ms | 10 ms | REST |

In `paired`, check 30 pairs per group and `would_select` equal to
`stream`. In `after_disconnect`, each group should have one fallback,
zero qualifying pairs, a missing stream reading and unknown stream p95.

## Verify a local recording

Use a local copy of the [worker's age file](prediction-markets.md#read-local-book-age),
`run/public-book-age-v1.json`, from an authorized workstation. Keep it
private. Supply the UTC evaluation time in milliseconds since the Unix
epoch. Use the same time and bytes to repeat a check. The example assumes
that the operator set `KRELLBOT_HOME` explicitly.

```sh
recording="${KRELLBOT_HOME:?}/run/public-book-age-v1.json"
as_of=$(python -c 'import time; print(time.time_ns() // 1000000)')
uv run --offline --no-sync python -m bench.book_age \
  --recording "$recording" --as-of-ms "$as_of"
```

Check `recording_sha256` and `as_of_ms` together. Every supplied file has
source `unverified_local_recording`, even a renamed fixture. A group number
identifies one provider, market and instrument within that snapshot only.
The report omits market keys, identity values and book data. No result is
applied. An invalid or unreadable recording exits with code 2.

* `unobserved` lists providers with no recorded book request. A failed
  attempt counts toward `unknown` instead. Missing readings keep the
  affected transport's overall p95 at `null`.
* `paired_p95_ms` uses only the eligible tail of up to 30 pairs. A gap,
  fallback, expired or non-increasing reading breaks that sample. A future
  reading disqualifies the group. Fewer than 30 pairs or a tie retains REST.
* Local receipt age excludes upstream latency. A Polymarket pair uses the
  older native outcome time. A failed public connection cannot supply an
  age. No synthetic observation fills that gap.

## Decision for Joe

Choose **A** to keep all network access off and use local evidence only,
**B** (recommended) to permit a bounded public HTTPS and secure WebSocket
trial to the existing Kalshi, Polymarket, Coinbase and Kraken book endpoints
on a designated machine while keeping both recordings and results private,
or **C** to permit the same trial and share only specific aggregates after
documenting provider rights, recipients and retention. Until approval,
use A. No option grants permission to publish raw books, use credentials,
sign requests or trade. Record refused subscriptions as unknown.

### Collect the bounded sample after Joe chooses B or C

Use the designated machine and the reviewed checkout. Start with a fresh,
private workstation home and a separate private output directory. From
**Markets**, save one open Kalshi contract and one open Polymarket contract
to the watchlist. Choose contracts that will still be open at the end of
the trial. Under **Backtest → Spot order books → Record watched pairs**,
watch one supported Coinbase pair and one supported Kraken pair. Start
with zero runs, positions and saved exchange credentials. Close the
workstation and stop other observation workers before sampling.

Use the same shell with the trial's absolute `KRELLBOT_HOME` set. Run
from the reviewed repository root on Linux, with the frozen Python
environment already installed. Keep the output directory private.

```bash
set -euo pipefail
umask 077
export KRELLBOT_HOME="${KRELLBOT_HOME:?Set the separate trial home first}"
export KRELLBOT_ENABLE_LIVE=0
unset KRELLBOT_PREDICTIONS_OFFLINE
test ! -e "$KRELLBOT_HOME/run/public-book-age-v1.json"
uv run --offline --no-sync python - <<'PY'
from krellbot import paths
from krellbot.application.prediction_runs import PredictionRuns

if PredictionRuns(paths.home(), {}).status()["runs"]:
    raise SystemExit("Choose a fresh trial home with no event paper runs.")
PY
trial_output=$(mktemp -d)
printf 'Private output directory %s\n' "$trial_output"
git rev-parse HEAD >"$trial_output/revision.txt"
for ((pass=1; pass<=30; pass++)); do
  timeout --kill-after=2s 25s uv run --offline --no-sync python -m krellbot.application.observation_scheduler \
    --once --book-mode compare --spot-budget 1 --kalshi-reads 10 --polymarket-reads 10 \
    >"$trial_output/pass-$pass.json"
  python - "$trial_output/pass-$pass.json" <<'PY'
import json
import sys
from pathlib import Path

result = json.loads(Path(sys.argv[1]).read_text())
if result.get("runs") != [] or result.get("offline") or "error" in result:
    raise SystemExit("Trial halted. Keep the private output for review.")
PY
  if ((pass < 30)); then
    sleep 17
  fi
done
python -c 'import time; print(time.time_ns() // 1000000)' >"$trial_output/as-of-ms.txt"
uv run --offline --no-sync python -m bench.book_age \
  --recording "$KRELLBOT_HOME/run/public-book-age-v1.json" \
  --as-of-ms "$(cat "$trial_output/as-of-ms.txt")" >"$trial_output/report.json"
```

The delay lets the scheduled books become due again. Each pass considers
at most one watch per provider. The event read limits cap requests per
rolling second, and a pass stops on its time limit. The loop preserves
partial output on failure and stops at 30 passes. Preserve it when a
market is unavailable, a subscription is refused, a budget runs out, or
the command stops early. Keep REST if the report has fewer than 30
qualifying pairs or a tie. Record the reviewed revision, cutoff and file
digest with the result. Keep the raw files private and apply the chosen
redistribution terms to the report. This four-watch trial measures age at
delivery. The separate D-05 ten-market check measures continuous cadence.
