# 0603 · Fee-inclusive spot entry protections

**Context** A strategy can stay eligible immediately after losing a position. Paper ticks and research can disagree when their fills occur on different bars. A protection needs a common rule and observable inputs in both.

**Options** Use wall time, count signals, or use the actual close of each attributed round trip and count closed candle intervals. A missed tick changes wall time and a signal may have no fill.

**Decision** An optional, versioned `risk.protections` field travels with the spot pack and its existing digest. Each engine reduces actual simulated fills into fee-inclusive closed trades. A pure evaluator applies the same bounded rules at each bar. Lock from the closing fill through the requested number of subsequent bars. Measure loss and profit against starting capital. Paper rebuilds its history from attributed journal rows and the daily-loss cash evidence. Missing evidence holds entries. Locks stay local to that strategy, venue, pair and mode.

**Consequences** Market exits, settlement and protective stops continue. A stop seen by a tick counts before another buy can commit. A recurring 1.1 installment is a purchase: a lock or missing evidence skips it, and it is never caught up. Live keeps no such history, so a live arm of a protected pack holds new entries rather than ignore the rules. Buying and selling may still occur at different prices and times across execution models. The research trace keeps both rule target and protection outcome. The legacy receipt stays unchanged for existing packs.

**Reversal** Remove the optional protection block from a new revision. Keep original revisions, traces, paper history and model version readable.
