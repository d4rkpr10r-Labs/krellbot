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

## Accounts waiting for manual input

The **Manual paper accounts** list follows scheduled health. It shows closing
accounts first. An empty schedule can coexist with an open manually checked
account. Neither the hourly scheduler nor the observation worker advances it.
A freeze holds new entries and leaves reductions available.

- For a grid, basket or margin account, choose **Open Strategies**. Match the
  first 12 characters of the saved revision. Open **Forward paper account**,
  then **Read account**. The next required UTC close is the next observation
  in order. Submit each missing bar, even if a later close is already due.
- For maker inventory, choose **Open Run in Advanced**. In **Spot order books**
  choose the displayed market. Open **Record watched pairs**, record the next
  book and check **Forward quotes**. A book recording alone cannot fill a quote.

Closing still requires manual checks until every position has been reduced.
Completed accounts appear in a count. A clock warning or unavailable account
needs verification. Healthy accounts remain visible when another ledger cannot
be read. Opening a tool changes the view without submitting data or orders.
