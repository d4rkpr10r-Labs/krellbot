# C-11 · Trial against competing tools

For blank scoring sheets, case checks and detailed analysis, use the
[moderator checklist](README.md) with this protocol.

The owner runs this trial with twelve first-time users. This kit holds
no results and makes no claim about any other tool. Each person explains
three simulated decisions in Krellbot and three matching decisions in
other tools: six timed tasks. Nothing leaves the computer. A saved
session holds a code such as P01, the task order, a fingerprint of the
setup, six times, whether help was given and eighteen right or wrong
marks. It holds no name, recording or notes.

| Slot | Krellbot task | Other tool |
| --- | --- | --- |
| `jesse-or-freqtrade` | C-09 spot task (the stop example) | Jesse or Freqtrade, the owner's choice |
| `bot-for-kalshi` | C-09 Kalshi task (the waiting example) | Bot for Kalshi |
| `homerun` | C-09 Polymarket task (the waiting example) | Homerun |

The Krellbot tasks, their steps and their answer key are the C-09 ones,
word for word: see the [C-09 guide](comprehension.md). Its tests pin
every label and number to the shipped app. Each slot is compared on its
own, and the target for each is the plan's: a median time at least 25%
lower than the other tool's, with no loss of accuracy.
[ADR 1111](../../adr/1111-matched-explanation-trials.md) records the
choices.

## Before the first session

Write the setup file into a private folder outside the Krellbot
checkout. The script refuses a folder inside it.

```sh
python scripts/competitive_trial.py setup ~/krell-trial
```

Fill in every empty field of `setup.json` in a text editor:

- `krellbot_build`: the Krellbot build used for all twelve people.
- For each slot: `tool` (for the first slot, `Jesse` or `Freqtrade`),
  `version`, `start` (what you open before the timer, with the prepared
  result present but closed), `card` (the task the person reads) and
  `key` (the required facts for parts 1, 2 and 3).

Prepare, in each other tool, one simulated or paper decision of the same
kind as its Krellbot task: a spot stop sale, or a limit order on a
prediction market that waits and then fills. Use made-up or public
inputs and no account, key or money. Write the card with the same three
questions as the Krellbot card (what happened, why, and would the same
inputs do it again?), at the same level of detail. Write the key from
what that tool shows. Have a second person check that each pair asks for
the same kind of facts and is about as hard, before anyone takes part.

The script refuses to time or score anything until every field is
filled in. Sessions are tied to the setup: changing it afterwards stops
the report. To change it, raise the protocol version, start a new folder
and run all twelve again. If a slot cannot be matched fairly, do not
substitute another tool; the kit gives no result without all three.

## People

- Recruit people who have not used Krellbot or any of these tools, and
  did not take part in C-09.
- Use one computer, browser, screen size and language for everyone.
  Prepare Krellbot for each person as the C-09 guide says. Reset each
  other tool to its prepared state between people.
- Give codes P01 to P12 in the order people agree. The code sets the
  order: each order of the three slots is used twice, and in every slot
  six people start with Krellbot and six with the other tool.
- Only replace someone who withdraws: the next recruit takes the same
  code. Never replace anyone because of how they did. Note the number of
  withdrawals for the report.

## Consent

Read this aloud. Type `consent` only after a clear yes.

> We are comparing how clearly a few simulators explain their decisions.
> There are six short tasks, each timed separately. Use only the screen
> and answer aloud. Tell me when an answer is final, or when you want to
> stop. I will keep only a session number, the task order, the times,
> whether I helped and right or wrong marks, on this computer. You can
> say no or stop at any time without giving a reason.

## Run a session

From the Krellbot checkout, with Python 3.10 or newer, on Windows, macOS
or Linux:

```sh
python scripts/competitive_trial.py collect P01 ~/krell-trial
```

- Before each task the script names the tool and what to open. Press
  Enter to show the task: the timer starts then and includes reading.
- Press Enter at the first final answer or give-up. At ten minutes say
  time is up and press Enter. If you pressed Enter early by mistake, say
  so when asked.
- Give no hints and press nothing for them. If you helped, answer no to
  unaided. Grade each part privately with that tool's key, using the
  C-09 scoring rules. Give no feedback until all six tasks are over.
- Once a task is graded, the script wipes the terminal and its
  scrollback, as in C-09. Use the same terminal checks.
- After the six tasks ask again, then type `save`. Anything else, or
  Ctrl-C at any point, saves nothing. If someone withdraws after saving,
  delete their file.

## How the report decides

For each slot, separately:

- Speed: each tool's median over all twelve people. A task counts at its
  time only if all three parts are correct, unaided, the timer stopped
  at the answer and it took under 600,000 ms. Anything else, including a
  give-up, help or a mistimed task, counts as 600,000 ms, so a fast wrong
  answer never helps either tool. With twelve times the median is the
  mean of the middle two. The slot needs Krellbot's median to be at most
  75% of the other tool's. This is checked in whole numbers, so 24.9%
  never passes as 25%, and the printed percentage is cut, never rounded
  up.
- Accuracy: Krellbot needs at least as many fully correct answers as the
  other tool, and at least as many correct for each of the three parts.
  Equal counts pass. A faster but less accurate Krellbot does not.

A slot is met only when both hold. No slot can make up for another.

## What it can and cannot show

It can show how these twelve people did on these six tasks, with these
versions and this setup. It cannot show that one tool explains better
in general: twelve people are too few for a general claim, the report
runs no significance test, the other tools' tasks are prepared by the
owner and may be easier or harder than Krellbot's, and the moderator
knows which tool is on screen. Krellbot's two waiting tasks share one
screen, so whichever comes second also measures practice; each comes
first for half the people. Report every slot, met or not, with the
protocol version, the setup, the versions and the number of
withdrawals.

## Score the trial

```sh
python scripts/competitive_trial.py report ~/krell-trial
```

Until `setup.json` is complete and P01.json to P12.json are all saved,
the report says what is missing and gives no result. It refuses a
damaged, changed or hand-edited file and names it. The fingerprints
catch accidental changes, not deliberate forgery, so never edit a
session file. `tests/test_competitive_trial.py` checks the kit with
made-up setups and sessions only. Those are not results.
