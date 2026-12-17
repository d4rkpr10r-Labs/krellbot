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

Every price in the comparison must come from an open contract with no
result yet. Kalshi prices use USD and Polymarket prices use pUSD. Check
the time of the market update, the quote and the capture. Each must fall
at or after opening and strictly before closing. A pre-opening book cannot
supply a midpoint even if you view it after opening. If an earlier price
fails these checks, the comparison stops there. A valid current price can
still appear on its own.

The latest book and market must be no older than 60 seconds. A missing,
crossed, repeated or off-grid book, changed rules or fee model, an invalid native token
mapping or a gap breaks the comparison. The feed uses up to twelve
consecutive captures and records the actual start and end. Check the
timestamps before comparing two different windows.

The feed reports when the market terms were observed (`market_observed_ms`)
separately from the capture (`at_ms`) and book (`book_ms`). A fresh book
can accompany older terms. The workstation marks the snapshot expired
when either observation exceeds 60 seconds or the contract closes.
It also ages matches without depth. An expired match stays visible for
inspection with **Try on paper** disabled. Read the feed again to check
the latest evidence. The timer includes the wait for the response, so a
slow scan can show an early expiry. The workstation checks again when
you click. See [ADR 1161](adr/1161-discovery-evidence-age.md) and
[ADR 1169](adr/1169-discovery-clock.md).

## Try the selected evidence

POST the item's exact `trial` object to `/api/v1/prediction-discovery/trial`
with the workstation session and CSRF token. A null object means no trial
is available. The feed can still show public quotes while a forecast
family is held out or its eligibility cannot be confirmed. A previously
offered trial can return 409 even when the books still match. Refresh
the feed and check local research eligibility before retrying.
See [ADR 0825](adr/0825-discovery-trial-eligibility.md).

The paper trial assumes 50% YES, 10 simulated units of capital, up to five
contracts and at least two cents of after-fee edge per contract. This
neutral baseline expires an hour after the first observation. It measures
how the existing engine would respond to a hypothetical probability.
A decision needs a later book to fill. Review waiting or refusal reasons,
fees and the ordered decision digest. Simulated cash excludes any held
contract's future payout. No strategy is armed and no own forecast is
registered. Gaps and no-trade decisions remain visible.

## Use the discovery feed

Open **Markets → Discovery feed → Read watchlist feed** to inspect existing
observations on both venues. To discover other markets, search in **Browse
contracts**, expand **Scan browser results for discovery** and choose the
numbered group you want to check. **Scan group again** rechecks the exact
same IDs even if the list has changed. Allow at least 15 seconds between
checks. If only part of a group returns, check the coverage warning.

Filter by **Movers**, **New** or **Closing soon**. A single market can meet
more than one filter. Open the linked title to inspect the contract's rules.
**Try on paper** runs the neutral scenario immediately. Review the ordered
decisions, fees and cash alongside the decision digest. If another capture
changed the evidence, recheck the interval before starting another trial.
