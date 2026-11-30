# 0005 — Event contracts as a separate instrument class

- Status: Proposed 2026-11-30 with [M41](../milestones/M41.md).
- Owners: domain, data, pack, execution, workstation.
- Replaces: nothing. Spot behaviour is unchanged.

## Context

The owner asked for prediction markets, starting with Kalshi, as an explicit
instrument class inside the existing engine and workstation. On `main`
(`ba25553`) everything is spot-shaped:

- `InstrumentRecord` refuses any `asset_class` but `spot`, and tests pin it.
- The `Venue` protocol requires entry-with-stop.
- v1 packs evaluate OHLCV candles to long/flat with a mandatory stop, over a closed list of spot venues and a pair pattern that rejects Kalshi tickers.
- The paper venue splits a pair into base and quote assets, and defaults unknown venues to Coinbase fees and USD seeding.

Adding `kalshi` to an enum would make every one of those assumptions wrong
at once.

An event contract is a different object. It pays a fixed amount to holders of
the outcome that happens, and nothing to the other side. It has a lifecycle
that ends in a result decided by the exchange, not in a price. Its price is
bounded by zero and the payout. Each market has its own price grid, and
contracts can be fractional. Its order book can be quoted from either leg.

## Decision

### A separate class, not a widened spot record

- `krellbot.domain.event_contract` and `krellbot.domain.event_prices` hold the event-contract records, beside `records.py`, with no venue imports.
- `InstrumentRecord` keeps refusing non-spot classes.
- An event-contract id is `event_contract:<provider>:<environment>:<ticker>`. Its prefix is not a spot venue, so it cannot be confused with a spot `venue:pair`, and demo and production never share one.
- A title is display text, never identity.

### One coordinate boundary

Kalshi's V2 orders and unified book quote everything as a YES price. A `bid`
is YES-ward and an `ask` NO-ward. The mapping is applied once, in
`event_prices`:

| Intent | Book side | YES price |
| --- | --- | --- |
| Buy YES at `p` | `bid` | `p` |
| Sell owned YES at `p` | `ask` | `p` |
| Buy NO at `n` | `ask` | `1 − n` |
| Sell owned NO at `n` | `bid` | `1 − n` |

- The book side is direction, not ownership: buying YES and selling owned NO are both bids. Ownership checks decide whether an order may reduce or open exposure.
- Kalshi's REST book lists YES bids and NO bids, each in its own leg price. The complementary ask is derived once, when the canonical book is built.
- There is no midpoint to fill from.
- Off-grid limits are refused. A suggestion, if any, never pays more or receives less than the limit.

### Modes keep data origin and order destination apart

| Mode | Data | Orders and cash |
| --- | --- | --- |
| Offline replay | Recorded datasets or fixtures | Local simulation |
| Local paper | Kalshi public data | Local simulation; no provider writes |
| Provider demo | Kalshi demo, with a demo key | Demo account (after the M41.15 decision) |
| Production read-only | Kalshi production, with a key | Reads only |
| Production execution | — | Refused: `PAPER_ONLY_RELEASE`, not qualified |

A local account has no provider environment, so a paper position can never be
mistaken for a provider position, and a demo account cannot hold a production
market.

### Ownership survives pack edits

- A position is keyed by account, market and a stable owner: `external` or `strategy:<id>`.
- A pack revision is order provenance, never an owner. Editing or upgrading a pack does not move inventory, reservations or obligations to a new owner.
- In M41, one strategy owns a market in an account, and holds one leg at a time. A second owner is refused until shared netting is designed.

### Settlement only from the provider's final result

- Kalshi statuses map to a domain lifecycle. Only an open market inside its trading window takes new exposure.
- A payout is computed only once the market is `finalized`. Kalshi's `settlement_value_dollars` is authoritative, so fractional resolutions such as a tie at $0.50 are paid as reported.
- A missing, unknown or contradictory result is unresolved: it is shown and blocks new entries for that strategy.
- Nothing settles from a title, news, a model, the last price or an expected expiration time.

### Reuse the engine's durable machinery

- Prediction paper orders go through the existing `Outbox` and the one operational store (`ops.sqlite`), as new ledger kinds. There is no separate Kalshi ledger.
- Reconcile-never-resubmit, typed store faults and journal receipts apply unchanged.
- Demo and any later production transport use the same intent-before-send path (ADR 0001).

### Paper is honest about what it cannot know

- Paper fills only marketable limit orders, against depth observed after the order exists. Each observation's depth is used once.
- Fees are a versioned estimate, labelled as one.
- No resting maker fills, because a touch is not proof of queue position.
- A candle series is not order-book history. Replay is labelled as replay, and historical depth gaps are stated.

### Strategy contract

- Prediction packs are `schema_version: 2` with `asset_class: "event_contract"`, validated by their own schema.
- v1 `schema.json` is unchanged, and builds that read only v1 already refuse v2.
- The reference rule compares a declared, timestamped probability estimate with the executable price after fees. A market price is never treated as a forecast, and model text never reaches an order path.

## Capability matrix

What Kalshi documents (spec 3.38.0), and what M41 uses:

| Capability | Kalshi | M41 local paper | M41 provider |
| --- | --- | --- | --- |
| Public REST market data, no key | Yes | Used, polled within a budget | — |
| WebSocket order book | Signed handshake required | Not used | Later |
| Limit orders (V2, YES-price coordinate) | Yes | Immediate-or-cancel, marketable only | Demo only, after M41.15 |
| Good-till-canceled, expiring, fill-or-kill | Yes | No | Demo only |
| Amend and cancel | Yes | Nothing rests | Demo only |
| Reduce-only | Immediate-or-cancel only | Ownership enforced locally | Demo only |
| Exit triggers and stops | Hidden, not launched | None | None |
| Fractional contracts (0.01) | Yes | Yes | Yes |
| Unit-payout binary markets | Yes | Supported | Supported |
| Scalar markets | Yes | Listed, not tradable; unresolved if held | Not supported |
| Combinations (multivariate) | Yes | Listed, not tradable | Not supported |
| Settlement floors | Documented, not launched | Not supported | Not supported |
| RFQ, perpetuals, margin | Yes | Out | Out |

## Compatibility

- **Spot:** no spot record, id, pack, receipt, store row or route changes meaning. Spot tests are not edited.
- **New records:** they carry `schema_version: "1"`, and a reader refuses any other version instead of guessing. New store rows are new ledger kinds in the existing `ledger` table; no migration rewrites an old row.
- **Rollback:** an older build ignores the new ledger kinds and refuses `schema_version: 2` packs with its existing "1 was expected" error.

## Sources

Official Kalshi documentation, retrieved 2026-11-30 (OpenAPI `info.version`
3.38.0; AsyncAPI `info.version` 2.0.0):

- API environments and keys
- Create, amend and cancel order (V2)
- Order-book responses and order direction
- Fixed-point migration and fee rounding
- WebSocket order-book updates
- Rate limits and exchange sharding
- Order errors
- Market lifecycle, settlement and settlement bounds
- Positions, series, event fee changes, settlements
- Historical data
- SDK overview and changelog

Each M41 task rechecks the facts it depends on against the specification
current at implementation time.
