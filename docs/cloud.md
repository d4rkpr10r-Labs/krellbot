# Krellbot on a server

The cloud lane is an always-on Krellbot on a server you own. It ticks your paper strategies on schedule, and you open it from your own devices over Tailscale. The step-by-step guides are in [`deploy/digitalocean`](../deploy/digitalocean/README.md) and [`deploy/docker`](../deploy/docker/README.md). This page says what the lane is, how it stays private, and how to run it.

The cloud deployment is for crypto paper trading and prediction-market paper trading. Live trading belongs on your own computer after separate venue qualification. Keep Krell and AI keys on your local workstation.

For DigitalOcean, use a release with a published image tag and matching registry digest. Check the [Droplet guide](../deploy/digitalocean/README.md) before creating a server. Both services use the same immutable image. A missing image blocks deployment.

## What it is not

- **No public port.** The workstation listens on `127.0.0.1:8765`, and no service publishes a port. The image has no `EXPOSE`, and the compose files have no `ports:`.
- **Not a hosted service.** It runs on your server, under your own accounts.
- **No live trading.** `PAPER_ONLY_RELEASE` refuses every live order in this release, whatever you set. `KRELLBOT_ENABLE_LIVE` is `0` in the image and in both Krellbot services.
- **Tailscale is read-only by default.** A Tailscale session can see everything and change nothing until you allow it from the host.
- **Never Funnel, never a public load balancer.** The Serve config turns Funnel off. Never put Krellbot behind a public load balancer, and never publish port 8765.

## Pick a recipe

