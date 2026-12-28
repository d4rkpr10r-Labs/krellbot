# Before this paper run

Look for the summary on the starter review, in Run and in the prediction
market setup. The same five rows cover the market, trigger, order size,
the most you can lose and reasons a trade may be blocked.

## Spot

A Dual moving average starter on the home screen uses the BTC/USD market
you picked. Its original example file names SUI/USD. The review reads
the saved version after the market choice, including any changed rules.
Returning to an unsaved starter first opens **Review paper setup**.

On a single-order plan, the percentage per buy limits the size of a
position. A stop uses the signal bar’s close. A price gap or trading
costs can make the eventual loss larger than the stop distance suggests.
Repeated trades can consume the whole simulated balance. A daily loss
limit pauses new buys.

If the saved revision has entry protections, **What can block a trade**
names each one with its length in bars, as a scheduled plan's review
does: "Its cooldown (2 bars) and stop-loss guard (4 bars) can hold new
buys after a closed trade." A lock holds new buys only, on the bar a
trade closes and that many bars after it. Exits and the stop still sell.
A cooldown follows every closed trade. A stop-loss guard, drawdown lock
or low-profit lock holds when its condition is met over its recent
trades, and every lock holds after a close whose result cannot be
confirmed ([Pack format](pack-format.md)). Closed paper trades of this
strategy on this market count, earlier runs included, so a run with none
starts with no lock. Settings the review cannot read say so. The review
shows the settings, not a lock in force: **Spot entry protections** in
the [Paper risk dashboard](paper-risk-dashboard.md) shows the last check
of each armed run.

If the summary says **Unknown**, check the saved rules and venue. A
file-only market needs a replay. A scheduled market still needs enough
closed bars, available paper cash and permission to buy.

### Scheduled plans

A recurring, scaled or timed plan (format 1.1) is reviewed the same way:
save and validate it in **Strategies**, then choose **Open in Run**. The
review lists when a buy comes due, what each buy spends with fees
included, the plan's cap, the stop and what can skip a buy. Type the paper
balance and the review shows the cap the engine will use: the plan's cap,
or the account percentage of that balance if it is less.

For a plan that buys 25 every two bars with a cap of 60 and a 10% account
limit, a balance of 1,000 gives a cap of 60: buys of 25, 25, then 10.
With 500 the cap is 50: 25, then 25. With 333.33 it is 33.333: 25, then
8.333. A skipped buy is never placed late. If the last 10 is under the
market's minimum order, it is skipped at every due bar. A new start or
applied revision starts a new cap.

One stop covers the whole position. It starts at the pack's stop rule
applied to the close of the bar that buys. It rises to the same rule at
each later close where a buy fills or the entry rule holds, and to a trail
where the plan has one and it is higher. It never moves down. A waiting
limit can fill after the rule stops holding, so a late fill sets its stop
from its own bar.

On a closed bar where an indicator in the rules has no value, the run
places no buy, cancels a waiting limit and raises the stop only by its
trail, if it has one. The exit rule cannot sell on that bar. The stop,
profit sales and a holding time still sell.

A position the strategy already holds at Start is not part of the cap.
The run buys nothing until it is sold. No profit target or holding time
sells it, because the run has no buy price or first buy for it. Only the
exit rule or the stop sells it, with any trail counted from Start, so its
value can be lost as well.

### Grid and basket plans

A grid or basket plan runs as a forward paper account, which you start
below its replay in **Strategies** or through the API
([Forward paper accounts](forward-paper.md)). Read the plan's review
first, on the same page.

A grid's cash is its `max_account_pct` of the starting cash. The review
lists each level as buy → target with its share of the grid's cash. A
level buys on the bar after one whose close is over its price and where
the entry rule held. On candles a price must be crossed, not touched. A
depth grid fills only against the recorded book. Each level's stop is set
once, when it buys, below its own buy price. It can sell on the bar that
buys, and it wins over the target on the same bar. A 100% stop, or an
average true range stop that would go below zero, sits at zero and never
sells.

A basket shows one cash balance, its targets with the quote cash (0%
when the plan names none), and the drift band in percentage points. Each
asset's stop follows the highest price paid since it last held none.

Both kinds act on the bar before. A bar where an indicator in the rules
has no value can still trade on the one before it, but after it nothing
buys or rebalances and the exit rule cannot start a sale; stops (and a
grid's targets) still sell. Near its engine limits the account closes
itself. A depth grid then sells only into recorded bids, so units the
bids never take stay held. Repeated trades can lose all the cash.
A margin plan can run as a forward paper account too, but the review
does not read margin plans, so it shows **Unknown**.

## Kalshi and Polymarket

Edit the forecast, minimum edge or order limit to see the manual preview
change. An imported pack can carry three different limits. For a market
cap of 8.10, a run cap of 30 and a loss cap of 12, the run can lose at
most 8.10 in paper funds. A qualifying YES or NO decision still needs a
newer book before a fill. Unknown fees, expired forecasts or missing
depth can leave a run with no purchase. The engine checks the submitted
inputs when you press Start.

## When the review is withheld

A review states one value for each term. Strategy text beside the
editor that names a field twice, such as two spending caps or an escaped
spelling of the same name, gets no review, order size, explained rules
or CSV export. Neither does a number too large to read, such as `1e400`.
Strategies says which and what to fix: "The same field appears twice.
Keep one value for each field, then save." Correct the text and the
review comes back.

Run reads the revision as the server parsed it, so its review states the
value Start uses. See [ADR 1117](adr/1117-ambiguous-review.md).
