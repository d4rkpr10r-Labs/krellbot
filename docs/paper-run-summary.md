# Before this paper run

Look for the summary on the starter review, in Run and in the prediction
market setup. The same five rows cover the market, trigger, order size,
maximum loss and reasons a trade may be blocked.

## Spot

A Dual moving average starter on the home screen uses the BTC/USD market
you picked. Its original example file names SUI/USD. The review reads
the saved version after the market choice, including any changed rules.
Returning to an unsaved starter first opens **Review paper setup**.

On a single-order plan the percentage per buy limits the size of a position. A stop uses the
signal bar’s close. A price gap or trading costs can make the eventual
loss larger than the stop distance suggests. Repeated trades can consume
the whole simulated balance. A daily loss limit pauses new buys.

Under **What can block a trade**, check for any cooldown, stop-loss guard,
drawdown lock or low-profit lock in the saved revision. A two-bar lock
blocks new buys on the closing bar and the next two bars. Stops and exits
remain available. A stop-loss or drawdown check uses the available trades
in its window. The low-profit check needs the full window. Drawdown and
net profit use closed trades after fees and are measured against starting
cash. The review shows the rules. Check the latest paper decision to see
whether they blocked an order.

If the summary says **Unknown**, check the saved rules and venue. A
file-only market needs a replay. A scheduled market still needs enough
closed bars, available paper cash and permission to buy.

### Scheduled buys, scaled sales and timed orders

Select a paper plan in **Strategies**, save it as a draft and validate it.
Open it in **Run**. Review the terms above the start button. A recurring
plan with 1,000 starting units, a 10% account cap and a plan cap of 60
can allocate at most 60 in total. A cycle of 25 can spend 25, 25, then
10, including fees, if all three orders qualify. Missed slots do not stack.

A scaled plan can split one cycle into successive buys. Its profit targets
refer to the average purchase price. A trailing stop starts from the entry
close and can tighten as later bars make new highs.

In the timed example a buy check is due every five bars. A resting bid can
still fill on a later close at a modeled price of 10 or less, through the
second bar after placement. An unfilled bid then expires. The six-bar exit
clock begins at the first fill, independently of the bid deadline.

### Keeping an open position

Open **What changes if I keep an open position?** before starting a revised
schedule. If 50 has already been allocated against a cap of 60, raising
the cap to 100 leaves at most 10 for the same position. Lowering it to 30
leaves no budget for buys. Starting a new schedule when flat gives it a
fresh budget.

A new duration counts from the verified first fill. A partial profit sale
prevents further additions until the position closes. A waiting bid does
not transfer. If the original timing or purchase evidence is missing, the
workstation holds actions that need those facts. Look at the recorded
fills, protective stop and any refusal reasons before continuing.

## Kalshi and Polymarket

Edit the forecast, minimum edge or order limit to see the manual preview
change. An imported pack can carry three different limits. For a market
cap of 8.10, a run cap of 30 and a loss cap of 12, the run can lose at
most 8.10 in paper funds. A qualifying YES or NO decision still needs a
newer book before a fill. Unknown fees, expired forecasts or missing
depth can leave a run with no purchase. The engine checks the submitted
inputs when you press Start.

## If the review disappears while editing

Check that each object gives only one value for each field. For example,
two spending caps in a single schedule leave the amount unknown. Use
finite numbers and remove the extra field. The preview and CSV export
become available again when the document is readable. Review the corrected
terms before saving and validating a new revision.

In **Strategies**, **Import pack file** opens a readable document as a
new draft. The form and the next Save use the same checked fields from
the current draft. A file the editor cannot read leaves your existing
draft in place. If a previous Save finishes after the new file opens,
its result belongs to the earlier draft. Check the new draft’s label,
then save and validate it before starting a paper run.
