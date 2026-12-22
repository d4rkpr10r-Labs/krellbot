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
