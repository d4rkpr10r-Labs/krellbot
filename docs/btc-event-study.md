# BTC threshold research

Use the research-only BTC family to ask whether a spot observation was available when an event decision was made. A spot proxy cannot determine venue settlement. Check the settlement rules before assigning a reference index, strike, direction and UTC cutoff. An exact rule digest records which terms were used. It does not certify an operator's interpretation.

## Point-in-time input

The Python module `krellbot.application.btc_events` provides `bind(recording, mapping, decision_ms=..., as_of_ms=...)` and `forecast(contract, stream, decision_ms=..., as_of_ms=...)`. Use the same decision and source clocks for both. The recording contains a Kalshi or Polymarket market observation captured no later than source time and strictly before the decision. Its event identity, close time, payout currency and written rules become part of the binding.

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

Use integer UTC milliseconds. Each row records bar start, actual receipt time and a decimal USD close. Multiple revisions keep their separate receipt times. Only closed bars received by source time and strictly before the decision qualify. A provisional row never becomes a final close by waiting. Equal receipt timestamps for the same bar are ambiguous. Supported proxies are Kraken BTCUSD or XBTUSD and Coinbase BTC-USD at 1h, 4h or 1d.

For a decision at 1796256000101 and an as-of time of 1796256000100, the example close was available. A later revision has no effect on that decision. The v1 probe assigns 60% YES for the favorable side of the strike, 40% on the other side and 50% on equality. These are fixed research assumptions with no claim of forecast skill. Stale or missing closes and decisions at or beyond contract close or reference cutoff have no probability.

## Frozen comparison

Call `krellbot.application.cross_market_study.study(home, cases)` with one to 128 distinct contracts. Each case contains `recording`, `mapping`, `spot`, `pack`, `decision_ms` and `as_of_ms`. The prediction pack supplies a time-valid prior forecast, cash, size, risk and minimum edge. The receiving home's spot holdout and withheld event forecasts remain protected.

Until the forecast sample is revealed, a sibling strike in a withheld event
is also unavailable. The check follows linked events across providers,
including indirect links from the frozen or current family policy. Changing
today's settings cannot reopen a sealed group. If an older policy is missing,
restore the original home before retrying. These checks apply to joint replay,
comparison, export and verification against local inputs.

Use an unlabelled recording that remained open on the same terms through
the decision. A quote exactly at the decision may invalidate a case, but
it cannot supply the baseline or a fill. A result visible by the decision
or a reopening after finalization invalidates the case. See
[ADR 0820](adr/0820-study-eligibility.md).

Check the opening time and settlement unit in the original recording.
Kalshi uses USD and Polymarket uses pUSD. From the selected observation
through the decision, the market update, any order book and the capture
must each fall at or after opening and strictly before closing. An
“open” status cannot override those times. The first later observation
used for an order must also meet those conditions. A book captured
after opening cannot supply a fill if its quote predates opening.
A valid earlier observation still allows the study to explain a missed cutoff. See
[ADR 1158](adr/1158-event-observation-eligibility.md).

Keep the original recording format and source, including when depth is
missing. A study can skip every simulated order and still score a forecast,
so it checks every frame before scoring. Repeated final observations must
agree on both the result and its payout. A conflicting payout invalidates
the study even when the YES or NO label stays the same. Review the original
venue observations before trying again. See [ADR 0823](adr/0823-frozen-study-source.md).

Each decision has three alternatives.

| Alternative | YES probability |
|---|---|
| Market | The latest eligible two-sided pre-decision YES midpoint |
| Spot | The mean of the prior and the BTC threshold probe |
| Removed | The original prior, with spot input removed |

The event pack supports six decimal places, so simulated execution rounds probabilities to that precision. Midpoint scoring retains the original decimal estimate. Each alternative starts in its own isolated ledger. The initial observation retains its true book time while the simulation clock advances to the declared decision. Only the first later observation is considered for a fill. Missing depth, a repeated timestamp or a missed deadline cannot produce an execution. A final result must come from a matching recorded contract. The spot signal can never settle it.

