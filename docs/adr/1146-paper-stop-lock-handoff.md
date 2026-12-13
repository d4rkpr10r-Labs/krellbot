# 1146. Confirm a stale paper stop lock denial

## Context

A process raising a simulated stop can lose CPU time after its lock
attempt fails. Another process can finish resuming the pack and release
the lock before the waiter checks its clock. The old denial then produces
a busy refusal even though the command can safely proceed.

## Options and decision

Extending the timeout changes the command budget. Reopening the lock
uses another descriptor. Changing the default for every caller would
affect shared close commands. Keep the original transaction and its
single descriptor. Only a paper stop raise opts into one nonblocking
probe when a denial predates the deadline and is handled at or after it.

The stop wrapper uses a context variable so the existing transaction
is still acquired through its usual single-home interface. It resets
the token before command execution and on failure. Concurrent threads,
ordinary paper commands, close commands and entry gates retain the
standard policy.

## Consequences and reversal

No extra sleep is allowed. A zero timeout uses one attempt. A still-busy
lock refuses the stop and leaves the wallet unchanged. A successful
handoff reads current state and performs the normal checks under lock.
Revert the wrapper and the probe to restore the previous behavior.
No stored data changes.
