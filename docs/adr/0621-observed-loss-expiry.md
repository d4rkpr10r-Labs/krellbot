# 0621 · Expire each displayed currency loss with its oldest mark

## Context

At exactly the policy age limit a wallet or event mark could still authorize entry while a forward mark was stale. The open risk panel expired individual positions but retained the previous numeric loss and clear status. Forward projections also carried raw submitted prices outside their checked valuation.

## Decision

Treat the age limit as an expiry instant everywhere. Calculate each currency’s shortest remaining observation lifetime in the same pass as its loss. A clear or breached value with no open positions needs no clock. Return a lifetime of zero for stale or unknown evidence. Restrict public values to the checked projection. Start the dashboard clock when the request begins so waiting for a response never extends a quote. Preserve the original decimal strings and the separate freeze status.

## Alternatives and reversal

Periodic polling alone can outlive short limits. A workstation timestamp assumes synchronized clocks. Relative expiry may withdraw a value slightly early. Refreshing retrieves a new report without mutating policy or holdings. Earlier clients can ignore this extra report field. Ledger, policy and mark storage remain unchanged. Keep the same expiry rule across providers if replacing the display.
