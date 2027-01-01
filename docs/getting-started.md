# Getting started

Krellbot is free and runs on your computer. It does not hold your money. The
public release is paper-only and places no live orders. Try a free crypto
strategy or test a forecast on Kalshi or Polymarket.
Neither path requires an exchange account or API key.

## Returning to a paper run

If Welcome appears after restarting, choose **Open saved paper runs** to
see your crypto paper runs that are still on, including ones with new buys
paused. Opening Run does not start another strategy or place an order. If
the shortcut is missing, choose **Let’s go**, then **Skip setup** and
**Run** to check what is saved before starting anything.

The shortcut does not appear for a run you stopped, even if it still holds
a position, or for a prediction-market paper run on its own. In Run, choose
**Advanced** and look under **Paper runs** for a stopped run. Prediction
runs are listed at the top of Run.

## Install

On Windows, use the [portable ZIP](#windows-x86-64-portable-zip).
On Linux or macOS, run the command for your system. [Install details](#install-details)
cover what the installer writes and how to remove it.

```sh
# Linux
curl -fsSL 'https://krellbot.dev/api/install?os=linux' | sh
# macOS
curl -fsSL 'https://krellbot.dev/api/install?os=mac' | sh
```

Then run `krellbot`. It starts the workstation on your computer only
(loopback) and opens it in your browser.

### Windows x86-64 portable ZIP

These steps assume a fresh machine. Leave hourly checks off for the trial.
If you've used Krellbot before, close the old workstation first. A new
extraction folder still shares the default data folder with older versions
and any scheduled tasks. For an isolated trial, run the following line in
the PowerShell window from step 4 **before** launching Krellbot. Repeat it
in each new PowerShell window you use for the trial. Your existing
strategies and history stay in the original folder.

```powershell
$env:KRELLBOT_HOME = Join-Path $env:USERPROFILE '.krellbot-beta-trial'
```

1. Download `krellbot-windows-x86_64.zip` from
   [Krellbot releases](https://github.com/d4rkpr10r-Labs/krellbot/releases).
   Open a regular PowerShell window in the download folder and run

   ```powershell
   (Get-FileHash -Algorithm SHA256 .\krellbot-windows-x86_64.zip).Hash
   ```

2. Compare the hash with the SHA-256 for that ZIP on the same release page.
   Stop if it differs or is missing. This beta is unsigned.
3. Right-click the ZIP, choose **Extract All** and select a new, empty
   folder. Keep `krellbot.exe` and the entire `_internal` folder together.
4. In File Explorer, open the extracted folder containing `krellbot.exe`.
   Type `powershell` in the address bar, press Enter and run

   ```powershell
   .\krellbot.exe workstation --open
   ```

Keep PowerShell open while using Krellbot. If the browser doesn't open,
copy the full `http://127.0.0.1` address and port from PowerShell into your
browser. Press Ctrl+C in PowerShell to stop. Repeat step 4 to reopen.

If Windows blocks the download or launch, stop. Keep your security settings
unchanged and save the exact error message for a [bug report](#report-a-bug).

## Your first run

On a fresh install, the first screen says **Try a pretend trading bot or
explore prediction markets**. Choose **Let’s go** to try a crypto strategy
with simulated money. **Browse markets** takes you
straight to [prediction markets](#try-a-prediction-market). It saves no
crypto strategy and starts no run. You can always choose **Workspace** to
start a crypto strategy later.

The **Crypto strategies** path takes five steps.

1. **Welcome.** Press **Let's go**. If you want Krell now, choose **Meet Krell
   (connect your AI)** instead. You can also do that later.
2. **Pick one free strategy to try.** Keep **Kraken · BTC/USD** selected
   and press **Try Dual moving average**.
3. **Start it with pretend money.** Review the 1,000 USD simulated balance
   and press **Start paper run**.
4. **Check the status.** An armed run means the setup was saved. Press
   **Looks good**.
5. **You're set.** Press **Open Krellbot** to reach your workspace.
   **Show me around** starts an optional tour.

You need no exchange account, key or license for any of this.

### See a simulated trade offline

Open **Run → Advanced**, expand **Synthetic paper rehearsal** and press
**Start rehearsal**. Watch **Simulated fills** for the sample strategy's
trades. The rehearsal uses synthetic prices and keeps its own balance.
It leaves your armed strategy untouched.

### Check your armed strategy

**Source demo.** Leave the hourly check off. To use public prices,
[check the demo once](cli.md#check-the-demo-once) in its separate data folder.

**Installed release.** For automatic checks, follow **Turn on the hourly
check** or open **More → Operations → Scheduler**. Choose **Install**, then
**Enable** if needed. Keep the computer awake and online so Krellbot can
read public prices.

In **Run → Advanced**, look for **Last successful check** under **Paper
status**. A check can succeed without making a trade.

## Before you start a paper run

Check the exchange, pair and interval. The wizard shows each side’s
estimated fee and price adjustment as percentages. Run and the strategy
explanation show basis points, where 100 basis points equal 1%. The
paper assumptions in pack evidence describe the current model for that
market. A historical result keeps the costs used in its own simulation.

Public candle support and automatic checks are separate. A scheduler
must be enabled for hourly checks. File-only markets require a local
candle file. A candle cannot establish how much would have filled.

On a binary contract, review the public sources and estimated taker
fees. The first possible automatic check depends on the scheduler.
Other runs can take the available slots. If the contract will close
first, use **Check market now** after starting the paper run. The
simulator can fill only against fresh depth observed after a decision.

## Run: Guided or Advanced

The **Run** tab has a **Guided** and an **Advanced** switch.

- **Guided** sets up a paper run one choice at a time:
  1. Pick a strategy.
  2. Pick a market and timeframe. Load price data if it is missing.
  3. Set the paper balance and limits.
  4. Review.

  Then **Arm on paper** starts the run. Guided shows how it is doing in plain
  words. With runs already going, Guided shows them instead of the setup steps.
- **Advanced** is the full panel: **Paper status**, controls for each run, and
  the history disclosures. Use it to pause new buys, stop a run, or read the
  details.

Guided uses the same paper engine as Advanced. Your choice is remembered.

## Try a prediction market

1. Choose **Browse markets** on first launch or **Prediction markets** in
   the workstation header. **More → Markets** also works. In older builds,
   use **Let’s go → Skip setup** to reach the workstation first.
2. For a first look without a market feed, choose **Try an offline replay →
   Compare example strategies**. Move the slider to see why only one
   strategy buys and how the final outcome affects its balance.
3. Choose **Kalshi** or **Polymarket**. Open a contract and read its
   resolution rules. Compare the YES and NO quotes, available size and
   time of the last update.
4. On an eligible open contract choose **Paper trade this market**. Start
   with **Probability edge**. Enter your probability of YES as a decimal,
   its source and timing. Set the paper balance, sizing and minimum edge.
   Choose **Validate pack** to review the rules. You can save the pack
   or try it on a recording before starting a run.
5. Choose **Start paper run**. In **Prediction paper runs**, choose **Check
   market now**. A later check with a fresh book can fill a pending order.
   Review fees and settlement here, or open **Run → Paper portfolio** for
   a combined view of crypto and prediction positions.

The [prediction markets walkthrough](prediction-markets.md) explains
how to set risk limits, enable local alerts and compare replays.

## Arm a paper strategy

1. Open **Run** and stay on **Guided**.
2. Choose a strategy, a market and a timeframe.
3. Set the paper balance and your limits, then review them.
4. Press **Arm on paper**.

In **Advanced**, the same step is the **Start paper run** button under
**Start your paper run**.

An armed run confirms the setup. A completed tick means the engine checked the
strategy. A strategy can complete a tick without making a trade. Armed paper
runs use simulated cash. Offline demo fixtures are described in
[paper trading](paper.md); their results are not market performance.

## What Paper status and Portfolio show

**Paper status** (Run, Advanced) shows one run at a time:

- the next action, the strategy and its market;
- your paper position and free cash;
- that run's own charts;
- **Pause new buys (doesn't sell)** and **Stop paper run**. A stopped run
  shows what it leaves behind.

Past paper fills are listed with side, quantity, price and fee. A stop fill
also shows its trigger price. A buy signal can appear without a fill.
Check the journal for a pause, a spending limit or a market minimum
that prevented the simulated buy.

**Portfolio history** (Run, Advanced, in a disclosure) shows the journal and
paper fills across your runs. **Equity** and **Deployments** stay empty until
a run has a known starting balance. Everything here comes from paper
simulation. It is not market performance.

## Connect Krell

Krell is the guide in the workstation. Your AI model is her brain. It is
optional, and Krellbot works without it.

1. Open the **Krell** tab and start the connect wizard. You can also find it
   under **Settings → AI model**.
2. **Give Krell a brain.** Read the note, then press **Next** or **Skip**.
3. **Choose your AI.** Pick a provider, then add your API key or sign in.
   OpenRouter and ChatGPT offer a sign-in.
4. **Choose a model.** Recommended models come first. You can search the rest.
5. **Test the connection**, then press **Finish**.

Your key or sign-in is stored in your operating system's keychain. Krellbot
never shows a key again and krellbot.dev never receives it. On a machine
without a persistent keychain, Krellbot shows a warning and stores nothing.

Krell works on paper only. She asks you to confirm changes before they run.
She cannot go live, read your exchange keys or place real orders. Read every
action she takes under **Operations → Agent activity**. Set limits under
**Settings → Agents & limits**.

To use Krellbot from Claude Desktop, Claude Code, Cursor or VS Code instead,
see [MCP](mcp.md). The client runs `krellbot mcp`.

## Exchange keys (optional)

You do not need an exchange key for paper. If you add one, **Settings →
Exchange keys** stores it in your operating system's keychain. Create it with
trade permission on and withdraw permission off. Live trading stays blocked in
this release, so a key does not let Krellbot place a live order.
[Live trading](live-trading.md) explains how live works in the builds that
allow it, on Kraken and Coinbase.

## Always-on and cloud

To keep paper runs ticking on a machine that stays on, see
[Headless / always-on runner](cli.md#headless--always-on-runner-scheduler-plumbing)
and [private access with Tailscale](cli.md#private-access-from-your-tailscale-devices).
Run Krellbot in a container or on DigitalOcean, paper only and with no exchange keys:
[docs/cloud.md](cloud.md).

## Where to get help

- Docs: [krellbot.dev/docs](https://krellbot.dev/docs/).
- What this release can't do yet: [known limitations](known-limitations.md).
- Check your install: **Settings → This computer** shows a diagnostic report.
  In a terminal, `krellbot doctor` prints the same checks, and
  `krellbot status` lists your armed paper runs.
- Build details and signing: **Settings → About**, or [evidence](evidence.md).
- Terminal commands: [CLI commands](cli.md).
- Security: [SECURITY.md](../SECURITY.md).

### If a pack file cannot be read

Krellbot skips unreadable pack files in Packs. **More → Operations → Alerts**
shows **Pack file skipped** with the file's path inside your workstation home.
Replace the damaged file with a known good copy. Other readable runs keep
checking. If an affected run cannot read its rules or a saved copy, it cannot
evaluate new signals. An existing exchange stop stays in place.

### If a journal line cannot be read

Run, Operations, and paper fills export still show readable records.
**More → Operations → Alerts** names the damaged journal file and the first
unreadable line. Krellbot holds new buys while the journal cannot establish
what each run owns. Protective stops already resting at the venue stay in place.

### If a saved run cannot be read

**More → Operations → Alerts** shows **Run record unreadable** with the
saved run name when Krellbot can recover it. Other readable runs keep
checking. A stop already resting at the venue stays in place.

### Report a bug

1. Open **Settings → This computer** and find **Diagnostic report**. Press
   **Prepare report**.
2. Under **What happened?**, write the steps that led to the problem.
3. Read the preview. Krellbot fills in your build, your operating system, the
   scheduler's status and your recent paper checks, with no keys and no
   balances. What you wrote under **What happened?** goes in word for word.
4. Press **Download report**. It saves `krellbot-diagnostic-report.json`.
5. Open a new issue on
   [GitHub Issues](https://github.com/d4rkpr10r-Labs/krellbot/issues) and
   attach that file. Say what you expected and what happened instead.

If the problem involves alerts, orders or runs, the report also offers an
**Operations section**. It downloads as a separate file, which you can attach
too. It lists your alerts, any unresolved orders, and each paper run's
exchange, pair and strategy, with no keys and no balances. If the workstation
won't open at all, run `krellbot doctor` in a terminal and paste what it
prints into the issue.

A GitHub issue is public. Before you attach anything, read both downloaded
files and what you wrote, and take out anything you don't want to share.
Never put an exchange key, an AI key, a license key or an exchange account id
in an issue.

### Where to talk

There is no forum or chat for Krellbot yet. One is planned. Until then, open a
[GitHub issue](https://github.com/d4rkpr10r-Labs/krellbot/issues) for a bug
or an idea.

### Roadmap

- Where Krellbot is heading: [product direction](product-direction.md).
- The plan to 1.0, step by step: [the 1.0 plan](milestones/M46.md).
- Every plan, earlier and later: [docs/milestones](milestones/).

## Install details

The Windows portable ZIP runs from its extracted folder. It uses the default
data home below and adds no launcher to `PATH`. For terminal commands in
this guide, use `.\krellbot.exe` in that folder in place of `krellbot`.

The site installer downloads a per-user, one-directory frozen release,
verifies its SHA-256 digest before staging anything, and writes the
launcher next to your shell's `PATH`.

Running `krellbot` with no arguments starts the workstation on loopback
and opens it in your default browser. `krellbot ui --open` and
`krellbot workstation --open` do the same.

Credential-source precedence when the engine later loads a key is a complete
`KRELLBOT_<VEN>_KEY` and `KRELLBOT_<VEN>_SECRET` environment pair, then
the keyring, then an explicitly configured `KRELLBOT_<VEN>_KEYFILE` if no
keyring pair exists. A partial environment pair is an error.

### What gets written

These paths apply to the site installer.

| What | POSIX | Windows |
| --- | --- | --- |
| Launcher | `~/.local/bin/krellbot` | `%LOCALAPPDATA%\Krellbot\bin\krellbot.cmd` |
| Frozen binary | `~/.local/share/krellbot/versions/<ver>/krellbot` | `%LOCALAPPDATA%\Krellbot\versions\<ver>\krellbot.exe` |
| Data home (default `$KRELLBOT_HOME`) | `~/.krellbot/` | `%USERPROFILE%\.krellbot\` |

The installer does not touch the data home. Paper state, journal, and
receipts survive install, update, and uninstall. Exchange keys connected
through the workstation remain in your operating system's keychain.

### Upgrades

Installing a newer build over an older one keeps the data home. The
installers in the release archive (`install-krellbot.sh` and
`Install-Krellbot.cmd`) write only the install folder
(`~/.local/share/Krellbot` on Linux, `%LOCALAPPDATA%\Krellbot` on Windows)
and never write or delete anything in `$KRELLBOT_HOME`:

- Your armed runs (paper, live and prediction), the journal, the outbox of
  live orders, the licence and the live grants carry over unchanged.
- The hourly scheduler entry names the `krellbot` in the install folder,
  so the next tick runs the new build.
- The build you replaced stays beside it in `Krellbot.old` until the next
  install.

The site installer at the top of this page works differently: it keeps each
build in its own `versions/<ver>/` folder. Whether its hourly entry moves to
the new build after an upgrade has not been verified yet.

To roll back, install the previous archive again. When the home holds only
paper and prediction state, the previous build reads it as it is, with one
exception below, and writes to it as it is: the order indexes a newer
build adds to `ops.sqlite` use SQLite's JSON functions, and every write
there keeps them up. Such writes were verified with SQLite 3.45.1, 3.46.1
and 3.53.1; a runtime without the JSON functions is untested and may fail
to write. Keep a backup of the home before upgrading. A home with live
state follows [Downgrades](#downgrades).

If you saved **Settings → Agents & limits** in the newer build and roll back
to v0.9.9, v0.9.9 keeps the file but cannot read its format. Releases before
v0.9.9 have not been checked.

- In v0.9.9, status and disarm still work, but a new paper arm is refused
  with "user policy file is invalid; fail closed", and Settings will not save
  limits.
- Installing the newer build again, without resetting anything, reads the
  file as you saved it: your limits are kept and paper arming works. This is
  the tested path.
- To arm in v0.9.9 instead, open **Settings → Agents & limits** and press
  **Reset to default limits**. This rewrites the file with v0.9.9's default
  limits (three agent arms at once, for example), so your own limits are
  gone and you set them again there. After the reset, v0.9.9 arms on paper,
  and the newer build, if you install it again, reads the reset file. This
  was checked by hand on a copy of a home; the upgrade test does not cover it.

### Downgrades

A downgrade never strands a live position. Once the data home holds live
trading state (a live arm, an open live position, a resting live stop or an
unresolved live order), it names the oldest build that can manage that
state in `live-state-marker.json`:

- The installers in the release archive (`install-krellbot.sh` and
  `Install-Krellbot.cmd`) read that file and refuse to put an older build,
  or one that cannot trade live, over the home. They never write it.
- An older or paper-only build that is started anyway opens those venues
  read-only. It does not tick, arm, reconcile, cancel or re-place a live
  order there, and it does not rewrite their records. It says which build
  to reinstall, and the stop resting at the exchange stays there. Paper and
  prediction runs carry on.

Builds before `0.10.0` lack this guard, so downgrading below `0.10.0` is
unsupported.

### Code-signing / notarization status

The downloaded artifact is verified against an HTTPS-pinned SHA-256
manifest **before** extraction. This cut remains an **unsigned
prerelease** until a secrets-gated signed release is published:

- macOS Gatekeeper may show a first-run warning.
- Windows SmartScreen may show a first-run warning.
- Linux stays checksum-pinned (no platform code-signature product).

Operator signing secrets, Gatekeeper / SmartScreen expectations, and
Linux policy: [docs/signing.md](signing.md).

### PATH check

If the site installer's launcher is not on your `PATH`:

- POSIX: add `~/.local/bin` to your shell's `PATH`. The installer's
  README prints the exact line for `bash`, `zsh`, and `fish`.
- Windows: add `%LOCALAPPDATA%\Krellbot\bin` to your user PATH
  (`Settings → System → About → Advanced system settings →
  Environment Variables`).

### Uninstall

There is no top-level engine CLI product command named
`krellbot uninstall`. Two separate removals exist (same honesty as
[docs/cli.md](cli.md#uninstall)):

**Release install** (site installer / managed launcher and staged
version directory): use the **installer's** uninstall flow. That flow
removes only the managed launcher and the staged version directory for
the version you ran with. `$KRELLBOT_HOME` (paper state, journal,
receipts) is **retained** by default. To delete the data home too,
pass `--purge-data` to the uninstall flow inside the installer.

**Scheduler unit** (hourly tick only — not the release install):

```sh
krellbot service uninstall
```

Running `krellbot uninstall` on the engine CLI prints this pointer and
exits nonzero; it does not remove files. Details:
[docs/cli.md](cli.md#uninstall) and [docs/service.md](service.md).

## Is the install ready?

```sh
krellbot doctor --json
```

`install_ready` is `True` when the runtime can serve the local UI:
home permissions are `0o700`, the keychain backend is a real persistent
one, and a loopback bind probe succeeds. It does not require keys, a
tick, or the scheduler unit.

`trading_ready` is the stricter gate: it also needs a fresh tick in
the journal and at least one stored key whose permissions were probed
with `trade=True` AND `withdraw=False`. Unknown permissions are
fail-closed; a present key with no probe never satisfies
`trading_ready`.

A fresh install is `install_ready=True` and `trading_ready=False`
until you add a key and the scheduler runs a tick. See
[docs/service.md](service.md) for the full field list.

## What a pack is

A pack is a JSON file. The format is open. You can write your own and put it in `~/.krellbot/packs/`. The client reads the file. It does not run code inside it.

If Packs says Krellbot couldn’t verify the new pack list, it discarded that
update. You may still see a previously verified list with its saved date.
If no saved list is available, try again later. Installed packs keep working.

The maintained pack catalogue costs **$39 a month**. To activate it, open
**Settings → Trust & billing → Redeem activation key**, enter the key from
your subscription, and choose **Redeem**. You can use your own packs,
free starters and community packs without a subscription.

Use Stripe’s billing portal to manage payments or cancel. Cancellation keeps
access through the paid period. The initial subscription purchase has a
14-day refund window. Stripe processes refunds, and a full refund revokes
the associated entitlement. Your statutory consumer rights still apply.

To share an unpaid community pack (separate from paid catalogue SKUs), see
the authoring checklist in
[community.md](community.md#authoring-checklist).

## What a window is

A window is the dates the chart covers. A return without those dates is not a result you can read.

## What a drawdown is

A drawdown is how far the result fell from a high point before it recovered. A high return with a large drawdown is still a large drawdown.
