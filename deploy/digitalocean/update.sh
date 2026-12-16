#!/usr/bin/env bash
# Run as the Droplet admin from /srv/krellbot/src. Stage all pulls off the boot path.
set -euo pipefail
umask 077
tag=${1:?Supply the new release tag}
digest=${2:?Supply its published sha256 digest}
[[ $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?$ && $digest =~ ^sha256:[0-9a-f]{64}$ ]] ||
  { echo "Invalid release or digest" >&2; exit 1; }
unset COMPOSE_FILE KRELLBOT_IMAGE KRELLBOT_RELEASE KRELLBOT_SHA256
root=$PWD
stack=$root/deploy/docker
[[ -f $stack/.env && -f $stack/compose.override.yaml && -f $stack/compose.pinned.yaml ]]
exec 9>"$stack/.env.pending.lock"
flock -n 9 || { echo "Another update is running" >&2; exit 1; }
git diff --quiet HEAD -- || { echo "Local edits in deployed checkout" >&2; exit 1; }
git fetch --tags
old=$(git rev-parse --verify HEAD)
candidate=$(git rev-parse --verify "refs/tags/$tag^{commit}")
scratch=$(mktemp -d)
staged=$scratch/release
pending=$(mktemp "$stack/.env.pending.XXXXXXXX")
switching=false
cleanup() {
  local result=$?
  trap - EXIT
  cd "$root"
  if [[ $switching == true ]]; then
    echo "Activation failed. Restoring previous release $old" >&2
    git checkout --detach "$old"
    cp "$scratch/previous.env" "$pending"
    mv "$pending" "$stack/.env"
    (cd "$stack" && docker compose up -d --no-build --pull never --wait --wait-timeout 120)
  fi
  rm -f "$pending"
  if [[ -d $staged ]]; then git worktree remove --force "$staged"; fi
  rm -f "$scratch/previous.env"
  rmdir "$scratch"
  exit "$result"
}
trap cleanup EXIT
git worktree add --detach "$staged" "$candidate"
cp "$stack/.env" "$scratch/previous.env"
(
  cd "$staged/deploy/docker"
  cp "$scratch/previous.env" .env
  ln -s ../digitalocean/compose.droplet.yaml compose.override.yaml
  ln -s "$stack/secrets" secrets
  bash ../digitalocean/pin-image.sh "$tag" "$digest"
  docker compose pull tailscale
  cp .env "$pending"
)

activate() {
  switching=true
  git checkout --detach "$candidate"
  mv "$pending" "$stack/.env"
  cd "$stack"
  docker compose up -d --no-build --pull never --wait --wait-timeout 120
  expected=$(docker image inspect --format '{{.Id}}' "ghcr.io/d4rkpr10r-labs/krellbot@$digest")
  [[ -n $expected ]]
  for service in krellbot scheduler; do
    id=$(docker compose ps -q "$service")
    [[ -n $id && $(docker inspect --format '{{.State.Running}} {{.Image}}' "$id") == "true $expected" ]] ||
      { echo "$service is not running the pinned image" >&2; return 1; }
    if [[ $service == krellbot ]]; then
      [[ $(docker inspect --format '{{.State.Health.Status}}' "$id") == healthy ]] ||
        { echo "Workstation not healthy" >&2; return 1; }
    else
      started=$(docker inspect --format '{{.State.StartedAt}}' "$id")
      docker exec "$id" python -c '
import datetime, json, sys, time
start = int(datetime.datetime.fromisoformat(sys.argv[1].replace("Z", "+00:00")).timestamp())
for _ in range(30):
    try:
        with open("/data/service/scheduler_heartbeat.json") as f:
            beat = json.load(f)
        now = int(time.time())
        if beat.get("kind") == "container" and max(start, now - 7200) <= beat["updated_at"] <= now:
            break
    except (OSError, ValueError, KeyError):
        pass
    time.sleep(1)
else:
    sys.exit("No fresh scheduler heartbeat since container startup")
' "$started"
    fi
  done
  switching=false
  echo "Verified workstation and scheduler on $tag@$digest"
}
activate
