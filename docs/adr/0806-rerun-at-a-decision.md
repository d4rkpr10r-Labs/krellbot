# 0806 · Show both stop rules at one compared decision

**Context** **Why different?** shows where paper and the replay first
differ. **Replay a stop rule**
([ADR 0701](0701-isolated-stop-variants.md)) summarises each versioned
stop rule over the whole window and gives only its first stop. Neither
shows what each rule did on the bar under inspection.

**Options** Start a new experiment at the selected candle, which drops
the position, indicator history and queued order that led to it. Change
the active run, which changes the evidence under review. Or replay both
rules from the comparison's own start and report the selected bar.

**Decision** On request, replay both versioned stop rules through the
ADR 0701 simulation, from the comparison's verified start and after its
pack, data and holdout checks. An optional `selected_ms` names the
compared bar by the time its candle opened. The replay then also reports
that bar: its signal, positions and resting stops at the open and the
close, its fills with their triggers, and the order queued, named entry
or exit as the comparison names them, with amounts in the comparison's
fixed-point form. Each rule is still one replay, and the field feeds no
hash, so every other field stays byte for byte as without it. A time
with no replay candle in the compared interval is unavailable, never
another bar. That includes the bar after the interval, which the replay
steps to fill and stop the last decision: a first stop can land on it,
but it decides nothing. Only the stop-variant route takes the field,
behind the same session, origin and host checks and the same strict
keys.

The screen holds each answer to the comparison's replay: pack, dataset,
engine version, history, window, starting cash, fee and slippage. Cash
is held to its exact value, never through a float, since the comparison
writes it in fixed point and a stop replay as Python's `Decimal` does.
Any difference asks the person to reopen the comparison instead of
showing a pair. Bars are named by the comparison's numbering and by
when their candle opened, because the replay's own count skips bars it
lacks.

**Consequences** One request is one replay and writes nothing. A click
asks for both rules, so it costs two. Choosing another bar closes the
pair and drops late answers. The stop replay, its hashes and all
recorded history are unchanged.

**Reversal** Remove the control and the field. Nothing stored depends on
them.
