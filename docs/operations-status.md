# Paper run health

Open **Operations** and scroll to **Paper run health**. The workstation pushes
updates every two seconds while the panel is open. Freeze changes appear on
the next push. The timestamp beside run data shows when Krellbot last read the
scheduler and check results, normally within ten seconds. If updates fail,
read once for a dated snapshot or retry the connection.

**Last check** is the local paper tick time. A checked run can still hold
its position. A refused check records a decision. Feed errors, missing candles,
stale data and clock errors need attention. Unknown evidence stays unknown.
The panel reads local history and never starts a check or calls a market.

**Next estimate** uses the installed scheduler's next tick and the current
rotation. The engine attempts up to two eligible event runs per tick, least
recently checked first. A paused or stopped run with held inventory or a
reservation remains eligible. Busy runs, new checks and a sleeping workstation
can change that order. File-only spot markets require local data. Off or
unreadable schedules and offline event feeds have no check estimate.
