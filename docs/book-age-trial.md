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

Joe's delegate chose B for D-06 and D-10, awaiting Joe's confirmation on
the current #1120 head. Until Joe designates the shared Linux machine,
A applies. Use only the two offline commands above. The designated run
keeps recordings and results private. Restrict egress to public book
requests over HTTPS and WSS on TCP 443. Do not use credentials, signed
requests, a proxy, trading endpoints or publication. C would require
separate redistribution rights.

<a id="collect-the-bounded-sample-after-joe-chooses-b-or-c"></a>

### Collect the private sample on the designated machine

On the designated machine, finish the offline benchmark first. Use a clean
reviewed checkout with its frozen Python environment provisioned.
Before any provider call, obtain Joe's written designation of the hostname
and approved 40-character Git commit in the same trial record. Export those
literal values as `JOE_NAMED_HOST` and `JOE_TRIAL_SHA`. Never populate them
from local discovery. These checks catch operator mistakes. The written
designation grants authority. A new head or host needs a new designation.
Keep the trial offline if either is missing. Use a private directory outside
the repository for inputs and results. The output directory must be new.
The command rejects a proxy or a set `KRELLBOT_PREDICTIONS_OFFLINE` flag.

Prepare `/private/markets.json` offline from verified public identifiers
for one open contract per provider with at least 30 minutes left.
Replace these invented identifiers, including the YES and NO token
mapping. The two spot books are Coinbase BTC-USD and Kraken XBTUSD.

```json
{
  "kalshi": "KXTEST",
  "polymarket": {
    "provider": "polymarket",
    "market_id": "123",
    "condition_id": "0xabababababababababababababababababababababababababababababababab",
    "version": "v1",
    "yes_asset_id": "456",
    "no_asset_id": "789"
  }
}
```

Run once from the repository root, using the designated hostname and
absolute paths. The `--offline` flag applies to uv package resolution.
The Python trial itself contacts the designated endpoints.

```sh
uv run --offline --no-sync python -m bench.private_book_trial --machine "$JOE_NAMED_HOST" --markets /private/markets.json --output /private/trial
```

| Provider | HTTPS GET | WSS book subscription |
| --- | --- | --- |
| Kalshi | external-api.kalshi.com/trade-api/v2/markets/{ticker}/orderbook | external-api-ws.kalshi.com/trade-api/ws/v2 |
| Polymarket | clob.polymarket.com/book for each token | ws-subscriptions-clob.polymarket.com/ws/market |
| Coinbase | api.exchange.coinbase.com/products/BTC-USD/book | ws-feed.exchange.coinbase.com |
| Kraken | api.kraken.com/0/public/Depth | ws.kraken.com/v2 |

Each of 30 passes has a 25-second deadline, at most five GETs and
four snapshot subscriptions. Passes are separated by 17 seconds.
A missing or refused reading stays unknown. A time limit or event
provider HTTP 429 stops collection. Preserve partial files on error.
Keep `revision.txt`, `run/public-book-age-v1.json` and `report.json`
private. The latter includes the cutoff and recording digest. Only
age evidence is stored. No transport selection is applied. A tie or
fewer than 30 qualifying pairs retains REST. This measures delivery
age. D-05 separately checks continuous cadence across ten markets.
