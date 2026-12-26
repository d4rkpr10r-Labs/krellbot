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

The first configured limit reached freezes every new entry. A missing mark, unreliable holdings or stale evidence also blocks admission. A fresh closed spot candle supplies the spot mark. For prediction contracts the mark is the observed bid for the held side, read during the contract's trading hours. On Polymarket those last while the market accepts orders, also after its `endDate` (see [ADR 1173](adr/1173-held-bid-clock.md)). Neither price guarantees available size. A missing bid cannot be replaced with a simulated fill price.

The status read returns loss and state per unit. Stale and unknown states have no numeric loss. Its `fresh_for_ms` gives each unit's time left in milliseconds, counted from when the server made the reading: the time until the oldest observation that unit's loss rests on reaches the age limit. It is `null` for a unit with no open holding, whose loss rests on no price, and `0` once no time is left, which includes every stale or unknown state. Count the time from when the request was sent, not from when the answer arrived. The **Paper risk dashboard** withdraws each currency's loss and state when its time runs out, even if left open, and says the prices are out of date and to refresh (see [ADR 0630](adr/0630-loss-figure-deadline.md)). Reads have no side effects. Settings changes, ticks, entry attempts and a paper **Close position** enforce the policy. When idle, a stale clock takes effect at the next check. Recheck the affected paper runs for new observations. Protective exits, manual closes and settlement continue. To clear all limits, save an empty `limits` object. Changing a limit or recovering a price never releases an existing freeze. Use **Operations → Release entry freeze** once the issue is resolved.
