# Security

Trust boundaries (loopback UI, OS keychain, paper vs live, opt-in
telemetry, no exchange keys to krellbot.dev) are summarized in
[docs/threat-model.md](docs/threat-model.md). Every host Krellbot can
contact is listed in
[docs/telemetry.md](docs/telemetry.md#every-host-krellbot-contacts).

The client is open so you can read what it does before you run it.

- An exchange key is sent only to its own exchange. krellbot.dev receives
  a license key if you add packs. It does not receive the exchange key.
- This repository does not contain the paid packs.
- Paper fills are kept on this machine, inside
  `$KRELLBOT_HOME/run/paper-<venue>.json`. No exchange sees a paper fill.
  Only if you turn telemetry on does krellbot.dev receive a record of each
  paper fill, with a size bucket instead of the quantity and no balance.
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
live tick, `krellbot keys check`, and `krellbot doctor`, which only checks
that a key is there), it looks in this order and stops at the first place
that has one:

1. The environment variables `KRELLBOT_<EXCHANGE>_KEY` and
   `KRELLBOT_<EXCHANGE>_SECRET`, for example `KRELLBOT_KRAKEN_KEY`. If both
   are set, that pair is used and the keychain is not read. If only one is
   set, the read fails.
2. The OS keychain: service `krellbot:<exchange>`, entries `key` and
   `secret`. If only one of the two is there, the read fails.
3. The file named by `KRELLBOT_<EXCHANGE>_KEYFILE`, only when the keychain
   has no entry for that exchange. Its first two lines that are not blank
   and do not start with `#` are the key and the secret. On macOS and Linux
   the file is refused if its mode gives its group or other users any
   access. On Windows it is read only when `$KRELLBOT_HOME/run/plaintext-ack`
   names the exchange.

The Exchange step in the workstation reads the keychain only: the status
and balances it shows come from the keychain entry, whatever the
environment holds. With an override set, the Exchange step can show one
key while the live path uses another.

An older install kept a Kraken key in `$KRELLBOT_HOME/state.json`
(`kraken_key` and `kraken_secret`). Most `krellbot` commands, including
`krellbot workstation` and `krellbot tick`, first move such a key into the
keychain and remove it from that file.

### The keychain is the supported place

The OS keychain is where Krellbot keeps an exchange key. The Exchange step
saves a key only to a native keychain (the macOS Keychain, the Windows
Credential Manager, the Secret Service on Linux, or KDE Wallet) and never
to a file. `krellbot keys add <exchange> --file <path>` reads the key and
the secret from the file's first two such lines and saves them through the
same keyring library; unlike the Exchange step, it does not check that the
backend is a native keychain. With `--delete-file` it then writes zeros
over the file and deletes it, which does not promise that the old bytes
are gone from the disk.

The environment variables and the keyfile are a developer override, not a
place to keep a key you trade with. A key in a file or in the environment
can be read by other programs running as you: any of them can open a file
you can open, and every program started from that shell inherits its
environment. When the workstation sees an override set for an exchange,
Settings → **This computer** names it.

### Where a key is sent

