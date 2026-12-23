# Discover prediction markets

The workstation discovery feed explains each match. A mover changed by at
least five percentage points in either direction between comparable YES
midpoints. The feed sorts by absolute movement, then closing time. New means
the market opened within 24 hours. Closing soon means the market closes
within 24 hours. A newly saved bookmark is not evidence of a new market.

## Local evidence

The session-protected GET `/api/v1/prediction-discovery` reads the watchlist
and archive. The CSRF-protected POST to its `/scan` route reads up to five
named public contracts without changing the watchlist. Pass one provider and
a list of distinct `market_ids`. The scan shares the local capture lock and
15-second interval. Repeating it inside that interval reads existing evidence.
It answers 409 `capture_busy` while the observation worker or another pass
holds that lock. In offline fixture mode it answers 403 `prediction_offline`
and reads nothing.

The latest book and market must be no older than 60 seconds. Older
evidence, or a capture dated after the local clock, reads as `stale`. A
missing, crossed, repeated or off-grid book, changed rules or fee model, an
invalid native token mapping or a gap breaks the comparison. The feed uses up
to twelve consecutive captures and records the actual start and end. Check
the timestamps before comparing two different windows.

The window never spans a capture gap. A failed latest read shows only
`capture_gap`. The first capture after a missed interval still shows its
midpoint and its new or closing soon match. It reads `capture_gap` until a
later capture can be compared with it.

## Try the selected evidence

POST the item's exact `trial` object to `/api/v1/prediction-discovery/trial`
with the workstation session and CSRF token. A null object means more
comparable evidence is needed. A 409 means the tape cannot be used as
selected. Refresh and inspect it again.

The paper trial assumes 50% YES, 10 simulated units of capital, up to five
contracts and at least two cents of after-fee edge per contract. This
neutral baseline expires an hour after the first observation. It measures
how the existing engine would respond to a hypothetical probability.
A decision needs a later book to fill. Review waiting or refusal reasons,
fees and the ordered decision digest. Simulated cash excludes any held
contract's future payout. No strategy is armed and no own forecast is
registered. Gaps and no-trade decisions remain visible.
