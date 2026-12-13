# 0620 · Report committed forward work during an entry freeze

## Context

A file-name search mistook the saved loss policy for a wallet. It also missed forward accounts stored by revision or market. A short entry sells inventory and a cover buys it back. Counting all buys would describe an exit as new exposure.

## Decision

Use the paper venue registry for spot wallets. Keep the spot and event summary intact and list grid, basket, margin and maker accounts separately. Verify each local receipt. Report the current account state and retained entry fills only. Margin counts entry reasons, maker counts executed bids and basket lists its markets together. A changed freeze generation or unreadable receipt makes the summary unavailable.

## Alternatives, consequences and reversal

Putting each forward account into the arm count would suggest it ran on a schedule. Exposing its raw receipt would disclose unneeded strategy data. The extra list can be omitted for older clients without changing a ledger or authorization. The report stays local and can take longer for very long histories. Reading it never advances an account.
