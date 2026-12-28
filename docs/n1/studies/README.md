# Moderator checklist for Joe

Use separate cohorts of consenting first-time users: ten for C-09 and twelve for C-11.
Keep each cohort together for all its tasks. Do not recruit the same person
into both studies. No automation counts as a participant.

| Protocol | Tasks per person | Instructions and private keys |
| --- | --- | --- |
| C-09 | 3, one each for spot, Kalshi and Polymarket | [Comprehension](comprehension.md) |
| C-11 | 6, matched A/B cases against Jesse or Freqtrade, Homerun and Bot for Kalshi | [Competitive trial](competitive-trial.md) |

## Rehearse the display before each study

Use invented answers and a disposable study directory. Have a second
operator inspect the participant display from the participant's seat.
Run this check on the actual terminal, display and sharing setup.

1. Keep the moderator terminal on a private display. Show only the paper
   app and the current public task card on the participant display.
   Disable mirroring, notifications, recording and shared clipboard history.
   Never share the desktop, collector terminal or its scrollback.
2. Open the private key sheet and enter a distinctive synthetic grade.
   Reveal the next task. Inspect the participant view, including its
   window switcher and accessible history. Neither the key nor the prior
   response, grade, session code or private prompt should be accessible.
3. Repeat with an interruption during grading. Confirm that no session
   was saved and reset the private terminal before showing the next public
   task. The timer clears a supported terminal after grading. Inputs are
   visible as you type, and an interruption can prevent the clear.
4. Run reports privately. Never run `--sheet` on a shared terminal.
   Inspect only the aggregate report for handoff. Remove the disposable
   inputs and outputs before collecting real observations.

If private material is visible, stop before collecting responses and
correct the display setup. A synthetic check cannot attest to consent,
native evidence or a participant result.

## Prepare before recruiting

Run these commands from the checkout with Python 3.10 or newer. Use a
private local account and storage outside every Git checkout. The two
directories must be new. The rehearsal exercises both scorers in memory
with invented boundary cases and writes no grades or session files.

```sh
umask 077
study="$HOME/krell-study"
trial="$HOME/krell-trial"
python -m scripts.study_packet dry-run
python -m scripts.study_packet prepare comprehension "$study"
python -m scripts.study_packet prepare competitive "$trial"
```

Each directory gets two private UTF-8 CSVs. Keep these off the participant
screen. Preserve row order and header names.

* **scores.csv** is the assignment and grading sheet. It has 30 or 72
  rows in presentation order. Each row identifies the protocol, code,
  step, task, elapsed milliseconds, unaided flag and three marks. For
  C-11 the task identifies the pairing slot and product. Never enter results into the
  blank sheet for import. The confirmed timer files supply every grade.
* **keys.csv** has three C-09 tasks or twelve C-11 cases. Fill in the
  exact version and starting screen, including environment and case
  identifier. Hash the frozen, private evidence file for each case with
  `sha256sum` and enter only the 64 hexadecimal digits in
  `result_sha256`. Record the three expected answers in order under
  decision, execution and consequence, following the linked keys.
  For C-09 these mean action, explanation and repeatability. Do not put
  names, paths, credentials or observations about participants in any cell.

Verify both pinned C-09 examples in fresh paper homes before testing users.
For C-11 use the A rows for the six cases used by the scored protocol.
Mirror those exact native tasks in the private setup sheet and moderator
materials. The separate B rows hold distinct rehearsal cases and stay out
of the scored cohort. The shipped timer schedules products and slots, and
checks the frozen setup fingerprint for each scored record. Privately
retain the native references, input hashes and setup sheet. Require a
second examiner to verify the keys and equivalence across products.
Use plain text cells. Set `lawful` to `yes` only when permitted to use the
evidence. Set `checked` to `yes` only after verification. If unavailable,
enter `no`, report the unavailable pairing and withhold that study's
verdict. A well-formed hash cannot establish authenticity or permission.
Fill the competitive `setup.json` before either preflight or collection.

```sh
python -m scripts.study_packet check comprehension "$study"
python -m scripts.study_packet check competitive "$trial"
```

## Run the scheduled tasks

Use the consent, reset and grading instructions in the linked protocol.
Read them before displaying the timer. Use these commands in place of
the individual collector commands. They call the same timers and save
the same v1 records. Run one command for one person in the correct study.
Assign P01 through P10 for C-09 and P01 through P12 for C-11 in recruitment order.

```sh
python -m scripts.study_packet collect comprehension "$study" P01
python -m scripts.study_packet collect competitive "$trial" P01
```

Keep grades private while entering them. Never coach or repeat attempts.
Stop at the first final answer or give-up. Mark any help as assisted and
unanswered parts incorrect. Ask for permission before saving. Replace a
participant only after a withdrawal, using the same code, as both protocols
require. Delete the withdrawn file and all derived score copies. Withhold
results for an incomplete cohort and report only counts of interruptions
and withdrawals.

## Reconstruct and report

Only after verifying all real, eligible, consented sessions against the
frozen protocol, use `--verified` for that study. It records the operator's
attestation at invocation only. The program cannot prove provenance.
Keep the detailed sheet private. Redirect only to a new, private file
if a retained copy is needed. Delete retained copies by the stated date.

```sh
python -m scripts.study_packet report comprehension "$study" --verified --sheet
python -m scripts.study_packet report comprehension "$study" --verified
python -m scripts.study_packet report competitive "$trial" --verified --sheet
python -m scripts.study_packet report competitive "$trial" --verified
```

The aggregate JSON excludes individual codes and keys. Report the frozen
builds, study conditions, interruptions and limitations alongside it.

* C-09 requires all three answers correct, unaided, in **under 300,000 ms**
  for **at least eight of ten on every path**. Diagnostic part totals
  credit unaided answers regardless of time. Time and assistance can overlap.
* C-11 reports the full and both-correct median reductions per opponent.
  Each must reach **25%**, without lower total or per-part accuracy.
  Full competitive medians use twelve attempts per product. The paired denominator is
  `both_correct`. Zero pairs yields a null reduction and no packet pass.
  `protocol_passed` reports the shipped scorer's full-cohort verdict.
  The packet's `passed` also requires the both-correct speed check.
  These verdicts use exact comparisons before displaying percentages.

The procedure never sends data or publishes a result.
