# 0914 · Pay a paper position only from coherent settlement evidence

Accepted for E-03b.

## Context and options

A final read can name a winner with a settlement time after the
observation that reports it. An open read can carry a result, a settlement
value, zero included, or a settlement time. Each contradicts itself. A
closed, determined, disputed or amended result is legitimate and waits for
the final.

Kalshi dates an observation by its HTTP Date header, rounded down to whole
seconds, or by this computer's receipt time when that is earlier. Its
settlement time keeps milliseconds. An honest final read in its settlement
second is up to 999 ms early, and more when this computer's clock trails
Kalshi's. Polymarket reports no settlement time.

Research readers already refuse an open read with an outcome under their
own codes: `settlement` for a paired leg, `market_unavailable` for a wallet
copy and `outcome_known` for BTC events and studies. A check inside
`trading_eligibility` would replace those codes. A strict time comparison
would hold honest finals and refuse honest recordings. A tolerance of a
minute would accept settlement times no one has reached.

## Decision

`settlement_evidence_error` returns `future_settlement` for a final whose
settlement time is more than five seconds after its observation, and
`open_with_outcome` for an open read with any settlement field.
`trading_eligibility` is unchanged. The paper ledger refuses an order on an
open read with an outcome. It already refused a final as `not_open`. A run
gives an eligibility reason first, then this one, and drops its own
retained signal. Another run's signal on the market survives. The ledger
refuses it against any read observed at or before the contradiction, so it
fills only on a strictly newer coherent open read, as after any other
non-open read. The Kalshi contract page lists the code among the reasons
paper trading is unavailable. Discovery treats such a capture as `not_open`
and ends a window at an older one, so it never offers a trial that a replay
would refuse. Preview and replay check every observation and refuse the
whole recording with a public message.

A held position that observes such a read becomes unresolved. It keeps the
report, the provider's status, inventory, cost basis and any earlier
payout. Cash does not change on a retry or after a restart. A different
report at the same observation time stays disputed. An open read with an
outcome also marks the market not open at its observation time, which
cancels older reservations on it. A later final within the tolerance
reconciles once, including a correction and under an entry freeze.

Each code describes one read, not the result, and never replaces another
reason the position is unresolved for. If nothing was ever settled on the
position and only such reads left it unresolved, a strictly newer coherent
non-final read gives it the state it gives any position: open, or pending
for a closed, determined, disputed, amended or paused market. Only a
coherent final pays. A position settled before, a zero payout included, or
unresolved for any other reason still waits for a final. Reservations the
read cancelled stay cancelled, and the ledger keeps the contradictory
report in its history.

## Consequences and reversal

A final read up to five seconds before its settlement time pays at once,
and its recording replays with the same decisions, cash and digests as
before. A final further ahead pays nothing. Its position is unresolved
until a final read no more than five seconds before its settlement time
pays it, or, under the rule above, a newer coherent non-final read restores
it. A recording that holds one is refused. Capture a new window. A clock
that trails the provider's by more than five seconds, where
`krellbot doctor` warns of skew, delays a run's payout by the excess. A
recording made through that clock can hold such a final, so it is refused
whole, and its settlement window cannot be captured again. Coherent
recordings and homes keep their receipts and digests, and the ledger format
is unchanged. No existing home changes without a further public read.

While a position is unresolved, its strategy buys nothing, and an event
family limit that covers its event refuses entries. With a paper loss
limit set, the position has no value, so either code freezes every new
entry on the workstation, as main does for any position it cannot value.
The freeze stays after the position recovers or its final pays, until
someone releases it.

To reverse, remove the callers of `settlement_evidence_error`. Positions it
left unresolved then settle at their next final read. A build without the
recovery gives such a position `awaiting_final_correction` at its next
coherent non-final read, so after rolling forward it waits for its final.
