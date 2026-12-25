# Krellbot on a DigitalOcean droplet

**Release prerequisite** — Wait for an owner-published Linux amd64 image and the SHA-256 digest distributed with its release. A desktop ZIP checksum cannot identify a container image. No Droplet is needed to check whether that information exists.

One droplet and one file of user data give you:

- **always-on paper strategies.** Krellbot ticks them on schedule. Live trading stays off;
- **access from your own devices** over Tailscale, at `https://<hostname>.<tailnet>.ts.net`;
- **read-only by default.** A Tailscale session can see everything but change nothing until you allow it;
- **no open port but SSH.** Never turn on Tailscale Funnel.

`cloud-init.yaml` sets up the droplet on its first boot, then runs the Docker Compose stack from [`deploy/docker`](../docker/README.md).

## What you need

- A DigitalOcean account with your SSH key added. Password login is turned off.
- A Tailscale account with MagicDNS and HTTPS certificates turned on. Both are on the DNS page of the admin console.
- A release containing this recipe, its public GHCR image and the corresponding digest. Use the cloud-init file from that release.

## 1. Make a Tailscale auth key

In the Tailscale admin console, go to Settings → Keys → Generate auth key. Make it:

- **one-off**, not reusable;
- **pre-approved**;
- **expiring** soon. A day is plenty;
- **tagged**, for example with `tag:krellbot`. Add the tag under `tagOwners` in your access controls first. A tagged machine doesn't sign out after 180 days. An **ephemeral** key works too, but the machine then leaves your tailnet when it's offline for a while, and you need a new key to bring it back.

Why so strict? DigitalOcean keeps your user data readable from the droplet's metadata service (`169.254.169.254`) for as long as the droplet exists. Anyone with a shell on the droplet can read it. A one-off key is spent by its first login, so the copy left there is useless. The setup also stops containers from reading the metadata service and deletes its own copy of the key.

## 2. Fill in the user data

Copy `cloud-init.yaml` and fill in the fields marked **FILL IN**:

- `KRELLBOT_TAG`: the release to run. A tag, never a branch.
- `IMAGE_DIGEST` in the setup script: replace the whole quoted value with the release’s `sha256:` plus 64 lowercase hexadecimal digits. Both the workstation and scheduler use `ghcr.io/d4rkpr10r-labs/krellbot:<release>@sha256:<digest>`. The pinned Compose overlay removes the local build. A missing pin or failed pull stops installation.
- `TS_HOSTNAME`: the droplet's name on your tailnet, such as `krellbot`.
- `KRELLBOT_TAILSCALE_ORIGIN`: `https://`, then the hostname, then your tailnet's DNS name. For example, `https://krellbot.tail1234.ts.net`.
- `KRELLBOT_TAILSCALE_USER`: your exact Tailscale login. Only it can sign in.
- Your auth key, in place of `REPLACE-WITH-A-ONE-OFF-TAILSCALE-AUTH-KEY`.

These settings stay in the metadata service too. Keep the filled-in file to yourself, and put nothing else secret in it. Paper trading needs no exchange keys.

## 3. Create the droplet

In the control panel:

1. **Create → Droplets**, and pick a region.
2. Image: **Ubuntu 24.04 (LTS) x64**.
3. Size: a **Basic droplet with 2 GB** of memory or more. Use x86-64 and allow room for the image and your paper data.
4. Authentication: **SSH key**. Choose yours.
5. Optional: add a volume for Krellbot's data (see [Backups](#backups)).
6. **Advanced options → User data**: paste your filled-in file.
7. **Create Droplet.**

