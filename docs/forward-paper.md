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

## Review a forward revision

In **Strategies**, open the saved revision and check **Before this paper run**.
Review the same five rows in **Forward paper account** before entering your
starting data. The block reasons describe a manual account. Submit a fresh
observation to advance it, even for protective exits.

- For a grid, choose one market. Read each buy → sell pair with its share
  of the starting cash budget. Candle limits require a move through the
  price. A depth grid instead needs eligible recorded bids and asks.
- A basket uses one shared wallet. Check the signal pair and the target of
  each asset, including any cash reserve. Drift is in percentage points.
- A borrowed short needs borrow rates. A perpetual needs funding rates.
  The stop uses the mark price. It sits above entry for a short and below
  entry for a long. Liquidation can occur first.

Check an unknown field against the saved execution terms. The review
does not establish eligibility or guarantee a fill. See
[ADR 1115](adr/1115-forward-plan-review.md).

## Workstation

In Strategies, open the exact saved grid, basket or margin revision and validate it.
Expand **Forward paper account**. Use **Read account** to recover an existing receipt
after reload. To begin an account, choose **Enter starting data** or paste the warm-up
JSON. Select **Start forward paper**. Enter the observation for the displayed UTC close before choosing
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
be less than 30 seconds old. Only a later, distinct book can support a fill. A skipped
sequence, a recording gap or a 30-second interval cancels both quotes before the next
match. A freeze cancels bids on the next check. A frozen offer may still sell inventory.
Risk shows cash, reserves and holdings valued at the last processed bid. Fee assumptions
use the initial paper venue rate. Global loss checks run during admission and after each
commit. Positive results cannot offset losses in other pools.

Use `close` with the last receipt to cancel quotes immediately. Supply another check
to sell existing inventory against observed bids. Keep advancing until the response
shows closed. Each advance returns only that check's transitions and the current
balance. The local maker-v1 ledger retains earlier steps and book fingerprints.

In Run's advanced view, open **Spot order books**, select the venue and pair,
then expand **Record watched pairs**. Watch and record the pair. Expand **Forward
quotes** and enter the cash, size, cap, expiry and reprice threshold. Start the
account once. Choose **Check newest book** after each new capture. Use **Read quote
account** on returning to the same market, including after stopping its watch.
Type CLOSE to cancel all quotes and request liquidation. Restore the watch if needed
and keep recording and checking until the account is closed. The risk dashboard
identifies the book bid separately from submitted closes and derivative marks.

## Enter the next close with fields

Use **Read account** after returning to the saved revision. Check the venue, market,
interval, UTC opening time and next close. Fill in the observed open, high, low, close
and volume for each named pair. The form keeps decimal text and starts each step empty.
**Process next close** submits exactly one observation under the displayed account
receipt. Check for a changed receipt before continuing.

- For baskets, provide every leg. The account supplies the same opening time for all.
- For margin, include the mark candle separately. The rate field appears when the
  account's carrying calendar requires it. Enter the signed fraction for funding and a
  nonnegative fraction for borrow. A fraction of 0.001 represents 0.1%.
- For depth grids, give bids and asks separately. Use price, a space and size on each
  line. Sort from the best level outward. Enter **none** only for a known empty side.
  A missing observation cannot establish zero depth.

Use **Enter observation as JSON** for the original manual input path. Switching
input modes clears partial values. Both paths use the same server validation.
The account response includes a read-only `next_input` description. An update cannot
replace it. A closed account has no next input.

## Start with market data fields

Once a grid, basket or margin plan is validated, open **Forward paper account** and
choose **Enter starting data**. Check the saved interval and instrument. Choose the
market for a grid with more than one option. Enter starting quote cash and trading
fees in basis points. Enter zero explicitly for a fee-free scenario.

Paste consecutive candle rows without a heading, one per line, in this order.

```text
opening_utc_ms,open,high,low,close,volume
```

Use 2–2048 rows ending at the latest closed bar. Include enough observations for
the indicators. Keep the full request within 1 MiB. Each basket series must contain
the same opening times. Enter mark candles independently for a margin account.

For a depth grid use one row per level, sorted best first, with both sides for every
candle. The book timestamp is the candle's closing time. Here is a synthetic example
showing a single bid and a known empty ask side.

```text
3600000,bid,10,2
3600000,ask,none
```

For a margin account enter the contract lot, settlement currency, maximum leverage,
maintenance and liquidation charges, and the number of bars between rates. Enter one
line per rate with the opening timestamp, a comma and the fraction. The first row
sets the carrying calendar. Include every due rate and at least one in the warm-up
window. Confirm that you checked the public terms. Krellbot checks consistency
but cannot independently verify your data source.

Review the inputs before starting. The account is local and retains its opening
settings. Switching to JSON clears partially entered values.
