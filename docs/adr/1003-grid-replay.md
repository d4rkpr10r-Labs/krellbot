# 1003 · Paper grid replay

**Context** The v1 grid label describes one long-only rule. To test a true
ladder, each level needs its own buy, profit order, stop, inventory and P&L.

**Options** Infer intrabar order and liquidity from highs and lows, or keep
strict bar crossings separate from executable recorded depth.

**Decision** Require two to fifty distinct weighted GTC limit entries and
one higher sale per entry in a 1.1 grid. Choose a versioned model in the
document. Use the preceding closed signal to fund resting orders and cap
the grid against initial capital. A strict bar crossing fills at the limit.
A protective stop wins an ambiguous bar, even on the purchase bar. A new
buy cannot take profit until the next observation. In recorded depth mode,
consume opposing levels once per frame and never manufacture size from a
candle. A stop there triggers when the bar's low or the best bid reaches it
and never sells above the stop. A partial purchase starts a sale for the
filled units only.

**Consequences** Simulations are deterministic, local and wallet-independent.
A fixed decimal context makes results independent of the caller. Bar size
and queue position remain unknown. Replaying a grid never arms it or
promotes a receipt. Digests bind the plan, recording, decisions and ledger.
Only verified 1.1 grid fields enter this engine. The engine is a library:
no page, route or command calls it yet, and T-03b adds it to the web
workstation. The `grid_cross` model is declared only by this replay. Existing
v1 histories, other paper schedules and the shared fill models are unchanged.

**Reversal** Remove the engine. Keep the schema field and receipts readable.
Change future execution assumptions under a new model version.
