# Krellbot

Krellbot is a free, open-source workstation for testing spot crypto strategies and binary prediction markets on your computer. The public release is paper-only. Both paths use simulated capital and need no exchange account or API key.

- **[Crypto strategies](docs/getting-started.md#your-first-run)** — Start with a free strategy, replay candles to inspect its decisions, or arm it with a paper balance.
- **[Prediction markets](docs/prediction-markets.md)** — Compare Kalshi and Polymarket contracts, build a strategy from a starter and replay it against recorded order books. Follow simulated fills, fees and settlement in a paper run.

Site: https://krellbot.dev
Docs: https://krellbot.dev/docs/
Getting started: [docs/getting-started.md](docs/getting-started.md)
Changelog: [CHANGELOG.md](CHANGELOG.md)
Security: [SECURITY.md](SECURITY.md)
Contributing: [CONTRIBUTING.md](CONTRIBUTING.md)
Code of conduct: [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)

## Install

To try the code in this repository, [build and start the workstation](docs/cli.md#build-from-source),
then follow [your first run](docs/getting-started.md#your-first-run). The site
installers below download the published build, which may differ from this checkout.

The [installation guide](https://krellbot.dev/docs/install) lists the supported processors for each operating system. Minimal Linux images need CA certificates,
curl and unzip first.

```sh
# Linux
curl -fsSL 'https://krellbot.dev/api/install?os=linux' | sh

# macOS
curl -fsSL 'https://krellbot.dev/api/install?os=mac' | sh
```

### Windows x86-64 portable ZIP

These steps assume a fresh machine. If you previously installed Krellbot,
use the separate trial data folder in the quickstart. Leave hourly checks off.

Follow the [Windows quickstart](docs/getting-started.md#windows-x86-64-portable-zip)
to verify the download and extract the entire ZIP to a new, empty folder.
Open a regular PowerShell window in the folder containing `krellbot.exe`
and `_internal`, then run

```powershell
.\krellbot.exe workstation --open
```

Keep PowerShell open. If the browser doesn't open, use the printed
`http://127.0.0.1` address including its port. If Windows blocks the app,
stop and leave your security settings unchanged.

### Site installer

The site installer downloads a per-user, one-directory frozen release
(artifact + SHA-256 manifest pinned by the site), verifies the digest
**before** staging anything, drops the binary under
`~/.local/share/krellbot/versions/<version>/` (POSIX) or
`%LOCALAPPDATA%\Krellbot\versions\<version>\` (Windows), and creates a
`krellbot` launcher at `~/.local/bin/krellbot` (POSIX) or
`%LOCALAPPDATA%\Krellbot\bin\krellbot.cmd` (Windows). Running `krellbot`
with no arguments (or `krellbot ui --open` / `krellbot workstation --open`)
starts the workstation on loopback and opens it in your default browser.
Then [arm your first paper strategy](#arm-your-first-paper-strategy) or [try an event contract](#try-an-event-contract).

**Signing status (this release):** HTTPS-pinned SHA-256 before extract.
Published cuts stay an **unsigned prerelease** until owner signing
secrets are wired and a signed tag is cut. Gatekeeper / SmartScreen may
warn on unsigned builds. Secrets-gated Developer ID + notarization
(macOS) and Authenticode (Windows), plus the Linux checksum policy:
[docs/signing.md](docs/signing.md). Install evidence (digest, signing
posture, reproduce a starter pack): [docs/evidence.md](docs/evidence.md);
same contract in the workstation under **Home → Advanced → About this
build**.

## Update policy

For the portable Windows ZIP, repeat the quickstart in a new folder.
For a site install, re-run the same install command. Each release is staged under
`~/.local/share/krellbot/versions/<version>/` (or the Windows
equivalent) and the launcher swaps only after a smoke check. The prior
launcher is kept at `~/.local/bin/krellbot.prior` until the new one
passes; rollback is manual (rename). The data home
(`$KRELLBOT_HOME`, default `~/.krellbot`) is **never** touched by
install or update.

## Uninstall

Uninstall, PATH checks, Tailscale Serve setup and other operational
snippets live in [docs/cli.md](docs/cli.md). Uninstall removes only the
managed launcher and staged version directory; `$KRELLBOT_HOME` is
retained by default.

## Where things live

The table covers site installs. The portable Windows program stays in
the folder you extracted and uses the same default data home.

| What | POSIX | Windows |
| --- | --- | --- |
| Data home (`$KRELLBOT_HOME`, default) | `~/.krellbot/` | `%USERPROFILE%\.krellbot\` |
| Frozen binary | `~/.local/share/krellbot/versions/<ver>/krellbot` | `%LOCALAPPDATA%\Krellbot\versions\<ver>\krellbot.exe` |
| Launcher | `~/.local/bin/krellbot` | `%LOCALAPPDATA%\Krellbot\bin\krellbot.cmd` |
| Prior launcher (after update) | `~/.local/bin/krellbot.prior` | `%LOCALAPPDATA%\Krellbot\bin\krellbot.cmd.prior` |

`$KRELLBOT_HOME` is independent of the install path and stores paper
state, the journal, and receipts. The workstation uses the operating system’s keychain for exchange keys.

## Arm your first paper strategy

Once the workstation opens, follow the [first paper strategy walkthrough](https://krellbot.dev/docs/getting-started). It shows how to save and validate a free starter, arm it with simulated cash, and check its first candle. An armed row confirms the configuration. A completed tick tells you that the engine evaluated the strategy. A strategy can complete a tick without making a trade.

A research run is optional before arming. If you want an offline demonstration,
[paper trading](docs/paper.md) documents the public repository pack/candle
fixtures; demonstration fixture results are not market performance.

## Try an event contract

Choose **Browse markets** on the welcome screen or **Prediction markets** in the header. Start with **Try an offline replay** to see how two price limits change the outcome of a synthetic rain forecast. Then select a provider and contract, read the resolution rules and choose **Paper trade this market** on an eligible contract. The [prediction markets walkthrough](docs/prediction-markets.md) covers strategy packs, risk limits and local alerts. Open **Run → Paper portfolio** to review crypto and contract positions together.

## Private access from your Tailscale devices

For an always-on workstation, keep the backend on loopback and let
[Tailscale Serve](https://tailscale.com/kb/1312/serve) provide tailnet-only
HTTPS. The exact launcher flags and Serve command are in
[docs/cli.md](docs/cli.md#private-access-from-your-tailscale-devices).

## Run it on a server

To keep paper strategies running around the clock on your own server, such as a DigitalOcean droplet, see [docs/cloud.md](docs/cloud.md). It stays paper only and opens no public port. You reach it over Tailscale or an SSH tunnel.

## Advanced and diagnostic commands

Use the terminal to install and launch the workstation. Once it opens, you can configure and arm a paper strategy in the browser. See [CLI commands](docs/cli.md) for diagnostics and scheduled ticks.

## Live and the UI gate

The workstation listens on loopback. The public build blocks live orders, including cancellations and edits. An environment variable, stored key or authorization file cannot turn them on. See [live trading](docs/live.md) for the policy and [paper trading](https://krellbot.dev/docs/paper) to run a simulation.

## Working on the engine

Building from source is for engine and UI development, separate from the
installed release. See [Build from source](docs/cli.md#build-from-source).

To propose a change, read [CONTRIBUTING.md](CONTRIBUTING.md): how to run the
checks, how tests are named, the risk paths, and how a change is reviewed.
Everyone who takes part follows the [code of conduct](CODE_OF_CONDUCT.md).
