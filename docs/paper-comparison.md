# Find where paper and replay diverged

Compare an armed Kraken or Coinbase paper run with a local replay. Both
are simulations. The replay checks the armed pack, data coverage and
holdout before exposing results. It never writes a trade or calls a venue.

With a workstation session, request a window around the first difference.

```text
GET /api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD&start=first&limit=21
```

The response scans the whole interval before paging. Rows are ordered by
bar time across both sources, including bars only one source has. The first
row is index 0. A missing bar on one side is a difference in coverage.
An unreadable or ambiguous comparison is unknown. The two are reported
separately in `comparison.first_divergence` and `comparison.first_unknown`.
Each includes the absolute index, timestamp, classification and reason.
A null first divergence alone cannot establish agreement.

Use `comparison.page.previous` or `next` as the numeric `start`. A null
value marks the end in that direction. Each request reads current evidence,
so check the pack, dataset and time range if a tick has arrived. The page
limit is 1 to 1,000 bars. Omitting only the start centers the page on the
first difference, then the first unknown if there are no known differences,
then the latest bars. Without either parameter the original API returns
the newest 1,000 bars. Counts always describe the entire interval.

If the status is unavailable, read the reason in `unavailable`. There
is no comparison window in that case.

## Read the six categories separately

A matching decision can buy a different amount at a different price.
For example, in the 24-bar ETH fixture both buy at index 4. Paper buys
0.10696 ETH at 3048.51. Replay buys 0.10685892 at 3051.5650200. The
first different decision remains at index 10.

The window includes per-bar `attribution` plus full-interval counts and
first difference indexes under `comparison.attribution`. Unobserved state
is never different, so its index marks the first unknown row instead. It
is null only when `coverage.unobserved_rows` is 0.

| Category | What it measures |
| --- | --- |
| Data | Paired timestamps or a missing side. A timestamp cannot verify identical candle values. |
| Gate | A restriction on one side that explains the difference. |
| Decision | What the two strategies did on that bar. |
| Size | Exact quantities of all paired fills, including stops. |
| Price | Exact fill prices of those same legs. |
| Unobserved state | Whether missing or ambiguous evidence prevents a comparison. |

No fills on either side makes price and size inapplicable. A missing
counterpart or an absent price stays unknown. Coverage also counts, in
`missing_both`, due bars with no row because neither side has them. It
counts from `window.from_bar_ms`, which can be the bar forming at the
arm, before the first tick, up to the last paper tick.
`first_missing_both_ms` names the earliest. Coverage describes the
recorded comparisons. It cannot establish equal market inputs,
execution quality or performance.

## Paper order references and reconciliation

On new paper evaluations, a local file linked to the journal preserves
whether unresolved order
state blocked new entries at that time. Resolving an order later does not
remove the recorded hold. An earlier tick without an explanation remains
unknown. A recorded hold describes entry eligibility only. It never
suppresses the comparison of a protective exit.

For a newly sent market entry or exit, `paper.modeled_px` shows the
decision's price reference from the order telemetry. The simulated fill
can use a forming close and incur slippage and rounding. The replay fill
uses a different model. Compare each value separately. An older entry,
a duplicate order or a stop fill without a new market order can have no
reference. The workstation never substitutes the wallet fill for it.


A small file under `evidence/paper-ticks-v1` links these fields to the
redacted journal record and armed pack by SHA-256. A missing, corrupt or
mismatched file leaves the fields unknown. Paper execution, the wallet
and the journal remain independent of these optional files.
