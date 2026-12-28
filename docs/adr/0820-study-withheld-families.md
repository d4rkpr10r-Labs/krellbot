# 0820 · A frozen BTC study withholds the forecast split's event families

## Context

A frozen BTC study (ADR 1302) blocked a contract only when the forecast list withheld its exact provider and market ID. The forecast split holds out whole event groups (ADR 1202): related records go to test or purged together, joined by the events their readings named and by the family links of every saved revision. So a study of another strike in a withheld event, or of an event that a family link joins to one, directly or through a chain across providers, was still judged and paid. That held in the study, its export, verify and selected rerun, the joint paper replay and both workstation routes. Watch export already withholds such markets (ADR 0910).

## Options

Keep the exact block: the workstation keeps scoring held-out groups. Use the group name sealed with each row: it names one event of a group, so a link saved after the lock or the middle of a chain is lost. Read the policy revision the split sealed, by number: that needs a new reader in the family limits module, a risk path, and still misses later links. Reuse watch export's reading of the sealed holdout: the same grouping and refusals, and no new reader.

## Decision

Reuse watch export's reading. Once per study, read the sealed holdout as watch export does: the markets of every record outside training (test, purged, or declared after the lock) and the groups those records join, from the events each record and each sealed row names and the family links of every saved revision. That one read decides what is withheld. The masked list is still read first, only so that a registry that cannot be read refuses the study whatever the split's state, as before. Block a decision as `forecast_withheld` when its contract is withheld or an event that any of its readings names, whenever captured, joins a withheld group. The block comes where the exact block came: after the checks that refuse malformed input, and before every other block, label and skip and before the checks of one market identity (ADR 0828) and of the bound reading's tokens, later terms and unit. A blocked decision reaches none of these checks. A decision too late by its own clock or skipped by `bind` reaches only the identity check, while one too late only by a later reading or a late bar, or skipped by `forecast`, reaches them all. It writes the same closed decision. Nothing is withheld when no split is sealed or after reveal. A family link that cannot be read while the split is sealed refuses the whole study as `forecasts_unavailable`, with the registry's message, because a link may be missing.

## Consequences

Every path that runs the study blocks the whole family. A blocked sibling looks exactly like the blocked withheld contract, so the study never shows which record, horizon or outcome is withheld, or whether it is a test or purged row. It shows that the contract or its family is withheld, as watch export already does. The refusal is the same for every contract. A decision that a withheld family blocks never reaches the token, later-terms and unit checks, as a withheld contract never did, so a study that one of those refused now blocks that decision.

While the split is sealed, a whole training-period event can become unstudyable. When one forecast of it is purged as skipped, late, void, unresolved, disputed or unverified, every contract in that event or linked to it is blocked, even one the split trained on whose outcome the forecast list shows.

The study format stays v1, as it did for the skip ADR 1158 added: no field, reason code or screen word is new, and a study that no withheld family touches keeps its bytes and digest. A study file made earlier that holds a decision in a withheld family now verifies as `blocked` in a sealed home.

Groups that grew since the lock withhold more. A forecast declared after the lock withholds its own contract at once and its family once its outcome names an event, as the split groups records. So a family block that appears later can show that some forecast's outcome was recorded in the meantime, never which forecast or what outcome, as watch export already can. The holdout read alone decides, so a split sealed, revealed or added to between the two reads still gives one state of it. The study trusts the events its readings name, as it trusts every recorded field, and does not read the capture archive. A revision deleted from the ledger outside Krellbot takes its links with it, as it does for watch export and the split. Replays and experiments stay outside the forecast holdout (ADR 1202) until ADR 0829. Results shown by the decision already make it too late or skipped, so no recording refusal is added.

## Reversal

To return to the exact block, decide by `key in held` alone, or by the masked list again. A study that no withheld family touches keeps its bytes and digest either way. In a sealed home, one that a withheld family touches is judged and paid again at those decisions, and verifying a file that marks them blocked then gives `unverifiable`.
