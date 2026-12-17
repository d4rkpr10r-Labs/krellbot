# 1005 · Shared paper basket

**Context** Independent single-asset runs can spend the same cash twice.
Target weights are meaningful only for a shared marked portfolio.

**Options** Combine isolated results, allocate in arbitrary purchase order,
or solve for funding after turnover costs in one synchronized replay.

**Decision** A 1.1 basket chooses an explicit signal market. Prior closed
signals drive next-open orders. One venue and quote asset fund every leg.
Reject aliases that duplicate an asset, missing marks, gaps, mixed
currencies, and weights above the pack risk cap. Rebalance only when drift
exceeds the band. Solve for equity after fees before selling excess units
and buying deficits. Cap every debit at remaining cash. Honor the original
percentage stop per asset. In a recorded frozen interval only sales and
protective exits can execute.

**Consequences** The replay's cash, holdings, decisions and fees are
inspectable. Prices, rounding and stops can move the portfolio outside the
band at close. Report that explicitly. No executable size is inferred.
The simulation cannot arm, share a forward wallet, inherit an unrelated
wallet freeze, or write to a local account.

**Reversal** Disable new replays at the command boundary. Keep the 1.1
schema, deployment refusal and prior receipts readable.
