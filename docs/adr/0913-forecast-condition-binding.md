# 0913 · Score each Polymarket forecast on the condition and token pair it was first read under

## Context

A forecast names a provider, a market ID and a horizon (ADR 1202). Polymarket can list a market ID again with
another condition, or with its two outcome tokens the other way round. Outcome checks and paper checks read the
market by its ID. A reading of the new listing could record the forecast's outcome: another condition's result,
or the result of the token that was NO when the forecast was made. It could also count as the open reading that
proves the forecast's lead time. The lock matched the saved midpoint by market only, so the midpoint could come
from a capture of another condition. ADR 0619 keeps a paper run on its pair. Forecasts are registered without a
read, so they had no pair.

## Options

Keeping a pair from registration would need a provider read or a capture at registration. Registration reads
nothing, whether from the declaration route, an estimate or a paper run's arm, and a capture can be up to a
minute old. Storing the pair
in the outcome record would add a field to the forecast list and to the holdout mask, and after a rollback an
earlier build would show it on held-back rows. Checking outcomes recorded earlier against a pair would change
existing records and splits without notice. Answering a reading of another pair with an error would tell the
reader that the check saw a different listing.

## Decision

The pair is the comparison digest ADR 0619 uses: provider, market ID, condition ID, protocol version, and the
YES and NO token IDs. It comes from the adapter's validated read of the market. Reads that differ only in
protocol version are the same pair. A pending Polymarket forecast keeps the pair of its first recorded reading
at or after registration. An outcome check reads the pair with the market and makes no extra request. A paper
check passes the read its run already checked (ADR 0619). The pair is saved in its own table,
`forecast_pair_v1`, in the transaction that records the reading, so a reading that is not recorded keeps no pair.

A reading of another pair never records or changes the forecast's outcome and never extends its proof of lead
time. While the forecast is pending, it still records a result or a market that is not open, because those can
only stop a forecast from being scored. It also records the events it names. The forecast stays pending until a
reading of its own pair shows the result. The outcome check still answers `checked: true`.

At the lock, a forecast that keeps a pair takes a midpoint only from a capture of that pair. Otherwise it has no
midpoint.

Kalshi forecasts, readings that name no pair, and forecasts whose outcome was recorded without a pair keep none
and are read as before. A stored pair that cannot be read is a damaged record. An outcome check of its contract
answers 503 `forecasts_unavailable` and records nothing, and the lock is refused.

## Consequences

A relisting leaves the forecast pending and unscored until the market lists its pair again. If the pair never
returns, the forecast stays pending and is purged from scoring.

A relisting between a forecast's registration and its first reading is not detected. The forecast keeps the new
listing's pair and is scored on its result. Its midpoint, captured from the earlier listing, is left out.
Checking the outcome right after registering a research declaration keeps its pair early. A paper run's first
check does the same for the run's forecast. A pending forecast saved by an earlier build takes the pair of its
next reading. It keeps the proof of lead time recorded before that, whichever listing the proof came from.

Outcome checks after the lock never touch the split, and the list shows no new field. The lock changes only
which midpoints it saves. Splits sealed earlier keep their midpoints, digests and scores. Outcome checks and
paper checks also read the new table by contract.

## Reversal

An earlier build ignores `forecast_pair_v1`, records an outcome from whatever the market lists, and saves
midpoints without checking the pair. When this build runs again, outcomes recorded meanwhile stay as they are,
and the kept pairs apply to later readings and locks. A backup and restore keeps the table with the rest of the
operational store. Removing the check and dropping the table restores the earlier behaviour.
