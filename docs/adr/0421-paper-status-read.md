# 0421 · Say when the paper status was read, and when it is out of date

## Context

Paper status reads the run's status when it opens, after an arm, after a
command or a stop, on **Refresh status** and when Run is chosen again. It
never polls. Run health beside it is read again every 30 seconds and shows
**Last check**: the time of the run's latest market check in the journal,
which can be hours old. The status carried no time of its own, so an
"Entries active" read hours earlier sat beside run health's time with
nothing to say which was older, and a failed refresh left it looking as
current as before.

## Options

Polling the status would break the panel's rule of bounded reads. Marking it
out of date after a fixed age would invent a number: on main, age withdraws
a figure only where the server sends its validity window (capital pool marks
and their `fresh_for_ms`), and run health shows its **Last check** without
judging it, leaving stale checks to the server's own state. A paper status
has no such window. It changes by commands and stops, not by the clock, so
an age limit would flag a correct status and teach people to ignore the
warning. The remaining option is to show when the status was read and mark
it out of date only on evidence.

## Decision

The panel shows **Status read, as of** a local date and time with seconds
(the workstation's `plainTime`), with the exact time in `dateTime`, in the
", as of" form it already uses for the resting stop's read time. The words
differ from run health's **Last check** on purpose. The time is when the
read was asked, so a slow answer is never dated later than the server could
have read it. Only a status read the panel accepts sets it: its first read
or a read for another market, the read after an arm, a refresh, the read
after a confirmed command, after a stop (including the read that finds
another run still going) or after a refused close. A command, a position
or stop read and an answer overtaken by a newer read never change it. A
failed read never sets it: a failed refresh, read after a confirmed command
or read after a refused close keeps it and marks it out of date (below); a
failed first read, read for another market or read after an arm clears it
with the status.

The earlier status and time stay, and the line starts with **Out of date**
and its reason ("Out of date: the last status read failed."), after:

- a failed status read: a refresh, the read after a confirmed command, or
  the read after a refused close;
- a command whose outcome is unknown, because its request failed;
- a refusal whose effect is not `refused`, or that has none;
- a refusal that says the run shown is gone, from any of the run's commands:
  `not_armed` (nothing is armed there), `paper_run_changed` (stopped or
  armed again) or `stored_mode_not_paper` (what is armed there is not a
  paper run). Other refusals (a freeze, a running tick, nothing to close,
  no resting stop, a busy config) say nothing the status shows, so it stays
  unmarked.

Only an accepted read clears the mark. The line carries the reason itself,
because the alert that first said it goes when the next command starts. The
newest reason replaces an older one; a plain refusal keeps it. A confirmed
command keeps the earlier time unmarked: the server confirmed the change,
and its follow-up read follows at once.

Live runs and statuses without a mode show no time: the line sits with the
paper run's controls.

The line is not a live region. The alerts beside it already announce each
failure, so it never speaks on a read or on its own.

## Consequences

The time is the workstation's, not the engine's. It does not date market
data or a tick. A status changed from another tab, the CLI or an MCP client
stays unmarked until a read: its time shows its age. The value lasts for the
panel's visit and adds no stored data, API field or receipt field.

## Reversal

- Remove the line and the panel's two state fields (`statusReadAtMs`,
  `statusOutOfDate`, which holds the reason). Nothing else reads them.
- To stop marking on a refusal code, take it out of the panel's list of
  refusals that say the run shown is gone.
- To mark by age instead, the server would first have to send a validity
  window for the status, as it does for capital pool marks.
