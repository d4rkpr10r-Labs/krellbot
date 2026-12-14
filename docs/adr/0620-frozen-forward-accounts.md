# 0620 · Report committed forward work during an entry freeze

## Context

A file-name search mistook the saved loss policy for a wallet. It also missed forward accounts stored by revision or market. A short entry sells inventory and a cover buys it back. Counting all buys would describe an exit as new exposure.

## Decision

Use the paper venue registry for spot wallets. Keep the spot and event summary intact and list grid, basket, margin and maker accounts separately. Verify each local receipt. Report the current account state and retained entry fills only. Margin counts entry reasons, maker counts executed bids and basket lists its markets together. A changed freeze generation or unreadable receipt makes the summary unavailable.

## Alternatives, consequences and reversal

Putting each forward account into the arm count would suggest it ran on a schedule. Exposing its raw receipt would disclose unneeded strategy data. The extra list can be omitted for older clients without changing a ledger or authorization. The report stays local and can take longer for very long histories. Reading it never advances an account.

## Refresh and identity

An arm can stop or a position can close without a new freeze generation.
Refresh the expanded report on focus and five seconds after each completed
read. Supersede an older request and discard late or malformed results.
Closing the details cancels receipt reads. A missing store is normal on a
new workstation. A store that cannot be listed makes this report unavailable.
Use the public revision digest, or the market digest for makers, to distinguish
accounts on the same pair. Neither identifier exposes a ledger path.

Keep the five-second gate checks and the immediate checks on focus and
manual refresh. Reuse the last valid snapshot only when both the generation
and the engaged flag match. A legacy kill can change the flag alone.
Consumers still receive stale and recovery transitions. The expanded
report refreshes independently, even when the gate stays unchanged.

The workstation rechecks the displayed generation before sending a release.
A changed or unreadable freeze needs another review. This read can prevent
a stale tab from submitting a release, but a second writer can still act
between the read and command. The shared kill command and live gates stay
unchanged. For an atomic guarantee, the owner would need to authorize
passing the reviewed generation to that command and comparing it while
holding the existing freeze lock, before either state write. A mismatch
must refuse without changing either the new generation or the kill file.
Removing the workstation check would restore the prior one-request behavior.