Or with [`doctl`](https://docs.digitalocean.com/reference/doctl/):

```sh
doctl compute droplet create krellbot \
  --image ubuntu-24-04-x64 --size s-1vcpu-2gb --region <region> \
  --ssh-keys <your-key-id-or-fingerprint> \
  --user-data-file cloud-init.yaml --wait
```

To keep the data on a volume, make one first with `doctl compute volume create` in the same region, and add `--volumes <volume-id>`.

The first boot takes several minutes: updates, Docker, and the image download.

## 4. Check it

```sh
ssh krellbot@<droplet-ip>
cloud-init status --wait                  # "done" when setup has finished
cd /srv/krellbot/src/deploy/docker
docker compose ps                         # krellbot shows (healthy)
docker compose logs -f krellbot scheduler tailscale
```

You log in as `krellbot`, which has sudo. Root can't log in over SSH. The setup log is `/var/log/cloud-init-output.log`, and its lines start with `krellbot-setup:`.

Then, on a device signed in to Tailscale with your login, open `https://<hostname>.<tailnet>.ts.net` and click **Log in with Tailscale**. The first load can take a minute while Tailscale gets the certificate.

If `cloud-init status` says `error`, read the setup log. If you left a `REPLACE-WITH` value or a tag that isn't a release, setup stops before Krellbot starts. User data runs only once, so destroy the droplet and create it again with the fixed file.

## Full control from Tailscale

A Tailscale session is read-only. To let it act, follow [Read-only by default](../docker/README.md#read-only-by-default) in the Compose guide, in `/srv/krellbot/src/deploy/docker` on the droplet. Add `-f compose.override.yaml` to the first command, so the workstation uses the droplet's data:

```sh
docker compose -f compose.ssh.yaml -f compose.override.yaml -f compose.pinned.yaml up -d krellbot

# On your computer:
ssh -N -L 8765:127.0.0.1:8765 krellbot@<droplet-ip>
```

Open `http://127.0.0.1:8765`, then go to Settings → This computer → **Allow full control from Tailscale**. Then put the workstation back with `docker compose up -d krellbot`.

## Backups

Krellbot keeps its data in `/srv/krellbot/data` on the droplet.

- **With a volume** attached when you created the droplet, the data is on that volume. Setup formats the volume only if it's blank. Back it up with volume snapshots (Volumes → More → Take snapshot), or schedule them. Attach one volume at most. If it's missing at boot, Docker waits for it, so Krellbot never writes to the wrong disk.
- **Without a volume**, the data is on the droplet's own disk. Turn on droplet backups, or take droplet snapshots.

For a file you can download, stop the stack first:

```sh
cd /srv/krellbot/src/deploy/docker
docker compose stop
sudo tar czf ~/krellbot-data.tgz -C /srv/krellbot/data .
docker compose start
```

## Update

For an existing pinned installation, back up your paper data and record the current commit, tag and digest. Set `tag` and `digest` from the same owner-published release. Run as the Krellbot admin from the deployed checkout. Leave the old release in place until the updater runs.

```sh
cd /srv/krellbot/src
bash deploy/digitalocean/update.sh "${tag:?}" "${digest:?}"
```

The updater prepares a separate Git worktree and pulls the workstation, scheduler and Tailscale images there. A failed pull leaves both the boot checkout and its `.env` unchanged. Do not run `git checkout` or `docker compose build` by hand. Boot uses `docker compose up -d` from the deployed release.

After the pulls, the updater switches the checkout and pin, starts Compose without building or pulling, and checks both running image IDs against the requested digest. Success requires a healthy workstation and a fresh scheduler heartbeat since startup. If activation fails it attempts to restore the previous checkout and pin and restart the previous stack. Check the exit status and logs. A power loss during activation or failed rollback requires manual recovery from the recorded release and backup. The updater never rolls back paper data.

Your data stays in `/srv/krellbot/data`. Ubuntu's security updates install themselves every day. If you see "System restart required" when you log in, run `sudo reboot`: Krellbot starts again on its own. Docker's own updates come with `sudo apt update && sudo apt upgrade`.

## Tear down

1. In the Tailscale admin console, remove the machine. Revoke the auth key under Settings → Keys if it's still listed.
2. Destroy the droplet. Destroy its volume and snapshots too, unless you want to keep the data.

## What it costs

A droplet, plus a volume and snapshots if you add them. Check DigitalOcean's pricing. Paper trading uses public market data and needs no paid service.

## Paper only

The cloud lane runs paper strategies. Live trading stays refused in this release, whatever you set. Never turn on Tailscale Funnel, never open a port for Krellbot, and never put an exchange key in the user data.

## What the setup does

On first boot, `cloud-init.yaml`:

- creates the `krellbot` admin user with the SSH keys DigitalOcean adds, and passwordless sudo. It turns off password login, and root login once the keys are in place;
- turns on daily unattended security updates;
- sets the firewall to deny everything inbound except SSH. Tailscale needs no inbound port;
- installs Docker Engine and the Compose plugin from Docker's apt repository, after checking its signing key's fingerprint;
- stops containers from reading the metadata service;
- prepares `/srv/krellbot/data`, owned by uid 10001 with mode 0700, on the volume if one is attached;
- clones Krellbot at your tag into `/srv/krellbot/src`. It writes `.env` and the auth key (mode 0600) into `deploy/docker`, then deletes its staging copy;
- links in `compose.droplet.yaml` as `deploy/docker/compose.override.yaml`, which keeps the data in `/srv/krellbot/data`;
- pulls the pinned image and starts `deploy/docker/compose.yaml` through the `krellbot` systemd service, which also starts it after a reboot.

Nothing it installs listens on a public port.
