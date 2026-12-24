# BTC threshold research

Use the research-only BTC family to ask whether a spot observation was available when an event decision was made. This is a library step only. No route, page or run uses it yet.

A spot proxy can inform a forecast. It never decides venue settlement. Check the settlement rules before you assign a reference index, strike, direction and UTC cutoff. A digest records which terms were used. It does not certify your reading of them.

## Point-in-time input

The Python module `krellbot.application.btc_events` provides `bind(recording, mapping, decision_ms=..., as_of_ms=...)` and `forecast(contract, stream, decision_ms=..., as_of_ms=...)`. Use the same decision and source clocks for both.

The recording is a Kalshi or Polymarket recording, for example one the capture archive returns for a watched contract. `bind` uses the latest reading captured no later than the source time and strictly before the decision. Later readings never change it. The binding holds your mapping and the reading's market, source, event, close time and payout currency. It also holds the reading's rule digest, which is the same digest the capture archive stores for that reading, and the reading's own digest. One digest covers all of these, so a changed term is a different contract.

A synthetic mapping and matching spot stream look like this.

```json
{
  "reference": "Synthetic BTC/USD test index", "timezone": "UTC",
  "cutoff_ms": 1796256001800, "comparison": "above", "strike_usd": "100",
  "venue": "kraken", "pair": "BTCUSD", "timeframe": "1h"
}
```

```json
{
  "venue": "kraken", "pair": "BTCUSD", "timeframe": "1h",
  "candles": [{"ts_ms": 1796252400000, "received_ms": 1796256000005, "close": "101"}]
}
```

Use integer UTC milliseconds and decimal strings. True, false, NaN, Infinity and exponents are refused. Each row records the bar start, the time the reply arrived and the USD close. A bar starts on its interval: a whole UTC hour, four hours or day. Record bars as the engine loads them: only bars that had closed when the request began. Each revision keeps its own receipt time.

A bar counts only once it has closed and was received by the source time and strictly before the decision. A row received before its bar closed stays provisional. Waiting never makes it a close. The newest bar is used, at its latest revision known then. A later revision has no effect.

Supported proxies are Kraken BTCUSD or XBTUSD and Coinbase BTC-USD at 1h, 4h or 1d.

For a decision at 1796256000101 and a source time of 1796256000100, the example close was available.

## Rows after the limit

The limit is the source time or one millisecond before the decision, whichever is earlier. A reading's limit time is its capture time. A spot row's is its receipt time.

- A row dated after the limit is ignored, whatever else it holds. It does not count toward any limit.
- A row whose own time cannot be read cannot be placed before or after the limit, so the whole input is refused.
- Every row at or before the limit is fully checked, including earlier readings and provisional bars.
- At most 10,000 readings and 100,000 spot rows may be at or before the limit.

Refusing a row that cannot be placed is the one way later data can affect a call. If that row was in fact written after the decision, it still stops the call. It can only stop it: no value from that row ever reaches a probability or a skip.

## The probe

The v1 probe gives 60% YES on the favorable side of the strike, 40% on the other side and 50% on equality. The threshold is strict: `above` means a close greater than the strike and `below` means a close less than it. A contract that pays on "$X or above" cannot be expressed. It is an uncalibrated probe with fixed numbers. It makes no claim of forecast skill, and its output says nothing about market performance or returns.

## Named skips

Nothing is guessed. Malformed input always raises `ValueError`, and it is checked before any skip. When `bind` cannot bind a reading, it then raises `Skip`, a kind of `ValueError`, with one of these reasons: `unknown_reference`, `no_contract_observation`, `ambiguous_contract_observation` (two readings at the same capture time), `outcome_token_mismatch` (well-formed Polymarket tokens that differ between readings or from the book; a reading or book with no well-formed token identity is malformed), `outcome_known`, `not_open`, `before_open_time`, `past_close_time`, `unsupported_payoff`, `combination_market`, `settlement_bounds_unsupported`, `stale_contract_observation` (a market reading more than 60 seconds older than the decision) or `missing_rules`.

`forecast` never raises `Skip`. It returns no probability and one of these `skip_reason` values: `unknown_reference` (only for a binding that `bind` would refuse), `past_cutoff`, `ambiguous_publication` (different rows for the bar and receipt time it would use; identical copies are one row), `no_available_close` or `stale_close` (a close more than one interval older than the decision). It refuses a binding whose reading was captured after the source time, or at or after the decision.

## Frozen comparison

`krellbot.application.cross_market_study.study(home, cases)` compares three forecasts for the same decisions. It is a library entry point only: no screen, route, run or command calls it yet. Its results are research evidence about these recordings. They are not market performance and say nothing about returns.

Each case is an object with exactly `recording`, `mapping`, `spot`, `pack`, `decision_ms` and `as_of_ms`. The recording, mapping and spot stream are the ones `bind` and `forecast` take. The pack is an event-contract pack for the same provider and market. Its forecast is the declared prior: known by the source time and not expired at the decision. Supply 1 to 128 cases and each contract once.

### Three alternatives

