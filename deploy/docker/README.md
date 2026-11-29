# Krellbot with Docker Compose

This runs Krellbot around the clock on a Linux host that you own. It is **paper only**: live orders stay off, and it needs no exchange keys. The workstation listens on `127.0.0.1:8765`, and no service publishes a port.

You can reach it two ways:

- **`compose.yaml`**: Tailscale. Open it from your own devices at `https://<hostname>.<tailnet>.ts.net`.
- **`compose.ssh.yaml`**: an SSH tunnel, with no Tailscale.

Never turn on Tailscale Funnel, and never publish port 8765.

## What you need

- A Linux host with Docker 24 or newer and the Compose plugin.
- This repository on the host. Compose builds the image from it. Check out a release tag, then run every command below from `deploy/docker`.
- For Tailscale: an account with MagicDNS and HTTPS certificates turned on. Both are under DNS in the admin console.

## Start with Tailscale

1. **Make an auth key.** In the Tailscale admin console, go to Settings → Keys → Generate auth key. Make it one-off (not reusable), pre-approved, and set to expire soon; a day is plenty. Tailscale uses it only for the first login. After that, the machine's identity lives in the `tailscale-state` volume.
2. **Save the key in a file that only you can read:**
   ```sh
   mkdir -m 700 secrets
   nano secrets/ts_authkey        # paste the key, then save
   chmod 600 secrets/ts_authkey
   ```
   After the first login you can empty the file, but don't delete it, because Compose expects it.
3. **Fill in your settings:**
   ```sh
   cp .env.example .env
   nano .env
   ```
   `KRELLBOT_TAILSCALE_ORIGIN` must be `https://`, then the machine's name, then your tailnet's DNS name. For example: `https://krellbot.tail1234.ts.net`. If the admin console shows the machine under another name, such as `krellbot-1`, use that name. `KRELLBOT_TAILSCALE_USER` is your exact Tailscale login.
4. **Start it:**
   ```sh
   docker compose up -d
   ```
   The first start builds the image, which takes a few minutes.
5. **Open it.** On a device signed in to Tailscale as that login, open `https://<hostname>.<tailnet>.ts.net` and click **Log in with Tailscale**. The first load can take a minute while Tailscale gets the certificate.

Tailscale signs a machine out when its key expires, after 180 days by default. To keep this host signed in, open its menu in the admin console and choose Disable key expiry.

Why the Tailscale container uses kernel networking (`/dev/net/tun` and `NET_ADMIN`): in userspace mode, Tailscale forwards tailnet connections on any port to `127.0.0.1`. Another device on your tailnet could then reach port 8765 without going through Serve, and fake the login header. In kernel mode, only Serve's HTTPS on port 443 reaches the workstation.

## Read-only by default

A Tailscale session is read-only. It can see everything but change nothing: arming, the kill switch and settings changes are all refused with `remote_read_only`.

To let Tailscale sessions act, change the setting from a local session on the host: Settings → This computer → **Allow full control from Tailscale**. You can't open that from inside this stack, because its workstation answers only Tailscale logins. `docker exec` gives you a shell but not a browser, and there is no command-line flag for this setting. Instead, briefly run the workstation on the host's loopback and use an SSH tunnel:

```sh
# On the host, in deploy/docker. This uses the same data, on the host's 127.0.0.1:8765.
docker compose -f compose.ssh.yaml up -d krellbot

# On your computer:
ssh -N -L 8765:127.0.0.1:8765 you@your-host
```

Open `http://127.0.0.1:8765`, go to Settings → This computer, and choose **Allow full control from Tailscale**. Then put the workstation back on Tailscale:

```sh
docker compose up -d krellbot
```

Compose warns about an orphan `tailscale` container while you switch; that is expected. Change the setting back the same way. A Tailscale session can never change it.

## Without Tailscale: an SSH tunnel

This needs a Linux host, where both services share the host's network, and port 8765 must be free there.

```sh
docker compose -f compose.ssh.yaml up -d
```

On your computer, run `ssh -N -L 8765:127.0.0.1:8765 you@your-host`, then open `http://127.0.0.1:8765`. Add `-f compose.ssh.yaml` to every command below.

## The scheduler

The `scheduler` service ticks armed paper runs at one minute past each hour (UTC) and runs the 15-minute heartbeat check. Paper health shows it as installed while it runs. It fetches public candles over HTTPS and has no ports.

Krell's AI connections need a keychain, and this container has none, so it shows the keychain warning and stores no key. Set those up on a laptop install.

## Data and backups

Everything Krellbot keeps is in the `krellbot_data` volume, mounted at `/data`. To back it up, stop the stack first:

```sh
docker compose stop
docker run --rm -v krellbot_data:/data:ro -v "$PWD":/backup alpine tar czf /backup/krellbot-data.tgz -C /data .
docker compose start
```

To restore:

```sh
docker compose down
docker run --rm -v krellbot_data:/data -v "$PWD":/backup alpine tar xzf /backup/krellbot-data.tgz -C /data
docker compose up -d
```

The `krellbot_tailscale-state` volume holds only the machine's Tailscale identity. If you lose it, start again with a new auth key.

To keep data in a host folder instead (for example, a mounted disk), the folder must be owned by uid 10001 with mode 0700:

```sh
sudo install -d -o 10001 -g 10001 -m 0700 /mnt/krellbot-data
```

Then change `data:/data` to `/mnt/krellbot-data:/data` for both `krellbot` and `scheduler`.

## Update

```sh
git fetch --tags
git checkout <new-tag>
docker compose build
docker compose up -d
```

Your data stays in the volume. To run an image you built or pulled yourself, set `KRELLBOT_IMAGE` in `.env` and use `docker compose up -d --no-build`.

## Logs, status and stopping

```sh
docker compose ps                                  # krellbot shows (healthy) when it answers
docker compose logs -f krellbot scheduler tailscale
docker compose restart                             # if the page stops loading after Tailscale restarted
docker compose down                                # stop and remove the containers; the volumes stay
```

`docker compose down -v` also deletes the volumes, and all your Krellbot data with them.
