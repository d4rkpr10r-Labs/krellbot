# BTC threshold research

Use the research-only BTC family to ask whether a spot observation was available when an event decision was made. The workstation uses it in the [joint BTC paper experiment](#in-the-workstation) and the [Frozen BTC studies](#frozen-btc-studies-in-markets) panel in Markets. No run uses it.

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

Nothing is guessed. Malformed input always raises `ValueError`, and it is checked before any skip. When `bind` cannot bind a reading, it then raises `Skip`, a kind of `ValueError`, with one of these reasons: `unknown_reference`, `no_contract_observation`, `ambiguous_contract_observation` (two readings at the same capture time), `outcome_token_mismatch` (well-formed Polymarket tokens that differ between readings or from the book; a reading or book with no well-formed token identity is malformed), `outcome_known`, `not_open`, `before_open_time`, `past_close_time`, `unsupported_payoff`, `combination_market`, `settlement_bounds_unsupported`, `stale_contract_observation` (a market reading more than 60 seconds older than the decision) or `missing_rules`. Last, a reading whose market record or book was read before the market's opening time, even one captured after it, is skipped as `before_open_time`, as the replay refuses such a read. A read exactly at the opening counts. See [ADR 1158](adr/1158-event-observation-eligibility.md).

`forecast` never raises `Skip`. It returns no probability and one of these `skip_reason` values: `unknown_reference` (only for a binding that `bind` would refuse), `past_cutoff`, `ambiguous_publication` (different rows for the bar and receipt time it would use; identical copies are one row), `no_available_close` or `stale_close` (a close more than one interval older than the decision). It refuses a binding whose reading was captured after the source time, or at or after the decision.

## Frozen comparison

`krellbot.application.cross_market_study.study(home, cases)` compares three forecasts for the same decisions. The workstation calls it for the [joint BTC paper experiment](#in-the-workstation), one decision at a time, and through `study_transfer` for the [Frozen BTC studies](#frozen-btc-studies-in-markets) panel. No run or command calls it. Its results are research evidence about these recordings. They are not market performance and say nothing about returns.

Each case is an object with exactly `recording`, `mapping`, `spot`, `pack`, `decision_ms` and `as_of_ms`. The recording, mapping and spot stream are the ones `bind` and `forecast` take. The pack is an event-contract pack for the same provider and market. Its forecast is the declared prior: known by the source time and not expired at the decision. Supply 1 to 128 cases and each contract once.

### Three alternatives

- `market`: the YES midpoint of the reading `bind` chose. It follows the forecast scorer's rule, so only Kalshi or Polymarket public data stands for the market, read at or after the opening time in the venue's own unit. A fixture recording has no midpoint, and this alternative is skipped as `no_midpoint`.
- `spot`: the prior and the probe averaged with equal weight, kept exact.
- `removed`: the prior unchanged, which is the same model with the spot input removed.

### Execution

Each alternative that has a probability runs main's exact prediction replay in its own temporary ledger. All three get the same frames: the reading `bind` chose, moved to the decision clock with its native book and market times unchanged; the first reading after the decision; and the first final after that. The pack, fees and limits are the same. The probability is rounded half-even to the pack's six places. The forecast expires at the earliest of the close, the cutoff and the prior's expiry.

The decision is always before that expiry here: a decision at or after the close or cutoff is too late, and a prior that has expired by the decision refuses the case. Before any replay, these block every alternative, checked in this order: `expired_fee_schedule`, `missing_decision_depth` (no asks on either side), `stale_decision_depth` (a book more than 60 seconds older than the decision), `missing_later_depth` (no later reading, or one that is not open, shows an outcome or has no asks on either side), `gapped_depth` (the later reading comes more than 60 seconds after the decision), `repeated_depth` (its book was observed at or before the decision), `missed_deadline` (it comes at or after the expiry), `mixed_fee_models` and `before_open_time` (its market record was read before the opening time). So a fill can only come from fresh depth strictly after the decision.

### Outcome and effect

The outcome reads every finalized reading captured after the source time. It is `no_final` when there is none. It is `disputed_clock` when any of them was observed before the later of the close and the cutoff, or settled before that time or after it was observed, so a final captured by the decision always disputes it. A later clean final cannot restore the label. It is `contradictory_final` when finals disagree on the result or the payout. Otherwise it is `settled` (yes or no with a payout), `void` (`void`, `cancelled` or `canceled`, as the forecast registry reads them) or `unresolved`. A replay settles only on the first final after the decision, and only when the finals after the decision alone would leave the outcome `settled`, `void` or `unresolved`.

Each decision has one effect and, except for the first three, a reason:

- `helped`, `failed` or `unchanged`: the spot blend's squared error against the prior's on a settled outcome.
- `blocked`: `forecast_withheld` (the frozen forecast split withholds this contract or [its event family](#withheld-event-families)) or `holdout_overlap` (the spot window shares a millisecond with a holdout this pack's id has locked on the proxy; the window runs from the earliest bar start among all spot rows, or the decision if that is earlier, to the decision). Blocks come first. The probe, midpoint and outcome are never computed.
- `too_late`: the decision came at or after the cutoff or the close of the newest reading captured by the source time (`past_cutoff`, `past_close_time`; any of the newest, if two share a capture time), or a reading captured by the source time already showed an outcome (`outcome_known`). This is read from the decision clock and those readings only, never from a later reading, and before any skip `bind` would give, so a market that reads closed or paused is still `too_late`, not `not_open`. Nothing else is computed for it. A reading captured after the source time and by the decision that shows an outcome also makes the decision `too_late` (`outcome_known`), but only its label: the forecasts and replays stay the ones the decision would have had, and it is never scored. A decision is also `too_late` when a fresh enough bar had closed by the source time but arrived after it (`late_publication`). Its price never enters the forecast.
- `skipped`: a named skip from `bind` or `forecast`, such as `ambiguous_contract_observation`, `outcome_token_mismatch` or `no_available_close`.
- `unknown`: the outcome reason, so an unknown outcome never counts as a failure.

`coverage` counts, per alternative, the decisions, forecasts, resolved forecasts, missing forecasts by reason, replays that ran and replays that did not, by reason. A decision that is `too_late` only by its label can still count as resolved there. `common` scores the three alternatives with the forecast scorer, only on decisions judged `helped`, `failed` or `unchanged` on which all three forecast. Each decision's group is its cutoff, so simultaneous cutoffs move together in the seeded interval, and its paired baseline is the midpoint.

### Withheld event families

While the forecast split is sealed, `forecast_withheld` also blocks a contract whose readings name an event that the split's grouping joins to a withheld record, as watch export does ([ADR 0910](adr/0910-watch-recording.md)). Every reading counts, whenever it was captured, so a contract that left a withheld event or joined one stays withheld. The grouping reads the events each record and each sealed row names and the family links of every saved revision, so a link removed after the lock still links, and a group that grew after the lock withholds every contract in it. Test and purged records block alike, so while the split is sealed a whole training-period event can become unstudyable: when one forecast of it is purged as skipped, late, void, unresolved, disputed or unverified, every contract in that event or linked to it is blocked, even one the split trained on whose outcome the forecast list shows. A forecast declared after the lock withholds its own contract at once, and its family once its outcome names an event. The block looks the same either way: it never shows which record, horizon or outcome, or whether that record is a test or purged row, only that the contract or its family is withheld, as watch export already shows. Once the split is revealed, nothing is withheld. The study trusts the events its readings name, as it trusts every other recorded field, and does not read the capture archive. See [ADR 0820](adr/0820-study-withheld-families.md).

### Inputs and errors

The study reads the home only for the forecast registry's masked list, then the sealed holdout with its family links, and the holdout locks, each once per study, so one report uses one state of each. The list is read only to refuse a registry that cannot be read. What is withheld comes from the holdout read alone, so a split sealed, revealed or added to between the two reads still gives one state of the split. It writes nothing there. Unlike `bind`, it checks every reading and every spot row, including those after the decision, each as `bind` checks one (so at most 20 book levels a side), because it reads later readings for the outcome and the next book and spot receipt times for the late label. A reading captured by the source time is checked exactly as `bind` checks it, so two readings at one capture time or Polymarket tokens that differ there stay that decision's named skip. Later readings come in strictly increasing capture order, and later Polymarket readings name one token identity. A malformed later row, later Polymarket readings that do not name one token identity, two later readings at one capture time or readings out of capture order refuse the whole study, whatever the decision. For a decision that is not blocked, every reading, whenever captured and the final included, must also name one event, series and settlement unit, as the replay requires, or the whole study is refused with the replay's message, even when the decision is too late or skipped ([ADR 0828](adr/0828-study-market-identity.md)). A blocked decision is never checked, so a contract that left a withheld event or joined one stays blocked. Three more checks refuse the whole study only for a decision that is not blocked, too late by its own clock or skipped by `bind`: later Polymarket readings must name the bound reading's tokens, no contract term may change after the decision, and the bound reading must settle in the venue's own unit (USD on Kalshi, pUSD on Polymarket), the last refused with the replay's message. They hold even when no replay would run, so a decision skipped by `forecast`, too late only by a later reading or a late bar, or with no final is refused too. No value from after the source time reaches a probability, and only readings after the decision reach a replay.

Malformed input raises `ValueError` and never returns a partial report. An unreadable forecast registry or, while the split is sealed, an unreadable family link (both `forecasts_unavailable`, since a link may be missing), or an unreadable holdout store raises `ExperimentRefused`, a kind of `ValueError`. Every Decimal step runs in the scorer's fixed context. The result holds no path, and its engine identity leaves out the Python version, so `study_sha256` is the same in any home and under any caller's Decimal context.

## Share and check a frozen study

`krellbot.application.study_transfer` shares a study without its inputs and checks it again from them. The [Frozen BTC studies](#frozen-btc-studies-in-markets) panel in Markets calls it through the local API. No run or command calls it.

`export(home, cases)` runs `study` on the cases and returns a draft as canonical JSON bytes. For each decision, in order, the draft holds the digest of its case, the decision and source times, the three probabilities, and each alternative's status and reason, the probability it replayed, its costs, its pack and frame digests, every replay step (status, reason, fills, fees, cash, quantity and payout) and its ledger digests. It also holds the outcome, the target, the effect and its reason. After the decisions come the effects, the coverage, the common scores and `study_sha256`. Each decision's `decision_sha256` covers its whole study row, including what the draft leaves out: the market and its provider (the costs still name the provider's fee schedule), the binding with its contract terms and reference, the probe, the midpoint's spread and reading, and the cutoff group. The draft holds no recording, spot row, pack, market name, free text or path. It does show times and simulated amounts, so decide whether those are appropriate to share. A digest of a well-known input can be recognized.

A decision the sending home blocked goes into the draft exactly as the study writes it: effect `blocked`, its reason (`forecast_withheld` or `holdout_overlap`), no probability, outcome or target, and every alternative blocked for that same reason with no replay. The reader refuses a blocked decision in any other shape. There is nothing in it to check, so no home can verify a draft that holds one. Its other decisions are still compared, unless this home does not block that decision and its recording is one the study refuses, such as one that changes its market: then the whole check is refused. `inspect` lists such decisions, so the sender can see this before sharing.

The receiver needs the original cases in the original order, and the same release and dependency lock. The Python version is not part of the study's identity.

`inspect(raw)` reads a draft and returns its count, its `study_sha256`, the digest of each case and, as `blocked`, the zero-based indexes of the decisions it marks blocked. Nothing runs, and every value is the sender's claim.

`verify(home, raw, cases)` checks the draft, then the engine, the number of cases and each case's digest, before anything runs. Then it runs the whole study in the receiving home and compares every field of the draft with the local result, except in the decisions the draft marks blocked. It never takes a digest in the draft as evidence. It returns:

- `verified`, with the number of decisions, of fills and of alternatives that did not run, and `study_sha256`.
- `mismatch`, naming the first `group` that differs, with its zero-based case `index`, its `alternative` and its zero-based `step` where it has them, the draft's value as `expected` and the local value as `actual`.
- `unverifiable`, naming the first decision the draft marks blocked, with the draft's `reason`, when none of the other decisions differs. That reason is the sender's claim, and nothing in this home checked it. The effects, the coverage, the common scores and `study_sha256` count the blocked decisions, so they are not compared, and a forged aggregate goes unnoticed. There is no `expected` or `actual` value.
- `blocked`, naming the first case the receiving home blocks and why (`forecast_withheld` or `holdout_overlap`), among the decisions the draft does not mark blocked. It is reported before any decision is compared and carries no forecast, replay or outcome. When the receiving home blocks a decision the draft also marks blocked, that block is not reported: the draft has no evidence for the decision, so the block stops no comparison, and reporting it would hide a difference in the decisions that can still be compared.
- `refused`, with the code and message of the `ExperimentRefused` the study raised because the receiving home's forecast registry, its sealed holdout's family links or its holdout locks could not be read. Neither names a path.

The groups are checked in this order. First `engine`, `cases` and `input` (each case's digest, blocked or not). Then, for each case the draft does not mark blocked: `clock` (the decision and source times); for each alternative in the order `market`, `spot`, `removed`, its `forecast` probability, `run` (status and reason), `replay` (the probability it replayed, the pack and frame digests and the costs), each step by the experiment verifier's groups (`time`, `decision`, `fill`, `fees`, `settlement`, `quantity`, `cash`, or `count` for a step only one side has) and `ledger` (the sequence and ledger digests); then `outcome`, `effect` and `evidence` (`decision_sha256`). Last come `effects`, `coverage`, `common` and `study`, only when the draft marks no decision blocked. A verified draft means these inputs reproduced every decision, step and score. It does not show that the inputs are genuine, that a forecast has skill or that trading would profit.

`rerun(home, raw, cases, index)` replays one disputed decision. It checks the inputs as `verify` does, then studies that case alone. A decision is computed from its own case and the home's blocks only, so it is the decision the whole study gives. It returns `decision_reproduced` or `mismatch`, with both decisions side by side as `draft` and `local`. Its `unchecked` list names what needs every case and is never checked: the other decisions, the effects, the coverage, the common scores (grouped by cutoff across decisions) and `study_sha256`. A rerun of a decision the draft marks blocked returns `unverifiable` before anything runs, and the draft's other decisions can still be rerun. An unverifiable, blocked or refused rerun shows neither decision.

A draft holds 1 to 128 decisions and at most 24 MiB, the experiment manifest's limit. Before parsing, the reader counts its objects and arrays, and its keys and list items by their `:` and `,`. No string or key the schema allows holds `{`, `[`, `:` or `,`, so those bytes are the draft's structure. It derives each limit from the schema, and a draft at every limit of the schema stays within all of them. A count map is refused for having too many keys before any key is read. The reader refuses invalid UTF-8, repeated keys, NaN and Infinity, wrong types, unknown fields, lone surrogates, a blocked decision in any shape but the one a block writes, unordered steps, a repeated case and a `transfer_sha256` that does not match, each with a plain `ValueError`. `transfer_sha256` only shows that the draft is intact: anyone can reseal a changed draft. Malformed cases also raise `ValueError`, and `export` raises `ExperimentRefused` as `study` does. Results do not depend on the caller's Decimal context, and a draft or a cases file with Windows line endings reads the same. `study_transfer.SCHEMA` describes the draft in JSON Schema draft 2020-12.

### Frozen BTC studies in Markets

Open **Markets**, then **Frozen BTC studies**. Nothing is sent until you press a button, and closing the panel forgets every file and answer. A study here is research on recorded data, never market performance. The [example pack](examples/joint/pack.json) and its [inputs](examples/joint/inputs.json) make a one-case study: the inputs' `recording` and `spot`, the pack's `spot_input` as `mapping`, its `decision_ms` and `as_of_ms`, and its `event_contract` as `pack`.

1. Choose a cases file: a JSON list of 1 to 128 cases in the form `study` takes, of at most 24 MiB. **Create study file** runs `export` in this home and shows the number of decisions, the decisions this home blocked and `study_sha256`. **Download study file** saves the draft exactly as the workstation wrote it.
2. Choose a study file of at most 24 MiB and select **Inspect study file**. The panel shows what `inspect` returns as the file's unverified claims, with each case digest. Nothing runs.
3. With the cases chosen, **Verify every decision** runs `verify` on the text that was inspected, and **Replay this decision** runs `rerun` on the decision you choose. A difference in one decision, or a decision that cannot be checked, chooses that decision for the replay. The panel shows each answer in its own words: `verified` with the numbers of decisions, fills and executions that did not run; `mismatch` with the first group that differs, where it is and each field of that group that differs between the draft and this home; and `unverifiable`, `blocked` or `refused` without any decision's results. For `unverifiable` the panel names every decision the study file marks blocked, from the file's own list, and says that only the others were compared, or that no decision was when the file marks them all. A replay that runs shows the draft's decision and this home's side by side, each alternative with its probability, its status and reason, and every step with its fills, fees, cash and payout, and it names what a one-decision replay does not check.

A withheld forecast or a holdout lock blocks a decision as the study does, in all three steps. A study file made in a home that blocks a decision holds only the block, so no other home can check that decision. Verify and replay report this home's own block of a decision the file holds evidence for before any decision is compared. The panel never shows a forecast, replay or outcome for a blocked decision.

The panel uses four local routes: `POST /api/v1/prediction-study/export`, `/inspect`, `/verify` and `/rerun`. Each one runs the local API's session, CSRF, origin and host checks before it reads the body, and a read-only Tailscale session cannot use them. The body is one JSON object in UTF-8 with no repeated keys and no NaN or Infinity, holding exactly `cases` for `export`, `draft` for `inspect`, `draft` and `cases` for `verify`, and those and a whole-number `index` for `rerun`. It is read a key and a value at a time, so a body that holds any other object or list is refused before any of it is built, and a key that is not one of those fields, or that comes again, is refused as soon as it is read, before its value. Each file is a JSON string of its own text, at most 24 MiB in UTF-8. A cases file may hold at most 1,572,864 objects and lists, one for each 16 bytes of its limit, counted by their brackets before it is parsed. Brackets inside its strings count too. The densest part of a real case, a recorded book level, takes at least 28 bytes, so a real cases file holds fewer than 900,000 objects and lists, and reaches the bound only if its strings hold more than about 670,000 brackets. A body may hold twice its files' limits and 256 bytes more, which covers a JSON file's text escaped as a JSON string: 48 MiB and 256 bytes for `export` and `inspect`, 96 MiB and 256 bytes for `verify` and `rerun`. An answer is the library's own result. For `export` it is what `inspect` reads from the new draft, with the draft itself as `document`. Every answer after the session checks carries `Cache-Control: no-store`.

Each refusal has a fixed message: `payload_too_large` for a body or file over its limit, `invalid_study_request` for a body that is not that object or an `index` outside the draft, `invalid_study_draft` for a draft the reader refuses, `study_draft_changed` when its `transfer_sha256` does not match, and `invalid_study_cases` for cases the study refuses or that hold too many objects and lists. When `export` cannot read the forecast records or a sealed holdout's family links, or the holdout locks, it answers 503 as `forecasts_unavailable` or `holdout_locks_unreadable`, while `verify` and `rerun` return `refused`, as the library does. A temporary ledger that cannot be made answers 503 as `study_storage_unavailable`.

The four routes run one request at a time and answer another with `study_busy` (409). A request takes that place when it starts to read its body. A refused upload gives it back at once. A request that reaches its study keeps it until the study's worker thread ends, and parsing the body, the study and encoding the answer all run in that thread. An upload that sends nothing for 60 seconds answers `upload_stopped` (408), and one whose client leaves during the upload answers `upload_stopped` (400). A study cannot be interrupted: once it starts it runs to the end, even if the page leaves, and its answer is then dropped. If the workstation starts to stop, the request answers `workstation_stopping` (503) within a quarter of a second, and the study's thread finishes before the workstation process exits. The study writes nothing to the home. On a 4-CPU test machine, 128 cases took 12 to 14 seconds to create or to verify and about a second to replay one decision. Memory was measured on Linux with CPython 3.13, as the most a request added to a process that already held its body. Python holds text at 1, 2 or 4 bytes a character, as its widest character needs. The body is read as text, and each of its files as text again, briefly at up to 6 bytes a character while that text widens, so reading a body can take about nine times its size: a body made to do so added 864 MiB at the 96 MiB limit of `verify` and `rerun`, and 432 MiB at the 48 MiB limit of `export` and `inspect`, before it was refused as too large. A 96 MiB body of keys the request does not have is refused at the first of them, and added 178 MiB. Of the cases files measured at the 24 MiB limit, one of objects that each hold a one-character string, with one character outside the Basic Multilingual Plane, took the most: its request added 558 MiB, with `export` or `verify`. One of nothing but recorded book levels added 184 MiB.

## Joint pack 3

A joint pack names one paper decision on one event contract. It is a closed JSON document with the integer schema version 3 and the asset class `joint`:

- `event_contract`: an event-contract pack with the integer schema version 2. Lint refuses `2.0`, which the event pack's own lint accepts but the replay cannot run. Its forecast is the prior, and its market, limits and size are what the paper replay uses. Its `id` is the joint pack's `id`.
- `spot_input`: the mapping `bind` reads. Lint checks it with the rules `bind` uses, so a mapping that passes lint is well formed for `bind`. Lint is stricter in one way: the reference must be public text (below). A placeholder reference such as `unknown` is well formed: the replay reports it as the skip `unknown_reference`.
- `decision_ms` and `as_of_ms`: the decision clock and the source time. The prior must be known by the source time, the source time must be at or before the decision, and the prior must not have expired by the decision.
- `model`: `btc_threshold_blend_v1`, the study's `spot` alternative, which averages the prior and the probe with equal weight.
- `rules_digest`: the rule digest of the contract terms the pack was written for, as `bind` returns it and the capture archive stores it.

The reference, the forecast source and the input version must be public text: lint refuses paths, credentials and webhook addresses, as it does in a spot plan 1.1. Lint messages are fixed and never repeat a value, and lint gives the same verdict under any caller's Decimal context.

No engine can arm, schedule or backtest a joint pack. Execution lint, the spot evaluator's runs, the arm and deploy steps of a draft and the arm gate, in paper and in live, refuse it with this message: "Joint pack 3 supports isolated paper replay only. No engine can arm, schedule or backtest it." The spot evaluator gives it no stop price, even when the document carries a stop rule. Everything that runs a pack through execution lint, such as a backtest, research or a schedule, refuses it too, and the experiment verifier and prediction runs refuse it as a pack they do not support. The local API's routes refuse it with their own codes and messages, such as `draft_not_runnable` for a joint draft and `invalid_pack` for an installed joint pack. A joint draft can be validated, but it never becomes runnable. A strategy bundle never brings a joint revision into a home: a strategy without a spot revision cannot be exported, the export of one that also has a spot revision includes the joint revision, and import leaves it out as `unsupported_format`. Pack discovery lists no joint pack.

### In the workstation

Open **Markets**, then **Joint BTC paper experiment**. Nothing is sent until you inspect a pack, and closing the panel forgets every file and answer. The [example pack](examples/joint/pack.json) and its [inputs](examples/joint/inputs.json) take you through every step.

1. Choose a joint pack file of at most 64 KiB and select **Inspect pack**. The page sends the file's own UTF-8 text. The workstation refuses repeated keys and a pack that does not pass lint, and it saves nothing. Check the contract, the comparison, strike and cutoff, the settlement reference, the spot proxy, the prior, the minimum edge, the maximum loss, both clocks and the rules digest against the contract's written terms yourself. The revision is the SHA-256 of the pack's canonical JSON.
2. Select **Save as draft** to keep that exact revision in your strategy drafts. The workstation saves only the revision you inspected, so a pack with other content is refused. A revision that is already saved keeps its state: one you validated stays validated. The draft store never rewrites a revision file it finds, so if a copy of this revision is already there but damaged or incomplete, as after a crash or a full disk between its two files, saving again cannot replace it. If the answer stays the same a moment later, move `drafts/<pack id>/<revision>.json` in your Krellbot home out of the drafts folder. Moving the `<revision>.meta.json` file beside it is not enough. Then save again: the revision is stored as a new draft, so a validated state or a link to the revision it was edited from does not carry over. A joint draft never arms, and the panel offers no way to arm or run it.
3. Choose one JSON file of at most 2 MiB that holds exactly the event `recording` and the `spot` history, as `replay` takes them, and select **Replay decision**. The workstation reads the saved draft again and replays it as [Paper replay](#paper-replay) describes. A revision that is no longer saved, or whose saved copy is damaged or incomplete, is refused, and the panel offers **Save as draft** again, which stores it as a new draft. A damaged copy has to be moved out of the drafts folder first, as in step 2. Nothing is written to the home, and no paper account, run or draft changes. The page shows the study's label first, then the blended probability, the paper status and reason and each step's cash, fees, payout and fills, with the receipt's digests under **Evidence digests**. One decision is not a score or market performance.

Choosing other inputs clears the receipt, and choosing another pack clears its review, its saved state, the inputs and the receipt. A withheld forecast or a holdout lock blocks the decision exactly as in the study: its receipt holds no probe, blended probability, contract or paper steps, and no outcome is read.

The panel uses three local routes. Each one runs the local API's session, CSRF, origin and host checks before it reads the body and takes only one JSON object with no repeated keys. Like the private replay and the paired study, it reads that object in UTF-8, UTF-16 or UTF-32, with or without a byte-order mark. The panel sends UTF-8. Everything it answers after those checks carries `Cache-Control: no-store`. A read-only Tailscale session cannot use them.

- `POST /api/v1/prediction-joint/inspect` takes exactly `pack` and returns the revision and the terms above.
- `POST /api/v1/prediction-joint/import` takes exactly `revision_id` and `pack` and saves the pack as a draft through the strategy store. It returns the revision and its state, `draft` or `validated`.
- `POST /api/v1/prediction-joint/replay` takes exactly `revision_id` and `inputs` and returns the receipt.

A body larger than its file's limit plus 256 bytes is refused as `payload_too_large`, and one that is not one JSON object with no repeated keys as `invalid_request`. Each route's own refusals have a fixed message: `invalid_joint_pack`, `joint_pack_changed` (the pack is not the revision named), `joint_revision_not_saved` (no saved copy of the revision, which a save mends), `joint_revision_damaged` (a saved copy that is damaged or incomplete, which saving again cannot replace) and `invalid_joint_inputs`. Whatever the draft store raises, a save answers with what the two files then hold: a revision file left without its details is a damaged copy, and a save that leaves no revision file answers `joint_files_unavailable`. A save that finds another save of the same revision between its two files reads it once more, a moment later, before it refuses. Unreadable forecast records or a sealed holdout's family links, holdout locks or draft files answer 503 as `forecasts_unavailable`, `holdout_locks_unreadable` or `joint_files_unavailable`.

### Paper replay

`krellbot.application.joint_paper.replay(home, pack, inputs)` replays one joint pack. The [joint BTC paper experiment](#in-the-workstation) calls it through the local API. No run or command calls it. `inputs` holds exactly the event `recording` and the `spot` history, in the forms above.

The replay is one decision of the frozen study, so every clock, skip, block and refusal above applies unchanged, including withheld forecasts and holdout locks. The pack's forecast is the `spot` alternative, and its paper execution is that alternative's: the exact prediction replay in its own temporary ledger, filled only from fresh depth strictly after the decision. A missing close or missing later depth never falls back to the prior. The home is read as the study reads it, and nothing is written there. The receipt's `contract_sha256` is the digest of the contract the study records for the decision. Exactly when it is not null, a recorded rule digest other than the pack's `rules_digest` refuses the replay with `ValueError`. A receipt whose paper execution ran always has one, and so does a decision that is too late only by a later reading or a late bar. A decision whose `label` is `blocked`, or that is too late by its own clock or skipped by `bind`, has none, so its rule digest is not compared. A pack that does not pass lint and inputs with other keys raise `ValueError` with a fixed message.

The receipt holds:

- `format` (`krellbot.joint-paper.v1`) and `engine`, without the Python version.
- `pack_sha256`, `recording_sha256` and `spot_sha256`: digests of the canonical JSON, so key order and line endings in the files do not change them.
- `contract_sha256` of the contract the study records (null when it records none) and `study_sha256` of the one-decision study.
- `label`: what the study says about a decision it does not judge, as its `effect` (`blocked`, `too_late`, `skipped` or `unknown`) and `reason`, both as listed under [Outcome and effect](#outcome-and-effect). Read it before the paper execution. A decision that is `too_late` with `outcome_known` because a reading after the source time and by the decision already showed the outcome keeps the replay it would have had, so its paper execution can show a fill and a payout. `label` is null when the study judges the decision `helped`, `failed` or `unchanged`. The receipt never says which: one decision is not a score.
- `probe`, `probability_yes` (the blend, or null) and `paper`: the `spot` execution as the study records it, with its status and reason, the digest of the derived event pack it ran, costs, the ordered waits, fills, fees and payout, and the sequence and ledger digests.
- `receipt_sha256` over all of the above.

`joint_paper.verify(home, pack, inputs, receipt)` reruns the replay in `home` and compares the whole receipt. A receipt from elsewhere grants nothing: rerun it locally, where your own forecast split and holdout locks apply.

The [example pack](examples/joint/pack.json) and its [inputs](examples/joint/inputs.json) are synthetic: a fixture recording, one spot bar and an invented prior. Its blend of 0.50 and 0.60 is 0.55. Under `paper.sequence` it waits at the decision, buys two YES contracts at 0.5 with a 0.035 fee on the next book, and records a payout of 2. The study judges this decision, so its `label` is null. The probe is intentionally uncalibrated. A receipt is simulated research evidence about one recording, never market performance.

```python
import json
from pathlib import Path

from krellbot import paths
from krellbot.application import joint_paper

pack = json.loads(Path("docs/examples/joint/pack.json").read_bytes())
inputs = json.loads(Path("docs/examples/joint/inputs.json").read_bytes())
receipt = joint_paper.replay(paths.home(), pack, inputs)
```

Before you write a joint pack for a real contract, check its written settlement source, comparison, strike, cutoff and contract id yourself. Share only recordings you have permission to distribute.
