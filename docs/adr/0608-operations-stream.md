# 0608 · Stream a guarded Operations snapshot

A scheduler and the workstation can be separate processes. A backend-local
event bus misses changes made by another process. Browser polling duplicates
the scheduler and paper-history work per tab.

Use a same-origin EventSource while Operations is open. Recheck the session
before each push, including after reading local state. Share the paper health
read for up to ten seconds across tabs. Check the freeze each frame. Send
only the status projection. Provider responses, notes and balances stay local.

Each connection renews after 300 frames. A quiet or broken connection hides
the stale reading. The manual read also supports clients without EventSource.
To reverse, remove the stream path and subscription and retain that GET.
