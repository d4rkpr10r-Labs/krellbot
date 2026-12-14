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
