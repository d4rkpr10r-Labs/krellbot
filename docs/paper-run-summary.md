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

A position the strategy already holds at Start is not part of the cap.
The run buys nothing until it is sold. No profit target or holding time
sells it, because the run has no buy price or first buy for it. Only the
exit rule or the stop sells it, with any trail counted from Start, so its
value can be lost as well.

## Kalshi and Polymarket

Edit the forecast, minimum edge or order limit to see the manual preview
change. An imported pack can carry three different limits. For a market
cap of 8.10, a run cap of 30 and a loss cap of 12, the run can lose at
most 8.10 in paper funds. A qualifying YES or NO decision still needs a
newer book before a fill. Unknown fees, expired forecasts or missing
depth can leave a run with no purchase. The engine checks the submitted
inputs when you press Start.
