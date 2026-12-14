# C-09 · First-use comprehension study

For blank scoring sheets, case checks and detailed analysis, use the
[moderator checklist](README.md) with this protocol.

The owner runs this study with ten first-time users. This kit holds no
results. Each person does three tasks, one per path. The study passes
when, on each path, at least 8 of 10 people answer all three parts
correctly, unaided, in under five minutes. Nothing leaves the computer.
A saved session holds a code such as P01, the task order, three times,
whether help was given and nine right or wrong marks. It holds no name,
recording or notes.

| Path | Task | Starts on |
| --- | --- | --- |
| Spot | The stop example (C-06) | Workspace |
| Kalshi | The waiting example (C-07) with Kalshi | Run |
| Polymarket | The waiting example (C-07) with Polymarket | Run |

The two venues share one screen, so whichever prediction task comes
second also measures practice. The code fixes the order: all six orders
are used, each venue comes first for five people, and the report says
how many did each venue first. No score is adjusted or dropped for this.

Each task asks the mission's three questions: what happened, why, and
would the same inputs do it again? The script shows the task text. Read
it aloud and let the person read it on screen. The examples are made up
and run on this computer: no venue account, key or connection is needed.
[ADR 1110](../../adr/1110-first-decision-study.md) records the choices.

## Before the sessions

- Use one build, computer, browser, screen size and language for all ten.
  Keep the computer awake during a session.
- For each person, start Krellbot with a new, empty home before they sit
  down. In the first-run wizard press **Let’s go**, then **Skip setup**.
  Workspace opens with no tour.
- Give codes P01 to P10 in the order people agree to take part. The code
  sets the task order. Only replace someone who
  withdraws: the next recruit takes the same code. Never replace anyone
  because of how they did.
- Use a private folder outside the Krellbot checkout. The script refuses
  a folder inside it.

## Rehearse the build

Before the first session, check that the build you will use still gives
the answers in the key below. From the Krellbot checkout:

```sh
uv sync --frozen --group dev
cd frontend
npm ci --include=dev
npx playwright install chromium
npm run build
npm run test:e2e -- e2e/first-decision-examples.spec.ts
```

It walks the three tasks as you will, each in a new, empty home with no
keys, on a 390 × 844 phone screen. It starts in the first-run wizard,
skips setup, opens each example from its page and checks every answer on
the screen against the key. The stop example sends no command. Each
waiting example sends only its four replays to the workstation on this
computer, and nothing goes to the internet. If it fails, do not run
sessions on that build. The rehearsal records nothing and is not a
session.

## Consent

Read this aloud. Type `consent` only after a clear yes.

> We are testing how clearly a simulator explains its decisions. There
> are three short tasks, each timed separately. Use only the screen and
> answer aloud. Tell me when an answer is final, or when you want to
> stop. I will keep only a session number, the task order, the times,
> whether I helped and right or wrong marks, on this computer. You can
> say no or stop at any time without giving a reason.

## Run a session

From the Krellbot checkout, with Python 3.10 or newer, on Windows, macOS
or Linux:

```sh
python scripts/comprehension.py collect P01 ~/krell-study
```

- Before each task the script names the page to open. Its example must be
  closed. Press Enter to show the task: the timer starts then and
  includes reading.
- Press Enter at the first final answer or give-up. At five minutes say
  time is up and press Enter. If you pressed Enter early by mistake, say
  so when asked: that task then cannot count.
- Give no hints and press nothing for them. If you helped, answer no to
  unaided.
- Grade each part privately, straight after the task. Give no feedback
  until all three tasks are over.
- Once a task is graded, the script wipes the terminal and its
  scrollback, so the next task never shows below a grade. Your answers
  stay visible while you type them. Use an ordinary terminal window,
  not tmux, screen or a pipe. Before the first session, run one made-up
  session and check that scrolling up shows no earlier grade. If the
  script ever says the screen was not cleared, clear the terminal from
  its menu before you press Enter.
- After all three tasks ask again, then type `save`. Anything else, or Ctrl-C
  at any point, saves nothing. Each code saves once.
- If someone withdraws after saving, delete their file.

## Scoring rules

- Correct: every required fact for that part, in their own words,
  read from the screen. Accept any rounding of a number shown on screen.
- Partial: some required facts but not all. Grade it not correct.
- Unknown: "I don't know", a guess they cannot point to on screen, or
  a part they did not reach. Grade it not correct.
- A claim that this was a real trade, real market data, a profit or a
  forecast makes that part not correct.
- A task succeeds when all three parts are correct, it was unaided, the
  timer stopped at the answer and the time is under 300,000 ms. A strong
  path cannot make up for a weak one, and each venue is scored on its own.

## Answer key

### Spot

Press **Workspace** → **Try a stop example**, then use **Stop distance**
and **Reset stop distance**. Bars count from 0, as the screen says.

1. At 2 × ATR, the original distance, Ratcheted v1 sold on bar 10 at
   about 3059.99 USD and Static v1 sold on bar 11 at about 2652.40 USD.
2. Bar 10 opened at 3061.52, below the ratcheted stop near 3403.11, so it
   sold at that open less slippage, not at the stop price. The static
   stop near 2963.89 stayed below bar 10's low of 3009.57, so it held.
   Bar 11 opened at 2653.73, below it, so it sold at that open less
   slippage. Both rules are required. The fee and slippage are welcome
   but not required.
3. At 7 × ATR both stops sold on bar 11. After the reset the screen shows
   2 × ATR again with the same two sales as in part 1. Both are required.

### Kalshi and Polymarket

Apply this key to each venue on its own, with that venue's row of the
table. Press **Run** → **Prediction paper runs** → **Why is the paper run
waiting?**, choose **Kalshi** or **Polymarket** as the **Example venue**,
then **Replay the repeated book**, **Replay a later book** and **Restart
the example**.

1. After the repeated book the decision waits: nothing filled, remaining
   cash 100 and fees 0. After the later book 5 YES contracts filled, the
   position is open, and the cash and fees are as in the table.
2. Both books have the same timestamp, so the first replay could not
   confirm a fill. The later book was recorded two seconds after the
   decision and still offered enough size at the 0.50 limit.
3. After the restart and both replays, the same wait and the same fill
   came back, with the same cash and fees.

| Venue | Remaining cash | Fees |
| --- | ---: | ---: |
| Kalshi | 97.4125 USD | 0.0875 USD |
| Polymarket | 97.4375 pUSD | 0.0625 pUSD |

## Score the study

```sh
python scripts/comprehension.py report ~/krell-study
```

Until P01.json to P10.json are all saved, the report says how many are
and gives no result. Once all ten are saved, it gives each path's count
and, for each venue, how many did it before the other venue. It
refuses a damaged, changed or hand-edited file and names it. Its digest
catches accidental changes, not deliberate forgery, so never edit a
session file. Report all three counts and the practice counts with the
protocol version, the build and the number of withdrawals.
`tests/test_comprehension_study.py` checks the kit with made-up sessions
only. Those are not results.
