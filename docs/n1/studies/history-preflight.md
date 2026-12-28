# Check the native history screens before recruitment

Use this moderator procedure after generating and verifying the private
six-case directory with C-11b. The generator and the history tool exchange
files. Neither checkout needs to execute code from the other one. Use the
same frozen engine and development environment throughout the study.

First, in the checkout with the case generator, verify the original private
folder. Keep the moderator materials off the participant machine.

```sh
umask 077
cases="$HOME/krell-cases"
PYTHONPATH=src python -m scripts.study_cases verify "$cases"
```

Then use the checkout with the history tool. Supply a **new**, neutral
destination outside the packet, the checkout and any working paper home.
For example, the following prepares one examiner session.

```sh
umask 077
session="$HOME/trial-preview-01"
PYTHONPATH=src python -m scripts.study_history "$cases" kalshi-A "$session"
```

Use exactly the assigned form. The accepted names are `spot-A`, `spot-B`,
`kalshi-A`, `kalshi-B`, `polymarket-A` and `polymarket-B`. Use a different
new destination for each. The tool creates one native result from synthetic
inputs. It never reads the scores, proposed answers or permission flags.
An altered input, disagreement with the proposed result, failed history
read or existing destination prevents preparation. Check the build and
original package. Never modify a hash or reuse a partially prepared home.

## Inspect the participant's starting point

Use a workstation build containing the **Replay history** panel for event
forms. The service alone can stage and verify cases but cannot present
them to participants. Launch only after a successful preparation. Use an isolated browser profile
and the matching local workstation build. Keep automatic checks off, skip
any new strategy setup and do not pair accounts or configure credentials.

```sh
KRELLBOT_HOME="${session:?Prepare a new session first}" KRELLBOT_PREDICTIONS_OFFLINE=1 \
  krellbot workstation --open
```

* For spot, open **Jobs**. The single completed backtest opens its native
  result. Confirm that the trace and trades reveal the decision, subsequent
  fill, costs and stop. The matching source in **Strategies** is a draft
  so the moving-average lengths are inspectable. Leave it unvalidated.
* For events, open **Markets → Replay history**. Open the sole replay and
  inspect each decision. Check the market, limit, recorded ask and size,
  quantity, cost, fee, currency, remaining cash and open settlement state.
  Opening the entry runs the isolated replay again.

These checks are for the examiner only. Before timing, use a fresh session
and profile, complete normal setup and leave the history list visible
with its result closed. Keep only the assigned form accessible. Never show
the examiner's command line, packet, previous cases or scoring materials.

A second examiner must confirm visibility and equivalent starting points
in both products, matching inputs, native outcomes and lawful use. Withhold
the comparison if a fact or pairing is unavailable. No run of this tool
counts as a participant, task grade, time observation or approval.
