# Prepare the six Krellbot comparison cases

Use the development environment from the frozen checkout. Run this step
before recruitment in a private account. Use a new directory separate from
the trial sessions. No network, exchange key or existing paper home is needed.

```sh
umask 077
cases="$HOME/krell-cases"
PYTHONPATH=src python -m scripts.study_cases prepare "$cases"
PYTHONPATH=src python -m scripts.study_cases verify "$cases"
```

Preparation refuses an existing directory. Verification runs all six
simulations again and checks every file byte against the package. It
refuses changed, missing, extra or linked files and unexpected directories.
On POSIX the package root must deny all group and other access, including
after transfer. On Windows use a private account and check the folder ACL
before use. Verification cannot certify Windows permissions. Keep the original
directory intact. If a command fails, check the checkout, environment
and destination. Rebuild into a new directory.

## Keep the three folders separate

* **participant** contains only the two approved task texts. The timer
  reveals the appropriate text. Never reveal a task before timing starts.
* **templates** contains a blank twelve-row key sheet in protocol order.
  Use the [moderator checklist](README.md) to create the actual private
  study directory and key sheet.
* **moderator** contains the six private input sets, native outputs and
  proposed answers. The index maps each protocol task to its folder
  and records SHA-256 for every input and result. The answer rows have no
  starting screen, permission or independent check. Do not give the
  moderator files to participants or import them as scores.

## Reproduce and match the tasks

For **spot-A** and **spot-B**, open a separate offline research workspace.
Use the supplied `pack.json`, hourly `candles.csv` and `settings.json`.
The two periods run the same dual moving-average starter with 1,000
simulated USD, a 40-basis-point fee on each side and zero slippage.
Check the trace, next-open buy and subsequent gap stop against the native
receipt and trades in `result.json`. Bar timestamps mark the beginning
of the hour. The signal uses the closing price.

For each **kalshi** and **polymarket** form, use its own `pack.json` and
`recording.json` with [exact event replay](../../prediction-markets.md).
Use a build with versioned Kalshi fees and Polymarket condition and outcome
token checks. Earlier readers can reject these recordings. Keep all fields
intact. Match the recorded fee terms, contract, book timestamps and size. Compare
the saved pack hash and recording hash with the index. Reconcile the
execution limit, later ask, fee, balance and unsettled YES position against
the native order and account in `result.json`. These synthetic identifiers
are for isolated replay only. Never request them from a provider.

Use the [matching protocol](competitive-trial.md) to arrange the same
forms in the counterpart's native product. Record exact builds and starting
screens privately. An independent examiner must reconcile both products
and confirm every scored fact can be found from the normal history screen
without extra hints. A simulation file alone cannot establish this. For
example, a replay summary showing a fill count without the recorded ask,
size and limit is insufficient. If either product cannot expose the facts
or run a comparable case lawfully, record that pairing as unavailable and
withhold the verdict. Never substitute these files for a competitor result.

Transfer verified answers individually into the private study key sheet.
Record the actual native result hashes if the matched forms changed.
Collect only after all twelve cases meet the protocol. This preparation
creates zero participant records and gives no credit toward a study result.
