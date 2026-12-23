# 0602 · Local event family limits

**Context** Separate run wallets permit multiple positions on the same event. A second run, market or outcome can exhaust the same loss allowance twice. A pending order can do so before its first fill.

**Options** Infer relationships from titles, pool cash across venues, or use provider identity plus explicit related groups. Titles can collide. Kalshi USD and Polymarket pUSD have different settlement units.

**Decision** Persist the native provider and event ID with workstation reservations. Use a versioned local policy in the operational ledger. Apply all matching groups, including overlapping limits. Count open markets across venues and cap loss independently per settlement unit. Count open cost, cumulative fees, negative realized results per run and contract, and the entire pending buy reservation. No credit for profits on other contracts or for possible offsets. Recheck at simulated fill under the same writer transaction as each transition.

**Consequences** API writes require the current policy revision. Absent limits preserve normal behavior. A holding without its event identity makes every limit in its settlement unit unknown. An unresolved settlement makes only the limits on its own family unknown. Unknown limits block covered entries. A fresh observation of an older holding records its event identity. Sales and settlement remain available. The grouping implies no equivalence between rule sets.

**Reversal** Replace the limits with an empty list through the authenticated endpoint. Retain family links and historical policy rows. A changed loss model requires a new version.
