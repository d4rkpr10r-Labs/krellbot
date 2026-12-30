# Live trading

> **This build cannot trade live.** Every public Krellbot build so far is
> paper-only: it refuses every live order, and no setting, key or file
> changes that. Krellbot 1.0 ships with live trading on both Kraken and
> Coinbase, once both pass qualification; if either is not ready, 1.0 waits.
> Builds that allow it go to named testers first. Krellbot has not yet
> placed a real order.
>
> This page explains how live trading works, so you know what to expect
> before your build allows it. Until then, every live control on this page
> refuses.

Live trading sends real orders to your exchange account, with your money.
Read [The risks](#the-risks) before you start. For a simulated run, see the
[paper trading guide](https://krellbot.dev/docs/paper).

## Venues

- **Kraken and Coinbase** are both live in 1.0. It ships once both pass
  qualification, and waits if either is not ready.
- **Binance** stays paper-only unless it passes its own qualification before
  1.0 is frozen.
- **Every other venue** is paper-only.

The workstation's preflight, live authorization, guardrails and live arm
each take Kraken and Coinbase. Live authorization offers BTC/USD: Kraken
calls it `XXBTZUSD`, Coinbase `BTC-USD`.

## 1. Make a trade-only key

Krellbot only accepts a **trade-only** key: one that can trade but can never
move money off the exchange. It refuses a key that can withdraw or transfer,
when you run preflight, when you arm, and again on every live tick.

**Kraken.** Create an API key with these permissions on:
- Query Funds;
- Query Open Orders & Trades;
- Query Closed Orders & Trades;
- Create & Modify Orders;
- Cancel & Close Orders.

Query Closed Orders & Trades is required: Krellbot reads your trade history
on every tick to see what filled, and reads your closed orders when it needs
an order's outcome. Without it, preflight stops when it reads your balance
and says the venue is unreachable.

Leave every funding permission off: every withdrawal, deposit and Earn
permission, including managing withdrawal addresses. Krellbot also accepts
the read-only Query Ledger Entries and Export Data permissions, and
WebSocket access. It refuses any permission it does not recognise.

**Coinbase.** Create a Coinbase Advanced API key with **View** and **Trade**
on and **Transfer** off.

**Store the key** in **Settings → Exchange keys**.

## 2. Run preflight

**More → Deploy → Live preflight.** Choose the venue, enter the strategy's
revision ID, and leave Mode on sandbox. Then press **Run preflight**.

Preflight never places an order. It checks:
- that you gave a revision ID;
- that the account is the venue you chose;
- the key's permissions: it refuses a key that can withdraw, a key that
  cannot trade and, on Kraken, a key with a permission it does not
  recognise;
- your free balance on the venue, which it shows.

It does not yet check that the venue would accept your first order, for
example its minimum order size.

## 3. Grant live authorization

**More → Operations → Live authorization** (under Advanced).
1. Type `LIVE` to confirm.
2. Choose how many hours the grant lasts. The default is 24; the most is 7
   days.
3. Press **Grant authorization**.

A grant covers one exact venue and pair. A new grant replaces the old one.
**Revoke authorization** removes it at once.

**When a grant expires or is revoked,** Krellbot stops trading that venue
completely:
- no new buys;
- no strategy exits;
- no stop repairs or stop raises.

The protective stop already resting at the exchange stays there, and nothing
else manages the position until you grant again. Renew a grant before it
runs out.

## 4. Check the guardrails

**More → Deploy → Live guardrails.** Choose the venue. Each rail shows
whether it is clear:

| Rail | Clear when |
| --- | --- |
| Paper-only rail | your build allows live trading |
| Kill switch | the kill switch is off |
| Grant expiry | a live grant is on file and has not expired |
| Stop required | the strategy has a protective stop |
| Max account percent | the strategy sets the largest share of your balance an entry may use |

Enter a revision ID to check the strategy's own rails. **Evaluate &
journal** checks every rail now and writes each refusal to the journal. The
live arm checks them all again before it arms.

**How large an entry is.** Each entry uses the strategy's max account
percent of your free quote balance on the venue (for BTC/USD, your free
USD). Krellbot first sets aside the assumed fee and slippage (see
[Fees](#fees)). There is no separate cap on order size, position size or
pairs beyond the one pair you granted.

## 5. Arm live

**More → Deploy → Live arm.** Choose the venue, enter the strategy's
revision ID, type `LIVE`, and press **Arm live**. Arming refuses unless:
- your build allows live trading;
- a grant covers this venue and pair;
- the strategy has a stop and a max account percent;
- the stored key passes its permission check.

The optional `KRELLBOT_ENABLE_LIVE` setting can turn live sends off.
Set it to `0` to refuse all live sends. Unset and the legacy value `1`
leave the other checks in force. Any other value refuses. The Docker
build and Compose recipes keep this setting at `0`.

## 6. Stop new buys, or get out

**Kill switch.** More → Operations. Give a reason, then press **Engage kill
switch**.
- New buys stop for every live run.
- Strategy exits and protective stops keep running, except behind a home
  restore's fence (below).
- It does not sell and does not disarm.
- **Release kill switch** lifts it.

**Restoring a home backup** fences every restored live run, which is
stricter than the kill switch:
- Before copying the runs, this build clears the saved account's
  agreements from the staged restore holds. An interrupted restore cannot
  use an earlier comparison to sell or change stops. If restore stops,
  keep the original backup and restore again into an empty home.
- The restore turns the kill switch on, with the reason "home restored",
  and pauses each live run's new buys.
- While the fence holds, Krellbot sends nothing on that exchange: no buys,
  no strategy exits, no stop repair or raise, and no check of orders whose
  outcome it does not know. A stop already resting at the exchange stays
  there and can still fill, but Krellbot is not managing the position.
- Only **Release kill switch** lifts the fence. Releasing it is not a live
  grant: the run still needs an unexpired grant for that exchange and pair.
  The deny-only environment setting still applies.
- After the release, the run's exits and stops wait until the exchange
  agrees with the restored records, and its new buys stay paused until you
  confirm the account and the records in More → Operations → **Restored
  home**. Confirming is the only way to resume a restored live run's buys.
- A kill switch you turn on after that release stops new buys only, as it
  does anywhere else, with two exceptions. One whose reason starts with
  "home restored" brings the fence back. And for a run whose buys the
  restore still pauses, the fence comes back when Krellbot cannot show from
  its records that the restore's kill switch was released: for example, an
  older Krellbot restored the home from a backup (a backup leaves those
  records out) or released its kill switch, or the record of the restore
  cannot be read.

**Pause new buys** holds new buys for the selected live run, including after a
restart. Exits, protective stops and order reconciliation continue. Use
**Resume new buys** to release that run's Pause or Close hold. Resume checks
the live authorization and independent holds. The next check still applies
the normal entry checks. The emergency kill switch controls all live runs.

**Close position** appears under **Live status** when this session confirms
the build allows live trading. Check the strategy and exchange, then type
the pair exactly. This sells real coins. Krellbot cancels the run's own
stop first, then sends a market sell for only the quantity the strategy
owns on that pair. Other holdings of the coin stay untouched. If the
exchange refuses the sell, the position has no stop. Krellbot tries to
replace it at the next check. Verify protection at the exchange. After a
close, new buys stay off until you choose **Resume new buys** and the safety
checks pass, or replace the run. **Stop live run** leaves any position and any
resting exchange stop in place and ends Krellbot's management of the position.

**If you sell on the exchange yourself,** Krellbot cannot link that sale to
its own order. It then holds that run's exits until you resolve the sale in
Operations.

## 7. When Krellbot does not know whether an order went through

Krellbot gives every order a client order ID and records it before sending
it. If the exchange's reply is lost, for example because the network
dropped, Krellbot **never sends that order again**. Instead:

1. Each later tick asks the exchange what happened to that ID first.
2. Until it knows, new buys on that venue are held.
3. Operations shows the alert "An order's outcome needs checking". After an
   hour it becomes "An order is still unresolved after an hour".

You can settle it yourself in **More → Operations → Unresolved orders**
(under Advanced). First match the client order ID to your exchange's order
history. Then either:
- choose **Resolve from venue record**; or
- answer **What happened at the exchange?** with "It did not execute" or "It
  executed" and the executed quantity, then type the client order ID to
  confirm.

Resolving sends nothing to the exchange.

## 8. Daily-loss limit

The daily-loss limit is a paper feature today. It is a percent of the run's
starting cash, and a live run has none. **A live run has no daily-loss
limit**, so choose its max account percent with that in mind.

## Fees

To size an entry, Krellbot assumes a taker fee plus 0.05% for slippage:

| Venue | Assumed taker fee |
| --- | --- |
| Kraken | 0.40% |
| Coinbase | 1.20% |

Your real fee tier may differ. For each live fill Krellbot can link to a
saved order, the journal records the fill ID, price, quantity and the fee
and fee currency reported by the exchange. Missing values stay unknown.
The sizing assumptions above never stand in for a fee you paid.

## Exporting records

In More → Operations:
- **Home export** (under Advanced): **Download home backup** saves your
  Krellbot home, including its journal, in one archive. It leaves out your
  live authorization and logs. If you have saved market observations,
  export includes committed observations. If the database is busy and
  Krellbot cannot read a consistent copy, export stops. Keep your previous
  backup and try again after capture finishes.
- **Journal** (under Advanced): browse records, with Mode set to Live. It
  has no download button. The home backup carries the whole journal.
- **Alerts:** **Export CSV**.
- **Deployments:** **Export deployments**.

Download the home backup to export the journal, including its `live_fill`
records. Compare them with your exchange's trade history. A fill may be
missing if Krellbot could not identify its order or the fill left the
exchange's recent history while Krellbot was offline.

## The risks

- **You can lose money.** Live trading uses real funds in your exchange
  account. Krellbot never holds your money, and it promises no returns.
  Packs are tools, not personalised advice. Backtests and paper results are
  not market performance.
- **Stops can fill worse than their price.** A Kraken stop becomes a market
  order when it triggers. A Coinbase stop is a stop-limit with its limit
  0.5% below the trigger, so if the price gaps through, it may not fill at
  all.
- **Keep your own orders off the pairs a live run trades.** A stop you
  placed yourself on such a pair can keep the run from putting its own
  stop back if that one goes missing.
- **An expired grant leaves a position unmanaged.** Only the stop already
  resting at the exchange protects it until you grant again.
- **There is no daily-loss limit on a live run.**
- **Krellbot only acts while it runs.** If your computer is off, asleep or
  offline, no tick runs, and only the stop resting at the exchange protects
  the position.
- **Exchanges fail too.** An exchange can be down, reject an order, or answer
  late. Krellbot reconciles every unclear order and never resends one, but
  it cannot trade while the exchange is unreachable.
- **Live trading has not been tested with real orders yet.** It goes to named
  testers before any public build allows it.

Engine contributors: see [live.md](live.md) for the gates, invariants and
implementation notes.
