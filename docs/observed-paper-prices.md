# What a paper position is worth now

Open **Run → Advanced → Paper risk dashboard** and find **Paper exposure by capital pool**. Expand it after a market check, or use **Refresh pools** to read the latest local evidence. Refreshing this panel does not contact a venue.

* **Closed candle** uses the close of the completed bar on that spot venue and pair. Its time is the end of that bar. A forming bar cannot overwrite it.
* **Bid** uses the best bid for the held event outcome. A Kalshi NO bid is derived from the YES book. Polymarket uses the native book for the held token.
* **Stale** means the recorded observation has passed the allowed age. The default is five minutes. The maximum age in global paper loss settings also applies here. A check whose book read fails, is out of date or is malformed records nothing, and neither does a price that cannot be saved. The last bid stays until it reaches that age. A paused, closed or determined market is not read again before it settles, so its last bid ages out too. A closed candle renews only when the next bar closes.
* **Unknown** means an observation or holding could not be verified. A book that was read with no bid for the held outcome, a crossed book, a price off the market grid or a book under a different outcome token records an unknown price. No observation yet, a damaged observation file, an outcome waiting for confirmation, unverified holdings, a wallet mismatch, an unreadable loss policy or a total too long to compute exactly also read unknown.

Open value is the sum of each verified quantity times its observed price in one pool. The paper result combines realized proceeds less their costs, open value less remaining cost, and recorded fees. An expired or unknown input removes the estimates. It does not erase balances, positions or open cost. The best bid does not guarantee the full position could sell there.

**Exposure by asset** and **Paper P&L ledger** replay historical fills, including the wallet value at a past fill. Those snapshots never supply a missing price to current exposure or loss checks. The authenticated exposure response includes a `valuation` on each pool and position. Check its `state` and `fresh_for_ms` before displaying a current price.
