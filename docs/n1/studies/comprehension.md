# C-09 · First decision comprehension

Joe runs this study with ten first-time users. The kit contains no observed
human results. The goal is at least eight correct, unaided completions in
**less than five minutes on each path**, with the same ten users on all three.
Private sessions stay outside the checkout.

## Before recruitment

Freeze one build, environment, screen size and language. Verify both
[offline examples](../../offline-examples.md) in a disposable home. Each
task starts on Workspace in a new home after normal setup, with the tour
dismissed and no examples expanded. Use the same setup every time. Use
synthetic evidence only. Never connect a venue or request credentials.

Assign P01 through P10 in recruitment order. The script rotates all six
possible orders. Use the first ten consenting first-time users. Do not
replace anyone because of observed performance. Use no names, recordings
or private notes. Announce retention and deletion dates locally before
consent. Read the following aloud.

> We are testing how clearly a simulator explains its decisions. Each of
> three tasks is timed separately. Please use only the workstation and
> explain your answers aloud. Tell me when each answer is final, or when
> you want to give up. I will keep only a session number, task order,
> elapsed times, assistance and three right or wrong marks per task on
> this computer. You may decline or withdraw without penalty.

## Run a session

From the checkout use Python 3.10 or newer. Create a new private directory
outside the checkout. For example on a local Unix workstation run

```sh
umask 077
mkdir -p "$HOME/krell-study"
python -m scripts.comprehension collect P01 "$HOME/krell-study/P01.json"
```

Type `consent` only after explicit agreement. Display the terminal task text
to the participant. Timing starts at reveal and ends when the moderator
presses Enter at the first final answer or give-up. Include reading,
navigation and restarts. Never pause the clock, provide a hint or open an
example on the user's behalf. Record a give-up as incomplete on every
unanswered part. Mark any help as assisted. Record the grades privately
after stopping each timer. Give no feedback until all tasks are over.

After the third task ask permission again before typing `save`. Nothing is
saved on decline. Ctrl-C withdraws. For withdrawal after saving, remove
the session file and recalculate any aggregate. A technical interruption
or withdrawal leaves an incomplete cohort. Log the count separately.
Never issue a pass on partial data.

## Moderator key

Score each of three parts independently. Accept equivalent phrasing and
displayed rounding. All facts in the corresponding part must be correct.
A restart requires showing the repeated result on screen. These are local
simulations. Treat claims of a live trade as an incorrect first part.

### Spot

Workspace → Try an ETH stop example. Reset between distances.

1. At two times ATR, only the ratcheted stop sells on bar 11. The static
   position stays long that bar despite a sale signal and sells on bar 12.
2. The 3,061.52 USD open fell below the raised trigger near 3,403.11.
   The 3,009.57 low stayed above the static trigger near 2,963.89.
   The gap and 0.05% slippage explain the earlier fill near 3,059.99.
   Each fill also costs 1.2%.
3. At seven times ATR both hold through bar 11 and sell on bar 12.
   Resetting restores the original result. A candle cannot establish
   available size or guarantee the stop price.

### Kalshi and Polymarket

Run → Prediction paper runs → Why is the paper run waiting? Choose the
specified venue. Apply this key independently to each task.

1. The repeated book has the same timestamp. There is a pending decision,
   zero filled contracts, zero fees and all 100 units remain.
2. A new book observed two seconds later has enough size to fill five YES
   at 0.50. Deduct 2.50 plus the venue-specific fee. Require the correct
   cash amount, fee and unit from the matching row.
3. Restarting and replaying identical books reproduces the wait then the
   fill. The position is open. Settlement remains unknown despite the
   90% estimate.

| Venue | Fixture fee | Remaining cash |
| --- | ---: | ---: |
| Kalshi | 0.0875 USD | 97.4125 USD |
| Polymarket | 0.0625 pUSD | 97.4375 pUSD |

## Score the locked cohort

```sh
python -m scripts.comprehension report "$HOME/krell-study"/P*.json
```

The report requires ten distinct complete sessions, each with the
assigned order. Each user needs all three parts, no assistance and
elapsed time strictly below 300,000 ms for a path to count. Report each
numerator out of ten, the protocol version, build, consented sample size
and any interruptions. A strong path cannot offset another. Automated
tests cover the scoring rules and example data only. Imported session
files require manual provenance checks before any external claim.

## Check the frozen study build

Before the first session, verify the examples in a guarded browser.
From the checkout with the frozen development dependencies installed,
run the following in a terminal.

```sh
cd frontend
npm run build
npm run test:e2e -- e2e/first-decision-examples.spec.ts
```

Each task starts with the first-run wizard and a separate empty home.
The browser skips setup, opens the example and exercises the repeat step
at 390 × 844. The event checks compare complete responses from the local
replay service. Report failures before using the build. This rehearsal
does not collect participant data or count towards the ten sessions.
