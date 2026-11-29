# Scheduling the tick

`krellbot tick` is a one-shot that runs every hour on the minute. The
schedule itself is owned by the operating system: macOS launchd, Linux
systemd user timers, or the Windows task scheduler. `krellbot service` and
`krellbot doctor` install and inspect the schedule without ever talking to
a live venue.

The renderers in `krellbot.service.render` are pure functions that take the
absolute path of the `krellbot` executable and the home directory. They do
not read `Path.home()` and they do not write files. Callers decide where to
write; the test suite writes only under an injected root.

## Headless / always-on runner

On an always-on or headless host, the documented runner entry is the
existing OS scheduler unit — not a new CLI product surface. Install it
with `krellbot service install` (or enable it from the workstation
Operations scheduler panel). The unit fires `krellbot tick` on the hourly
cadence; the stable package entry the install path proves importable is
`krellbot.service.runner`.

A container has no OS scheduler. There, a second container runs the
[container scheduler](#container-scheduler) instead. The cloud lane
([cloud.md](cloud.md)) sets it up for you.

Operator actions (arm, status, kill-switch, live confirmation) stay in the
web workstation. Keep the workstation on loopback; for private access from
your Tailscale devices, use the Tailscale Serve + `--tailscale-origin` /
`--tailscale-user` flow documented in [cli.md](cli.md) — never expose the
backend directly or use Funnel.

A Tailscale session is **read-only by default**. It can see status, receipts,
alerts and settings, but every change is refused with `remote_read_only`:
arming and disarming, the kill switch, pausing and resuming entries, live
grants, key changes, pack installs, research jobs and settings writes. The
scope is stored in the data folder (`remote_access.json`). A missing or
unreadable record counts as read-only.

To let Tailscale sessions act, start the workstation **without** the Tailscale
flags, open Settings → This computer on this computer, and choose
'Allow full control from Tailscale'. Change it back the same way. A Tailscale
session can never change the scope, even under full control, and there is no
command-line flag for it. A running Tailscale workstation picks up the change
on its next request.

## The heartbeat check

The tick delivers opted-in alert notifications after it runs, so a tick
that never runs reports nothing. A second scheduler entry,
`krellbot service heartbeat`, runs every 15 minutes from its own units,
independently of the tick. It is plumbing for the scheduler, not a command
to run by hand.

Each check reads only scheduler and journal state: the scheduler's
`last_error`, the armed venues and the journal. It sends `scheduler_stale`
(an armed venue's last tick is two hours old or more) and `tick_failure`
(a scheduler install or enable error) to the desktop and email channels
you opted in to. It shares the workstation's and the tick's record of what
was sent, and their lock, so each alert occurrence is still sent once. It
never fetches candles, builds a venue, reads keys or ticks. With every
channel off it does nothing. A failing notifier is recorded in the
Operations Notifications panel and never stops the check.

The heartbeat runs on the same computer as the tick, so it
**cannot report a powered-off computer**: while the computer is off or
asleep, neither runs. It also stays quiet about ticks missed while the
computer was off. On wake the scheduler runs the missed tick, so neither
the first check nor the first after a gap of more than 45 minutes sends
`scheduler_stale`. If the tick still does not run, the next check reports
it.

Installing from the workstation (the Operations Scheduler panel) writes and
enables both the tick and the heartbeat units. `krellbot service install`
writes only the tick unit. `krellbot service uninstall` removes both.

## Container scheduler

A container has no launchd, systemd or task scheduler, so nothing would tick
a paper run. The cloud lane runs a second container from the workstation
image, on the same `/data` home, with this command:

```
krellbot service run --container
```

Like the units, it is a scheduler entry, not a command to run by hand. It
keeps the units' cadence:

- `krellbot tick` every hour at :01 UTC. On start it catches up once when
  the last tick is over an hour old, as the tick timer's `Persistent=true`
  does. A slot missed while a tick ran long is skipped, not queued.
- `krellbot service heartbeat` at :00, :15, :30 and :45. A check missed
  while the loop was down is not caught up.

Both run in the loop's own process, through the same entry the units run,
so a tick takes its venue's tick lock: two loops, or a loop and a manual
tick, never tick a venue at once. A failed tick or check is logged by
exception type only, and the loop goes on. Only `--venue NAME` and
`--offline-candles CSV` may follow a `--`, and they go to every tick;
anything else exits 2. On SIGTERM (`docker stop`) the running tick finishes,
then the loop exits 0. The compose files give it a 60-second stop grace
period for that.

The loop writes `<home>/service/scheduler_heartbeat.json`
(`/data/service/scheduler_heartbeat.json` in the container) when it starts
and after every tick and check. It holds `kind` (`container`),
`updated_at`, `last_tick` and `last_heartbeat`, in unix seconds. The loop
opens no listener and adds no route; everything below is a plain read of
that file. Under two hours old, the file is **fresh**; older, it is
**stale**. A missing, unreadable or foreign file counts as no file.

- **Paper health** (`GET /api/v1/paper/health`). A fresh file reports the
  scheduler as installed and enabled. A stale one reports it as installed
  but not enabled, so while a paper run is armed, Run → Paper status says
  "Automatic checks need attention." If OS units are installed, they decide
  instead of a stale file, so a restored cloud backup never hides a laptop's
  unit. With no file, the OS units decide, as before.
- **Operations → Scheduler** (`GET /api/v1/scheduler`) and the diagnostic
  report follow the same rules and add `kind: "container"`. The panel reads
  "Container scheduler: running · last tick 9:01 PM · next check 10:01 PM"
  (or "no tick yet"). When the file is stale, it reads "Container scheduler:
  no tick for 3 hours" and "Restart the scheduler container." It shows no
  Install or Enable button for this scheduler.
- **`krellbot doctor`**. `service_installed` is true while the file is
  there, and the text line reads `service installed: yes (container
  scheduler, last seen 120s ago)`. A stale file adds the warning `container
  scheduler last seen 9000s ago (stale)`, unless the OS unit is installed.
  The JSON keys don't change.

## Renderers

Three platforms, one body shape:

- **macOS** — a launchd plist at
  `<home>/Library/LaunchAgents/dev.krellbot.tick.plist`. The label is
  `dev.krellbot.tick`. `StartCalendarInterval` has only `Minute = 1`; there
  is no `Hour` key so the host fires every hour on the minute. The
  `ProgramArguments` array is exactly `[executable, "tick"]`. `RunAtLoad`
  is false; the logs land at `<home>/logs/tick.out.log` and
  `<home>/logs/tick.err.log`.
- **Linux** — a pair of user units, `krellbot-tick.timer` and
  `krellbot-tick.service`, under `<home>/.config/systemd/user/`. The timer
  fires on `OnCalendar=*-*-* *:01:00` with `Persistent=true` so a missed
  tick on a sleeping laptop still runs when it wakes. The service has no
  `User=` line because user units run as the caller.
- **Windows** — a task XML with
  `<StartWhenAvailable>true</StartWhenAvailable>` and a `CalendarTrigger`
  that repeats every hour (`PT1H`) from minute 1. The Task XML schema has
  no per-task environment-variable element, so the `Exec` block runs through
  `cmd.exe` to set `KRELLBOT_HOME` for exactly the child tick:

  ```
  <Command>%SystemRoot%\System32\cmd.exe</Command>
  <Arguments>/d /c set "KRELLBOT_HOME=<home>" &amp;&amp; "<executable>" tick</Arguments>
  <WorkingDirectory><home></WorkingDirectory>
  ```

  A `<WorkingDirectory>` is set to the home so relative paths resolve
  there too. All three platforms now set `KRELLBOT_HOME` in their unit so
  the tick writes to the same home the logs use.

The heartbeat units sit beside them and run `<executable> service heartbeat`
with the same `KRELLBOT_HOME`; the tick units are unchanged:

- **macOS** — `dev.krellbot.heartbeat.plist` with `StartInterval = 900`,
  logging to `<home>/logs/heartbeat.out.log` and `heartbeat.err.log`.
- **Linux** — `krellbot-heartbeat.timer` and `krellbot-heartbeat.service`.
  The timer fires on `OnCalendar=*-*-* *:00/15:00` with `Persistent=false`,
  so a check missed during sleep is skipped rather than run on wake.
- **Windows** — `krellbot-heartbeat.xml`, task `\krellbot\heartbeat`, a
  `CalendarTrigger` repeating every 15 minutes (`PT15M`) with
  `<StartWhenAvailable>false</StartWhenAvailable>`.

## Installing

```
krellbot service install --dry-run
```

Prints the unit body for the current platform and writes nothing. Use this
to inspect what will land on disk before committing.

```
krellbot service install
```

Writes the unit under your real home: `~/Library/LaunchAgents` on macOS,
`~/.config/systemd/user` on Linux, `~/Tasks` on Windows. `--root PATH`
writes there instead, which is how tests avoid touching the real home.
`--dry-run` still writes nothing.

```
krellbot service uninstall
```

Deletes only the unit files `install` wrote: the plist, both Linux units,
or the Windows task XML. It also deletes the heartbeat units the
workstation install wrote. Files outside the named set are never touched.

## Scheduler install vs. release install

There are two installs in this release and they do different things:

- **Release install** (the site installer / frozen one-dir binary) places
  the launcher at `~/.local/bin/krellbot` (POSIX) or
  `%LOCALAPPDATA%\Krellbot\bin\krellbot.cmd` (Windows), and stages the
  binary under `~/.local/share/krellbot/versions/<ver>/` or
  `%LOCALAPPDATA%\Krellbot\versions\<ver>\`. The data home stays at
  `$KRELLBOT_HOME` (default `~/.krellbot`).
- **`krellbot service install`** writes only the OS scheduler unit. It
  does not move the launcher, change `$KRELLBOT_HOME`, or download
  anything. Run it after the release install and only when you want the
  hourly tick.

`krellbot doctor --json` reports `service_installed` (the scheduler unit,
or the container scheduler) and `install_ready` (whether the local UI can
run). A fresh release install is `install_ready=True` even before
`krellbot service install` has been run — the scheduler is part of
the live arm step, not the install.

## Inspecting health: `krellbot doctor`

`krellbot doctor` runs every health check with no network unless a clock
source is injected. By default the CLI injects the public Kraken Time
endpoint (`https://api.kraken.com/0/public/Time`, reading `result.unixtime`)
so skew is checked against a real wall clock; tests pass a fake source and
prove zero socket calls.

```sh
krellbot doctor           # text, exit 0 when ok
krellbot doctor --json    # machine-readable, same keys, same exit code
```

The checks, each a row in text and a field in JSON:

| Field | Meaning |
| --- | --- |
| `home_mode_ok` | True if `KRELLBOT_HOME` is `0o700` on POSIX. `null` on Windows (skipped, not failed). |
| `keychain_backend` | The OS keychain backend name. A `null`, `fail`, or `fake` backend is a warning. |
| `keys` | Per venue: present or absent. With an injected permission probe, also `trade` and `withdraw`. Without a probe those keys are omitted — the key's permissions are unknown. |
| `service_installed` | True if the unit file exists for this platform under the write root, or a [container scheduler](#container-scheduler)'s heartbeat file is present. A heartbeat file two hours old or more still counts, and adds a warning unless the unit file exists. |
| `last_tick_age_s` | Seconds since the last `kind=tick` journal record. `null` if no record. |
| `last_tick_stale` | True when `last_tick_age_s` is missing or `>= 2 * 3600`. |
| `clock_skew_s` | `now - unixtime` from the injected source. `null` if no source. |
| `clock_warn` | A warning string when `abs(skew) > 5`. `"clock not checked"` when no source. |
| `license_status` | Status from `catalog/license-cache.json`, or `missing`. |
| `armed` | Per armed pack: `venue`, `pair`, `cap`, `ok`, `warning`. Unknown pair warns `minimums not loaded`. |
| `warnings` | Aggregated human-readable warnings. `ok` is `true` iff this list is empty. |
| `install_ready` | **New.** `True` iff `home_mode_ok is not False` AND the keychain backend is a real persistent one AND a `127.0.0.1:0` bind probe succeeds. Does not require keys, a tick, or the scheduler unit. |
| `trading_ready` | **New.** `True` only when `install_ready` is `True`, the journal has a tick in the last 2 hours, and at least one stored key had its permissions probed with `trade=True` AND `withdraw=False`. Unknown permissions are fail-closed: a present key with no probe does **not** satisfy this gate. |

JSON keys are stable. `ok` is true only when `warnings` is empty. Exit
code is 0 when `ok`, 1 otherwise. The `install_ready` / `trading_ready`
booleans live beside `ok`; they do not change `ok` and they do not
suppress the existing warnings.

### When does `install_ready` go true?

Right after the release install, on a host that:

- has its data home mode at `0o700` (POSIX) or skips the check
  (Windows),
- has a real persistent keychain backend (macOS Keychain, Windows
  Credential Manager, Linux Secret Service — not null/fail/fake), and
- can bind a TCP socket to `127.0.0.1` on a free port.

It does **not** require a stored exchange key, a journal tick, or the
OS scheduler unit. A brand-new install with no packs and no keys is
still `install_ready=True`.

### When does `trading_ready` go true?

Only after all three:

- `install_ready` is `True`.
- `last_tick_stale` is `False` — a tick ran in the last two hours. This
  is the journal record left by `krellbot tick` when the scheduler
  fires it.
- At least one stored key has a permission probe that returned
  `can_trade=True` and `can_withdraw=False`. If no probe ran, the
  fields `trade` and `withdraw` are not present in the JSON, and
  `trading_ready` stays `False`.

`trading_ready` is the right thing to gate an automated live arm on.
The dashboard does not bypass it: live-arm POSTs return `403` before
any state change.

## What the doctor never does

- Opens a URL without an injected time source. The CLI is the only caller
  that injects one, and it points at the public Kraken endpoint.
- Invents exchange minimums. When a pack's pair is not in
  `paper.default_rules`, the warning is `minimums not loaded` — never a
  fabricated `0.0001`.
- Prints a secret. The output never references the API key, the API
  secret, or the license key.
- Touches any address other than `127.0.0.1`. The bind probe is
  strictly loopback; no venue, no catalog, no `krellbot.dev` is ever
  contacted during `krellbot doctor`.
