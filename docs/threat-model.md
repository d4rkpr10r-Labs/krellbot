# Threat model

Short trust-boundary map for the local workstation and engine. Operational
detail and procedures live in [SECURITY.md](../SECURITY.md); this file names
what is trusted, what is not, and what must never cross a boundary.

## Assets

| Asset | Where it lives | Must not leave |
| --- | --- | --- |
| Exchange API key / secret | Native OS **keychain** (wizard / `keys add`); optional env or legacy keyfile for load precedence only | Plaintext product storage; issue trackers; **krellbot.dev** |
| AI provider key or sign-in token | Native OS **keychain**, service `krellbot-ai:<connection id>` | Files, logs, journal, telemetry, API responses; any host but its own provider; **krellbot.dev** |
| TradingView alert signing key | Native OS **keychain**, service `krellbot:tradingview`, entry `signing-key` | Files, environment, logs, journal, telemetry, API responses, alert messages; **krellbot.dev** |
| Live / paper journals, paper ledger | `$KRELLBOT_HOME` on the operator machine | Remote control plane; telemetry as balances or raw qty |
| License / pack purchase token | Operator machine; sent only when buying packs | Exchange credential channels |
| Bootstrap session token | Served HTML meta + session cookie on loopback | Printed URL; non-loopback hosts |
| Operator intent to go live | Typed `LIVE` grant in the workstation | Silent CLI promotion; env-only “enable live” without grant |

## Trust boundaries

```
[browser on same machine]
        |  loopback HTTP only (127.0.0.1 + Host/Origin/CSRF/session)
        v
[workstation API + local engine] ---- OS keychain ---- [exchange venue]
        |                              ^
        |                              | trade-only key; withdraw off
        | never exchange keys ---------+
        v
[krellbot.dev]  license / optional packs / opt-in telemetry only
```

1. **Loopback UI.** The workstation binds `127.0.0.1` only and refuses
   non-loopback `Host` headers. Status reads are local nonsecret metadata
   under `$KRELLBOT_HOME`; they do not probe a venue or read the exchange
   key. Auth is bootstrap token + session cookie + CSRF/Origin checks.
   Anything that reaches a non-loopback client is outside the intended
   trust perimeter.

2. **OS keychain.** New credential stores go to the native keychain, not a
   plaintext file. Presence of a key is not readiness: trade/withdraw
   permissions are fail-closed until a real probe runs. No workstation path
   sends exchange credentials to **krellbot.dev**.

3. **krellbot.dev.** May receive a license key for packs and, only when the
   operator opts in, telemetry payloads. It is not in the trading loop and
   must never receive exchange keys, secrets, or withdraw-capable material.

4. **Paper vs live.** Paper fills stay on this machine
   (`$KRELLBOT_HOME/run/paper-<venue>.json`); no exchange sees a paper fill.
   Live order send additionally requires an operator live grant (typed
   `LIVE` in the workstation), a trade-only key, and
   `PAPER_ONLY_RELEASE = False`. While `PAPER_ONLY_RELEASE` is `True` (current
   release policy), every live send refuses closed regardless of keys or
   grants. Agents do not flip that flag.

5. **Opt-in telemetry.** Telemetry is off until the operator types `y`.
   Until then nothing leaves the machine. Enabled payloads are a fixed,
   documented shape (install id, pack/venue/pair metadata, bucketed
   notional — never balances, API keys, license values, or raw quantity).
   See [telemetry.md](telemetry.md).

