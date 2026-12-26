# 0829 · A sealed forecast holdout refuses replays and Discovery trials of a withheld market

## Context

While a forecast split is sealed, the forecast list and scores hide each withheld record's outcome (ADR 1202), watch export refuses a withheld market (ADR 0910) and a frozen BTC study blocks a decision on one (ADR 0820). The prediction replay read no holdout. Given a recording of a withheld market, of another market in its event, or of an event a family link joins to it, a replay, a streamed import, a comparison with a saved paper run and its single-decision rerun all answered with the settlement and realized P&L. An event experiment exported a draft whose steps carry the payout, and verified it. Discovery offered a trial of such a market and ran it. ADR 0820 had left replays and experiments outside the holdout.

## Options

Hide only the settlement in the answer: the cash, fees and P&L still show it. Check after the replay, before answering: the replay has run and written a private ledger by then. Write a rule for replays: two rules could disagree about what is withheld. Check before the replay with watch export's own reading and rule.

## Decision

Check before the replay, with watch export's rule. That rule is now one function, which watch export, the study, the replay and Discovery all call. Given a home, the replay reads its sealed holdout right after the recording's own checks, before the strategy, any ledger or a streamed import's first observation. It refuses the market when the holdout withholds it, or when an event its readings name joins a withheld group. While sealed, records it cannot read refuse too. The replay routes answer in watch export's status, code and words: 409 `forecast_withheld` or 503 `forecasts_unavailable`, never cached. That covers the JSON route, the streamed import, a comparison with a saved paper run and its `rerun_index`. Exporting or verifying an event experiment meets the same check. Export answers 409 `experiment_refused` and verify `refused`, each in those words. Discovery reads the holdout once for each feed or trial. A withheld market keeps its title, quote and new or closing-soon match, with no window, mover or trial, and reads `forecast_withheld`, or `forecasts_unavailable` while the records cannot be read. Its trial answers the existing 409 `evidence_changed` and replays nothing. Nothing is withheld when no split is sealed or after the reveal.

## Consequences

The refusal comes before anything runs, so its words, status and cost are the same whatever the outcome. It shows only what watch export shows: that the market or its family is withheld. A recording and its SHA-256 saved before the lock cannot bypass it: the check reads the recording's market and events, not when it was made. As the study does (ADR 0820), the replay trusts the events its recording names and does not read the capture archive. A home whose split does not withhold the market replays the file as before. With no split sealed, or after the reveal, replays, drafts and trials keep their bytes and digests. A replay that started before the lock finishes, since the lock cannot hide what was already seen (ADR 1202).

The study, its export and verify, and the joint paper replay keep their one holdout read (ADR 0820): their replays get no home, after the study has blocked every withheld decision. Discovery's trial replays with no home just after the same call decided its row. Recording previews, draft inspection, paired simulation and spot experiments work out no outcome and are unchanged: a preview counts the caller's own file, inspection reads only what a draft claims, and paired simulation refuses a capture with settlement evidence.

A paper run on a withheld market keeps working. Its ticks, fills, exits, settlement and displays are unchanged, as ADR 1202 accepts. Only replaying its recording is refused while sealed. ADR 0820's sentence that replays and experiments stay outside the holdout no longer holds.

## Reversal

Remove the replay's check and Discovery's row check. In a sealed home replays, event experiments and trials then answer as before. Every other home keeps its bytes and digests either way.
