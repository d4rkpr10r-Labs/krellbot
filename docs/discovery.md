# Discover prediction markets

The workstation discovery feed explains each match. A mover is a market
whose best YES bid and best YES ask both moved five percentage points or
more in the same direction across the window. A move on one side only, such
as a wider spread, does not count. New means the market opened within 24
hours. Closing soon means the market closes within 24 hours. A newly saved
bookmark is not evidence of a new market.

## Read an item

- `bid` and `ask` are the best YES bid and ask in the latest capture.
  `midpoint` is halfway between them. `at_ms` is the time of that capture.
- `market_observed_ms` is when that capture's market record was read. It
  can be older than the book (`book_ms`) and is null exactly when `at_ms` is.
- `from_ms` is the time of the oldest capture in the window. `from_bid` and
  `from_ask` are the best YES bid and ask in that capture. All three stay null
  until the window holds two comparable captures.
- `change_points` is the move the bid and the ask both made between those two
  captures. It is the smaller of the two moves when both went the same way.
  It is 0 when they did not.
- The feed sorts by the size of `change_points`, then by closing time.

## Local evidence

The session-protected GET `/api/v1/prediction-discovery` reads the watchlist
and archive. The CSRF-protected POST to its `/scan` route reads up to five
named public contracts without changing the watchlist. Pass one provider and
a list of distinct `market_ids`. The scan shares the local capture lock and
15-second interval. Repeating it inside that interval reads existing evidence.
If the observation worker or another pass holds that lock, the scan waits up
to two seconds. Then it answers 409 `capture_busy`. In offline fixture mode it
answers 403 `prediction_offline` and reads nothing.

A malformed request answers 400 `invalid_request`. A trial body over 1,024
bytes or a scan body over 2,048 bytes answers 413 `payload_too_large`. An
unreadable watchlist answers 409 `watchlist_unreadable`. An unreadable
archive answers 503 `discovery_unavailable`.

The latest book and market must be no older than 60 seconds. Older
evidence, or a capture dated after the local clock, reads as `stale`.
Each feed and scan answer states this limit in milliseconds as `max_age_ms`.
A missing, crossed, repeated or off-grid book, a book read before the market
opened, changed rules or fee model, an invalid native token mapping or a gap
breaks the comparison. The feed uses up to twelve consecutive captures and
records the actual start and end. Check the timestamps before comparing two
different windows.

A watchlist unusual-activity alert uses this same comparison. After each saved
capture of a watched market, Krellbot compares the newest two comparable
public captures taken since the market was saved, and records a move of ten
points or more in the YES midpoint. A market that reads `forecast_withheld` or
`forecasts_unavailable` records no move, and Operations neither lists nor
sends a move it recorded earlier. A scan of a market you do not watch records
nothing. See
[Operations chat alerts](telemetry.md#operations-chat-alerts) and
[ADR 0503](adr/0503-watchlist-activity-delivery.md).

A capture must have exactly the fields the archive writes. A damaged latest
capture reads as `invalid_observation` for its own market only. A damaged
older capture ends that market's window. Other markets are not affected.

The window never spans a capture gap. A failed latest read shows only
`capture_gap`. The first capture after a missed interval still shows its
midpoint and its new or closing soon match. It reads `capture_gap` until a
later capture can be compared with it.

Other reasons:

- `no_observations`: the archive holds no capture of the market.
- `not_open`: the latest capture shows the market is not open to new trades
  at the local time, for example before it opens or after it closes. An
  open market that reports a result, a settlement value or a settlement
  time also reads `not_open`. So does a market record read before the
  opening time, even if you view it after opening, or one whose payoff is
  not in the provider's own unit: USD on Kalshi, pUSD on Polymarket. An
  older capture like that ends the window.
  See [ADR 1167](adr/1167-discovery-trading-hours.md).
- `depth_unknown`: the latest capture has no book, no YES bid or ask, a
  crossed, locked or off-grid leg, or a book read before the opening time.
  The item keeps its new or closing soon match but shows no prices.
- `need_comparable_book`: no earlier capture can be compared with the latest
  one. The item shows the latest prices without a change.
- `forecast_withheld`: a locked forecast split withholds the market, or an
  event that a capture in its window names joins a withheld forecast's group,
  as for watch export. The item keeps its latest prices and its new or
  closing soon match, but shows no change, mover or trial until the split is
  revealed. See [ADR 0829](adr/0829-replay-withheld-markets.md).
- `forecasts_unavailable`: the forecast records, the holdout or a family
  link cannot be read while they could withhold the market, so no market
  offers a trial. The item keeps its latest prices.

## Try the selected evidence

POST the item's exact `trial` object to `/api/v1/prediction-discovery/trial`
with the workstation session and CSRF token. The object names the market, the
`sequence` of the latest capture in the window and the digest of the window's
evidence. Later captures do not change the window it names. It expires once
that capture is more than 60 seconds old. A null object means no trial is
offered, and the item's reason says why. A 409 `evidence_changed` means the
evidence cannot be used as selected, for example because a forecast split
locked since the read withholds the market. Refresh and inspect it again.

The paper trial assumes 50% YES, 10 simulated units of capital, up to five
contracts and at least two cents of after-fee edge per contract. This
neutral baseline expires an hour after the first observation. It measures
how the existing engine would respond to a hypothetical probability.
A decision needs a later book to fill. Review waiting or refusal reasons,
fees and the ordered decision digest. Simulated cash excludes any held
contract's future payout. No strategy is armed and no own forecast is
registered. Gaps and no-trade decisions remain visible.

## Use the discovery feed

Open **Markets** and choose **Read watchlist feed**. It reads saved
evidence for both providers and contacts neither of them. To check other
markets, search in **Browse contracts**, open **Scan browser results for
discovery** and choose a numbered group. A scan reads at most five visible
contracts from the provider, and only when you choose a group. **Scan group
again** rechecks the same IDs even if the list has changed. Allow 15
seconds between scans. The coverage line says how many contracts the scan
captured, how many were read in the last 15 seconds and show earlier
evidence, and how many could not be read. Each row gives its own reason.

Filter by **Movers**, **New** or **Closing soon**. A market can meet more
than one filter. Each row says why it matched and shows the YES bid and
ask at both ends of the window. Open the title to check the contract's
rules.

**Try on paper** runs the neutral scenario on the exact window shown. It
starts no paper run and changes no order or balance. The button turns off
once the latest book or market record is older than the feed's limit, 60
seconds, or the contract has closed. The row says which and how to read
again. A row with a match but no book ages the same way. A trial that is
already running waits for the workstation's answer, and its row shows the
expiry after that. The page counts from when it sent the read, by the
computer's wall clock or its steady clock, whichever has run longer.
Sleep, a slow answer or a clock set forward can turn the button off early.
Nothing turns it back on without a new read. The page checks again when
you click and when you return to a hidden tab. The workstation checks the
evidence again when the trial starts.
See [ADR 1161](adr/1161-discovery-evidence-age.md).
Review the ordered decisions, fees and cash beside the decision digest.
The result tests the engine on recorded books. It is not a forecast or
market performance. The local forecast holdout is checked before scoring and before returning the result.
If the evidence changed, expired or became withheld, read the feed
again. For a row from a scan, scan the group again.

The page refuses a reply that names other contracts, another window or
other terms. A lost session asks you to reconnect. A read-only Tailscale
session cannot scan or try on paper. Change its scope in Settings from a
local session. Offline sample mode cannot scan. When another capture holds
the lock, scan again in a few seconds.
