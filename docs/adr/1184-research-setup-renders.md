# 1184. Keep the public candle form independent of backtest edits

## Context

The first trace keyboard test timed out again at 5,316 ms on cf986051.
In a separate instrumented copy using the same 200-bar fixture, the
empty setup committed twice and the public candle form rendered nine
times with identical props. The fixture entered four setup fields, ran
the job and loaded its result again. The two bar selections only updated
the trace and detail.

## Options and decision

Keep the existing 37 initially mounted trace buttons. Reducing the
window would drop reachable targets used for scrolling into view.
Preserve the explicit result reload, which can return newer evidence.

Reuse an already empty market list during reset. Always clear populated
lists and reset the selected index on a revision or client change,
including when no market reader is available. Fetch the new markets
as before. Memoize the public candle form with its dataset setter as
the only prop. Its own controls, alerts and job polling still update.

## Evidence and reversal

The new tests require one initial commit and no history form renders for
unrelated edits or result loads. They also switch exchange, change saved
versions and remove the market reader. These checks measure render work.
The separate diagnostic spent most of its time in DOM queries. It cannot
establish the cause of the timeout or a change in benchmark latency.

Remove the form's memo wrapper and restore unconditional empty arrays
on reset to reverse the change. No job, receipt or trace data changes.