**Helped** means the blend had lower squared probability error than the unchanged prior. **Failed** means higher error. **Unchanged** means equal error. **Too late** identifies missed deadlines or a relevant completed bar published after the allowed boundary. Publication timing can explain a skip after the fact, but the late price never enters that prediction. Missing inputs are unavailable. A missing or unverifiable binary outcome is unknown.

Read `common_scores` first. It compares all three alternatives on the same resolved cases. The broader `scores` also shows coverage by alternative. Simultaneous BTC cutoffs form one uncertainty group. Check ordered fills, fees, payouts and explicit skips separately. Favorable calibration alone cannot imply trading profit. The study hash binds the engine, ordered inputs, decisions and scores.

## Compare local cases

Open **Markets → Frozen BTC studies**. Select the local UTF-8 JSON array
under **Local study cases JSON** and choose **Compare local cases**.
This runs an isolated comparison without creating a draft. Imported
drafts cannot supply scores or substitute for missing inputs.

Read the number of common resolved cases first. The workstation reports
aggregate scores only with 100 or more common resolved cases across at
least 30 BTC cutoff groups. The common cases must cover at least 80% of
the resolved prior forecasts. Below any threshold the report shows
coverage instead. Individual inputs, outcomes, effects and reasons for
skips remain available for checking each decision. Neither an effect nor
the scores establish forecast skill or prove a trading edge.

For samples with sufficient coverage, compare Brier scores.
Brier is the mean squared error of a probability against a binary outcome.
Lower is better. The difference subtracts each alternative's error from
the midpoint's error on exactly those common cases. A positive value
favors the alternative. Each column also shows how many resolved forecasts
were available before restricting to the common cases. A missing score
stays unknown. The 95% interval for each difference uses 1,000 seeded
bootstrap samples of BTC cutoff groups. User-selected cases may
reflect hindsight even when their timestamps are consistent.

Expand a decision to see all three YES probabilities, the recorded
outcome and any reason to skip simulation. **Helped** and **failed**
compare the blend against the prior without spot. A prediction can be
scored even if no later depth was available to simulate a fill. A replay
can evaluate the evidence and choose no trade. Create the draft and replay
the decision to inspect fills and costs separately.

## Share and check a frozen study

Prepare a UTF-8 JSON array of the original cases described above in
`cases.json`. Keep this private file with the operator who controls the
recordings. Use the same application version, Python major and minor
versions and dependency lock on the checking machine.

Open **Markets → Frozen BTC studies**.

1. To share a study, select **Local study cases JSON**, choose
   **Create study draft**, then **Download study**.
2. To read a received draft, select **Study evidence JSON** and choose
   **Inspect study draft**. This step leaves the study unverified.
3. Attach the original cases to **Local study cases JSON** and choose
   **Verify full study**. Keep the original order.
4. To investigate a disputed result, choose the indicated **Study
   decision** and **Replay selected decision**. Review the draft and
   local replay for each alternative, including skips and fees.

When the selected decision differs, **First changed field** shows the
draft value and the local value above both traces. A timing difference
uses UTC milliseconds. Inspect the intent, limit, position or model even
when the cash balances agree. A reason SHA-256 lets you distinguish
different decisions while the original source text stays private.
Reproducing one decision leaves the rest of the study unverified.
See [ADR 0824](adr/0824-disputed-study-values.md).

Export computes the study and returns a new draft. The draft contains input hashes, effect labels,
timestamps, simulated prices, fills, fees, positions, balances, payouts
and explicit skip reasons. It omits original market data, names, packs
and free text. Decide whether the financial detail is appropriate to share.
Each JSON file is limited to 64 MiB.

Inspection only lists untrusted digests and counts. The receiver selects
matching local cases in the original order for verification. The engine
checks receiving-home holdouts and withheld forecasts. A verified result
means all three alternatives reproduced each decision and the full study
digest, including its aggregate scores. This cannot establish authenticity,
forecast quality or permission to trade.

The workstation numbers decisions and steps from one. A mismatch
identifies the first affected case, alternative and step where available.
A reproduced decision applies only to that case. Missing inputs, mismatches
and unavailable holdouts prevent verification.