- `market`: the YES midpoint of the reading `bind` chose. It follows the forecast scorer's rule, so only Kalshi or Polymarket public data stands for the market. A fixture recording has no midpoint, and this alternative is skipped as `no_midpoint`.
- `spot`: the prior and the probe averaged with equal weight, kept exact.
- `removed`: the prior unchanged, which is the same model with the spot input removed.

### Execution

Each alternative that has a probability runs main's exact prediction replay in its own temporary ledger. All three get the same frames: the reading `bind` chose, moved to the decision clock with its native book and market times unchanged; the first reading after the decision; and the first final after that. The pack, fees and limits are the same. The probability is rounded half-even to the pack's six places. The forecast expires at the earliest of the close, the cutoff and the prior's expiry.

The decision is always before that expiry here: a decision at or after the close or cutoff is too late, and a prior that has expired by the decision refuses the case. Before any replay, these block every alternative, checked in this order: `expired_fee_schedule`, `missing_decision_depth` (no asks on either side), `stale_decision_depth` (a book more than 60 seconds older than the decision), `missing_later_depth` (no later reading, or one that is not open, shows an outcome or has no asks on either side), `gapped_depth` (the later reading comes more than 60 seconds after the decision), `repeated_depth` (its book was observed at or before the decision), `missed_deadline` (it comes at or after the expiry) and `mixed_fee_models`. So a fill can only come from fresh depth strictly after the decision.

### Outcome and effect

The outcome reads every finalized reading captured after the source time. It is `no_final` when there is none. It is `disputed_clock` when any of them was observed before the later of the close and the cutoff, or settled before that time or after it was observed, so a final captured by the decision always disputes it. A later clean final cannot restore the label. It is `contradictory_final` when finals disagree on the result or the payout. Otherwise it is `settled` (yes or no with a payout), `void` (`void`, `cancelled` or `canceled`, as the forecast registry reads them) or `unresolved`. A replay settles only on the first final after the decision, and only when the finals after the decision alone would leave the outcome `settled`, `void` or `unresolved`.

Each decision has one effect and, except for the first three, a reason:

- `helped`, `failed` or `unchanged`: the spot blend's squared error against the prior's on a settled outcome.
- `blocked`: `forecast_withheld` (the frozen forecast split withholds this contract) or `holdout_overlap` (the spot window shares a millisecond with a holdout this pack's id has locked on the proxy; the window runs from the earliest bar start among all spot rows, or the decision if that is earlier, to the decision). Blocks come first. The probe, midpoint and outcome are never computed.
- `too_late`: the decision came at or after the cutoff or the close of the newest reading captured by the source time (`past_cutoff`, `past_close_time`; any of the newest, if two share a capture time), or a reading captured by the source time already showed an outcome (`outcome_known`). This is read from the decision clock and those readings only, never from a later reading, and before any skip `bind` would give, so a market that reads closed or paused is still `too_late`, not `not_open`. Nothing else is computed for it. A reading captured after the source time and by the decision that shows an outcome also makes the decision `too_late` (`outcome_known`), but only its label: the forecasts and replays stay the ones the decision would have had, and it is never scored. A decision is also `too_late` when a fresh enough bar had closed by the source time but arrived after it (`late_publication`). Its price never enters the forecast.
- `skipped`: a named skip from `bind` or `forecast`, such as `ambiguous_contract_observation`, `outcome_token_mismatch` or `no_available_close`.
- `unknown`: the outcome reason, so an unknown outcome never counts as a failure.

`coverage` counts, per alternative, the decisions, forecasts, resolved forecasts, missing forecasts by reason, replays that ran and replays that did not, by reason. A decision that is `too_late` only by its label can still count as resolved there. `common` scores the three alternatives with the forecast scorer, only on decisions judged `helped`, `failed` or `unchanged` on which all three forecast. Each decision's group is its cutoff, so simultaneous cutoffs move together in the seeded interval, and its paired baseline is the midpoint.

### Inputs and errors

The study reads the home only for the forecast registry's masked list and the holdout locks, each once per study, so one report uses one state of each. It writes nothing there. Unlike `bind`, it checks every reading and every spot row, including those after the decision, each as `bind` checks one (so at most 20 book levels a side), because it reads later readings for the outcome and the next book and spot receipt times for the late label. A reading captured by the source time is checked exactly as `bind` checks it, so two readings at one capture time or Polymarket tokens that differ there stay that decision's named skip. Later readings come in strictly increasing capture order, and later Polymarket readings name one token identity. For a decision that is not blocked, too late by its own clock or skipped, they must also name the bound reading's tokens. A malformed later row, later Polymarket readings that break either rule, a contract term that changes after the decision, two later readings at one capture time or readings out of capture order refuse the whole study. No value from after the source time reaches a probability, and only readings after the decision reach a replay.

Malformed input raises `ValueError` and never returns a partial report. An unreadable forecast registry (`forecasts_unavailable`) or holdout store raises `ExperimentRefused`, a kind of `ValueError`. Every Decimal step runs in the scorer's fixed context. The result holds no path, and its engine identity leaves out the Python version, so `study_sha256` is the same in any home and under any caller's Decimal context.
