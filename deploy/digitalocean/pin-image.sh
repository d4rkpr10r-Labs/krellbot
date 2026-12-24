#!/usr/bin/env bash
# Run from deploy/docker on the Droplet. Keep the old pin until the pull succeeds.
set -euo pipefail
umask 077
tag=${1:?Supply a release tag}
digest=${2:?Supply its published sha256 digest}
[[ $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?$ && $digest =~ ^sha256:[0-9a-f]{64}$ ]] ||
  { echo 'Invalid release tag or image digest' >&2; exit 1; }
[[ -f .env && -f compose.override.yaml && -f compose.pinned.yaml ]] ||
  { echo 'Missing Droplet configuration' >&2; exit 1; }
release=$(git rev-parse --verify "refs/tags/$tag^{commit}")
current=$(git rev-parse --verify HEAD)
[[ $release == "$current" ]] ||
  { echo 'Check out the matching release tag first' >&2; exit 1; }

# Shell variables have precedence over Compose env files.
unset COMPOSE_FILE KRELLBOT_IMAGE KRELLBOT_RELEASE KRELLBOT_SHA256
pending=$(mktemp .env.pending.XXXXXXXX)
trap 'rm -f "$pending"' EXIT
grep -vE '^(COMPOSE_FILE|KRELLBOT_IMAGE|KRELLBOT_RELEASE|KRELLBOT_SHA256)=' .env >"$pending"
printf '\nCOMPOSE_FILE=compose.yaml:compose.override.yaml:compose.pinned.yaml\nKRELLBOT_RELEASE=%s\nKRELLBOT_SHA256=%s\n' \
  "$tag" "${digest#sha256:}" >>"$pending"
docker compose --env-file "$pending" config --quiet
docker compose --env-file "$pending" pull krellbot scheduler
mv "$pending" .env
