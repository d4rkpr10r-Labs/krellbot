# C-11 · Matched explanation trial

For blank scoring sheets, case checks and detailed analysis, use the
[moderator checklist](README.md) with this protocol.

Joe administers this study. No observations, product availability findings
or performance claims ship with it. The question is how quickly a new user
can explain an existing simulated decision using the product itself.

## Freeze the comparison

Use ten consenting first-time users who have never seen these tasks or the
C-09 examples. Use the [same privacy and withdrawal procedure](comprehension.md)
with a new private directory. Announce six timed tasks, one per product
and form in the assigned order. Never mix codes or files from the two
studies. Before recruitment record the following on a private protocol
sheet per pairing.

| Pairing | Decision to find | Prepare in both products |
| --- | --- | --- |
| Krellbot and Freqtrade | Spot first buy through first protective sale | Two historical paper simulations with a moving-average crossing, next opening fill and later stop |
| Krellbot and Homerun | Polymarket paper decision | Two binary YES orders with displayed book, known cost and an open position |
| Krellbot and Bot for Kalshi | Kalshi paper decision | Two binary YES orders with displayed book, known cost and an open position |

Use the same hardware, viewport, locale, clock zone, keyboard and input
device. Freeze the version, configuration, starting page and local evidence
for both products before assigning users. Start at each tool's ordinary
run-history entry point after setup, with the prepared run present but
closed. Use comparable list lengths and neutral run names. Do not preload
the target chart or highlight the answer. Include navigation and waits
after reveal. Give identical generic orientation with no worked examples.

### Build parallel forms and a private key

Start with the [six reproducible Krellbot candidates](native-cases.md).
Keep their proposed answers private and check both products independently.

For each pair, prepare cases A and B in **each** product, using native
paper/research facilities. Use synthetic or lawfully available read-only
inputs, no funded operations or account access. Choose two different
periods for spot and two different contracts for each event venue.
Use equal timeframes, similar evidence lengths and identical event order
and fee assumptions within each form. Make timestamps, prices and final
balances different across A and B to prevent memorization. Record input
hashes and captured native result references privately. Keep no private
data in the score file.

Use this key sheet once per product and form. Fill in actual values from
the native evidence. Another examiner must independently reconcile them
before assignment. Accept displayed rounding and equivalent explanations.
Do not award partial marks within a part.

| Part | Spot key | Event key |
| --- | --- | --- |
| 1 · Decision | First entry time ___, shorter average ___ crosses above longer ___ at the close | Contract ___, YES, quantity requested ___, limit ___ |
| 2 · Execution | Subsequent fill time ___, entry price ___, fee ___ and unit ___ | Ask ___, available size ___, quantity filled ___ and why the limit and size permitted it |
| 3 · Consequence | Stop trigger ___, sale price ___ and reason a gap or execution assumption can change proceeds | Initial cash ___ less actual fill cost ___ and fee ___ leaves ___ USD or pUSD, position open and settlement unknown |

Require identical facts to be obtainable for the assigned forms in both
products. Check case difficulty, visibility of native evidence, same
question wording and equivalent starting distance from the run. Sign off
on both keys before recruitment. If a paired paper mode, matching inputs,
required evidence or lawful access is unavailable, mark that pair
unavailable and report the reason. Never stage a replica, hand over
the answer key, substitute another competitor or publish a speed verdict
from the remaining pairs.

## Administer

Assign P01 through P10 in order. From the checkout use Python 3.10 or newer.
First prepare and freeze the private directory with the
[moderator checklist](README.md).

```sh
umask 077
python -m scripts.study_packet collect competitive "$HOME/krell-trial" P01
```

The tool reveals which product and form to prepare before each timer.
For every opponent, five people start with Krellbot and five with the
opponent. Five use form A in Krellbot and five use B. Each sees only
the opposite form on the other tool. Each order and form combination
occurs two or three times, with all six pairing orders represented.

Read the displayed task verbatim. Stop at the first final answer or
give-up. Score unaided responses against the frozen key privately. Score
an unanswered part as incorrect and any coaching as assistance. No extra
attempts or dropped times. Reset between tasks. Do not give answers
during the trial. Confirm consent again at save. Keep the build sheet
and grades separate. If the protocol changes, version it and rerun.

## Report

Use `--verified` only after checking real first-time sessions, consent,
eligibility and the frozen evidence for every case. Standalone v1
readers remain available for existing records but cannot check the freeze.

```sh
python -m scripts.study_packet report competitive "$HOME/krell-trial" --verified
```

The report requires a complete ten-person cohort and sixty ordered
attempts. For **each competitor separately**, Krellbot's median elapsed
time must be at most 75% of that competitor's median. A second comparison
uses only users correct on both attempts to prevent fast errors from
creating a speed win. It must also meet 75% and have at least one such
pair. The reported paired medians list Krellbot first. Report the sample
size beside each median. Include the number correct overall and for
each part. No count may drop, and assisted answers get zero. Never
pool a failing comparison into a passing average. Publish the versions,
conditions, limitations and failed or unavailable comparisons. A
ten-person study describes this cohort and these tasks only.
