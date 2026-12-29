# Security

Trust boundaries (loopback UI, OS keychain, paper vs live, opt-in
telemetry, no exchange keys to krellbot.dev) are summarized in
[docs/threat-model.md](docs/threat-model.md). The hosts Krellbot can
contact, and when, are listed in
[docs/telemetry.md](docs/telemetry.md#every-host-krellbot-contacts).

The client is open so you can read what it does before you run it.

- Krellbot puts an exchange key only in requests it builds to that
  exchange's own API, never in a request to krellbot.dev or an AI
  provider, and it never sends the secret. If the exchange answered one of
  those requests with a redirect, the key and that request's signature
  could go to the host the redirect names: see
  [Where a key is sent](#where-a-key-is-sent). krellbot.dev receives a
  license key if you add packs. It does not receive the exchange key.
- This repository does not contain the paid packs.
- Paper fills are kept on this machine, inside
  `$KRELLBOT_HOME/run/paper-<venue>.json`. No exchange sees a paper fill.
  Only if you turn telemetry on does krellbot.dev receive records of paper
  fills, each with a size bucket instead of the quantity and no balance.
- Telemetry is off until you turn it on: `krellbot telemetry enable`
  waits for `y`, and the workstation's opt-in switch writes the same flag.
  See [docs/telemetry.md](docs/telemetry.md).
- This release is paper-only. It sends no live order, whatever key, grant
  or setting you have. See [Live trading in this release](#live-trading-in-this-release).

## Reporting a security problem

Do not open a public issue for a security problem, such as a way an
exchange key could leak, a way past the live gate, or a way into the local
API from another site or another computer. Report it privately through
GitHub's private vulnerability reporting: open this repository's
**Security** tab and choose **Report a vulnerability**. The report is not
public while it is dealt with.

Never put an exchange key or secret, a license key or an account id in a
report, an issue, a log or a screenshot.

## Exchange keys

### Where a key is read from

When Krellbot needs an exchange key (the live arm, the live preflight, each
live tick, the close of a live position, `krellbot keys check`, and
`krellbot doctor`, which only checks that a key is there), it looks in this
order and stops at the first place that has one:

1. The environment variables `KRELLBOT_<EXCHANGE>_KEY` and
   `KRELLBOT_<EXCHANGE>_SECRET`, for example `KRELLBOT_KRAKEN_KEY`. If both
   are set, that pair is used and the keychain is not read. If only one is
   set, the read fails.
2. The OS keychain: service `krellbot:<exchange>`, entries `key` and
   `secret`. If only one of the two is there, the read fails. If the
   keychain cannot be read at all, the read fails too and the file below
   is never tried. That is the case on a computer with no keychain
   service, such as a Linux server with no Secret Service or KDE Wallet.
3. The file named by `KRELLBOT_<EXCHANGE>_KEYFILE`, only when the keychain
   has no entry for that exchange. Its first two lines that are not blank
   and do not start with `#` are the key and the secret. On macOS and Linux
   the file is refused if its mode gives its group or other users any
   access. On Windows it is read only when `$KRELLBOT_HOME/run/plaintext-ack`
   names the exchange.

The Exchange step in the workstation (the key form under Settings →
**Exchange keys**, which the live-ready path below also shows for Kraken)
reads the keychain only: the status and balances it shows come from the
keychain entry, whatever the environment holds. With an override set, the
Exchange step can show one key while the live path uses another.

An older install kept a Kraken key in `$KRELLBOT_HOME/state.json`
(`kraken_key` and `kraken_secret`). Most `krellbot` commands, including
`krellbot workstation` and `krellbot tick`, first move such a key into the
keychain and remove it from that file. Like `krellbot keys add` below, the
move does not check the key, or that the keychain is a native one.

### The keychain is the supported place

The OS keychain is where Krellbot keeps an exchange key. The Exchange step
saves a key only to a native keychain (the macOS Keychain, the Windows
Credential Manager, the Secret Service on Linux, or KDE Wallet), never to a
file, and only once the check below passes. `krellbot keys add <exchange> --file
<path>`, and `krellbot setup-kraken <path>` for a Kraken key, read the key and
the secret from the file's first two such lines and save them through the same
keyring library. Unlike the Exchange step, they do not check that the backend is
a native keychain, and they do not check the key. With `--delete-file`,
`krellbot keys add` then empties the file, writes zeros into it and deletes it.
Because the file is emptied first, the zeros go into an empty file instead of
over the key, and the key can stay readable on the disk. If that file held a key
you trade with, delete that key at the exchange and create a new one; for Kraken
or Coinbase, store the new one through the Exchange step, not from a file.

The environment variables and the keyfile are a developer override, not a
place to keep a key you trade with. A key in a file or in the environment
can be read by other programs running as you: any of them can open a file
you can open, and every program started from that shell inherits its
environment. A native keychain does not hide a key from every program
running as you either: such a program may still be able to read the entry.
What keeping the key there adds is that it is not in a plain file, not in
a shell's environment and not in `$KRELLBOT_HOME`, which a Krellbot backup
copies. When the workstation sees an override set for an exchange,
Settings → **This computer** names it.

`krellbot backup create` and the workstation's home export
(**Download home backup** in Operations) copy every regular file in
`$KRELLBOT_HOME` into their archive, except the live grant file
`live-authorization.json`, anything in a folder named `logs`, and files
whose names end in `.lock`, `.bak`, `-wal`, `-shm` or `-journal`. The only
content they look for is a PEM private key or a `kb_live_` token: if one of
those files holds either, they write no archive at all. Export and restore
also check for those markers written with JSON Unicode escapes. This check
does not recognize every way of encoding a secret. A key in any other
form goes into the archive with the file that holds it: a Kraken key in a
keyfile kept there, for example, or the key an older install left in
`state.json` when `krellbot backup create` runs before that key has been
moved out. Keep a keyfile outside `$KRELLBOT_HOME`.

### Where a key is sent

Krellbot puts an exchange key only in the requests it builds to that
exchange's API host, `api.kraken.com` or `api.coinbase.com`, never in a
request to krellbot.dev or to an AI provider. The requests are listed in
[docs/telemetry.md](docs/telemetry.md#every-host-krellbot-contacts).

- Kraken: the key goes in the `API-Key` header and the request's
  signature in `API-Sign`. The secret only signs the request; it is not
  sent.
- Coinbase: each signed request carries a token that names the key and
  that one request's method and path, is valid for two minutes and is
  signed with the private key. The private key is not sent.

These requests follow a redirect, and their headers go with it. If
`api.kraken.com` or `api.coinbase.com` ever answered one of them with a
redirect, the Kraken key and that request's signature, or the Coinbase
token, would be sent to the host the redirect names, even over plain
`http://`. The secret and the private key would not. Only a request that
sends a body stops instead at a redirect with status 307 or 308: every
Kraken request that carries the key sends one, and on Coinbase the
order preview and requests that place, change or cancel orders send one.
Krellbot's requests to AI providers and to Kalshi and Polymarket refuse
every redirect.

The loopback API never returns a key from the keychain: `POST
/api/v1/keys/{venue}/export` always refuses.

### Trade-only, and withdraw-capable keys refused

Krellbot accepts only a key that can trade and cannot withdraw. It asks the
exchange what the key may do:

- Kraken (`GetApiKeyInfo`): the key must have `query-funds`,
  `query-open-trades`, `query-closed-trades`, `modify-trades` and
  `close-trades`. It is refused if
  it has `withdraw-funds`, `add-funds`, `earn-funds`, `add-withdraw-address`
  or `update-withdraw-address`, if it has any permission Krellbot does not
  know, if the answer is missing or malformed, or if Kraken will not say.
- Coinbase (`key_permissions`): the key must report `can_trade` as true,
  and it is refused if it reports `can_transfer` as true. Krellbot reads no
  other field, so an answer that leaves out `can_transfer`, or a permission
  Coinbase adds later, is not refused.

If the check cannot reach the exchange, the key is not accepted either. The
check runs when the Exchange step saves a key, in `krellbot keys check`, in
the live preflight before its other reads, and, in a release that allows
live trading, at every live arm, every live tick and every close of a live
position. A refused key is never reported as connected.

A key stored by `krellbot keys add` or `krellbot setup-kraken`, or moved
out of `state.json`, has not been checked. Each time the Exchange step
opens, it still reads that key from the keychain and sends that exchange
requests signed with it for the account's balances, open orders and recent
trades, without the check. Run `krellbot keys check <exchange>` after
storing a key that way. A key set through an override is never read by the
Exchange step, and every other path that sends it runs the check first.

Only Kraken and Coinbase keys can be checked or used for live trading.
`krellbot keys add` also takes a key for the other exchanges Krellbot
names; nothing in this build sends such a key anywhere.

### Live trading in this release

`PAPER_ONLY_RELEASE` in `src/krellbot/release_policy.py` is `True`, so this
release sends no live order, whatever key, grant or setting you have. The
live arm, the live tick and the close of a live position refuse before
they read a key. The Exchange step, the live preflight and `krellbot keys
check` still send the signed reads above. For a selected revision, preflight
can also send a signed POST with the proposed order details. Kraken checks
the buy and its stop through `AddOrder` with `validate=true`. Coinbase
previews the initial market buy only. Neither check places an order.
Only the owner changes that flag.

The kill switch blocks new spot paper arms and buys. On Kalshi and
Polymarket it blocks arming and resuming prediction paper runs and
opening new paper positions. The synthetic paper rehearsal uses no
market data and can still run.

In a release that allows live trading:

- A live arm needs at least an operator live grant for that exchange and
  market (typed `LIVE` in the workstation), `KRELLBOT_ENABLE_LIVE=1`, the
  kill switch released, and a key that passes the check above.
- Each live tick needs that grant and `KRELLBOT_ENABLE_LIVE=1` again, and
  checks the key again, before it sends an order.
- The kill switch refuses new live arms, live preflight and new buys.
  While it is engaged, a live tick still sends the strategy's exits, places a
  missing protective stop again, raises stops and asks the exchange about
  orders whose outcome is unknown, and closing a live position still
  sells. The kill switch does not sell anything by itself and does not
  disarm a run.
- Restoring a home backup engages the kill switch, with a reason that
  starts "home restored", and pauses each restored live run's new buys.
  Until the kill switch is released, Krellbot sends no order to an
  exchange where such a run is armed, exits and stops included, does not
  ask that exchange about orders whose outcome is unknown, and refuses to
  close a live position there. Engaging the kill switch again while those
  buys are still paused brings the same fence back.

`krellbot arm --mode live` never arms a live run: it does not ask you to
type `LIVE`, and it sends you to the workstation's live arm, the only path
that arms one after that grant. In a release that allows live trading,
once that grant and `KRELLBOT_ENABLE_LIVE=1` are in place and the kill
switch is released, it still reads the key and runs the check before it
refuses. See
[docs/live-trading.md](docs/live-trading.md) for the kill switch and the
restore fence.

## Code signing and notarization

The site installer pins each release to a SHA-256 manifest over HTTPS,
and the installer verifies that digest **before** staging or extracting
the artifact. That checksum pin is always part of the integrity story.

**Current published channel:** frozen binaries are still treated as an
**unsigned prerelease** until owner-held signing secrets are configured
and a signed cut is cut with `ARTIFACTS_SIGNED` flipped. Until then:

- macOS: Gatekeeper may show a first-run warning (Open Anyway).
- Windows: SmartScreen may show a first-run warning (More info → Run anyway).
- Linux: checksum-pinned only; no platform code-signature product.

`release-frozen.yml` can produce Developer ID + notarized macOS and
Authenticode Windows artifacts when signing is requested and the
required GitHub Actions secrets are present (fail closed if requested
but missing). Secret **names**, Gatekeeper / SmartScreen expectations,
and the Linux checksum policy are documented in
[docs/signing.md](docs/signing.md). Never put cert material in the repo.

Install evidence for outsiders (pinned digest, `ARTIFACTS_SIGNED`
posture, how to reproduce a starter pack without market-performance
claims): [docs/evidence.md](docs/evidence.md). The same contract is
surfaced in the workstation under **Settings → About this build**.

## Unknown permissions are fail-closed

`krellbot doctor` reports only whether a key for each exchange can be
read, as `present` or `absent`. It sends no permission check, so it never
reports what a key may do, and the `trading_ready` it prints is always
false: it needs, among other things, a key that a permission check found
can trade and cannot withdraw. The key the doctor finds may come from the
keychain or from a developer override (see
[Where a key is read from](#where-a-key-is-read-from)). `krellbot keys
check <exchange>` asks Kraken or Coinbase what a key may do.

## Where the workstation talks

The workstation (`krellbot workstation`, `krellbot ui --open`, or bare
`krellbot` on a frozen install — `ui` is an alias for `workstation`)
binds `127.0.0.1` only and refuses a request whose `Host` header is not a
loopback name with the workstation's own port. Started with
`--tailscale-origin` and `--tailscale-user`,
it instead answers only requests that come from this computer, as
Tailscale Serve's do, with that `.ts.net` origin as their host and that
Tailscale login. It then never serves the bootstrap token, and such a
session can only read unless full access is stored for this home (see
[docs/cli.md](docs/cli.md#private-access-from-your-tailscale-devices)).

Most of what the workstation shows is read from `$KRELLBOT_HOME` on this
computer. What it fetches from other hosts, and when, is listed in
[docs/telemetry.md](docs/telemetry.md#when-you-ask-in-the-workstation).
In this release only the Exchange step and the live preflight send an
exchange key. Each time the Exchange step opens, it reads the key from
the keychain and asks that exchange for the account's balances, open
orders and recent trades. In a release that allows live trading, the
live arm and the close of a live position send it too. No workstation
path sends exchange credentials to `krellbot.dev`.

Each start of the workstation makes a new bootstrap token with
`secrets.token_urlsafe(32)`: 32 random bytes, written as URL-safe text.
The page receives it only in a `<meta name="krellbot-bootstrap">` tag,
which is served only until the token is used, and never in the printed
URL. The page exchanges it once, from a loopback origin, for an HttpOnly,
SameSite=Strict session cookie and a CSRF token.

## Live-ready path and trust screen

The web workstation shows the live-ready path under Settings →
**Paper & safety**, in the panel "Exchange keys and trading permissions":
Welcome, Security (trust snapshot), Exchange (trade-only probe of a Kraken
key), and Live state. Welcome and Security are read-only; the Exchange
step is the Kraken key form from Settings → **Exchange keys**, which
accepts a key and secret in one credential-bearing
`POST /api/v1/keys/{venue}`, checks the key with Kraken, then stores only
a trade-only pair in a native keychain. No wizard step asks for a license
token. The Security step renders
the local trust posture from `trust_snapshot()` (also served as
`GET /api/v1/trust`): the detected keychain backend class, the
resolved `$KRELLBOT_HOME` path and POSIX mode, the loopback bind,
the `live_arm_ui_allowed = False` rail, and a fail-closed aggregate
diagnostic.

The aggregate diagnostic is computed from BOTH the backend and the
home mode. A persistent keychain on a 0o755 home, or a 0o700 home
with no persistent keychain, is still fail-closed: the diagnostic
banner names `krellbot doctor` as the next CLI action. A null backend
is never reported as a green check. The "Key permissions" line on
the Security step is a REQUIREMENT statement ("Trade-only permission
required, withdraw permission never granted. No exchange key is
probed from the Security step."), not a validated connection — the
Security step does not probe a key. The Exchange POST does.

The wizard's Welcome step states three truthful things: "The engine is
free and open-source.", "Exchange keys are stored locally in the OS
keychain and are not sent to krellbot.dev." and "You can run a paper
strategy without an exchange account or a paid pack."

The Live state step keeps **paper-only release** and **live grant** as
separate rails: while `PAPER_ONLY_RELEASE` is True, a grant file (or a
stored trade-only key) never makes the surface claim live-ready.
Krellbot puts an exchange key only in requests it builds to its own
exchange ([Where a key is sent](#where-a-key-is-sent) says what a redirect
would carry); trust and keys status bodies never echo credentials and
never claim a live connection.

Static assets are entirely local — no CDN, no Google font, no
external script.
