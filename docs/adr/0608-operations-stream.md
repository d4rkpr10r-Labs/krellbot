# 0608 · Stream a guarded Operations snapshot

A scheduler and the workstation can be separate processes. A backend-local
event bus misses changes made by another process. Browser polling repeats
the scheduler and paper-history reads in every tab.

Use one same-origin EventSource while Operations is open. Check the session
and origin with the same gate as every read, before each push, after the
local read and while waiting between pushes. End the stream soon after the
session ends or the workstation starts to stop, so shutdown waits only for a
read in progress, or a quarter second between pushes. Allow four open
streams. Share the run data for up to ten seconds, and read it again once a
scheduled check has passed. Read the freeze on every push. Send only the
status projection: no run ids, provider responses, notes, balances, paths or
operator reasons.

Spot health uses paper health's own reader and rule, so one run never reads
two ways. Event estimates follow the engine's rotation and its own
eligibility test. A time the workstation cannot know is left out.

Each stream ends after 300 pushes and the browser opens a new one. A
reconnect keeps the last reading, dated. A quiet or closed stream hides it.
Only a lost connection is announced. A one-time read covers clients without
EventSource. To reverse, remove the stream path and the panel's subscription
and keep the one-time read.