| Where | Guide |
| --- | --- |
| A DigitalOcean droplet | [`deploy/digitalocean/README.md`](../deploy/digitalocean/README.md). Paste one filled-in `cloud-init.yaml` as user data. It sets up the droplet and starts the Compose stack. |
| Any VPS with Docker | [`deploy/docker/README.md`](../deploy/docker/README.md). Check out a release tag, add your settings and auth key, then `docker compose up -d`. |
| A home server | The same Compose guide. To skip Tailscale, use its [SSH-tunnel variant](../deploy/docker/README.md#without-tailscale-an-ssh-tunnel) (`compose.ssh.yaml`, Linux only). With Tailscale, you need no port forward on your router. |

## How it stays private

The stack in `deploy/docker/compose.yaml` has three services: `tailscale`, `krellbot` and `scheduler`.

- **The workstation binds 127.0.0.1 inside the Tailscale container's network namespace** (`network_mode: service:tailscale`). There, loopback means what it means on a laptop: only processes in that namespace reach it.
- **Tailscale Serve proxies to it.** Serve answers HTTPS on port 443 at `https://<hostname>.<tailnet>.ts.net` and sends each request to `http://127.0.0.1:8765` with the visitor's Tailscale login. The workstation admits only the login in `KRELLBOT_TAILSCALE_USER`, at the origin in `KRELLBOT_TAILSCALE_ORIGIN`. The session, CSRF and Origin checks still apply.
- **Tailscale runs in kernel mode** (`TS_USERSPACE: "false"`, with `/dev/net/tun` and `NET_ADMIN`). In userspace mode, Tailscale forwards tailnet connections on any port to `127.0.0.1`. Another device on your tailnet could then reach port 8765 directly, skip Serve, and fake the login header. In kernel mode, only Serve's port 443 reaches the workstation.
- **The scheduler shares the data volume, not the network.** It mounts the same `/data` and runs on the stack's own bridge network. It needs only outbound HTTPS for public candles, and it can't reach the workstation.
- **The firewall allows SSH only.** On a droplet, ufw denies every inbound connection except SSH. On another server, set the same rule in its firewall. Tailscale needs no inbound port: it connects out.

## Secrets

- **Paper needs none.** It uses public candles and no exchange keys. Never put an exchange key on the server.
- **The Tailscale auth key is read from a file**, `deploy/docker/secrets/ts_authkey`, which you create with mode 0600. Compose hands it to the container as a Docker secret (`TS_AUTHKEY: "file:/run/secrets/ts_authkey"`). It never goes in `.env`, a compose file or the image. Make it **one-off, pre-approved and expiring**. Tailscale logs in with it once (`TS_AUTH_ONCE`); after that the machine's identity lives in the `tailscale-state` volume.
- **DigitalOcean user data stays readable** from the droplet's metadata service (`169.254.169.254`) for as long as the droplet exists. A one-off key is spent by its first login, so the copy left there is useless. The setup deletes its own staging copy of the key, and blocks the stack's containers from the metadata service. Put nothing else secret in the user data.
- **AI keys on a headless host aren't supported yet.** Krell keeps AI keys in the OS keychain, and a container has none. There, Krell's connect wizard says "The OS keychain is not available, so the key was not stored or changed." and stores nothing, and Settings → This computer shows the keychain as not persistent. Set up Krell on a laptop install. M46 D9 selects local-only storage under M40.5 in [`milestones/M40.md`](milestones/M40.md).

## The containers

- **User and data.** The image runs as uid:gid 10001:10001. `/data` is the data home (`KRELLBOT_HOME=/data`), owned by uid 10001 with mode 0700. A host folder you bind to `/data` must match: `sudo install -d -o 10001 -g 10001 -m 0700 <folder>`.
- **Filesystem.** The root filesystem is read-only, and `/tmp` is a tmpfs.
- **Settings.** `KRELLBOT_TAILSCALE_ORIGIN` and `KRELLBOT_TAILSCALE_USER`, both or neither. With both, the entrypoint passes them as `--tailscale-origin` and `--tailscale-user`. With only one, the container refuses to start.
- **Health check.** Every 30 seconds the image's health check reads `GET /api/v1/capabilities` on `127.0.0.1:8765`. In Tailscale mode every request needs the owner login, so the healthy answer is the workstation's own 403, "Tailscale owner login required". Without the Tailscale settings, healthy is a 200 with `live_orders: false`. `docker compose ps` shows `krellbot` as `(healthy)`. The scheduler's health check is off.
- **Scheduler.** It runs `krellbot service run --container`: a tick at :01 past each hour (UTC) and the heartbeat check every 15 minutes. Its stop grace period is 60 seconds (`stop_grace_period: 60s`), so `docker compose stop` lets a running tick finish. Details are in [service.md](service.md#container-scheduler).

## Full control from Tailscale

It's the same flow as on a laptop: from a local session on the host, open Settings → This computer and choose **Allow full control from Tailscale**. The stack's workstation answers only Tailscale logins, so you briefly run it on the host's loopback and open it through an SSH tunnel. The steps are in [Read-only by default](../deploy/docker/README.md#read-only-by-default). On a droplet, add `-f compose.override.yaml`, as [Full control from Tailscale](../deploy/digitalocean/README.md#full-control-from-tailscale) shows.

Change it back the same way, with **Make Tailscale sessions read-only**. A Tailscale session can never change this setting, and there is no command-line flag for it.

## Health

**Operations → Scheduler** names the container scheduler:

- Running, for example: "Container scheduler: running · last tick 9:01 PM · next check 10:01 PM". Before the first tick it says "no tick yet".
- Stale, when the loop hasn't written its heartbeat file for two hours: "Container scheduler: no tick for 3 hours", then "Restart the scheduler container."

While a paper run is armed, **Run → Paper status** says "Automatic checks need attention." when the scheduler is stale, with a link to Operations.

When it's stale, in `deploy/docker` on the host:

```sh
docker compose ps                         # is the scheduler running?
docker compose logs --tail 50 scheduler   # how each tick and check ended
docker compose restart scheduler
```

## Running it

Run these in `deploy/docker` on the host (`/srv/krellbot/src/deploy/docker` on a droplet).

- **Back up.** Everything Krellbot keeps is in `/data`. With Compose, stop the stack and tar the `krellbot_data` volume, as [Data and backups](../deploy/docker/README.md#data-and-backups) shows. On a droplet the data is in `/srv/krellbot/data`: take volume snapshots or droplet backups ([Backups](../deploy/digitalocean/README.md#backups)). A backup holds `remote_access.json`, so a restore keeps the Tailscale setting it was taken with.
- **Update on DigitalOcean.** Follow the [pinned update and rollback steps](../deploy/digitalocean/README.md#update).
- **Other source installs.** Check out a new release tag, then rebuild:
  ```sh
  git fetch --tags
  git checkout <new-tag>
  docker compose build
  docker compose up -d
  ```
  Your data stays in the volume.
- **Logs.** `docker compose logs -f krellbot scheduler tailscale`.
- **Stop.** `docker compose stop` stops the stack; `docker compose start` starts it again. `docker compose down` removes the containers and keeps the volumes. On a droplet, the `krellbot` systemd service starts the stack at every boot; `sudo systemctl disable --now krellbot.service` stops it and keeps it stopped.
- **Tear down.**
  1. In the Tailscale admin console, remove the machine. Revoke the auth key under Settings → Keys if it's still listed.
  2. On your own server, `docker compose down -v` deletes the volumes, and all your Krellbot data with them.
  3. On DigitalOcean, destroy the droplet. Destroy its volume and snapshots too, unless you want to keep the data.

## Related

- [Threat model: Cloud host](threat-model.md#cloud-host)
- [Scheduling the tick: Container scheduler](service.md#container-scheduler)
- [Private access from your Tailscale devices](cli.md#private-access-from-your-tailscale-devices), the same flow on a laptop
