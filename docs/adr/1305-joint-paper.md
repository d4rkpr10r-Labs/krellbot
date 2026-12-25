# 1305 — Joint pack 3 replays one decision in isolated paper

## Context

An event-contract pack (schema version 2) can hold a prior, but not the published spot close that changed it. A derived probability on its own loses that provenance. The frozen BTC study (ADR 1302) already blends a prior with the BTC probe and replays the blend in paper on the next book, but only for a caller that assembles study cases by hand.

## Options

A callback or plugin language would erase the bounded inspection that every other pack format keeps. Parsing free-form settlement text would guess at terms. Copying the BTC family's mapping rules, clocks or execution rules into the pack layer would let them drift from the code that research runs use. Letting the spot engine or the prediction runs read the new format would give it an arm, schedule or live path.

## Decision

Joint pack 3 is a closed document: an event-contract pack, the BTC/USD mapping `btc_events.bind` reads, a decision clock and source time, the model `btc_threshold_blend_v1` and the `rules_digest` of the contract terms it was written for. Its id is the event pack's id, so a holdout lock on that id covers it. `pack_format` names it `joint`.

`check_document` lints it with the event pack's own checks plus its integer schema version, the mapping rules of `bind` itself (so a placeholder reference stays the named skip it is in the study), the shared public-text rule of spot plan 1.1 for its free text and the clock order the study refuses to break. Messages are fixed, and the lint runs in a fixed Decimal context. Execution lint, the spot evaluator's runs, the draft arm and deploy steps and the arm gate refuse the format with one fixed message, the spot evaluator gives it no stop price, and the local API's routes refuse it with their own codes. Drafts validate it but never mark it runnable. Bundle import leaves it out as `unsupported_format`, although the export of a strategy that also has a spot revision includes it, and pack discovery skips it.

`joint_paper.replay` runs the pack as one decision of the study: its forecast is the study's `spot` alternative and its paper execution that alternative's exact prediction replay, in its own temporary ledger. Every clock, skip, block and refusal is the study's, so withheld forecasts and holdout locks hold, and nothing is written to the home. Whenever the study records a contract for the decision, as it does for every paper run, a rule digest other than the pack's refuses the replay. The receipt binds the pack, recording, spot history, contract, study and paper execution by their digests. It carries the study's label for a decision the study does not judge, such as a decision too late because an outcome was shown by then, but never whether the blend helped or failed. `verify` compares a whole receipt with a local rerun.

## Consequences

The Markets workstation's joint BTC paper experiment calls the replay through three loopback routes behind the local API's session, CSRF, origin and host checks. They inspect a pack without saving it, save exactly the inspected revision as a draft through the strategy store and replay only that saved revision, so a revision that is not saved, or whose saved copy is damaged or incomplete, is refused, never replayed. The draft store never rewrites a revision file it finds, so saving again cannot replace a damaged copy; the refusal names that file, `<revision>.json`, to move out of the drafts folder, after which a save stores the revision as a new draft. Every route that arms, schedules or runs a pack through execution still refuses it. No run or command calls the replay, and a receipt is simulated research evidence, never market performance. Bundle portability for joint packs is left for later work. The operator still has to check that the mapping matches the contract's written rules: the digest records which terms were used, not that they were read correctly. A received receipt grants no trust until it is rerun locally.

## Reversal

Version the format before changing the model, the clocks or the receipt. Removing joint pack 3 means dropping its `pack_format` branch and lint, after which a joint document is an unknown format again. Packs of schema versions 1, 1.1 and 2 lint, evaluate and hash as before either way.
