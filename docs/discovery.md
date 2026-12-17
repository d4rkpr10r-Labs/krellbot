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

The latest book and market must be no older than 60 seconds. A missing,
crossed, repeated or off-grid book, changed rules or fee model, an invalid native token
mapping or a gap breaks the comparison. The feed uses up to twelve
consecutive captures and records the actual start and end. Check the
timestamps before comparing two different windows.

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

Removing a watch cancels pending activity notifications, including failed
deliveries awaiting another attempt. Saving the same contract again starts
a new watch. Before each send the workstation checks the exact captured
marker and the saved watch under the local watch lock, then releases the
lock before contacting the destination. A send already in progress cannot
be recalled. Older markers without a saved generation remain readable
but are ineligible for delivery.
