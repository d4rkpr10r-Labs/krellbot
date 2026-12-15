# Forward paper

The local workstation accepts authenticated, same-origin POST requests with CSRF to
`/api/v1/strategies/drafts/{revision_id}/forward-paper`. Choose a validated grid revision.
This paper account has independent quote cash. A single operator step processes one new
closed observation. No timer, remote venue, keys, or real funds are involved.

1. Submit `{"action":"start","observation":...}` using the grid recording shape with
   2–2048 consecutive bars ending at the latest close and at most 1 MiB per request.
   Cash and fee assumptions are locked. Warm-up bars and any bar already open at start
   cannot fill. One revision has one account. Fork a distinct revision for another.
2. Read with `{"action":"read"}`. Keep the returned receipt. Check next_close_ms and
   submit `{"action":"advance","receipt":"...","observation":...}` once that bar closes.
   Supply venue, pair, timeframe and frames with just that candle and its aligned book for
   depth mode. Omit cash and fee_bps. Timestamps are opening milliseconds. Keep the exact
   interval, even when catching up. Catch-up bars a full interval late allow reductions
   only. Verify the observations yourself. Other positions never use these marks.
3. Submit `{"action":"close","receipt":"..."}` to stop future buys and request a sale on
   the first bar opening at or after the request. Keep advancing until closed. Missing bids can delay a depth sale.
   A freeze blocks new exposure and preserves exits. A freeze followed by release invalidates
   the preceding bar's instruction. Reload after a conflict before submitting another step.

After release, the first account check establishes when entries may resume. Keep
submitting all missing observations in order. Only a bar opening at or after that check
can add exposure. For example, if hourly trading resumes at 14:30 UTC, the first eligible
bar opens at 15:00 and closes at 16:00. Bars covering the pause can still process sales,
covers, funding and protective exits. Restarting the workstation preserves this boundary.
Older accounts with a prior freeze but no saved resumption time also need that first check.

Freshness is checked again before saving. A bar reaching its age limit during planning
can still reduce exposure. If your clock moves backward or an entry expires while its
receipt is being prepared, the command reports a conflict. Check the clock, read the
account and retry the same observation if it is still due. Restoring an older freeze
file cannot lower the generation already seen by an account.

Paper risk reports the account separately with observed value, cash and fees, including
any realized loss after close. Submitted marks expire according to the paper loss policy.
A stale position under a configured loss limit holds new entries. Positive returns never
offset losses on other accounts. At 100,000 bars including warm-up, an account automatically starts closing.
Keep submitting observations until the last reduction fills.

## Basket accounts

Start with a basket recording ending at the latest close. Omit frozen_ms. Forward freeze
decisions always come from the workstation. On each advance, send venue, timeframe and
series with the exact same pairs and one new closed candle per pair. The entire observation
must align or the account stays unchanged. All purchases draw from one settlement balance
after sales and fees. The risk dashboard reports the separate asset holdings in this pool.

Close requests liquidate all assets at the first opening prices after the request, even during a
freeze. A freeze by itself keeps stops and overweight sales while blocking new purchases.

## Margin accounts

Warm up with public instrument terms, synchronized trade and mark bars, and complete
rates as in margin replay. Omit frozen_ms. Each subsequent observation supplies venue,
pair, timeframe, one new trade candle in frames, one aligned mark in marks, and rates
with the single applicable rate or an empty list between rates. Public terms, initial
cash and fees are fixed at start. Verify the source yourself. Missing economics block
the whole step. No order size at the venue is implied.

Paper risk shows direction, absolute units and submitted mark. Open cost means current
isolated collateral after carrying charges. Observed value includes unrealized movement.
Free cash excludes both collateral and borrowed proceeds. Freezes still permit funding,
stops, liquidation and buy-to-cover exits. Liquidation permanently closes this account.

## Workstation

In Strategies, open the exact saved grid, basket or margin revision and validate it.
Expand **Forward paper account**. Use **Read account** to recover an existing receipt
after reload. To begin a new account paste the warm-up JSON and select **Start forward
paper**. Paste the single observation for the displayed UTC close before choosing
**Process next close**. After a conflict or timeout, read again before repeating a step.
To stop, type CLOSE and select **Request closure**. Continue until the account says closed.
Check each holding and the freshness of its submitted close or mark in Paper risk.
The separate replay control never changes this account.

