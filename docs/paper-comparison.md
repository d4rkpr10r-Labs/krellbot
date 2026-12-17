# Find where paper and replay diverged

Compare an armed Kraken or Coinbase paper run with a local replay. Both
are simulations. The replay checks the armed pack, data coverage and
holdout before exposing results. It never writes a trade or calls a venue.

With a workstation session, request a window around the first difference.

```text
GET /api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD&start=first&limit=21
```

The response scans the whole interval before paging. Rows are ordered by
bar time across both sources, including bars only one source has. The first
row is index 0. A missing bar on one side is a difference in coverage.
An unreadable or ambiguous comparison is unknown. The two are reported
separately in `comparison.first_divergence` and `comparison.first_unknown`.
Each includes the absolute index, timestamp, classification and reason.
A null first divergence alone cannot establish agreement.

Use `comparison.page.previous` or `next` as the numeric `start`. A null
value marks the end in that direction. Each request reads current evidence,
so check the pack, dataset and time range if a tick has arrived. The page
limit is 1 to 1,000 bars. Omitting only the start centers the page on the
first difference, then the first unknown if there are no known differences,
then the latest bars. Without either parameter the original API returns
the newest 1,000 bars. Counts always describe the entire interval.

If the status is unavailable, read the reason in `unavailable`. There
is no comparison window in that case.

## Read the six categories separately

A matching decision can buy a different amount at a different price.
For example, in the 24-bar ETH fixture both buy at index 4. Paper buys
0.10696 ETH at 3048.51. Replay buys 0.10685892 at 3051.5650200. The
first different decision remains at index 10.

The window includes per-bar `attribution` plus full-interval counts and
first difference indexes under `comparison.attribution`.

| Category | What it measures |
| --- | --- |
| Data | Paired timestamps or a missing side. A timestamp cannot verify identical candle values. |
| Gate | A restriction on one side that explains the difference. |
| Decision | What the two strategies did on that bar. |
| Size | Exact quantities of all paired fills, including stops. |
| Price | Exact fill prices of those same legs. |
| Unobserved state | Whether missing or ambiguous evidence prevents a comparison. |

No fills on either side makes price and size inapplicable. A missing
counterpart or an absent price stays unknown. Coverage also counts
intervals with no bar on either side, outside the list of observed rows.
Coverage describes the recorded comparisons. It cannot establish equal
market inputs, execution quality or performance.

## Restarting the same paper strategy

Each new comparison page includes a `comparison.run_sha256` value.
**Journal**, **Rule**, **Trigger** and **Fill** links check the run as
well as the pack, data, bar and time. If an older link cannot be verified
after restarting, close the panel and choose **Why different?** again.

A verified tick from another run cannot supply a signal or refusal here.
After a restart in the same second, a tick without a verifiable run number
can show **Unknown**. Check the original journal before relying on that
bar. Other recorded bars remain available. See
[ADR 1127](adr/1127-paper-comparison-identity.md).

## Paper order references and reconciliation

On new paper evaluations, a local file linked to the journal preserves
whether unresolved order
state blocked new entries at that time. Resolving an order later does not
remove the recorded hold. An earlier tick without an explanation remains
unknown. A recorded hold describes entry eligibility only. It never
suppresses the comparison of a protective exit.

For a newly sent market entry or exit, `paper.modeled_px` shows the
decision's price reference from the order telemetry. The simulated fill
can use a forming close and incur slippage and rounding. The replay fill
uses a different model. Compare each value separately. An older entry,
a duplicate order or a stop fill without a new market order can have no
reference. The workstation never substitutes the wallet fill for it.


A small file under `evidence/paper-ticks-v1` links these fields to the
redacted journal record and armed pack by SHA-256. A missing, corrupt or
mismatched file leaves the fields unknown. Paper execution, the wallet
and the journal remain independent of these optional files.

## Open a decision in Run

In **Run → Advanced**, select the active paper market and choose **Why
different?**. The first differing bar opens automatically, even when it
predates the latest 1,000 bars. Bar indexes start at zero. Choose a bar
or page through the interval to investigate another decision.

- **Journal** shows the paper tick time, decision and recorded hold.
- **Rule** reads the entry, exit and stop from the verified pack.
- **Trigger** shows the replay candle and any recorded paper stop trigger.
- **Fill** keeps the paper reference, wallet price and replay fill apart.