For integrations, POST to `/api/v1/prediction-study/` followed by
`compare`, `export`, `inspect`, `verify` or `rerun` with the workstation session and
CSRF header. Send one UTF-8 JSON header line up to 1,024 bytes with
`draft_size` and, only for rerun, zero-based `index`. After a newline send
that many draft bytes followed by the cases file. Comparison and export use no draft.
Inspection uses no cases. Verification and rerun require both files.

## Joint v3 paper pack

Open **Markets → Joint BTC paper experiment** in the workstation. Use the
two synthetic files linked below to try the full flow.

1. Choose the joint pack JSON, up to 64 KiB. **Inspect joint pack** checks
   the declarative fields locally without saving or running anything.
2. Review the provider, ID, UTC clocks, threshold, source, probability,
   risk limit and hashes. **Save as draft** stores that exact revision. An identical
   previously validated revision keeps its state and stays unarmed.
3. Choose the matching spot and event inputs JSON, up to 64 MiB.
   **Replay joint decision** runs an isolated simulation and reports
   skips or individual decisions, fills, fees, cash and payout. Open
   **Evidence hashes** for the recorded inputs and simulation digests.

A draft grants no execution authority. A missing or changed saved pack,
withheld outcome or protected window prevents a result. Selecting another
file clears the previous evidence.

For diagnostics in a source checkout, use the same pair of files.

```shell
krellbot lint docs/examples/joint/pack.json
krellbot joint docs/examples/joint/pack.json docs/examples/joint/inputs.json
```

The [pack](examples/joint/pack.json) names the BTC threshold blend, one
published prior in a v2 event strategy, an explicit BTC/USD proxy and two
UTC clocks. The [recorded inputs](examples/joint/inputs.json) travel
separately. Use only recordings you have permission to distribute.
The fixture blends 0.50 and 0.60 to 0.55. Look under `paper.sequence`
for the wait, two-contract fill with a 0.035 fee and recorded payout of 2.
The prior, probability model and data are synthetic. The blend is uncalibrated.

For your own study, check the event's written settlement source, comparison,
strike, cutoff and contract ID yourself. Set `rules_sha256` to the SHA-256
of the JSON array of primary and secondary rules, encoded with Python's
`json.dumps([primary, secondary], separators=(",", ":")).encode()`.
The reference is a public label. Keep paths, account details and credentials
out of the pack. Use a matching spot feed and include publication times for
closed bars. A receipt with `paper.skip` records a refusal.
Missing spot data never selects the prior-only alternative.

The outer hash binds the joint document. The inner paper pack hash
identifies the derived v2 decision. Event recording, spot history, recorded
contract, ordered decision sequence, final paper ledger and whole receipt
each have their own digest. Reattach inputs locally and call
`joint_paper.verify(home, pack, inputs, receipt)` to rerun with local
holdouts and compare the complete output. Imports arrive as drafts. This
format has no arm, account or live-order action.

### Share one decision directly from a joint replay

After **Replay joint decision**, open **Study this joint decision** in
the joint panel. This uses the saved v3 draft and the same local inputs.
There is no need to create a separate array of cases.

1. Choose **Compare local cases** to see the market midpoint, spot blend
   and original forecast for that decision. A single observation cannot
   establish skill. The aggregate view stays at coverage only.
2. Choose **Create study draft**, then **Download study**. The detached
   study contains the simulated numbers and timestamps described above.
   Keep the original pack and inputs separate and private.
3. In the second workstation, inspect and save the same pack. Select the
   original inputs and replay the joint decision. Expand **Study this joint
   decision** and choose the downloaded file under **Study evidence JSON**.
4. Choose **Inspect study draft**, then **Verify full study**. Use
   **Replay selected decision** to compare any disputed fill or skip with
   the local result.

The workstation reads the saved revision afresh, checks the local
holdouts and recomputes the joint receipt for each comparison, export,
verification or rerun. Selecting different files clears this study.
Inspection alone neither runs a study nor verifies the file. A missing
draft, changed recording or newly protected window can prevent verification.

For this one-case workflow the existing study request header also carries
`joint` with `revision_id` and `receipt_sha256` from the local replay.
After the draft bytes, send the original joint inputs file. Omit `joint`
and all local data during inspection. The transfer format stays at v1.
