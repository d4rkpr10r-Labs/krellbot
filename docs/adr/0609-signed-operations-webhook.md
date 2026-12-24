# 0609 · Give remote operators a one-way entry freeze

Operators need status and a way to stop new exposure away from the workstation.
Forwarding the workstation port grants access to an entire UI. Accepting
third-party chat messages as commands would also entangle notification
delivery with authority. A new listener makes the boundary explicit.

Run a separate foreground process only when requested. Bind IPv4 loopback
and accept two signed, empty POSTs. Use a private tunnel for remote access.
The status key grants a short, fixed projection. A separate optional key
authenticates only a freeze of a specific released generation in this
listener instance. Check that generation again inside the existing writer
lock. A restart invalidates signatures and a local release advances the
generation. Neither status nor authentication needs a durable nonce ledger.

The relay operator must protect keys, restrict access and keep clocks aligned.
A lost freeze reply requires a status check. Stop the process and revoke its
keys to disable access. Doing so leaves any entry freeze intact.
