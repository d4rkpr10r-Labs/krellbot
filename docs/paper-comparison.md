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

A paged response also carries the evidence the Run panel shows.
`comparison.rules` holds the verified pack's timeframe, entry, exit,
stop and indicators, and nothing else from the pack. Each listed bar
adds `input`, the replay's candle for that bar, and `paper.journal_ms`,
the time the paper tick was journaled. `input` is null when the dataset
has no candle at that time. `journal_ms` is null when more than one
paper tick names the bar. In either view, `paper.signal`, `position`
and `action` are null when the bar's tick cannot be read as one
evaluation (`duplicate_ticks` or `tick_unreadable`). The newest-1,000
view without paging parameters is otherwise unchanged.

If the status is unavailable, read the reason in `unavailable`. There
is no comparison window in that case.
A paged read of a run no dataset covers still lists the blocks its
journal recorded: see [When no dataset covers the run](#when-no-dataset-covers-the-run).

## Read the six categories separately

A matching decision can buy a different amount at a different price.
For example, in the 24-bar ETH fixture both buy at index 4. Paper buys
0.10696 ETH at 3048.51. Replay buys 0.10685892 at 3051.5650200. The
first different decision remains at index 10.

The window includes per-bar `attribution` plus full-interval counts and
first difference indexes under `comparison.attribution`. Unobserved state
is never different, so its index marks the first unknown row instead. It
is null only when `coverage.unobserved_rows` is 0.

| Category | What it measures |
| --- | --- |
| Data | Paired timestamps or a missing side. A timestamp cannot verify identical candle values. |
| Gate | A restriction on one side that explains the difference, or the same rule holding both (same). |
| Decision | What the two strategies did on that bar. |
| Size | Exact quantities of all paired fills, including stops. |
| Price | Exact fill prices of those same legs. |
| Unobserved state | Whether missing or ambiguous evidence prevents a comparison. |

No fills on either side makes price and size inapplicable. A missing
counterpart or an absent price stays unknown. Coverage also counts, in
`missing_both`, due bars with no row because neither side has them. It
counts from `window.from_bar_ms`, which can be the bar forming at the
arm, before the first tick, up to the last paper tick.
`first_missing_both_ms` names the earliest. Coverage describes the
recorded comparisons. It cannot establish equal market inputs,
execution quality or performance.

## Restarting the same paper strategy

Each comparison page includes a `comparison.run_sha256` value. Later
pages, the list of blocked entries and exits, and **Journal**, **Rule**,
**Trigger** and **Fill** links check the run as well as the pack, data,
bar and time. If an older page or link cannot be verified after
restarting, close the panel and choose **Why different?** again.

New paper ticks also write a small file under `evidence/paper-ticks-v2`
that names the run's number. A tick whose file names another run or pack
never supplies a signal or refusal here. A tick another run may have
written shows **Unknown** without its paper decision when no file ties it
to this run. This can happen in the second the run started. Check the
journal before relying on that bar. Other recorded bars remain
available. See [ADR 1127](adr/1127-paper-comparison-identity.md).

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

In **Run → Advanced**, open the paper run and choose **Why different?**.
The first differing bar opens automatically, even when it predates the
latest 1,000 bars. Indexes count from zero. When an unknown bar, or a
due bar neither side has, comes before it, the panel calls it the first
observed difference and says an earlier difference cannot be ruled out.
Choose a bar or page through the interval to investigate another
decision. After a page change, focus moves to the bar it opens.

- **Journal** shows the paper tick time and decision, then paper's hold
  and the replay's hold on the bar, each with the rule its code stands
  for, also on a bar that a different signal or position decides. When a
  tick recorded several holds at once, it shows the first in a fixed
  order, the kill switch first.
- **Rule** reads the entry, exit and stop from the verified pack.
- **Trigger** shows the replay candle and any recorded paper stop trigger.
- **Fill** keeps the paper reference, wallet price and replay fill apart.

If two ticks cover the same bar or a tick's quantities cannot be read,
the paper signal, position, action and fill read **unknown**. That tick
adds no paper marker or blocked entry, and its lane reads **unknown on
this bar**. The replay, the reason and the journal time stay visible.
The time reads unknown when two ticks name the bar.

**No recorded market order fill** on the paper side means the tick was
readable and recorded no such fill. A stop can still appear separately.
If the tick recorded a fill without its price, the quantity stays visible
beside **unknown price**.

These links open local evidence. Reopening a link checks the bar timestamp,
pack and dataset digests. A changed comparison asks you to reopen it.
A reload or going back to a link opens it. When the run stops, or Run
reads its panels again, the panel closes and stays closed until you ask.
**All counts and model differences** includes the research run ID if one
is available. Opening the panel never starts a run.

## Read the decision markers

Under the page buttons, **Decision markers** lists each bar on the page
as **Bar N** with the time its candle opened, in this browser's time
zone. Each marker is a button that names its source, kind, action, rule
and input bar, the decision it answers. Open one with a click or Enter
to inspect that bar. An input bar on another page opens a page that
starts there.

- **Signal** is the entry or exit condition the bar's close met. A
  repeated entry signal while a position is open sends no order.
- **Intent** is an order the decision sent: a paper market order whose
  tick recorded its reference price, or a fill the replay queued at the
  close, even one it could not fund.
- **Fill** is the simulated execution. A paper fill sits on the tick
  that accounted it. A replay fill sits on the bar the backtest executed
  it, usually the bar after its decision, which can be on the page before.
- **Stop change** is a paper tick raising its resting stop. It shows the
  wallet's stop before and after, never the level requested.
- **Refusal** is a gate that held what a side was due to do, with the
  gate's rule and the sentence for its code. It reads that side's own
  record, so it stays visible where the runs already hold different
  positions. A replay refusal is a stop that held its decision, one of
  the pack's entry protections, or a buy it could not fund.

A stop fill also offers **Stop crossed on bar N**, the candle that
reached the trigger, and **Stop set on bar N**. For paper that is the
latest recorded raise, and only if it left exactly that trigger. A tick
that decided to exit, sold or not, ends the search: the paper exit
cancels the stop before it sends, and the journal does not say whether
that cancel ran. So does a tick that found the stop missing and put one
back, or tried to: the journal records that order, never its level. For
the replay it is the entry decision, since the replay keeps its entry
stop. When the evidence cannot say, the marker reads "Bar that crossed
the stop unavailable" or "Bar that set the stop unavailable". A tick
that cannot be read as one evaluation has no paper markers. A bar with
no marker recorded no event, which does not prove that nothing could
have happened.

In the synthetic ETH fixture the paper wallet raised the stop to 3403.11
at index 9. The candle at index 10 opened at 3061.52, below the trigger,
and the stop sold at 3059.98. Its marker sits on index 10, crossed on
index 10 and set on index 9. The stop price was never a guaranteed fill.
When the daily loss limit holds the first entry, index 4 shows a paper
signal and a refusal, "The daily loss limit held new entries.", with
rule daily loss and no paper intent or fill. The replay's intent is
still marked.

A paged response adds `markers` to each listed bar and
`paper.stop_change`, `{"from", "to"}` or null. Each marker has `source`,
`kind`, `action`, `rule` and `input_index`, the absolute index of the
decision it answers. Fills add `price` and `qty`. Stop fills add
`crossed_index` and `stop_set_index`, null when unknown, and paper stop
fills `trigger` and `trigger_bar_ts`. A stop change adds `from` and
`to`, and a refusal `text`. The newest-1,000 view carries neither.

A raise is kept in the same local file as `paper.modeled_px`, as an
optional `stop_change` in its version 1 record, when both levels fit in
14 integer digits and 18 places, as every price a venue's price step
gives does. A damaged wallet level keeps no stop change, and the tick
and the record's other fields are unaffected. A reader without it, as
after a rollback, still verifies the file and reads the other fields.
Ticks written before raises were kept, and a missing or malformed file,
show no stop change. The journal and the wallet are unchanged.

## Rerun the other stop rule

On a bar the replay has, choose **Rerun the other rule** under the
evidence. The workstation simulates both versioned stop rules, as
**Replay a stop rule** does, and shows what each did on that bar.
**Static v1** keeps the entry stop, and is the rule of the replay above.
**Ratcheted v1** raises the stop after a continuing entry signal. Both
start from the comparison's verified history, pack, dataset, cash and
costs, with next-open fills. Only the stop rule differs. Executable size
stays unknown. Nothing is written: the paper run, its journal and the
evidence above stay as recorded.

Each rule shows the bar's signal, its position and resting stop at the
open and at the close, any fill with its trigger, and the order queued
for the next open. Its first stop gives the time its candle opened, in
this browser's time zone, and its bar number when this page lists that
bar. **Reproduction hashes** hold the rule's scenario, ordered-decision
and final-ledger hashes.

In the synthetic ETH fixture, at index 10 the static rule is still long
at the close with its exit queued, and its stop fires on bar 11. The
ratcheted rule raised its stop to 3403.11301269531268, and it fires on
bar 10 at 3059.9892400. The paper wallet sold at 3059.98. The same stop
bar does not make the fill prices equal.

The pair appears only when both rules start from the comparison's
replay. A changed pack, dataset, engine version, window, starting cash,
fee or slippage asks you to reopen the comparison. Starting cash counts
as changed only when its value differs, however each side writes it
(`1000` or `1E+3`). A bar the replay has no candle for reads
unavailable, never another bar. Choosing another bar closes the pair,
and an answer for the earlier bar is dropped. Each choice of
**Rerun the other rule** costs two stop replays.

The stop-variant route takes an optional `selected_ms`, the time the
bar's candle opened:

```text
GET /api/v1/paper/stop-variant?venue=coinbase&pair=ETH-USD&stop_model=ratcheted_v1&selected_ms=1772445600000
```

The answer then adds `selected`: the bar's `bar_ts`, `index`, `signal`,
`position_before`, `position_after`, `stop_before`, `stop_after`,
`fills`, `queued` and `unfunded`. Each fill has a `kind` of `entry`,
`exit` or `stop`, with `qty`, `price` and a stop's `trigger`, in the
order the bar filled them. A buy the replay could not fund lists no
fill and sets `unfunded`. `queued` is the `entry` or `exit` queued at
the close, or null. `selected` writes its amounts in fixed point, as
the comparison does, so `0.00000010` never reads `1.0E-7`; `first_stop`
keeps the stop replay's own text. `stop_before` is null on the bar an
entry fills, even though the queued entry already carries its stop,
because nothing rests until a position exists. Every other field and
hash is as without it.

`index` counts from the first traded candle, as `first_stop.index`
does. Where the replay lacks a bar the comparison lists, it is lower
than the comparison's index. A time with no replay candle in the
compared interval answers `selected_bar_unavailable`. So does the bar
after the interval: the replay steps it to fill and stop the last
decision, so a first stop can land on it, but it decides nothing. The
bar-sensitivity route takes no `selected_ms`.

## Compare three modes at the same time

Under the decision markers, **Backtest, paper and replay** draws the
page's bars on one time axis, one lane per mode:

- **Backtest** is the research run the comparison links, read from its
  stored job: what the run decided on each bar and the fills it
  recorded there.
- **Paper** is this run's journaled ticks. A paper fill sits on the
  tick that accounted it.
- **Replay** is the comparison's own backtest of this run's bars. A
  replay fill sits on the bar that executed it.

All three are simulated, never market performance. Distance along a
lane follows the time between the page's bars. A filled upward triangle
is an entry signal, a hollow downward one an exit, a dot a flat or
warmup bar, a ring a fill, and a dash a bar that lane cannot read, such
as a paper tick that cannot be read as one evaluation. A lane draws
nothing on a bar it is known not to have: no paper tick, no replay bar,
or a bar after the backtest's last bar.
**Shared bar** is a slider over the page's bars, and a click on a lane
picks the nearest bar. It is the panel's one selected bar: the bar list,
the decision markers and the evidence follow it, and move it in turn.
A marker or page change that opens another page moves it to the bar
opened. Each lane reads the selected bar in words.

The backtest's settings sit beside the replay's: pack, data, engine
version, first evaluated bar, first traded bar, starting cash, fee and
slippage. The replay evaluates up to 720 bars of history before the
first bar it trades, and trades none of them. A research run evaluates
and trades from its own first bar: one that starts earlier can trade
before the replay does, and one that starts at the replay's first traded
bar has none of that history. The panel says the lanes are the same only
when every setting is read once and is the same, because only then do
both step the same candles from the same state. Each setting that
differs is named above the lanes with both values, one that cannot be
read is named as unknown, and **Backtest settings beside the replay**
lists them all. A run that ends before a listed bar has no bar there,
and the panel says where it ends. Its end changes no bar before it: no
order is queued and no position is closed because a run ends. In the
synthetic ETH fixture the research job ran at its default cash of 10000
and the replay at the paper run's 1000. On index 5 both bought at
3051.5650200, the backtest 1.06858924 and the replay 0.10685892: the
lanes differ for that reason alone. A job of the same run at 1000 buys
0.10685892. On index 10 all three decide exit while paper is already
flat and the replay is still long.

A bar joins only on its exact time, and only when the stored run's
candle is the replay's. A time the run's trace repeats, lacks or names
with anything but a whole number reads unknown, and so does a bar inside
the run's own declared holdout. A bar reads "no fill" only when the
run's fill record is complete: its fills file names the job and holds
every leg the run's costs file counted for its receipt. Otherwise a bar
without a recorded fill reads unknown. The lane is unavailable, with its
reason, when no research run of this pack is stored, none used the
replayed data, the linked run kept no bar-by-bar record (a batch
member), its job fails its checks, or it cannot be read. The comparison
itself is unchanged in every case.

A paged response adds `comparison.backtest` and, on each listed bar,
`backtest`: `{"signal", "fills"}`, or null when unknown. `fills` lists
`{"side", "price", "qty", "is_stop"}` with the run's exact amounts. It
is empty only when the record is complete, and null otherwise.
`comparison.backtest` has `status` (`shown` or `unavailable`), `reason`
(`no_research_run`, `other_dataset`, `no_stored_trace`, `unverified`,
`unreadable` or `runs_not_read`; null when shown), `fills_complete` and
`settings`: one `{"name", "backtest", "replay", "same"}` for each of
`pack`, `data`, `engine_version`, `first_evaluated_ms`,
`first_traded_ms`, `starting_cash`, `fee_bps`, `slippage_bps` and
`slippage_mult`. `same` is null when either side is unknown, and cash
compares by value. `last_bar_ms` is the run's last bar. It is null, and
both first bars unknown, when the lane is unavailable or the run's
coverage record and trace disagree on where it starts or ends. The
run's newest job is read: the latest creation time, kept to the second,
then the larger job id, so of two jobs created in one second the larger
id is read, before and after a restart. The job's fills and costs files
are each read once, bounded, and nothing is written. The newest-1,000
view carries neither field.

## Find blocked entries and exits

Under the bar's evidence, **Blocked entries and exits** lists every
entry or exit that paper or the replay was due to make and a rule held,
across the whole comparison, not only the bars on the page. Filter by
**Source** (paper or replay), **Decision** (entries or exits) and
**Reason**, the code the run recorded, in plain words. Each block names
its source, decision and reason, the rule that reason stands for, its
input bar with the time its candle opened, and how the comparison
counted that bar. Times in the list are UTC; the markers and bars above
it use this browser's time zone. **Open bar N** shows that bar's
evidence, on this page or on a page that starts there; each button also
names its source and decision, so two blocks on one bar keep two names.
The list shows 20 blocks at a time; **Earlier blocks** and **Later
blocks** move through them. A new filter starts again from the first
block. The filters and the page stay while you move between bars, and
reset when **Why different?** closes.

The list reads the holds the decision markers show, so a refusal marker
and its block read the same code, rule and words. On a paged read the
held bar's own reason says them too, but only for the side its
classification names; the other side's hold is in its marker, its
block and the bar's **Journal** evidence. A block is a decision a side
recorded as held: a paper tick's gate on an entry or exit it was due to
send and did not, the replay taking no entry on the bar its stop
filled or while one of the pack's entry protections held it, or a
replay entry it could not fund. A missing fill with no recorded gate is
not a block. Two holds on one bar are two blocks. Each bar counted as
*A gate held the signal* has a block, and paper's own holds on bars
where the runs already differ are listed too, and read in that bar's
evidence beside the difference that decides it. Only this arm's paper
ticks on this market are read.

Every code this version of Krellbot can record as a hold has its own
sentence. A test reads those codes from the engine's source, field by
field, following the values, tables and functions that feed each field,
and fails when a code it finds has none. It does not follow a code
through a closure, another name for a function, or a helper that fills
a table handed to it. A code reads its rule only from the field that
can record it: one from an older or newer version, or in a field that
cannot record it, reads **Unknown code** and says the rule is unknown,
never another rule. When part of the journal could
not be read, the list says how many lines and files, since a block
recorded there may be missing. A reconciliation hold is read from its
tick's evidence file: when that file is missing or damaged, the block
is not listed and that note does not count it, and the bar's own reason
says its gate is unknown.

For a pack with entry protections, look for **cooldown**, **stoploss
guard**, **drawdown lock** and **low profit lock**, and for the holds
on protection evidence that could not be checked: **protection
unavailable**, **closed trade unverified** and **protection state
unreadable**. Each side names the rule that held its entry, and each
block says what the armed pack set for it, for example "As armed, this
strategy holds new entries on the bar each trade closed on and the next
2 bars." Money limits read as a share of starting capital, exactly, with
the basis points the pack gave. A hold on evidence that could not be
checked names every rule the pack set. These are the armed pack's
numbers: the comparison reads only the exact pack bytes the run was
armed with, and the replay runs those bytes. A paper tick reads the pack
file as it finds it, so a paper block shows those numbers only when its
tick recorded that it checked exactly them. Otherwise, for example after
the file was edited and put back, or for a tick from before Krellbot
recorded this, the block says the settings paper used are unknown.

The two sides count different trades. Paper counts every closed paper
trade of this pack on this market, earlier runs included, while the
replay counts only its own and starts with none at the arm. So the same
rule with the same numbers can hold an entry on one side and not the
other.

When paper and the replay both held an entry under the same lock, or
both took no entry on the bar their stops filled, the bar counts as the
same decision: its gate reads *same*, and both blocks stay listed. Two
different rules, a hold on evidence that could not be checked, or a hold
on one side only stay a gate difference. On the bar its stop filled the
replay names its stop rule first, as the backtest checks the stop
first, while paper names a protection lock first, so a stop bar under a
lock stays a gate difference. See
[ADR 0816](adr/0816-protection-inspection.md).

A paged read adds `comparison.refusals`: `version`, `total`, `bars`,
`facets` (counts by `source`, `signal` and `code`, unknown codes as
`unknown`), `filter`, `matching`, `page` (`start`, `limit` 20,
`previous`, `next`), up to 20 `items`, and `journal` (`lines` and
`files` that could not be read, in months since the arm). Each item has
`index`, `bar_ts`, `class`, `source`, `signal`, `code`, `rule` and
`text`. A replay protection hold has the `rule` `protections`, and
`replay.held_by` on its bar is the protection's code. Where only the
replay's protections held the entry, the bar's `gate.code` is
`protections` too. Filter with `refusal_source` (`paper` or `replay`),
`refusal_signal` (`entry` or `exit`), `refusal_code` (1 to 64 lowercase
letters, digits and underscores) and `refusal_start`, each at most once
and only on a paged read; anything else is a 400
`invalid_refusal_filter` before any paper evidence is read. Other
`refusal_` names are ignored. The answer stays the same size however
long the run has been armed. A refusal marker's `action` and `text` are
its block's `code` and sentence, and on a paged read a held bar's
`reason` and `gate.text` are that sentence too, so
`loss_limit_unavailable` no longer reads as the daily loss limit, and an
unknown code no longer reads as its gate's reasons. The replay's holds
say "the replay", since on this panel "backtest" names the linked
research run. A bar's `gate.journaled` is the code its tick recorded
only when the gate's field can record that code in this version, and
`unknown` otherwise, on a paged read and in the newest-1,000 view, so
text recorded where a code belongs never reaches an answer. Otherwise
the newest-1,000 view is unchanged. See
[ADR 0826](adr/0826-holds-beside-a-difference.md).

## When no dataset covers the run

When no local dataset covers every bar the paper run was due to
evaluate, no replay runs, and **Why different?** says so. Under that
notice, **Blocked entries and exits in the paper journal** lists the
entries and exits this run was due to make and a rule held, as its own
paper ticks recorded them. Nothing is compared: no bar is counted as a
match or a difference, and no block opens a bar. Each block names its
decision, its reason in words, the rule behind that reason, and the
time its candle opened, in UTC. Filter by **Decision** and **Reason**.
The list shows 20 blocks at a time. To compare the run with a replay,
import or fetch the market's candles from its first bar to its last.

These are the blocks the comparison lists for paper, read from the same
ticks in the same way. A missing fill alone is not a block. A
reconciliation hold comes only from its tick's evidence file, never
from the journal line alone. A bar that another run may have recorded,
that has more than one tick, or whose amounts cannot be read is counted
as unknown and lists nothing, and the list says how many. When part of
the journal could not be read, it says how many lines and files.

If the strategy's locked holdout covers any bar of the run, or the
holdout record cannot be read, the list is not shown, since its blocks
would show what the strategy did in the holdout. One sentence under the
notice says which of the two it is. Every other reason shows its notice
alone. A saved link to a comparison bar never opens
this list. A filter or page read after a new tick, a restart of the
strategy, or a change to a block's evidence says the journal changed.

A paged read adds `journal_refusals`: the fields of
`comparison.refusals`, plus `label`, `bar_count` (the bars the run
recorded since it was armed), `unknown` and `run_sha256`. Its items have
no `index` or `class`. The same `refusal_` fields filter and page it.
When the holdout hides it, the read adds `journal_withheld` instead:
`holdout_locked` or `holdout_unreadable`, and nothing else.
An unpaged read is unchanged. See
[ADR 1128](adr/1128-journal-only-refusals.md).

## Inspect scheduled buys

A recurring-buy plan (a spot execution plan with a budget schedule,
including its scaled entries, profit targets, limit buys and holding
time) is never replayed. The replay models one entry at a time, and
replaying the strategy without its schedule would compare a different
one. On any venue, **Why different?** says so (`unavailable.code` is
`scheduled_plan`) and shows **Scheduled buys, bar by bar** instead: what
the run's own receipts say the plan did on each bar it evaluated since
it was armed. A stop or bar-timing rerun of such a plan is still refused
as research refuses it.

Each bar reads **Bought**, **Sold**, **Waited**, **Blocked** or
**Unknown**, with its reason in words and that reason's sentence: the
rule behind a block, or why no buy was due. The comparison's own
sentence is used wherever a code means the same for a scheduled buy. A
protection block adds the armed settings only when that bar's record
shows it checked them. A bar also lists what it bought, spent, sold or
sold by the stop, the plan's budget used out of its cap, scheduled buys
missed before it, and a limit buy's last bar. A bar that sold, by the
stop too, reads **Sold**. A sale counts as due only where the record
shows it: on the strategy's exit, when the plan's holding time ran out,
or at a profit target on a bar a buy was due. A profit sale decided and
then held on a bar no buy was due leaves no trace in the receipt, so
that bar reads **Waited** · Not due. A bar reads **Unknown** when the
journal has more than one tick for it, no receipt, another arm's
receipt, a receipt that cannot be read or does not add up, or a reason
this version does not know; also when a buy or sale was due and the
record shows it neither made nor held. Nothing is guessed from a code it
does not know. Filter by **Reason**: its **Unknown** lists exactly the
bars counted unknown. The list shows 25 bars at a time, centred on the
first block, with **First block**, **Earlier bars** and **Later bars**.
A page read from changed evidence is not shown.

A tick that finds its bar already decided shows that an earlier check of
the bar bought or sold and its record was lost. The run journals that
fill later from the paper wallet's receipt, as a reconciled record. The
bar then reads **Bought** or **Sold** from that receipt and says it was
recorded late, when exactly one such receipt of this run checks out;
otherwise it reads **Unknown**. A bar with only such a record, because
the next tick was of a later bar, is listed from it too.

A paged read adds `scheduled`: `version`, `label`, `evidence` (a digest
of the arm and every bar), `bar_count`, `counts` by outcome, `codes`,
`filter`, `matching`, `first_blocked`, `page` (`start`, `limit`,
`previous`, `next`) and up to `limit` `bars`, and `journal`. Filter with
`refusal_code` and page with `start`; the other `refusal_` fields are
ignored. The answer stays the same size however long the run has been
armed. An unpaged read has no `scheduled`.

## Strategy review log

`GET /api/v1/paper/strategy-review?venue=coinbase&pair=ETH-USD` reads
the review of the paper run armed on that market, or answers 404
`no_paper_arm` when none is armed there. A read-only Tailscale session
can read it.

The review puts what was expected beside what was observed, under
`evidence`. Expected is the summary of the linked research run's newest
stored job: its first and last day (`from`, `to`), trade count, total
return, maximum drawdown, and whether it used the replayed dataset
(`same_dataset`). The **Backtest** lane shows that job only when the run
used the replayed dataset; the review shows it either way and marks
which. When that job cannot be read, `expected` and `receipt_sha256` are
null and `expected_reason` gives the lane's reason: `no_research_run`,
`no_stored_trace` (for example a run only a batch holds), `unverified` or
`unreadable`. The screen then says the figures are unknown and why.
`run_id` names the linked run whenever a stored record of it recomputes
from its inputs, and is null otherwise. Observed is the comparison's six
counts since the arm, unknown bars included, and its window. The two
cover different bars and measure different things. No statistical test
is applied. `review_key` is the digest of this evidence with the arm
(`arm_id`, `armed_at_ts`, the pack file's digest), the canonical pack
digest and the replayed dataset's digest.

When the comparison cannot run, `status` is `unavailable`, `evidence`
and `review_key` are null, and `unavailable` gives the comparison's own
`code`, `message` and `refusal_code`, for example `no_ticks_since_arm`
or `no_covering_dataset`. If the comparison fails outright, the code is
`replay_compare_unavailable`, and Krellbot's log names only the kind of
error, never its text. The history is still shown.

`POST /api/v1/paper/strategy-review` records one decision. It takes JSON
with exactly `venue`, `pair`, `review_key`, `decision` (`keep`,
`pause_entries` or `retire`) and `reason`, at most 8192 bytes. It keeps
the loopback, session, origin and CSRF checks of other writes, before the
body is read, and a read-only Tailscale session cannot use it. Recording
needs evidence: while the comparison cannot run, a decision is refused
with the comparison's reason. A decision on an unknown backtest is
recorded with its `expected_reason`. The reason is one line of 1 to 600
characters, trimmed. Line breaks, tabs, control characters, direction
marks and other hidden formatting characters are refused (400
`invalid_review_reason`); spaces that do not break, soft hyphens and the
joiners inside emoji are kept. A reason that looks like a private key or
a `kb_live_` license key is refused, and no error repeats the reason. The
evidence is recomputed first. If its key is not the one sent, because of
a new tick, another backtest, another arm or a changed pack, the answer
is 409 `review_changed` or the comparison's reason and nothing is
written: read the review again. While another decision is being written
the answer is 409 `review_busy`. A computer clock outside the dates the
log can read back answers 409 `review_clock_invalid`. The last decision
sent again with the same reason on the same evidence adds nothing
(`appended` is false), even once the log is full, so a retry after an
answer that never arrived reads as recorded.

A decision is only a record. It does not pause, stop, arm or change the
paper run. To act on one, use **Pause new buys** (`paper.pause_entries`)
or **Stop paper run** (`paper.disarm`), which `commands` names.

Each decision is one line of
`strategy-reviews/<venue>-<pair>-<canonical pack sha256>.jsonl` in the
home, appended and flushed to disk under `run/strategy-review.lock`, not
the venue's tick lock, so a tick never waits for a decision. A line holds
its time, decision, reason, `review_key` and the evidence above, so the
history shows what the comparison said when each decision was made. The
digest comes from the armed pack file. Arming the same pack bytes again
keeps the same log. If the pack file is edited after the arm, its history
cannot be found (`history_problem` code `review_revision_unknown`) until
the file is put back as it was armed. Times come from the computer's
clock: after the clock is set back, a later line can show an earlier
time, and the lines stay in the order they were recorded.

`history_status` says how the log read:

- `complete`: every line read back. A last line that lost only its line
  break still reads back whole: it is shown, and the next decision adds
  the line break before its own line. A last line that does not parse
  was cut off while it was written and never confirmed. It is not shown,
  and the next decision drops it.
- `damaged`: some lines do not read back. The lines that do are shown,
  and `history_problem` counts the others. A last line without its line
  break that parses but is not a decision this log can show, such as
  another pack's or a later version's, counts here too: a write that was
  cut off never parses.
- `unreadable`: the log is not a plain file, is reached through a link,
  or is over 4 MiB. No history is shown.
- `full`: less than 16 KiB is left before 4 MiB. The history is shown.
- `unavailable`: the armed pack file changed since the arm or cannot be
  read, so the log of its revision cannot be found (`history_problem`
  code `review_revision_unknown`, with no `path`). No history is shown
  until the pack file is put back as it was armed, and no decision is
  added.

For `damaged`, `unreadable` and `full` a new decision answers 409 with
the same code as `history_problem` (`review_log_damaged`,
`review_log_unreadable` or `review_log_full`), and Krellbot leaves the
file as it is. Only a full log answers the last decision sent again as
recorded (200, `appended` false): in a damaged log a line that does not
read back may be a later decision. To start a new log by hand, move what
`history_problem.path` names somewhere else, for example out of the
Krellbot home. The path is relative to the home: the log, or the
`strategy-reviews` folder itself when that is a link. Nothing is
deleted. The moved copy keeps every line, including any that did not
read back, but the review no longer shows them. The next decision starts
a new log.

The log is private plain text, readable only by its owner where the
system allows. A home backup copies it with the rest of the home.
Diagnostics, the journal and the pack export never carry it. The screen
sends the reason only in the request body, never in the page address,
browser storage or an error. Keep credentials and other secrets out of
the reason.

### Review a paper deployment

1. Open **Run**, switch to **Advanced**, then choose **Review strategy**
   in the paper run's status. Nothing is read until you do.
2. **Expected · backtest** shows the linked backtest's days, trades,
   return and maximum drawdown, or says in plain words why they are
   unknown. *Other data* means it did not use the candles the paper run
   is compared on. **Observed · paper run since it started** shows its
   bars, in UTC like the backtest's days, its paper ticks and the
   comparison's six counts. Both sides are simulated, never market
   performance, and no statistical test is applied.
3. Type a reason, then choose **Record keep**, **Record pause new buys**
   or **Record retire**. **Decisions** lists the newest first, each as
   *Recorded:* and the decision, with what the comparison showed then.
   While the comparison cannot run, or the log can't take a decision,
   the screen says why and offers no recording.
4. When the evidence changed, or an answer never arrived, choose **Read
   again**. Your reason stays typed. Check **Decisions** before you
   record again. The same decision with the same reason, sent again on
   unchanged evidence, adds nothing.
5. Recording changes nothing else. To act on a decision, use **Pause new
   buys** or **Stop paper run** under **Control the run**, and read what
   they do there before you confirm.
