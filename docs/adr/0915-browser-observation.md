# 0915. Step a watch session from the open workstation

Accepted for D-06d.

## Context

The foreground scheduler can advance armed paper runs. An operator who wants the public book measurements alone should not need to run that command or authorize trades.

## Decision

Each authenticated request for a pass operates the existing observation scheduler with no run checks. Use its persistent read windows, capture due times, worker lock, watch lists, gap recording, observation archive and automatic mode qualification. REST is the default. The operator chooses whether to include watched spot pairs. The session requests at most one due watch per venue in a pass. Existing worker authentication settings continue to govern optional Kalshi subscriptions.

The start request binds a random ticket to the current workstation session, transport mode and spot setting. The local file retains a digest instead of the ticket or session credential. Home-wide locks serialize ownership and passes across tabs. Stop can revoke permission during an outstanding pass. The bounded pass may complete, but its result cannot renew a revoked ticket. A new owner can start after that pass exits. Wait at least one second between completed passes and expire idle tickets after 30 seconds.

## Consequences

No installed process, timer or automatic restart. No trading, delivery, reveal or scheduler configuration changes. An entry freeze permits public capture. Offline mode and injected transports or clocks block public sessions. Stop still works offline. Existing command-line progress continues to refer only to the separate foreground worker. A new web control can use this boundary without handling provider credentials.
