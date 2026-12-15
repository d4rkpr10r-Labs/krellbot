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

The status read returns loss and state per unit. Stale and unknown states have no numeric loss. Reads have no side effects. Settings changes, ticks and entry attempts enforce the policy. When idle, a stale clock takes effect at the next check. Recheck the affected paper runs for new observations. Protective exits, manual closes and settlement continue. To clear all limits, save an empty `limits` object. Changing a limit or recovering a price never releases an existing freeze. Use **Operations → Release entry freeze** once the issue is resolved.

## When a result expires

The oldest open observation contributing to each currency sets its deadline. A
mark is stale as soon as it reaches the configured age. This applies to spot
candles, held event bids, recorded maker bids and submitted forward prices.
A forward loss counts against that currency. Positive forward results cannot
offset losses elsewhere.

The dashboard withdraws an expired amount even if left open. Use **Refresh
risk checks** for a new reading. The displayed freeze state remains the state
at the last check. Reading a report cannot engage or release the freeze.

The status field `fresh_for_ms` contains the remaining milliseconds by currency.
Zero means no active observation can support the result. A null value means
that the calculation needs no open-position mark. Use `usage` for the status
and exact fixed-point loss. Forward positions expose their price only inside
the checked valuation returned by the exposure view.
