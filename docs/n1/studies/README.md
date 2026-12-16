# Moderator checklist for Joe

Use two **separate ten-person cohorts** of consenting first-time users.
Keep each cohort together for all its tasks. Do not recruit the same person
into both studies. No automation counts as a participant.

| Protocol | Tasks per person | Instructions and private keys |
| --- | --- | --- |
| C-09 | 3, one each for spot, Kalshi and Polymarket | [Comprehension](comprehension.md) |
| C-11 | 6, matched A/B cases against Freqtrade, Homerun and Bot for Kalshi | [Competitive trial](competitive-trial.md) |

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
   was saved and the next public task starts without prior material.
   Hidden input and an alternate terminal screen are additional safeguards.
   They cannot protect an exposed moderator window.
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

* **scores.csv** is the assignment and grading sheet. It has 30 or 60
  rows in presentation order. Each row identifies the protocol, code,
  step, task, elapsed milliseconds, unaided flag and three marks. For
  C-11 the task is opponent/product/form. Never enter results into the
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
For C-11 prepare distinct A and B cases within each product. Privately
retain the native references, input hashes and setup sheet. Require a
second examiner to verify the keys and equivalence across products.
Use plain text cells. Set `lawful` to `yes` only when permitted to use the
evidence. Set `checked` to `yes` only after verification. If unavailable,
enter `no`, report the unavailable pairing and withhold that study's
verdict. A well-formed hash cannot establish authenticity or permission.

## Freeze before the first session

Use one of these arrangements before the first successful check.

* **Native files**. When permitted to keep the private captures with the
  study, create an `evidence` subdirectory. Name the first result file
  `01`, the next `02`, continuing in the order of data rows in `keys.csv`,
  excluding its header. End with `03` for comprehension or `12` for the
  comparison. Use the original bytes, no extensions, links or extra files.
  The tool reads each file locally and checks its SHA-256 against the
  corresponding key row. It never opens a file as a program.
* **Key sheet**. For captures that must stay in their original locations,
  leave the `evidence` directory absent. Check each original against its
  listed SHA-256 manually before enrollment and before reporting.

```sh
python -m scripts.study_packet check comprehension "$study"
python -m scripts.study_packet check competitive "$trial"
```

The first successful `check` freezes the parsed key rows, assigned order,
task wording and evidence mode. `collect` does the same if first. This
writes a local digest to `.study-protocol/identity.sha256` and a visible
`protocol.txt` receipt with no grades or participant details. Keep both
with the private packet. Compare the receipt with the examiner's record.
A copy that omits the hidden folder cannot use the receipt alone. Later
checks, collection and both reports compare against the same digest.
Files in `evidence` are verified again on every command. An interrupted
check, mismatch or lost marker requires investigation. Withhold the
result. Restore only the original verified files. Never edit the digest,
swap out a case or start another attempt for a participant.

Only a moderator can verify authenticity, consent and eligibility. The
digest detects unintended changes. Anyone able to replace the entire
packet could replace the marker too.

## Run the scheduled tasks

Use the consent, reset and grading instructions in the linked protocol.
Read them before displaying the timer. Use these commands in place of
the individual collector commands. They call the same timers and save
the same v1 records. Run one command for one person in the correct
study. Assign P01 through P10 in recruitment order within each cohort.

```sh
python -m scripts.study_packet collect comprehension "$study" P01
python -m scripts.study_packet collect competitive "$trial" P01
```

Use a private interactive terminal. Disable recording, sharing and
transcripts. Never pipe the collector. Confirm that the terminal
supports hidden grade input before the
study. Keep other terminals, prior responses and private material
off the participant screen.

The first Enter at the final answer or give-up stops timing. Turn
the display away before pressing Enter again for private grading.
In xterm-compatible terminals, grade prompts use the alternate screen.
It clears before the next task. On all interactive terminals, enter yes
or no without visible feedback. If the terminal cannot hide grades, record
an interruption and withhold the result. Do not repeat the attempt.
Return the display only for the next task reveal.

Keep grades private while entering them. Never coach or repeat attempts.
Stop at the first final answer or give-up. Mark any help as assisted and
unanswered parts incorrect. Ask for permission before saving. Do not
replace participants after an interruption or withdrawal. Delete a
withdrawn file and all derived score copies. Withhold results for any
incomplete cohort. Log only the number of interruptions separately.

## Reconstruct and report

Only after verifying ten real, eligible, consented sessions against the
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

The aggregate's `preflight` field identifies the check as `native-files`
or `key-sheet`. Both outputs require the original protocol files.
If either or both are missing, withhold the result and restore the
original packet. Never recreate a freeze after collecting sessions.

Only for sessions independently documented as predating protocol
freezing, add `--legacy-v1` alongside `--verified`. The aggregate records
`manual-v1`. This exception requires that neither protocol file nor
the evidence directory is present. Missing files alone cannot establish
that a study predates freezing. Never use this option to recover a copy.

The aggregate JSON excludes individual codes and keys. Report the frozen
builds, study conditions, interruptions and limitations alongside it.

* C-09 requires all three answers correct, unaided, in **under 300,000 ms**
  for **at least eight of ten on every path**. Diagnostic part totals
  credit unaided answers regardless of time. Time and assistance can overlap.
* C-11 reports the full and both-correct median reductions per opponent.
  Each must reach **25%**, without lower total or per-part accuracy.
  Full medians use ten attempts per product. The paired denominator is
  `both_correct`. Zero pairs yields a null reduction and no pass. Use the
  original scorer verdict, never a rounded percentage.

The procedure never sends data or publishes a result.
