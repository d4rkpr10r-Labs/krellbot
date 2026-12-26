# Paper run health

Open **Operations** and find **Paper run health**. While the page is open,
the workstation pushes the health of each paper run every two seconds.
**Read at** shows when Krellbot read the runs. That reading is shared for up
to ten seconds, and read again once a scheduled check has passed. The panel
reads local records only. It never starts a check or calls a market.

## Spot runs

**Health** names the run's paper health in a word. **Run** describes the
same state in a sentence, read from the same records by the same rule.
**Next check** is the scheduler's next tick. A market read from local files
has no scheduled check. **Deployments** shows each spot run's last check.

## Event runs

**Last check** is when the run was last checked. **Next check (estimate)**
places each run in the scheduler's rotation. Each tick checks up to two
event runs, least recently checked first. A paused or stopped run that still
holds a position or a reservation keeps its place. Busy runs, new checks and
a sleeping computer can change the order. The estimate does not know about
the optional observation worker. See
[Read the timing estimate](prediction-markets.md#read-the-timing-estimate).

## When no time is shown

Krellbot never makes up a time. No next check is shown when automatic
checks are off or cannot be read, when event feeds are offline, or for a
paused or stopped run with nothing held. A check dated after the
workstation's clock reads **Clock error**. Damaged run records read as
unknown, never as no runs.

## The freeze

The freeze panel and the banner show the freeze. When a push sees the
freeze change, they read it again at once.

## Connection

The page keeps one stream open. The server checks the session before every
push. The stream ends soon after the session ends or the workstation stops.
Each stream ends after about ten minutes and the browser opens a new one.
At most four can be open at once.

While the browser reconnects, the last reading stays, with its time. After
20 seconds without a push, or when the stream closes, the reading is hidden.
Choose **Read once** for a dated reading or **Retry updates** to reconnect.
Only a lost connection is announced to screen readers.
