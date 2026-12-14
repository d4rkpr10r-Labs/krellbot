# 1183. Use one current trace offset per keyboard move

## Context and options

The End and Home test took 6,659 ms under load and timed out. An
instrumented 200-row Research result showed four reads of `scrollTop`
and a write of the same value for one move to a fully visible row.
An End jump used three reads. At the first row, Arrow Up called focus
again even when that button still held focus.

Reusing the rendered window's offset would miss manual scrolling before
the scroll event or within the overscan margin. Returning early at a
boundary could leave a partially hidden row clipped.

## Decision

Read the viewport offset once per handled key. Only write a different
offset and then read back the browser's actual position, including any
clamping. Always use the resulting offset to update the virtual window.
Focus a mounted button only if focus must move. Keep pending focus for
jumps that require a new window. Selection stays independent of focus.

## Evidence and reversal

Four regression cases exercise manual travel, a clipped first row,
fractional limits on End and a still-pending scroll event. They require
one read and zero writes for a visible move, and two reads for a move
that scrolls. These operation counts cannot identify the cause of the
timeout or establish the large-history latency target.

Restore unconditional scroll assignments and focus calls in the key
handler to reverse the change. No trace data or model changes.
