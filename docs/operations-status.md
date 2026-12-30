# Operations status

**Operations** shows **Paper run health** and **Continuous capture**, each
in a panel of its own that updates while the page is open. Neither panel
says anything about the other.

## Paper run health

Open **Operations** and find **Paper run health**. While the page is open,
the workstation pushes the health of each paper run every two seconds.
**Read at** shows when Krellbot read the runs. That reading is shared for up
to ten seconds, and read again once a scheduled check has passed. The panel
reads local records only. It never starts a check or calls a market.

### Spot runs

**Health** names the run's paper health in a word. **Run** describes the
same state in a sentence, read from the same records by the same rule.
**Next check** is the scheduler's next tick. A market read from local files
has no scheduled check. **Deployments** shows each spot run's last check.

### Event runs

**Last check** is when the run was last checked. **Next check (estimate)**
places each run in the scheduler's rotation. Each tick checks up to two
event runs, least recently checked first. A paused or stopped run that still
holds a position or a reservation keeps its place. Busy runs, new checks and
a sleeping computer can change the order. The estimate does not know about
the optional observation worker. See
[Read the timing estimate](prediction-markets.md#read-the-timing-estimate).

### When no time is shown

Krellbot never makes up a time. No next check is shown when automatic
checks are off or cannot be read, when event feeds are offline, or for a
paused or stopped run with nothing held. A check dated after the
workstation's clock reads **Clock error**. Damaged run records read as
unknown, never as no runs.

## The freeze

The freeze panel and the banner show the freeze. When a push sees the
freeze change, they read it again at once.

## Continuous capture

**Continuous capture**, below **Paper run health**, shows the last capture
pass: who ran it (the Markets page, the terminal worker, or a single
`--once` pass of it), when it ended, and the request limits and budgets it
ran with. For a pass that captured, it also shows what that pass checked,
captured, recorded as gaps and left due, and any venue paused after provider
failures. A pass of the terminal worker also shows its observation age. The
95% figure appears only when every open watched market had an age.

Only a pass writes this record, and reading it changes nothing. It says
**Last seen**, never that capture runs. When no later pass is seen within
30 seconds of the last one, it shows only who ran that pass and when. A
missing, damaged or unreadable record, or one dated after this computer's
clock, reads as unknown. With no current reading the panel says only that.
A reading whose paper part cannot be read still shows its capture part. The
record says nothing about the automatic paper checks, and they say nothing
about capture. See [ADR 0627](adr/0627-last-capture-pass-in-operations.md).

## Connection

The page keeps one stream open. The server checks the session before every
push. The stream ends soon after the session ends or the workstation stops.
Each stream ends after about ten minutes and the browser opens a new one.
At most four can be open at once.

While the browser reconnects, the last reading stays, with its time. After
20 seconds without a push, or when the stream closes, the reading is hidden
and **Continuous capture** says there is no current reading.
Choose **Read once** for a dated reading or **Retry updates** to reconnect.
Only a lost connection is announced to screen readers.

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
  choose the displayed market and **Record due books**. Open that market’s
  **Maker account**, choose **Read account**, then **Step on the newest book**.
  A book recording alone cannot fill a quote.

Closing still requires manual checks until every position has been reduced.
Completed accounts appear in a count. A clock warning or unavailable account
needs verification. Healthy accounts remain visible when another ledger cannot
be read. Opening a tool changes the view without submitting data or orders.

## Rejected catalogue updates

When Packs rejects a store update during verification, the Operations journal
records whether the last verified list was available. It leaves the saved
catalogue unchanged and keeps the rejected reply out of the journal. A store
outage alone does not produce a rejection entry. If the journal cannot be
written, Packs still shows the rejection.