## Maker accounts

POST a JSON object to `/api/v1/paper/forward-maker` through the authenticated local
session with CSRF. Include venue, pair and action. For `start`, include settings with
cash, quantity and max_inventory as fixed-point strings, lifetime in observations
and reprice_bps as integers. The market must be supported by the spot recorder and
have a known quote currency. A market has one account starting with zero units.
A close permanently retires that account. Use `read` to recover its latest receipt.

Use `advance` with that receipt to check the newest fresh local snapshot. Books must
be less than 30 seconds old. A book with an identical payload to any earlier check
cannot supply size again. Coinbase stream snapshots have no native sequence number.
When REST resumes, its number must exceed every earlier REST number in this account,
including before a restart or a close request. A refused book leaves the receipt
unchanged. Check again after the recorder receives a new book. A skipped
sequence, a recording gap or a 30-second interval cancels both quotes before the next
match. A freeze cancels bids on the next check. A frozen offer may still sell inventory.
If the book reaches 30 seconds before the check is saved, the account stays unchanged.
Use the next fresh book. You can still request closure without a book.
If the clock is earlier than the previous check, correct it and retry closure.
An older account already closing can sell only on a fresh book later than both
the last observation and the recorded close request.
Risk shows cash, reserves and holdings valued at the last processed bid. Fee assumptions
use the initial paper venue rate. Global loss checks run during admission and after each
commit. Positive results cannot offset losses in other pools.

Use `close` with the last receipt to cancel quotes immediately. Supply another check
to sell existing inventory against observed bids. Keep advancing until the response
shows closed. Each advance returns only that check's transitions and the current
balance. The local maker-v1 ledger retains earlier steps and book fingerprints.
If an older account contains an out-of-range Coinbase REST sequence number,
the account cannot open new orders or use REST depth. After requesting closure,
check a fresh, distinct stream snapshot to sell the remaining inventory.

In Run's advanced view, open **Spot order books**, select the venue and pair,
then expand **Record watched pairs**. Watch and record the pair. Expand **Forward
quotes** and enter the cash, size, cap, expiry and reprice threshold. Start the
account once. Choose **Check newest book** after each new capture. Use **Read quote
account** on returning to the same market, including after stopping its watch.
Type CLOSE to cancel all quotes and request liquidation. Restore the watch if needed
and keep recording and checking until the account is closed. The risk dashboard
identifies the book bid separately from submitted closes and derivative marks.

### Reviewing a freeze

Open **What continues?** on the entry freeze banner. The workstation lists forward
accounts separately from scheduled runs. Each row shows the venue, markets,
strategy type, direction, current account state and number of retained entry fills.
A partial fill counts once per execution. Open orders, cancelled bids and buys
that cover a short do not count as entries. Historical entries remain visible after
closure. The risk dashboard shows current holdings and valuation instead.

While the details stay open, they refresh on focus and five seconds after
each read finishes. Match accounts by the full strategy revision ID, or the
market ID for maker quotes. An unavailable report means the workstation
could not verify all the records. Check the local history before acting.
New forward accounts cannot start while a freeze is confirmed.

Use one workstation tab when releasing a freeze. The workstation rereads
the generation before it sends a request. If the freeze has changed or
cannot be verified, review the latest reason and recorded entries again.
The reread and the command are separate. A simultaneous change from
another tab or a loss rule can still occur between them.

A frozen account can reduce its position. Use the next observation in Strategies
or the next book check in Run to process outstanding exits. A maker bid from
before the freeze cannot buy after release. Checking that account clears the old
bid. Opening the summary makes no trades and contacts no provider.

### Reading balances

**Planned for bids** on a grid account shows the amount set aside for outstanding
purchases at their limit prices, including fees. Available cash excludes that amount.
A pending sale uses existing inventory. Requesting closure removes outstanding bids.
A bid still needs an eligible observation and entry authorization before it can fill.

For example, a grid with 360 in cash and 40 planned for its next bid shows
320 available. Requesting closure cancels the bid and makes the 40 available
again. Cash is still 360. Cancelling a bid does not sell the inventory.

Open cost on the grid excludes the fee. The paper result deducts fees once and
includes price changes on remaining inventory. An isolated margin account shows
the posted balance after carrying charges separately from its marked value.
The posted balance can fall below zero if the open gain still covers maintenance.