An exchange key is sent only to its own exchange, never to krellbot.dev
and never to an AI provider. The requests are listed in
[docs/telemetry.md](docs/telemetry.md#every-host-krellbot-contacts).

- Kraken: the key goes in the `API-Key` header. The secret only signs the
  request; it is not sent.
- Coinbase: each request carries a token that names the key, is valid for
  two minutes and is signed with the private key. The private key is not
  sent.

The loopback API never returns a stored key: `POST
/api/v1/keys/{venue}/export` always refuses.

### Trade-only, and withdraw-capable keys refused

Krellbot accepts only a key that can trade and cannot withdraw. It asks the
exchange what the key may do:

- Kraken (`GetApiKeyInfo`): the key must have `query-funds`,
  `query-open-trades`, `modify-trades` and `close-trades`. It is refused if
  it has `withdraw-funds`, `add-funds`, `earn-funds`, `add-withdraw-address`
  or `update-withdraw-address`, if it has any permission Krellbot does not
  know, if the answer is missing or malformed, or if Kraken will not say.
- Coinbase (`key_permissions`): the key must report `can_trade` as true,
  and it is refused if it reports `can_transfer` as true. Krellbot reads no
  other field, so an answer that leaves out `can_transfer`, or a permission
  Coinbase adds later, is not refused.

If the check cannot reach the exchange, the key is not accepted either. The
check runs when the Exchange step saves a key, at every live arm, in the
live preflight, at every live tick and in `krellbot keys check`. A refused
key is never reported as connected. `krellbot keys add` does not check the
key; a key added that way, or set through an override, is checked when it
is first used.

Only Kraken and Coinbase keys can be checked or used for live trading.
`krellbot keys add` also takes a key for the other exchanges Krellbot
names; nothing in this build sends such a key anywhere.

### Live trading in this release

`PAPER_ONLY_RELEASE` in `src/krellbot/release_policy.py` is `True`, so this
release sends no live order, whatever key, grant or setting you have. The
live arm and the live tick refuse before they read a key. The Exchange
step, the live preflight and `krellbot keys check` still send the signed
reads above, which never place an order. Only the owner changes that flag.

In a release that allows live trading, a live order needs at least an
operator live grant for that exchange and market (typed `LIVE` in the
workstation), `KRELLBOT_ENABLE_LIVE=1`, the kill switch released, and a key
that passes the check above. `krellbot arm --mode live` never arms a live
run: it does not ask you to type `LIVE`, and it sends you to the
workstation's live arm, the only path that arms one after that grant.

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
surfaced in the workstation under **Home → Advanced → About this
build**.

## Unknown permissions are fail-closed

`krellbot doctor` only reports `trade` and `withdraw` after a real
permission probe ran. Without a probe, the dashboard and the doctor
treat the key's permissions as unknown and refuse to mark
`trading_ready = True`. The key may come from the keychain or from a
developer override (see [Where a key is read from](#where-a-key-is-read-from));
its presence alone cannot satisfy a green readiness light until the probe
runs.

## Where the workstation talks

The workstation (`krellbot workstation`, `krellbot ui --open`, or bare
`krellbot` on a frozen install — `ui` is an alias for `workstation`)
binds `127.0.0.1` only and refuses non-loopback `Host` headers. Most
status reads are local, nonsecret metadata under `$KRELLBOT_HOME` and do
not read an exchange key or contact an exchange. The Exchange step's key
status is the exception: it reads the key from the keychain and asks that
exchange for the account's balances. No workstation path sends exchange
credentials to `krellbot.dev`.

Each start of the workstation makes a new bootstrap token with
`secrets.token_urlsafe(32)`: 32 random bytes, written as URL-safe text.
The page receives it only in a `<meta name="krellbot-bootstrap">` tag,
which is served only until the token is used, and never in the printed
URL. The page exchanges it once, from a loopback origin, for an HttpOnly,
SameSite=Strict session cookie and a CSRF token.

## First-run wizard and trust screen

The web workstation exposes the live-ready path on Workspace home
(Advanced → **Live-ready path**): Welcome, Security (trust snapshot),
Exchange (trade-only probe), and Live state. Welcome and Security are
read-only; the Exchange step accepts a key and secret in one
credential-bearing `POST /api/v1/keys/{venue}`, probes the selected
venue, then stores only a trade-only pair in the native keychain.
No wizard step asks for a license token. The Security step renders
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
probed from this page."), not a validated connection — the Security
step does not probe a key. The Exchange POST does.

The wizard's Welcome step states three truthful things: the engine
is free and open-source, exchange keys are stored locally and not sent to
krellbot.dev, and official packs are optional and recommended.

The Live state step keeps **paper-only release** and **live grant** as
separate rails: while `PAPER_ONLY_RELEASE` is True, a grant file (or a
stored trade-only key) never makes the surface claim live-ready. An
exchange key leaves this computer only in requests to its own exchange
(see [Where a key is sent](#where-a-key-is-sent)); trust and keys status
bodies never echo credentials and never claim a live connection.

Static assets are entirely local — no CDN, no Google font, no
external script.
