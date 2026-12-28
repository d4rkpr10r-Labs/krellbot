# 0631 · Keep a typed paper close on the run the person reviewed

## Context

A typed Close (`positions.close`) read the arm, took the venue's tick lock,
then read candles before it saved its marker and cancelled the stop. Stop
and arm never wait for the tick lock: a paper stop keeps the run's exits
while a tick or a close holds it ([ADR 0035](0035-managed-paper-exits.md)),
and the same strategy can be armed again at once. A probe stopped and
re-armed the same strategy while a close read candles. The close sold the
new run's position, cancelled its stop and held its new buys: the marker
check compared only the pack and the mode. The request named only the
venue and pair, so a run replaced while the person typed the pair was
closed in place of the one they had reviewed.

## Options

Holding the paper command lock across the close's network reads would make
stop, pause and resume wait for every close, or refuse. Making stop or arm
wait for the tick lock would change how a stop keeps managed exits. Neither
is needed.

## Decision

A paper close is bound to the run it first read: the same run as the tick
compares it (venue, pair, mode, pack, arm time and arm number) from the same
armed bytes (`pack_sha256`). It is checked once the tick lock is held, again
after the candle read and before the snapshot, and a last time under the
paper command lock before the marker is saved and the stop cancelled. A
market with nothing armed when the tick lock is taken is still answered
`not_armed`. Another run armed there by any of these checks, or the run
stopped by the second or the third, is refused with `paper_run_changed`.
Either way nothing is cancelled, sold or marked, and a run that changed
while the candles were read has no snapshot read. Pause, resume and a
freeze leave the run the same, so a close still goes through them.

The paper panel sends back the arm number its status showed (`arm_id`, from
`X-Krellbot-Paper-Arm`), and the engine refuses a close naming another
number with `paper_run_changed` (`not_armed` when nothing is armed). The
header, added for the Close receipt ([ADR 0618](0618-manual-close-loss.md)),
is now also read back by a command. After either answer the panel reads the
reviewed run's own market again, whatever is selected: a read for no
market returns the first run armed anywhere, which can be another run
while the reviewed strategy runs again on its market. From that read:

- the same run (venue, pair, mode, pack and arm number) changes nothing;
- a run armed there now stays shown with a note that the run you reviewed
  was replaced and the close sent nothing, never that it stopped: a
  revision applied in place also makes a new arm number, and that strategy
  never stopped. The panel follows that market, as after a stop but
  without reading it a second time, so its health, position, refresh and
  later commands are for that run, not the first one armed anywhere. Its
  pair must be typed again;
- nothing armed there means the run stopped: the panel says so and that the
  close sent nothing, and follows another run, as after its own Stop. With
  no other run, "The close sent nothing." stands just after the stop note,
  which reads it as its description;
- a failed read claims nothing: the refusal and the status stay, marked out
  of date.

The note takes focus, as after the panel's own Stop, unless the person
moved it. The refusal stays only beside a run armed there now after
`paper_run_changed`, where its words hold: nothing was cancelled or sold,
and the run armed there now is to be reviewed before the close is confirmed
again. Under another market, or beside a run armed there after `not_armed`,
its words would not be true, so it goes. The panel withdraws any refusal
once the status it shows is for another venue, pair or mode, or for no run,
as when another market is chosen while that read is under way.

A request without a number (an older page, the live panel, another caller)
closes the run armed when the close starts, and a paper close is bound to it
from then on.

## Consequences

Once the stop is cancelled the close completes. A run stopped after that
point keeps its sale, and a run armed again after it is not held by the
close. A run replaced between the snapshot and the marker is refused at the
marker. By then the snapshot may have recorded what had already happened: a
stop the price reached and what an earlier cancelled stop sold, as the next
tick would record them, and a scheduled fill whose tick record was lost,
journaled for the run the close read. After a re-arm at another version of
the strategy, the next tick would have left that fill unjournaled.

Live closes are unchanged: they are not bound to their first read, and this
build's live gate refuses them first. A request that names an arm number is
checked against the run armed now whatever the mode, before the live gate,
so a live request naming another number is refused with `paper_run_changed`,
whose words speak of a paper run. No live caller sends one: the header comes
with paper arms only, and the live panel sends none.

## Reversal

Removing the checks and the `arm_id` field restores the old behaviour.
Older pages work either way.
