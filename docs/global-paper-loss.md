# Global paper loss

A loss budget is optional. The local session can read `GET /api/v1/paper/global-loss` and replace settings with `PUT` at the same address, using the loopback origin, session and CSRF header. Send the entire set of active limits with the latest revision. A first policy can look like this.

```json
{
  "revision": 0,
  "limits": {"USD": "50", "USDT": "40", "pUSD": "20"},
  "max_age_seconds": 7200
}
```

Each amount is a positive fixed-point string. The age limit is 1–604800 seconds. Choose an age that matches the expected time between closes and book observations. A revision conflict returns 409. Read current settings before retrying.

Krellbot combines each strategy's realized result and open value, subtracting remaining cost and fees. The budget covers the retained local paper history. USD results across Kalshi and USD spot wallets contribute to one threshold. Polymarket pUSD and spot USDT stay separate. Positive results in one unit cannot offset losses in another.

The first configured limit reached freezes every new entry. A missing mark, unreliable holdings or stale evidence also blocks admission. A fresh closed spot candle supplies the spot mark. For prediction contracts the mark is the observed bid for the held side. Neither price guarantees available size. A missing bid cannot be replaced with a simulated fill price.

For a held Kalshi or Polymarket position, both the market update and the
bid must be observed during trading hours. A delayed book can arrive
after the close even when the provider still lists the market as active.
The value becomes unknown at close or if a check cannot verify the
market or bid. If market updates disagree on hours, the replacement
needs newer market terms and a bid at least as recent as the previous
one. After a failed check, a new book alone cannot restore the price.
The market update must also be newer than that failure. The position stays open
for settlement. Check the run again to replace an older cached quote
that lacks trading hours. The quote and its trading hours are stored
separately. If the files are incomplete or disagree, check the run
again to obtain a verified pair. Status reads never write or lock the
files. An entry check waits for a publication in progress. A pending
clock file means that publication did not finish. The bid stays unknown
until a newer market update and a current book replace the pair.
See [ADR 1173](adr/1173-held-bid-clock.md) and
[ADR 1182](adr/1182-observed-mark-window-binding.md).

The status read returns loss and state per unit. Stale and unknown states have no numeric loss. Reads have no side effects. Settings changes, ticks and entry attempts enforce the policy. When idle, a stale clock takes effect at the next check. Recheck the affected paper runs for new observations. Protective exits, manual closes and settlement continue. To clear all limits, save an empty `limits` object. Changing a limit or recovering a price never releases an existing freeze. Use **Operations → Release entry freeze** once the issue is resolved.
