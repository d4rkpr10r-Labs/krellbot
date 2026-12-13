# Backtest metrics

Every figure on this page comes from a backtest: simulated fills on
historical bars. None of it is market performance, and none of it is a
forecast. Research labels these figures as backtest wherever it shows them.

A research run has two sets of metrics:

- **Receipt metrics.** Total return, CAGR, maximum drawdown, return over
  drawdown, per-year returns, trade count, exposure and buy-and-hold. They
  live in the 13-key receipt (`receipt.metrics`) and are described in
  [backtest.md](backtest.md#receipt). This page does not change them.
- **Analytics.** The trade list, the risk metrics and the uncertainty of the
  per-round-trip return below. They are never part of `receipt.metrics`,
  `ResearchResult.detail` or the stored `{legacy_receipt, trace}` result. A
  research job stores them in a side-car,
  `<home>/research-analytics/<job_id>.json`, which names the job's run id
  and the `receipt_canonical_sha256` of the receipt it describes. The
  workstation serves it at `GET /api/v1/jobs/{job_id}/analytics`. Research
  shows the trade list and risk metrics under **Trades and risk** (Advanced)
  in the result, and the uncertainty beside the round-trip sample line.

Code: `src/krellbot/backtest/trades.py` (trade list),
`src/krellbot/backtest/metrics.py` (risk metrics and uncertainty, outside
`compute_metrics`), `src/krellbot/application/research.py`
(`research_analytics`, the side-car block). Reference values worked out by
hand: `tests/test_backtest_trade_excursions.py`,
`tests/test_backtest_risk_metrics_reference.py` and
`tests/test_research_trade_uncertainty_reference.py`.

## Compare separately funded portfolios

In Research, under **Shared-capital backtest**, tick **Separate capital
pools**. Add the saved revisions and datasets of one venue, quote currency
and interval, set **Pool starting capital** in that pool's quote currency,
and select **Save pool**. Repeat for each pool. Packs you have not saved run
as the last pool. One study holds at most 16 packs across its pools.

Every pool shares the window and any fee or slippage you set; otherwise
each pool's fee follows its venue's default. Inside a pool the packs share
one balance exactly as an ordinary shared-capital backtest does: bars must
align, markets must be distinct, and the first pack in order is funded first
on a bar. No pool funds another. For example, nine hourly Kraken USD packs
can compete for one USD balance while a four-hourly Coinbase USDC pack spends
its own. Two pools on one venue, quote currency and interval are refused
(`duplicate_pool`): their packs belong in one pool.

Every pool is read and checked (revisions, markets, datasets, gaps, the
window and holdout locks) before any pool is scored. A refusal names its
pool, such as "Pool 2. Pack 1: its dataset has gaps.", and nothing is
scored. A pool the engine refuses, a cancel, the 15-minute wall-time limit
or a restart likewise ends the whole study with no pool's result kept. A
pool over a locked holdout stops the study, and a portfolio never records a
holdout reveal. Like every portfolio job, a study runs alone.

**Inspect pool** names each pool by venue, quote currency and interval,
with its starting and final equity in its own currency, and shows that
pool's figures, fills, unfunded entries and fill model at its own interval.
If the model list is missing, reordered or disagrees with a pool's run ID
or interval, the model is unknown and the ledger figures are still readable.
Nothing is converted, summed or moved between pools, and there is no
combined return: compare pools side by side. Pools can cover different bar
counts inside the window, so check each pool's bars before comparing
percentages. Each pool keeps its own run ID; the study ID binds every pool's
run inputs in order, so changing a pool, its packs or its capital, or the
order of the pools, changes it. Related research on a pack lists a study
once, by its study ID.

API clients send `profile: "pools_v1"` on `research.portfolio`, with a
`pools` list in place of the top-level `packs` and `starting_capital`. Each
pool holds exactly `packs` and `starting_capital`, in the ordinary format;
`from_ms`, `to_ms`, `fee_bps`, `slippage_bps` and `slippage_mult` stay at the
top. Any other field, such as a fill model or a holdout, is refused before
the job is saved. The stored study lists each pool's pack count in
`pool_sizes` and each pool's own portfolio document under `result.pools`, in
order; its own capital, quote and figures are null. Its fill-model receipt
has one row per pool, at that pool's run ID. A study file that is not whole
reads as unavailable, never as one of its pools. Without the profile a
request is the single shared ledger it always was, with its eight-pack
limit, result format and run IDs unchanged. See
[ADR 0713](adr/0713-independent-portfolio-ledgers.md).

## Fee totals and fee impact

Fee totals, the zero-cost rerun (gross return) and the rerun at twice the
fee and slippage are the costs block from M28.9: `cost_assumptions` and
`ResearchService.run_with_cost_reruns` in
`src/krellbot/application/research.py`, served at
`GET /api/v1/jobs/{job_id}/costs` and shown in the Research Costs panel.
That is the only derivation of fee totals and fee impact. The trade list
below shows each round trip's own fees, read from the same per-record fill
legs as the costs block's total. So the Costs panel's total fees equal the
round trips' fees plus the entry fee of a position still open at the end.

## Trade list

### Fill legs

The engine keeps one fill slot per bar (`BarRecord.fill`). When a fresh long
is stopped on its own entry bar, that slot holds only the stop. The entry
leg is rebuilt exactly as the engine priced it: the bar's open times
`1 + slippage`, the stop's quantity, and the fee on that cost. Every bar's
legs must reproduce the ledger's cash and quantity after the bar. If any bar
does not, the trade list is `null` (with its statistics), never a guess.

The costs block and the trade list read these legs per record
(`backtest/trades.record_legs`), so they count the same fills. The research
fills side-car (`GET /api/v1/jobs/{job_id}/fills`, the selected-bar detail)
keys the same legs by bar timestamp. On data that repeats a bar timestamp it
keeps only the later bar's legs; that is a known gap, recorded in
`docs/milestones/PARKING.md`.

### Round trips

A round trip is one position from the buy that opened it to the sell that
closed it. For each one:

| Field | Meaning |
| --- | --- |
| `entry_ts_ms`, `exit_ts_ms` | The bars whose fills opened and closed the position. |
| `bars_held` | Bar closes the position was held through: exit bar minus entry bar. A stop on the entry bar holds through none (0). |
| `qty` | The quantity bought and sold (the engine always sells the whole position). |
| `entry_price`, `exit_price` | Fill prices, slippage included. |
| `entry_fee`, `exit_fee`, `fees` | The fee on each fill and their sum. |
| `exit_kind` | `stop` or `signal`. |
| `planned_stop` | The stop the entry signal set: `target.stop_price` on the bar before the entry bar, as the decision trace shows it. |
| `stop_fill` | For a stop exit, the realized fill: `min(stop, open) * (1 - slippage)` on the bar that triggered it. `null` for a signal exit. |
| `net_pnl` | Exit proceeds less both fees less the entry cost, in the quote currency. |
| `return_pct` | `net_pnl / (qty * entry_price + entry_fee) * 100`: the return on what the entry spent. |
| `mae_price`, `mae_pct` | Maximum adverse excursion: the lowest price seen while held, and `(price / entry_price - 1) * 100`. |
| `mfe_price`, `mfe_pct` | Maximum favourable excursion: the highest price seen while held, as a percent the same way. |

**Excursion inclusion rule.** Every bar from the entry bar to the bar before
the exit bar gives its low and high: the entry fills at the entry bar's
open, so that whole bar follows it. The exit bar gives only prices known to
come before the exit: its open, and for a stop the stop's base price
`min(stop, open)`. Its high and low may have come after the position left,
so they do not count. A stop on the entry bar therefore gives that bar's
open and its stop base price only.

MAE and MFE are signed and measured from the entry fill price, slippage
included. A trip held through at least one close counts the entry bar's
low; a trip stopped on its entry bar counts that bar's open. Either price is
at or below the entry bar's open, which is at or below the fill when
slippage is 0 or more, so MAE is not above 0. That rests on the data being
consistent (each bar's low at or below its open), which the CSV reader does
not check. MFE can be below 0 when the price never traded above the fill.

### Open position and missed entries

A position still held at the last bar is reported as `open_trade` (entry,
bars held through the last close, planned stop, excursions over every bar
through the last). It is not a round trip and is left out of every trade
statistic.

A buy whose quantity rounds down to zero (the budget bought less than
0.00000001) bought nothing. It is a missed entry (`missed_entries`: the bar
it would have filled on and the price it would have paid), never a trade.

## Risk metrics

### Per-bar returns and annualization

The per-bar return is `r_t = equity_t / equity_(t-1) - 1` for every bar after
the first, from the backtest's equity at each close. A run with `n` bars has
`n - 1` returns (`return_count`).

Returns are annualized by timeframe. Crypto trades around the clock, so a
year is 365.25 days of bars, as for CAGR:
`bars per year = 365.25 * 86,400,000 / bar length in ms`. That is 8766 for
`1h`, 2191.5 for `4h` and 365.25 for `1d`.

The risk-free rate is 0.

| Metric | Definition |
| --- | --- |
| `volatility_pct` | Sample standard deviation `s` of the returns (`n - 1` denominator), times `sqrt(bars per year)`, times 100. |
| `sharpe` | `mean(r) / s * sqrt(bars per year)`. |
| `sortino` | `mean(r) / d * sqrt(bars per year)`, with the downside deviation `d = sqrt(sum(min(r, 0)^2) / n)` over all `n` returns (target 0). |

All three are `null` with fewer than two returns, an unknown bar length, or
an equity at or below 0 on any bar but the last (the next return would
divide by it). Sharpe is `null` when `s` is 0, and Sortino when no return is
below 0 (then `d` is 0). A volatility of 0 is a real 0.

### Longest drawdown duration

`longest_drawdown` is the longest stretch under a running equity peak, in
bars: from the last bar at the peak (`start_ts_ms`) to the first bar back at
or above it (`end_ts_ms`, `recovered: true`). A bar equal to the peak is
back at it and becomes the new peak bar. A drawdown still open at the end
runs to the last bar (`recovered: false`). Of two equal spells the earlier
is kept. With no bar below its peak, `bars` is 0 and the other fields are
`null`. The receipt's `max_drawdown_pct` is the depth; this is the length.

### Trade statistics

These come from the trade list above and nowhere else. Net profit is after
both fees. A win is a round trip with a net profit above 0, a loss one below
0; a breakeven trip is neither.

| Metric | Definition |
| --- | --- |
| `trade_count`, `wins`, `losses` | Closed round trips, and how many won and lost. |
| `win_rate_pct` | `wins / trade_count * 100`. |
| `profit_factor` | Gross profit (sum of winning net profits) over gross loss (the size of the sum of losing net profits). `null` with no losing trip; 0 with no winning one. |
| `expectancy` | Mean net profit per round trip, in the quote currency. |

All are `null` when there are no round trips, and when the trade list itself
is `null`.

### Uncertainty of the per-round-trip return

`uncertainty` describes how much the round trips' returns vary, and how
precisely their mean is pinned down by this one sample. It reads the trade
list above and nothing else: the return of a round trip is its `return_pct`,
the return on what the entry spent, after both fees, in percent.

With the `n` closed round trips' returns `r`:

| Field | Definition |
| --- | --- |
| `round_trips` | `n`, the closed round trips. |
| `mean_return_pct` | `mean = sum(r) / n`. `null` with no round trip. |
| `stdev_return_pct` | The sample standard deviation `s = sqrt(sum((r - mean)^2) / (n - 1))`. `null` with fewer than two round trips. |
| `stderr_return_pct` | The standard error of the mean, `se = s / sqrt(n)`. `null` with fewer than two round trips. |
| `interval` | From 30 round trips on: the 95% interval for the mean, `mean - 1.96 * se` to `mean + 1.96 * se` (`low_return_pct`, `high_return_pct`, with `confidence_pct` 95, `z` "1.96" and `method` "normal_approximation"). `null` below 30. |
| `interval_note` | Below 30 round trips, exactly `too few round trips for an interval (N)`, with `N` the round trips; `null` when there is an interval. |

`stdev_kind` is `sample` and `min_round_trips_for_interval` is 30, so the
block says which rule it followed.

- **Sample, not population, standard deviation.** The round trips are a
  sample of the trades the strategy could make, not every trade it ever
  will. Dividing by `n - 1` (Bessel's correction) estimates the spread of
  that process without the downward bias dividing by `n` has; with few
  trips the difference matters. Volatility above uses the same rule.
- **z = 1.96.** The two-sided 95% quantile of the standard normal
  distribution (1.959964…), to two places.
- **Why 30.** The interval leans on the normal approximation to the
  sampling distribution of the mean (the central limit theorem). Below 30
  round trips that approximation is not trusted, so no interval is given,
  rather than one that looks more certain than it is.
- **Open position and missed entries.** A position still open at the last
  bar has no realized return and is not a round trip; a missed entry
  bought nothing. Neither is counted, here or in the trade statistics.
- **Equal returns.** When every round trip returned the same, `s` and `se`
  are 0 and the interval has zero width. That says the sample did not vary,
  not that the mean is certain.
- **What the interval is not.** It is about the mean return per round trip
  in this backtest's own sample. It assumes the round trips are independent
  draws from one distribution, which compounding position sizes, changing
  markets and overlapping signals can break, and it does nothing about a
  strategy chosen because it looked good on this data. It is not a forecast
  and not a range for future or live results.

The whole block is `null` when the trade list is `null`. A side-car written
before this block existed has no `uncertainty` key; it still loads, and
Research shows the uncertainty as unavailable.

Research shows the block in one line beside the round-trip sample line,
labelled simulated, for example: "Simulated return per round trip, 64 round
trips: mean 0.50%, standard deviation 2.00%, standard error 0.25%; 95%
interval for the mean 0.01% to 0.99% (normal approximation)". The sample
line itself still says no statistical confidence is computed for the
receipt's figures, which stays true: the interval is for this mean only.

## Seeded backtest study

Open **Seeded backtest study** under a completed research result, enter a
seed from 0 to 4294967295 and choose **Run study**. Compare the same seed,
receipt and study input hashes across workstations. The authenticated read
`GET /api/v1/jobs/{job_id}/statistics/{seed}` requires a local backtest,
its matching run record and trade sidecar, and a digest of its original
trades and decision trace. It does not submit a job,
reveal a holdout or promote an experiment.

At completion the workstation records a SHA-256 digest under
`research-statistics/` that binds the job, run and receipt to the ordered
study inputs. A study checks those inputs before making any draws. A
missing or inconsistent digest, changed trade or changed trace returns
`404 statistics_unavailable`. This detects changed or damaged files. It
does not prove where they came from. Someone able to replace all of the
local files could also replace the digest.

Jobs from earlier versions keep their receipts and analytics. They have
no digest from the original run, so Krellbot cannot check a study from
those files. Start a new development backtest instead. No study request
rewrites the old run. See [ADR 1166](adr/1166-resampling-evidence.md).

- **Trade order.** Take the largest drop from a prior peak in cumulative
  net profit in quote units, starting at zero, after each closed trade.
  Monte Carlo shuffles those amounts 1,024 times without replacement and
  reports the 95th percentile of that decline. Fixed amounts ignore how
  capital and sizing could change with the path.
- **Mean return.** Draw the same number of completed trades with replacement
  1,024 times. Report the 2.5th and 97.5th percentiles of their sample
  mean net return percentages. Both studies use nearest ranks and need
  two trades. Small samples and dependent trades can mislead.
- **Entry rule.** Exclude warm-up and the last decision. A hit means a next
  observed bar closed above its open after an entry target. Count targets
  even when already invested. Compare those hits against every circular
  alignment of the next-bar outcomes, up to 1,024 alignments. For longer
  series include the original and 1,023 distinct random shifts. The one-sided
  p-value counts alignments with at least as many hits, divided by alignments
  tested. Circular shifts retain clustering and assume a stable null process.
  No variation in targets or directions means unknown. Gaps can separate
  adjacent observations. This tests direction only and ignores fills, costs
  and how many rules the researcher tried.

A missing completed-trade record is different from a known sample of
zero or one trade. Both withhold drawdown and bootstrap estimates. The
workspace can still show entry timing when the trace supports it.
If a response contradicts itself, the workspace withholds the report.
It checks that losses are nonnegative, interval endpoints are in order,
and event counts fit the eligible observations. The p-value must equal
the extreme count divided by the shift count, exactly or rounded to at
least five decimal places. These checks use the recorded digits before
display rounding.

Study inputs bind the complete trade list and decision trace to a digest.
This identifies local inputs without authenticating their origin. A changed
seed can change the estimates without changing the backtest. No statistic
is a forecast or approval to trade.

## Number format and determinism

Prices, money, returns and ratios are exact Decimal text on the wire (plain
digits, never exponent notation); counts, bars and timestamps are integers.
Every figure is computed with Decimal under a fixed 28-digit context
(half-even rounding), so the same run gives the same digits on every
machine. Square roots (volatility, Sharpe, Sortino, the standard deviation
and standard error) are Decimal's own `sqrt` in that context: correctly
rounded to 28 significant digits, half to even, whatever context the
caller runs in. The screen rounds through `frontend/src/components/format/`: two
places for percents and ratios, the quote's cents for money, up to 8 places
for prices. Wherever it shows a value rounded, the exact one is in that
value's title.

## Assumptions and limitations

- **Simulated fills.** Fills follow the engine's rules in
  [backtest.md](backtest.md#fill-rules): signals fill at the next bar's open,
  stops fill on the triggering bar at `min(stop, open)`, slippage is a fixed
  number of basis points, and the fee is the same taker fee on every fill.
  There is no spread beyond slippage, no partial fill, no queue position, no
  market impact and no funding. Real fills can be worse.
- **Bar data only.** The order of prices inside a bar is unknown. That is
  why the exit bar's high and low are left out of the excursions, and why a
  stop is assumed to fill at the stop or the open, whichever is lower.
- **Short samples are noisy.** Volatility, Sharpe and Sortino from a short
  window, or from few trades, can swing widely with one bar or one trade.
  No statistical confidence is computed for them. The only interval here is
  the one above, for the mean per-round-trip return, from 30 round trips
  on.
- **Size-dependent money figures.** Net profit and expectancy are in the
  quote currency and depend on the starting cash and on compounding: each
  entry spends up to `max_account_pct` of the equity at the time.
- **Gaps and repeated bars.** Every figure here counts the bars that are
  present, not the time that passed. A run that allows gaps (`allow_gaps`)
  measures returns between consecutive bars that are present, so a missing
  stretch is one longer return, not several, and annualizing still assumes
  evenly spaced bars. `bars_held`, `return_count` and `longest_drawdown.bars`
  also count bars present: across a gap they understate the time elapsed,
  and a repeated bar timestamp counts as a bar of its own.
- **Past is not future.** A backtest describes one path through past data.
  It does not predict live or paper results.

## Development or confirmation label

Every research run record (M29.1) has a label, which Research shows in the
result's provenance strip (**Development or confirmation**) and in each
batch member's row. It is not a metric. It is derived on every read from the
run record and, for a failed job, the error code its job file stores beside
the record (`src/krellbot/research/run_label.py`); it is served at
`GET /api/v1/jobs/{job_id}/label`, with each member's label for a batch. It
is never written into the record, so the record's bytes, its key set and its
`run_id` (which hashes the 13 run inputs only) are unchanged, and a record
written before labels existed reads the same label a new one does.

- `confirmation — holdout revealed N times` (`1 time` for N = 1): the run
  is on record as a reveal of the locked holdout
  (`holdout_reveal.recorded` is `true`, with an integer `count` of at least
  1), whatever its request echoes, so a recorded reveal is never hidden. N
  is that count: how many times the holdout had been revealed when this run
  revealed it, this reveal included. A reveal on record counts whatever
  state the job ended in.
- A run that asked for confirmation (`request.confirmation` is `true`) and
  has no reveal on record is not labelled a confirmation:
  - `confirmation refused — no reveal recorded` when the job failed with a
    refusal code (for example `holdout_not_locked` or
    `confirmation_outside_holdout`);
  - `confirmation failed — no reveal recorded` when it failed otherwise:
    the runner raised (`job_failed`), returned no result
    (`missing_result_ref`), the reveal could not be saved
    (`holdout_lock_not_saved`), or no error code is known;
  - `confirmation cancelled — no reveal recorded` when it was cancelled;
  - `confirmation not recorded — no reveal recorded` in any other state.
- Every other run is `development`. Batch members always are: a batch
  refuses `confirmation`.

A job a restart interrupted keeps no request (requests are never
persisted), so its record names no confirmation and it reads `development`.
That label says only what the record kept. If Krellbot stopped after a
confirmation run's reveal reached the holdout lock store and before the
job's file was saved, the lock store still holds that reveal under the
job's id, and the next confirmation counts it. The holdout-locks route,
`GET /api/v1/research/holdout-locks/{strategy_id}`, is the source for
reveals.

## Parameter and cost sweep

A sweep (`research.sweep`, in Research under Advanced) runs one strategy
over a grid: every variant of the values its pack declares under
`parameters` (see `docs/pack-format.md`), crossed with up to 9 cost
scenarios, each a distinct `{fee_bps, slippage_bps}` pair of whole basis
points from 0 to 1000. Without scenarios it runs at the request's own fee
and slippage. Every figure is a simulated backtest, never market
performance (`src/krellbot/application/research_sweep.py`).

- **Trials.** One trial is one variant at one cost scenario: the variants in
  declared order (the first parameter varies slowest), each at every
  scenario in the order listed, with ids `t01`, `t02`, and so on. A
  variant's trial at the first scenario is an ordinary research run; its
  trials at the other scenarios are the costs rerun of
  [Fee totals and fee impact](#fee-totals-and-fee-impact) at those costs.
  Every trial scores the dataset bytes the sweep read when it started; one
  that read other bytes keeps no result (`dataset_changed`).
- **Caps.** At most 64 trials (the pack format's 64-variant cap), refused
  with `sweep_too_large` before any job exists. Trials run one at a time
  inside the one job, or a few at a time in its trial workers (below), so
  the job queue's limits are unchanged. A sweep may
  start trials for 15 minutes of wall time: the limit is checked before
  each trial, and a trial already running finishes, because a backtest is
  never cut short. The holdout run follows a sweep that ran every trial,
  so a sweep can overrun the limit by one trial plus its holdout run. A
  sweep that reaches the limit records the trials it did not reach as
  cancelled (`sweep_time_limit`), chooses no best trial and scores no
  holdout.
- **Trial workers.** With `KRELLBOT_RESEARCH_WORKERS` at 2 to 4 (see
  [Parallel research jobs](#parallel-research-jobs)), a grid of more than
  one trial is scored in that many separate processes, never more than the
  computer's processors or the grid's trials. The sweep still runs alone,
  so no other job starts processes beside it. Each process scores one
  trial at a time, writes nothing, and hands back the trial's result and
  the bars it scored. The job records the trials in the planned order, and
  only once every process has ended does it choose the best trial and
  score the holdout. So when the sweep completes, its trials, ledger,
  receipts, best trial (ties included) and holdout are the same as with one
  worker. A Bayesian search, a request that declares holdout bounds and a
  grid of one trial run in the job itself, one trial at a time. A cancel,
  the time limit, a process that fails to return a trial and processes
  that cannot start are handled as for an expanded walk-forward (see
  **Trial workers** under
  [Walk-forward evaluation](#walk-forward-evaluation)). Trials sent ahead
  read the dataset and the lock file sooner than one worker would, so a
  dataset that changes, or a lock another Krellbot sets, while the sweep
  runs can refuse fewer of them; the holdout check still reads the bars
  every trial scored. Each process holds its
  own copy of the code and the bars it reads, so memory use grows with the
  workers. Starting the processes takes time, and no speed-up has been
  measured, so a small grid may not finish sooner. Without the setting,
  with one worker or in a frozen build, trials run one at a time as before.
- **Selection.** The request names one receipt metric before the run:
  `total_return_pct`, `cagr_pct` or `return_to_dd` (higher is better), or
  `max_drawdown_pct` (lower is better; it is the drop, as a positive
  percentage). The receipt's other metrics are refused: `trade_count` and
  `exposure_pct` have no better direction, and `per_year` and
  `buy_and_hold` are not one number. The best trial has the best value
  among the trials at the first cost scenario; choosing across scenarios
  would only pick the cheapest costs. A trial that did not succeed, or
  whose value is null (`cagr_pct` under a day, `return_to_dd` with no
  drawdown), is never best. A tie goes to the earliest trial.
- **Neighbours.** For each declared parameter, the trials one declared step
  away from the best: the values next to the best one in the declared,
  ascending list, every other value and the cost scenario as the best
  trial's. The first or last value listed has no neighbour on that side.
- **Best per cost scenario.** The trial each scenario would choose, by the
  same rule.
- **In-sample, then the holdout once.** Every trial meets the strategy's
  locked holdout as any research run does, so a trial whose window touches
  it is refused (`holdout_overlap`): the best is chosen on in-sample data
  only. Once every trial has run, the locked holdout is scored exactly once,
  for the best trial's variant at its costs, over the lock's own bounds,
  and recorded as a reveal (see the label above). A strategy with no lock
  gets no holdout run and no reveal, and the sweep says so. A lock another
  Krellbot on the same home set while the sweep ran can cover bars a trial
  already scored (any trial's bars, whatever bytes it read); then, or when
  the bars a trial scored cannot be known, the holdout is refused before
  any run (`best_trial_scored_holdout`), with no reveal and no confirmation
  label, because the selection is not shown to be in-sample for that lock. A cancel that
  lands after the reveal was recorded stops nothing; the job reads
  cancelled and the sweep says so in a note. The sweep job's own label
  (`GET /api/v1/jobs/{job_id}/label`) is its holdout run's, or
  `development` when it made no holdout run.
- **The ledger.** Every trial, failed and cancelled ones included, is in
  `<home>/research-sweeps/<job_id>/`: `ledger.json` holds one
  `research.experiments.record_trial` record per trial (four fields, the
  job id as its experiment) and `results.json` each trial's run record and
  receipt metrics, keyed by trial id. A cancel stops between trials; the
  trial in flight keeps no result, and every trial not reached is recorded
  cancelled with the inputs the sweep resolved for it, so every trial counts
  toward the run record's variants tried. `GET /api/v1/jobs/{job_id}/sweep`
  serves it all, with each trial's label.

### Bayesian search on development data

Turn on **Bayesian search** in Research → Parameter and cost sweep and
give a variant budget from 1 to 64. The `research.sweep` request then
carries `"optimizer": {"model": "gp_ucb_v1", "budget": 8}`
(`src/krellbot/application/bayesian_sweep.py`, ADR 0712). Instead of every
declared variant, the search runs at most the budget of them, chosen one
at a time, each at every cost scenario. A grid with fewer variants than
the budget runs each of them once.

- **Refused before any job exists.** An optimizer that is not an object
  with exactly `model` and `budget`, another model, or a budget that is not
  a whole number from 1 to 64 is refused (`invalid_optimizer`), as is an
  optimizer on any job kind other than `research.sweep`. The smaller of the
  grid and the budget, times the cost scenarios, must be at most 64 trials,
  and a grid over 64 variants is refused whatever the budget
  (`sweep_too_large`). So a grid too large to sweep in full can still be
  searched: 64 variants at 3 cost scenarios is 192 trials, but a budget of
  4 runs 12.
- **How it chooses.** Before each proposal, the scores so far under the
  first cost scenario are rescaled to −1 to 1, the better direction
  positive (lower is better for `max_drawdown_pct`, higher for the rest;
  equal scores all read 0). A Gaussian process over the variants' positions
  in the declared lists gives each untried variant an estimate and an
  uncertainty, and the search proposes the one with the highest estimate
  plus 1.5 times its uncertainty. Equal bounds go to the earliest variant in
  declared order. Only a first-scenario trial that succeeded with a finite
  value informs later proposals. A failed or refused trial, or a null
  value, informs nothing, and no variant is proposed twice. With no score
  yet, every variant is equally uncertain, so the earliest one is next. The
  arithmetic is Decimal in a fixed context, so the same development scores
  give the same proposals on every platform and Python version.
- **What it records.** Each proposal lists the trial it started, how many
  earlier scores informed it, its estimate and uncertainty (12 decimal
  places) and its bound (13). Scores are rescaled at each proposal, so
  figures cannot be compared between proposals. Trial ids number the trials
  in the order they ran. A proposal and its trials, still `not_run`, are
  saved before its first trial runs. Only proposed variants become trials,
  in the ledger and in variants tried.
- **Cancel, time limit and restart.** These work as in a full sweep, but
  only for the trials the search proposed. Both are checked before each
  proposal is made as well as before each trial. One seen between proposals,
  or before the first, stops the search there: no further proposal is
  recorded, so no variant that never ran counts as tried. One seen during a
  proposal's trials records the rest of them cancelled and proposes nothing
  more. A restart reads interrupted, with each proposal saved and the last
  one's trials that never ran still `not_run`.
- **The holdout is never scored.** The search steered itself by
  development results, so it never runs a confirmation, scores a holdout
  or records a reveal. A search sent with `confirmation: true` is refused
  before any job exists (`invalid_sweep`), in words that say a search never
  scores a holdout. Every trial still meets the strategy's locked holdout,
  if one exists, before it runs, as any research run does, and a trial
  whose window touches it is refused (`holdout_overlap`). Declared holdout
  bounds are locked as in any run: when a trial that declared them
  succeeds. Changing only the holdout's bars changes nothing the search
  proposes or scores.
- **The lock is read again when the search ends.** When the search ends
  (finished, cancelled or at the time limit), the lock for its strategy and
  market is read once more, and the holdout entry says only what is then
  true:
  - No lock: `no_lock` (`holdout_not_locked`), the code a full sweep gives,
    in words for a search. Declared bounds that no trial locked, because
    none succeeded, read the same way.
  - A lock file that cannot be read: refused (`holdout_locks_unreadable`),
    whether or not a trial succeeded.
  - A lock over bars a trial scored: another Krellbot on the same home can
    lock a holdout while the search runs, over bars a trial already scored.
    Once a trial has succeeded, the lock is checked as a full sweep checks
    it before scoring. If it covers bars a trial scored, the entry is
    refused (`best_trial_scored_holdout`) and says the lock was set while
    the sweep ran. If some trial's bars cannot be known (a trial failed, or
    the dataset changed) while a lock exists, it is refused in the same code
    and says so, as a full sweep's is.
  - Any other lock: not scored (`optimizer_development_only`), saying a
    holdout is locked and covered no bars a trial that succeeded scored.

  In every case nothing is scored and no reveal is recorded.
- **What it cannot show.** The best is picked, by the selection rule above,
  among the variants the search proposed, from the same development results
  that steered it, so it is optimistic. The result says so right after the
  best, outside the proposals' record. A variant it did not propose never
  ran and could score better. A neighbour step the search did not propose
  has no trial. A small budget can miss the best variant of the grid. Omit
  `optimizer` to run every variant and score the locked holdout once.

Research shows a search's result only when it agrees with how a search
runs (`frontend/src/features/research/client.ts`); otherwise the whole
result is unavailable rather than a table that could mislead. Among what it
checks: each proposal's prior-score count is the earlier proposals whose
first-scenario trial succeeded with a score, and its figures are at the
fixed scale above, with an uncertainty from 0 to 1. Its holdout entry,
written when the search ends, is one of those above, with no score, run or
reveal. The best, if any, is at the first cost scenario, and a neighbour
names a trial only at the best's scenario. Each cost scenario's best is at
that scenario, listed at that scenario's own costs. Each trial is listed at
its cost scenario's fee and slippage. Where the scenario names a fee or a
slippage, the trial's run record names no other; where it names none, the
trial runs at the engine's default, which its record may name. No two
trials share a trial id, no trial is labelled a confirmation, and no
trial's run record asked to confirm or carries a reveal. **Load sweep**
reads the same job again and never sends another search.

## Walk-forward evaluation

A walk-forward (`research.walk_forward`, in Research under Advanced, beside
the sweep) runs one strategy through rolling in-sample and out-of-sample
folds over the sweep's grid
(`src/krellbot/application/research_walk_forward.py`). Every figure is a
simulated backtest, never market performance.

- **Folds, in bars.** The window is the request's `from_ms` and `to_ms` (the
  whole dataset when it sends none). Its bars are the distinct bar
  timestamps in it, so a repeated timestamp is one bar. With
  `in_sample_bars` I and `out_of_sample_bars` O, fold k (from 1) has the I
  bars starting at bar (k - 1) * O as its in-sample window and the O bars
  right after them as its out-of-sample window. The out-of-sample window
  starts at the first bar after the in-sample window ends, so the two share
  no bar (`research.holdout.assert_disjoint`'s closed-interval rule). Folds
  roll by O bars, so out-of-sample windows abut and never overlap. A window
  of N bars makes (N - I) // O folds; the bars after the last full
  out-of-sample window, fewer than O, are not used, and the plan says how
  many (`unused_bars`).
- **Each fold.** The sweep's grid runs on the in-sample window, the best
  trial is chosen by the sweep's rule (see Selection above), and that
  variant, at its costs, is scored once on the out-of-sample window. Every
  fold's trials are in the sweep's trial ledger.
- **Gap and aggregate.** A fold's gap, for each selectable metric, is the
  chosen trial's in-sample value less its out-of-sample value. The
  aggregate, for each metric, is over the folds whose out-of-sample run
  scored and that have both values: the in-sample mean, the out-of-sample
  mean, and the gap's mean, which is the first less the second. All three
  are `Decimal` under the 28-digit context of the risk metrics, from each
  receipt metric's shortest decimal spelling, and are sent as exact text.
  There is an aggregate only when every fold ran; a cancel that lands after
  the last fold stops nothing, and the walk-forward says so in a note. When
  the in-sample and out-of-sample windows hold different numbers of bars,
  their figures are not like for like (a total return over 6 bars against
  one over 4), and Research says so beside the gap.
- **Default caps.** At most 8 folds and at least one; each fold's grid is a sweep's
  (at most 64 trials and 9 cost scenarios); so at most 512 in-sample trials
  and 8 out-of-sample runs. One run at a time inside the one job, and 15
  minutes of wall time for the whole walk-forward, checked before each
  trial and each out-of-sample run. Requests outside the caps are refused
  before any job exists, with the arithmetic. The grid's size is checked
  before the pack is linted; a pack that then fails lint, or nests too deep
  to lint, is refused `invalid_pack` before any job exists.
- **Expanded walk-forward.** Tick **Expanded walk-forward** or send
  `profile: "expanded_v1"` to allow up to 16 folds and 256 trials a fold,
  in the same 15 minutes. Nothing else changes. Without it, every cap,
  file and response stays as above. The pack still declares at most 64
  variants. A trial is one variant at one cost scenario, so 64 variants at
  four fee/slippage pairs in basis points (`10/5, 10/10, 20/5, 20/10`) make
  256 trials. The first pair picks each fold's choice. Leave the pairs
  blank to use the setup's costs. A 17th fold, or more than 256 trials a
  fold, is refused before any job exists, with the arithmetic. It takes
  much longer: one fold of 256 trials on 1,250 synthetic bars took 13.5
  seconds in one run.
  More trials raise the chance that the best one won by luck. Every
  figure is still a simulated backtest, never market performance.
- **Expanded progress files.** After each expanded trial Krellbot writes
  one small progress file for that trial's block of 16, not the whole
  ledger and folds. Each fold boundary writes both in full and deletes the
  progress files. A read uses a progress file only whole, and only when it
  is a regular file that matches its digest, its job, its place and the
  trials planned there. It ignores any other file. The fold then reads as
  the run had recorded it at its last good trial, with each trial counted
  once. A read while the job runs reads the full save again after the
  progress files, so it never shows fewer trials than an earlier read. A
  restart never resumes the job and never scores anything.
- **Trial workers.** With `KRELLBOT_RESEARCH_WORKERS` at 2 to 4 (below),
  an expanded walk-forward scores each fold's in-sample trials in that
  many separate processes, never more than the computer's processors.
  Each process scores one trial at a time and writes nothing. The job
  records the trials in the planned order, picks each fold's variant and
  runs every out-of-sample run itself. So when the study completes, the
  ledger, receipts, digests and trial ids are the same as with one worker.
  A request that declares holdout bounds scores its trials one at a time
  in the job itself. A process never records a lock or a reveal; a lock
  already set still refuses any trial over it. If a process fails to
  return a trial, the job scores that trial and every later one itself, as
  it does when the processes cannot start at all. A process ends by itself
  if the app is killed outright. A process cannot stop mid-trial, so after
  a cancel the job still waits for the trial it asked for. It keeps that
  trial as one worker keeps a trial the cancel reaches once it has scored:
  cancelled, with its inputs and coverage, but no digest and no result.
  One worker can meet the same cancel earlier, inside the trial, so a
  cancelled study matches one worker whose cancel came just after that
  trial scored. Later trials already sent finish, but they are recorded
  like trials the job never reached, and the job ends once they finish.
  After the time limit, the trial the job waits for is kept, as with one
  worker. A crash loses at most the trials in flight, one per process.
  Without the profile, with one worker or in a frozen build,
  trials run one at a time as before. Each process holds its own copy of
  the code and the bars it reads, so memory use grows with the workers.
- **The locked holdout.** No fold may touch it. A request with a fold window
  over the strategy's locked holdout, or over the holdout bounds it
  declares, is refused before any job exists (`holdout_overlap`), and so are
  declared bounds that differ from the lock (`holdout_lock_changed`). Before
  each out-of-sample run the lock is read again: a lock another Krellbot set
  while the walk-forward ran stops it when it covers a bar of a window a run
  has started on, or a bar a remaining fold would score
  (`holdout_locked_mid_run`, with words that say which). A run scores only
  bars inside its own window, whatever bytes it read and however it ends,
  so a failed run never stops a walk-forward. A walk-forward never scores
  the holdout and never records a reveal.
- **Labels.** Out-of-sample figures are "walk-forward out-of-sample
  (simulated)": not a holdout confirmation. Every run of a walk-forward
  reads `development`, and the pack evidence record never counts one as
  out-of-sample, since it classes a run out-of-sample only when its holdout
  reveal is in the lock file. `GET /api/v1/jobs/{job_id}/walk-forward`
  serves every fold, the aggregate and the ledger.

## Parallel research jobs

The workstation runs one job and keeps up to four waiting by default.
Set `KRELLBOT_RESEARCH_WORKERS=2` (or 3 or 4), then restart the
workstation, to let ordinary backtests overlap. Each worker adds four
waiting places. Any other value, including a blank one, uses the default.
When the queue is full, a new submission gets HTTP 429 and creates no job.
In **Research**, open **How many jobs can run at once** and choose
**Check job capacity** to see how many jobs run and wait. The
session-gated `GET /api/v1/research/capacity` reports the same counts and
limits.

A run that declares a holdout, confirms one or names a window pin runs
alone. So do batches, sweeps, walk-forwards, shared-capital backtests and
public candle fetches. Jobs start in the order they arrive. A later job
waits behind an exclusive job even when a worker is free, so one job never
scores while another writes a new lock, pin or dataset. A cancelled job
frees its worker only when its run stops. A job whose own record cannot be
written still frees its worker. Workers are local threads that share one
processor core. Overlapping backtests each run slower, the whole set ends
later than on one worker, and they use more memory. An expanded
walk-forward and a sweep's grid are the exceptions: each runs alone and
uses the workers as processes (see **Trial workers** under each above).
More workers help when
more jobs must wait, or when a short backtest should start beside a long
one. Results are the same as a run on one worker.
