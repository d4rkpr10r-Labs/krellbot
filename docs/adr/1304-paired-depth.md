# 1304 · Pair recorded fills while preserving both unmatched legs

**Context** A quote is not evidence of available size. Venue times, rounding and settlement assets differ. The paired study has neither an account nor order-routing authority.

**Options** Assume a simultaneous hedge at displayed prices, require both orders to fill completely, or independently sweep each recorded book and retain every residual.

**Decision** Version 1 requires explicit local approval of the exact Q-03 pair. At a single reference time, inspect two captured observations and buy opposing outcomes. Reject unavailable, stale, settled, off-grid, out-of-order or incompatible evidence independently. Each leg is one immediate hypothetical buy that sweeps its recorded asks. Its fees round per fill as one paper order does. Kalshi fee terms must name a waiver-aware model and still apply at the reference time. Each leg must settle in its own venue's cash. A standalone quote supplies a display price only. Paired size is the lesser filled count. The remainder stays exposed on its original venue. No order history can be imported as proof.

**Consequences** This is a depth sensitivity study. It does not establish atomic execution, funding, settlement or profit. Fees are paper estimates, not venue receipts. Cash and fees stay separate in USD and pUSD. The matching time and residual quantities are explicit. A later execution model must take a new version.

**Reversal** Remove the read-only simulation route without changing local rule approvals, saved runs or recorded frames.