If two ticks cover the same bar or a quantity is unreadable, the paper
signal, position, action and fill read **unknown**. The timeline omits
unverified paper markers. You can still inspect the replay, the reason
for uncertainty and any unambiguous journal time.

**No recorded market order fill** on the paper side means the tick was
readable and recorded no such fill. A stop can still appear separately.
If the tick recorded a fill without its price, the quantity stays visible
beside **unknown price**.

These links open local evidence. Reopening a link checks the bar timestamp,
pack and dataset digests. A changed comparison asks you to reopen it.
**All counts and model differences** includes the research run ID if one
is available. Opening the panel never starts a run.

## Read the decision timeline

The marker strip follows the bars on the current page. Select a marker
with a click or Enter to inspect its input bar, then choose **Rule** or
**Trigger**. A replay fill can take you back one page to the bar that
queued it. A paper stop marker reports the tick that accounted for the
sale. Its trigger candle can be earlier or later.

- **Signal** shows an entry or exit condition. A repeated signal can occur
  while a position is already open.
- **Intent** marks a newly dispatched paper order with recorded evidence,
  or a queued replay order. **Fill** gives the simulated execution.
- **Stop change** reports a confirmed increase in the local resting price.
  Earlier records can lack this evidence.
- **Refusal** gives the recorded reason. A daily loss hold can leave a
  signal without an order.

In the synthetic ETH example the wallet raised the stop to 3403.11 at
index 9. The next candle opened at 3061.52, below the trigger, and the
paper sale filled at 3059.98. The stop price was never a guaranteed fill.
A blank column alone cannot establish whether a trade was possible.

## Rerun the other stop rule

On a bar with replay data choose **Rerun the other rule**. Static v1 keeps
the entry stop. Ratcheted v1 can raise it after continuing entry signals.
Both simulations start with the original window and history. Neither
changes the paper run. They share the next-open fill model and costs.
Available trading size is unknown.

At ETH index 10 the static replay stays long and queues a sale. Its stop
fires at 11. The ratcheted replay stops at 10 and exits at 3059.9892400.
The paper wallet reported 3059.98. Matching the stop bar does not make
the fill prices identical. Use **Reproduction hashes** under each rule to
inspect its scenario, decisions and final ledger.

The stop-variant route accepts an optional `selected_ms` timestamp for
this view. A bar absent from the verified interval stays unavailable.
A new bar selection closes the previous pair of simulations.

## Compare three modes at the same time

Choose a timestamp on any of the three rows or use the arrow keys on
**Shared bar cursor**. The marker strip, bar picker and all rows move
together. Horizontal distance follows elapsed time within this window.
Up and down triangles identify entry and exit signals. A ring marks a
recorded execution. A dot marks a different signal such as warmup.

- **Backtest** reads a completed research job for the same pack and data.
  A missing or ambiguous trace row, or a conflicting candle, leaves the
  bar unavailable. An older job can also lack its separate fill file.
- **Paper** shows the accounting tick, even when a stop fired on a
  different candle.
- **Replay** reconstructs the armed window using the paper starting
  balance and assumed next-open fills.

The stored backtest and replay can have different starting balances
and indicator history. On the synthetic ETH fixture the index 5 purchases
both use 3051.5650200. Their quantities are 1.06858924 and 0.10685892
respectively. These are simulated results. A recorded trade does not
prove that size was available in the market.

## Strategy review log

`GET /api/v1/paper/strategy-review?venue=coinbase&pair=ETH-USD` reads a
review of one active paper deployment. A completed comparison is required.
The expected figures come from a verified saved backtest, if available.
The observed counts compare each paper bar since arm with a local replay.
Counts include unknown bars. These are separate windows and measures.
No statistical test is applied.

To save a decision, send the displayed `review_key`, venue, pair, decision
(`keep`, `pause_entries` or `retire`) and a single-line reason of up to
600 characters to `POST /api/v1/paper/strategy-review`. This requires a
same-origin session and CSRF token. Reload if evidence changed or a tick
was in progress. Recording a review has no effect on orders or controls.