6. **AI providers.** A model the user connects for Krell is an outside
   service the user chose. See [AI providers](#ai-providers).

7. **Cloud host.** The cloud lane runs the same loopback workstation on a
   server the operator owns, reached over their tailnet. See
   [Cloud host](#cloud-host).

## AI providers

```
[workstation API + local engine] ---- OS keychain (krellbot-ai:<id>)
        |
        |  https only (plain http only to 127.0.0.1, ::1, localhost)
        |  conversation + data Krell reads; key in a request header
        v
[the AI provider the user connected]        nothing AI-related -> krellbot.dev
```

- **What crosses.** The conversation with Krell and the Krellbot data she
  reads through her tools go to the connected provider, plus a model-list
  request and one short `ping` tool message when a model is connected or
  re-checked. Nothing AI-related goes to **krellbot.dev**. Settings and the
  start of each Krell conversation say this, naming the provider and host.
- **What never crosses.** Exchange keys, the license and session tokens. The
  AI key goes only to its own provider, in a request header.
- **Keys.** AI keys and sign-in tokens live in the OS keychain under
  `krellbot-ai:<connection id>`, apart from exchange keys. Only a native OS
  keychain is used, by the same allow-list as exchange keys; a chained
  keychain is used only when every keychain in the chain is on that list.
  `$KRELLBOT_HOME/ai/connections.json` (0600) holds only metadata. The
  loopback API never returns a key, error messages never echo one, and
  removing a connection deletes its keychain entry. Connection ids are
  generated by Krellbot and checked on every route that takes one.
- **Plain HTTP.** Endpoints must be `https://`. Plain `http://` is accepted
  only for a model on this computer (`127.0.0.1`, `::1`, `localhost`), and
  requests to this computer never go through a proxy. URLs carrying a user
  name, password, query, parameters or fragment are refused, and redirects
  are never followed, so a key cannot be re-sent to another host. Stored
  records are checked again when read, which catches a corrupted or
  hand-edited file; it is not a defence against local malware, which can
  edit any file and is outside this model (see below).
- **Untrusted replies.** Provider responses are untrusted input. No agent
  path can arm live trading, read or export exchange keys, or place or close
  orders, whatever a model says.

## Cloud host

The cloud lane ([cloud.md](cloud.md)) runs the workstation in Docker Compose
on a server the operator owns, such as a DigitalOcean droplet. It is paper
only and holds no exchange or AI key.

```
[operator's devices] --tailnet, HTTPS :443 only--> [tailscale: Serve, kernel mode]
                                                          |  http://127.0.0.1:8765
                                                          |  (shared network namespace)
                                                          v
[scheduler: bridge network] ------ /data volume ------ [krellbot workstation]
        |  outbound HTTPS: public candles
        v
[candle sources]

[internet] --inbound: SSH only (ufw on a droplet)--> [host]
```

| Asset | Where it lives | Must not leave |
| --- | --- | --- |
| Tailscale auth key | `deploy/docker/secrets/ts_authkey` (0600); on a droplet also the user data | Env vars, `.env`, compose files, the image, git |
| Tailscale machine identity | The `tailscale-state` volume | The host and backups the operator controls |
| Paper journals and ledger, `config.json`, `remote_access.json` | The `/data` volume (`/srv/krellbot/data` on a droplet), uid 10001, mode 0700 | The host and backups the operator controls |
| Exchange and AI keys | Never on the cloud host | n/a |

- **Droplet compromise.** Root on the host, through a stolen SSH key, an
  unpatched package or a container escape, owns everything on it: `/data`,
  the Tailscale identity and the scope in `remote_access.json`. It finds no
  exchange or AI key, and live orders stay refused by `PAPER_ONLY_RELEASE`.
  It does become a machine on the operator's tailnet (see tailnet access
  below). Mitigations: SSH takes keys only, and root login goes off once the
  admin user has the keys; ufw denies every other inbound port; security
  updates install daily; the Krellbot containers run as uid 10001 with a
  read-only root, `no-new-privileges` and no added capabilities (only the
  Tailscale container gets `NET_ADMIN`). The
  `krellbot` admin user has passwordless sudo and the `docker` group, so its
  SSH key is as strong as root. Recovery is to destroy the droplet, remove
  the machine from the tailnet and revoke any key it held.
- **User data and the metadata service.** DigitalOcean serves user data at
  `169.254.169.254` for the droplet's life, and cloud-init keeps root-only
  copies under `/var/lib/cloud`. The Tailscale auth key is in it.
  Mitigations: the key is one-off, pre-approved and expiring, so its first
  login spends it; Tailscale logs in with it once (`TS_AUTH_ONCE`); setup
  deletes its staging copy; a `DOCKER-USER` rule rejects traffic from
  bridge-network containers to the metadata address; nothing else secret goes
  in user data. What remains: a shell on the droplet, or a host-network
  container (the full-control step runs one briefly), can still read it, and
  `deploy/docker/secrets/ts_authkey` keeps a copy until the operator empties
  it.
- **A stolen data volume, snapshot or backup.** It holds paper journals and
  the ledger, `config.json` (armed packs) and `remote_access.json` (the
  Tailscale scope); never an exchange or AI key. It shows paper activity, not
  funds. A droplet backup or snapshot also holds the Tailscale machine
  identity, the spent auth key and cloud-init's copy of the user data, so
  treat it like the droplet. Restoring a home restores its scope: a backup
  taken under full control restores full control.
- **Tailnet access and shared tailnets.** Serve answers any device the
  tailnet's access rules let reach port 443, but the workstation admits only
  the configured login, origin and loopback proxy. Other users and tagged
  devices get 403. Access rules are the outer layer: let only the operator's
  login reach the Krellbot machine, and let the Krellbot machine reach none of
  the operator's other devices, so a compromised host is not a way into the
  tailnet. Don't share the machine with other tailnets. Whoever administers
  the tailnet can change its rules, so run it on a tailnet the operator
  controls.
- **Userspace networking bypass.** In userspace mode, Tailscale forwards
  inbound tailnet TCP on any port of the machine's Tailscale address to
  `127.0.0.1`. A tailnet peer could reach port 8765 directly, skip Serve, and
  send a forged `Tailscale-User-Login` header as a loopback client. The stack
  runs Tailscale in kernel mode (`TS_USERSPACE: "false"`, `/dev/net/tun`,
  `NET_ADMIN`): only Serve's port 443 is handled, and nothing listens on port
  8765 at the Tailscale address. `tests/test_compose_contract.py` pins kernel
  mode.
- **Supply chain.** The Dockerfile pins its base images (Node, Python and uv)
  by digest, and `npm ci` and `uv sync --frozen` install exactly the lock
  files. A droplet installs Docker from Docker's apt repository only after its
  signing key matches fingerprint `9DC858229FC7DD38854AE2D88D81803C0EBFCD88`,
  and checks out a release tag (`refs/tags/<tag>`), never a branch. What
  remains: the Tailscale image is pinned by version tag, not digest, and the
  git tag is not signature-checked until owner signing lands
  ([signing.md](signing.md)).
- **What the loopback, Host and Origin checks still guarantee.** The
  workstation binds `127.0.0.1:8765` inside the Tailscale container's network
  namespace, so nothing on the internet, on the Docker bridge (the scheduler
  included) or on the host's own network reaches it. In Tailscale mode every
  request must come from a loopback client, with `Host` equal to the
  configured `.ts.net` host and `Tailscale-User-Login` equal to the
  configured login; an `Origin` header must match the configured origin. The
  session cookie, CSRF and `remote_read_only` checks then apply as before.
  The checks do not stop a process inside that namespace, or root on the
  host, from sending the same headers: that is the same trust a laptop gives
  its local processes. In the SSH-tunnel variant the workstation is on the
  host's own loopback, so every local user there is trusted the same way.

## Adversaries and assumptions

| Actor / failure | Assumption / mitigation |
| --- | --- |
| Remote network attacker | Loopback bind + Host refusal; no CDN/external scripts in the wizard shell |
| Malicious or compromised krellbot.dev | No exchange keys ever sent; license/telemetry are separate channels |
| Malicious pack / journal string | Embedded JSON escapes so content cannot break out of inline script |
| Operator mistake (withdraw key, live arm) | Trade-only requirement; typed live grant; paper-only release rail |
| Local malware with keychain access | Outside product control; same class as other desktop wallets |
| Malicious or compromised AI provider, prompt injection | Sees only the conversation and data Krell reads; replies are untrusted; no agent path reaches live, keys or orders |
| Network attacker on AI traffic | https required except to loopback; no redirects followed; key sent only to the provider's own host |
| Compromised cloud host | No exchange or AI key on it; paper-only release rail; on a droplet, keys-only SSH, inbound SSH only and daily security updates. See [Cloud host](#cloud-host) |
| Tailnet peer or shared tailnet | Only the configured login, origin and loopback proxy are admitted; kernel-mode Tailscale, so only Serve reaches loopback; Tailscale sessions read-only by default |

## Explicit non-goals

- Hosting operator exchange keys or funds.
- Making the CLI a user live-arm surface (CLI stays plumbing).
- Claiming Gatekeeper/SmartScreen silence until owner-held signing is live
  (`docs/signing.md`).
- Treating research, fixtures, or paper P&L as market performance.
- A hosted Krellbot service, a public listener, Tailscale Funnel or a public
  load balancer. The cloud lane is self-hosted, and reached only over
  Tailscale or an SSH tunnel.

## Related docs

- [SECURITY.md](../SECURITY.md) — operational security notes
- [cloud.md](cloud.md) — the self-hosted cloud lane
- [telemetry.md](telemetry.md) — opt-in egress shape
- [live.md](live.md) — live arm gate and paper-only release
- [paper.md](paper.md) — local paper simulator
- [signing.md](signing.md) — artifact integrity and signing posture
