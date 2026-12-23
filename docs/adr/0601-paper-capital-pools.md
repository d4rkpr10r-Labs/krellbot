# 0601 · Separate capital pools and currencies

**Context** Spot runs draw on the same cash at a venue. A prediction run has its own funded ledger allocation, even if another run on that provider uses the same quote. The settlement unit for a Polymarket paper contract is pUSD.

**Options** Adding starting balances counts the same spot wallet more than once. One total by currency hides isolated allocations. Converting currencies requires a priced, dated conversion source.

**Decision** The v1 exposure read groups spot by venue and quote, and events by provider, run ID and settlement unit. Cash is the recorded wallet balance once per pool. Only order reservations reduce available event cash. Open cost aggregates remaining principal before fees in a single group. Show recorded quantities separately. Withhold unsupported figures, including holdings whose journal and wallet disagree.

**Consequences** The read makes no market-price claim. It includes stopped event runs until their exposures resolve. An unreadable source is reported independently so the other source stays visible. The legacy per-asset endpoint and receipts are unchanged.

**Reversal** Remove the panel and route. No migration or order-history rewrite is involved.
