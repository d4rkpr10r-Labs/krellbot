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
a resting buy or profit sale fills at its own limit. Recorded depth only
decides whether it fills and caps its size. Recorded bids price only pack
exits and stops, and a stop never sells above its stop. A stop there
triggers when the bar's low or the best bid reaches it, also on the
purchase bar. A triggered stop keeps its cap until it sells out, even after
a later pack exit. A pending pack exit becomes a stop if the stop triggers.
Size taken at a price stays spent across frames while that price is shown,
as in event-contract paper fills. A frame with no rows on a side clears
that side's spent size. Never manufacture size from a candle. A partial
purchase starts a sale for the filled units only and cancels the rest. No
level buys while another has stop or exit units left to sell.

**Consequences** Simulations are deterministic, local and wallet-independent.
A fixed decimal context makes results independent of the caller. Bar size
and queue position remain unknown. Replaying a grid never arms it or
promotes a receipt. Digests bind the plan, recording, decisions and ledger.
Only verified 1.1 grid fields enter this engine. Every frame and book is
checked before a replay starts. A recording holds at most 1,000,000 book
rows, and a replay stops above 100,000 fills. These bounds keep one call
within seconds and its JSON result within tens of megabytes. The call
needs more memory than that while it runs. A measured replay of 100,000
frames and 1,000,000 rows returned 21.7 MB of JSON and grew the process by
228 MB. The web workstation runs the engine from **Strategies** through a
local route. That route takes a recording of at most 1 MiB and replays only
a saved, validated grid revision. No command calls it. Only this replay
declares `grid_cross` and its own `depth_constrained` assumptions. Existing
v1 histories, other paper schedules and the shared fill models are
unchanged.

**Reversal** Remove the engine. Keep the schema field and receipts readable.
Change future execution assumptions under a new model version.