History lives in
`strategy-reviews/<canonical-pack-sha256>/<venue>-<pair>.json` under the
local home. Decisions include the linked run ID when verified, review
key, reason and UTC time. The file is private to the workstation, stored
in plain text, and separate from receipts and journals. Keep credentials
and other secrets out of the reason.

### Review a paper deployment

1. Open **Run**, switch to **Advanced**, then choose **Review strategy**.
2. Check the backtest dates and run ID. Check the paper interval, unknown
   bars and gates beside them. A dataset warning means the replay and
   the linked backtest used different source data.
3. Enter a reason. Choose **Record keep**, **Record pause entries** or
   **Record retire**. The newest entry appears first in the local history.
   After an interrupted request, refresh and check that history before
   trying again.
4. If you want to change the deployment, use **Pause new buys** or
   **Stop paper run** separately under **Control the run**. Read the
   consequences there before confirming a command.

## Find rejected decisions

Under **Why different?**, expand **Rejected decisions**. Filter the
whole comparison by paper or replay, entry or exit, and refusal code.
Each entry gives its UTC time, input bar and rule. Choose **Inspect
bar** to check the original signal, trigger and available order
evidence. The list shows up to 20 blockers per page.

A blocker is an actionable decision held by a recorded rule. A missing
fill alone cannot establish a refusal. If paper and replay both held an
entry, each can have an entry in the list even when the headline
classification describes just one. The same paper gate priority used
for comparison determines the displayed rule when multiple holds apply.
An unsupported recorded reason appears as unknown.

Select a refusal marker to see its rule and what to check on that bar,
even when different positions explain the comparison. If a buy was
held because the armed file was missing or changed, check the original
revision. The comparison requires the exact original bytes. Once the
file can be verified again, `pinned_exits_only` identifies a historical
hold where the run retained verified exit rules.

For a pack with entry protections, look for **cooldown**,
**stoploss_guard**, **drawdown_lock** or **low_profit_lock**. The
inspector names the primary recorded blocker on each side. If both
simulations block the same entry for the same rule, the decision can
match while both refusal markers remain visible. A same-bar stop or
unavailable protection history has its own explanation. See
[ADR 0816](adr/0816-protection-inspection.md).

### When the candles are missing

An ordinary Kraken or Coinbase paper run can have recorded decisions
before a local dataset covers its full interval. In **Run → Why different?**,
look for **Paper journal only** below the missing dataset notice. Expand
**Rejected decisions** to filter by direction and code. Check each UTC bar
time and rule. Unverified bars are counted separately and an unexplained
missing fill stays outside the list.

Import candles covering the full interval to compare with replay. The
journal list cannot establish a replay decision or a matching result.
A windowed request with `no_covering_dataset` includes
`journal_refusals` version 1. Its indexes order recorded paper bars only.
A locked comparison remains locked. See
[ADR 1128](adr/1128-journal-only-refusals.md).

## Inspect scheduled buys and exits

For a recurring v1.1 paper plan, open **Run → Why different?**. The
single-entry replay cannot reproduce the schedule. **Scheduled paper
decisions** uses the current run's recorded receipts. It opens the first
recorded blocker, or the latest receipt when no blocker is known.

Filter **Scheduled decision rule** across the whole interval and choose
**Open receipt**. Check the UTC bar, signal, quantities bought and sold,
stop quantity, missed installments, limit deadline and allocated budget.
A scheduled buy can be blocked while a stop or profit exit sells units.
If a sale was explicitly held, its blocker takes priority over a buy
that was not due on the same bar.
A waiting limit has no fill yet. An expired limit cannot fill later.
After a restart with a held position, the tighter of the prior and
current caps can limit new buys. Spending already allocated can exceed
a newly lowered cap. The schedule preserves that history and does not
force a sale. If `schedule_unknown` appears, compare the wallet with
the journal before relying on any prior allocation. The check does
not authorize a buy. See [ADR 0826](adr/0826-inspecting-carried-refusals.md).

The amounts are paper quantities and quote allocations. They cannot
establish available market depth.

Unknown or ambiguous evidence stays outside the list. A changed arm or
new receipt invalidates earlier page selections. Close and reopen the
view for a fresh read. Detailed evidence requires a windowed request.
See [ADR 0821](adr/0821-scheduled-decision-evidence.md).
