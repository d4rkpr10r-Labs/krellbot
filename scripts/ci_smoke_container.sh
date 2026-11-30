#!/usr/bin/env bash
# Build the Krellbot image, run it, and check its contract from inside the
# container's own network namespace:
#   1. the workstation answers on 127.0.0.1:8765 and listens nowhere else;
#   2. a request with a non-loopback Host header is refused;
#   3. after it writes (a session seeds the demo fixture and exports the
#      home) and a settle time, nothing is written outside /data (docker diff).
# It also checks that the process runs as uid 10001, the health check
# passes, and with both Tailscale settings the workstation still binds
# loopback only and asks for the Tailscale owner login (placeholder values;
# no Tailscale is contacted).
#
# Exits non-zero on any failure. Needs a running Docker daemon. It publishes
# no port and never pushes the image.
#
# Settings:
#   KRELLBOT_SMOKE_IMAGE            image tag to build (default krellbot:smoke)
#   KRELLBOT_SMOKE_SETTLE_SECONDS   wait before docker diff (default 60)
#   KRELLBOT_SMOKE_BUILD_FLAGS      extra docker build flags, word-split
set -euo pipefail

IMAGE="${KRELLBOT_SMOKE_IMAGE:-krellbot:smoke}"
SETTLE_SECONDS="${KRELLBOT_SMOKE_SETTLE_SECONDS:-60}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NAME="krellbot-smoke-$$"
TS_NAME="krellbot-smoke-ts-$$"
VOLUME="krellbot-smoke-data-$$"
LOOPBACK_HOST="127.0.0.1:8765"
FOREIGN_HOST="krellbot.example.com"

# The image has no curl; its own Python stdlib client makes the request from
# inside the container. It prints the status line, then the body.
PROBE='import http.client, sys
c = http.client.HTTPConnection("127.0.0.1", 8765, timeout=5)
c.putrequest("GET", sys.argv[1], skip_host=True)
c.putheader("Host", sys.argv[2])
c.endheaders()
r = c.getresponse()
print(r.status)
print(r.read().decode("utf-8", "replace"))'

# Make the workstation write, as a browser would: redeem the one-time
# bootstrap token, then seed the labelled demo fixture (a write into the
# home) and export the home (a write through a temporary folder). Prints one
# "path status" line per call. The token is never printed.
WRITES='import http.client, json, re
HOST, ORIGIN = "127.0.0.1:8765", "http://127.0.0.1:8765"
def call(method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", 8765, timeout=60)
    h = {"Host": HOST, **(headers or {})}
    data = None if body is None else json.dumps(body).encode()
    if data is not None:
        h["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    return r.status, r.getheader("Set-Cookie") or "", r.read()
_, _, html = call("GET", "/")
token = re.search(rb"name=\"krellbot-bootstrap\" content=\"([^\"]+)\"", html).group(1).decode()
status, cookie, body = call("POST", "/api/v1/session/bootstrap", {"token": token}, {"Origin": ORIGIN})
print("/api/v1/session/bootstrap", status)
session = re.search(r"krellbot_session=([^;]+)", cookie).group(1)
auth = {"Origin": ORIGIN, "Cookie": "krellbot_session=" + session, "X-Krellbot-CSRF": json.loads(body)["csrf_token"]}
for path, payload in (("/api/v1/demo-fixture/seed", {"confirm": True}), ("/api/v1/home/export", {})):
    print(path, call("POST", path, payload, auth)[0])'

# Every LISTEN socket in the container, as "address:port", from /proc.
LISTENERS='import ipaddress
for name in ("/proc/net/tcp", "/proc/net/tcp6"):
    try:
        rows = open(name).read().splitlines()[1:]
    except OSError:
        continue
    for row in rows:
        f = row.split()
        if f[3] != "0A":
            continue
        addr, port = f[1].split(":")
        raw = bytes.fromhex(addr)
        if len(raw) == 4:
            ip = ipaddress.IPv4Address(raw[::-1])
        else:
            ip = ipaddress.IPv6Address(b"".join(raw[i:i + 4][::-1] for i in range(0, 16, 4)))
        print(f"{ip}:{int(port, 16)}")'

status=0
fail() {
  echo "FAIL: $*" >&2
  status=1
}

cleanup() {
  local rc=$? c
  for c in "$NAME" "$TS_NAME"; do
    if { [ "$rc" -ne 0 ] || [ "$status" -ne 0 ]; } && docker inspect "$c" >/dev/null 2>&1; then
      echo "--- $c logs ---" >&2
      docker logs "$c" >&2 || true
    fi
  done
  docker rm -f -v "$NAME" "$TS_NAME" >/dev/null 2>&1 || true
  docker volume rm "$VOLUME" >/dev/null 2>&1 || true
}
trap cleanup EXIT

# probe [container] path host
probe() {
  local target="$NAME"
  if [ "$#" -eq 3 ]; then
    target="$1"
    shift
  fi
  docker exec "$target" python -c "$PROBE" "$1" "$2"
}

echo "== build $IMAGE"
# shellcheck disable=SC2086 # extra build flags are word-split on purpose
docker build ${KRELLBOT_SMOKE_BUILD_FLAGS:-} -t "$IMAGE" "$ROOT"

echo "== run (no published ports, /data on a fresh volume)"
docker volume create "$VOLUME" >/dev/null
docker run -d --name "$NAME" -v "$VOLUME:/data" "$IMAGE" >/dev/null

ready=""
for _ in $(seq 1 60); do
  if out="$(probe /api/v1/capabilities "$LOOPBACK_HOST" 2>/dev/null)" && [ "$(head -n1 <<<"$out")" = "200" ]; then
    ready=1
    break
  fi
  if [ "$(docker inspect -f '{{.State.Running}}' "$NAME")" != "true" ]; then
    break
  fi
  sleep 1
done
if [ -z "$ready" ]; then
  fail "the workstation did not answer on $LOOPBACK_HOST"
  exit 1
fi

echo "== 1. answers on loopback, listens nowhere else"
caps="$(probe /api/v1/capabilities "$LOOPBACK_HOST")"
echo "GET /api/v1/capabilities -> $(head -n1 <<<"$caps") $(tail -n +2 <<<"$caps")"
if ! grep -q '"live_orders":false' <<<"$caps"; then
  fail "capabilities does not report live_orders false"
fi
index="$(probe / "$LOOPBACK_HOST")"
echo "GET / -> $(head -n1 <<<"$index")"
if [ "$(head -n1 <<<"$index")" != "200" ] || ! grep -q '<div id="root"' <<<"$index"; then
  fail "the workstation shell is not served at /"
fi
listeners="$(docker exec "$NAME" python -c "$LISTENERS" | sort -u)"
echo "listening: $(tr '\n' ' ' <<<"$listeners")"
if [ "$listeners" != "$LOOPBACK_HOST" ]; then
  fail "expected one listener on $LOOPBACK_HOST, got: $listeners"
fi
uid="$(docker exec "$NAME" python -c 'import os; print(os.stat("/proc/1").st_uid, os.getuid())')"
echo "uid (pid 1, exec): $uid"
if [ "$uid" != "10001 10001" ]; then
  fail "the container does not run as uid 10001"
fi

echo "== 2. refuses a non-loopback Host header"
foreign="$(probe /api/v1/capabilities "$FOREIGN_HOST")"
echo "GET /api/v1/capabilities (Host: $FOREIGN_HOST) -> $(head -n1 <<<"$foreign") $(tail -n +2 <<<"$foreign")"
if [ "$(head -n1 <<<"$foreign")" != "403" ]; then
  fail "a non-loopback Host header was not refused"
fi

echo "== 3. writes only under /data"
writes="$(docker exec "$NAME" python -c "$WRITES")"
echo "$writes"
if grep -qv ' 200$' <<<"$writes"; then
  fail "a session write did not return 200"
fi
echo "settling ${SETTLE_SECONDS}s"
sleep "$SETTLE_SECONDS"
if [ "$(docker inspect -f '{{.State.Running}}' "$NAME")" != "true" ]; then
  fail "the container stopped"
fi
written="$(docker exec "$NAME" sh -c 'ls -A /data')"
echo "/data holds: $(tr '\n' ' ' <<<"$written")"
if [ -z "$written" ]; then
  fail "nothing was written under /data"
fi
diff_out="$(docker diff "$NAME")"
outside="$(grep -Ev '^[ACD] /data(/|$)' <<<"$diff_out" || true)"
echo "docker diff outside /data: ${outside:-<none>}"
if [ -n "$outside" ]; then
  fail "the container wrote outside /data"
fi

health="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$NAME")"
echo "health: $health"
if [ "$health" != "healthy" ]; then
  fail "the health check is not healthy"
fi

echo "== Tailscale settings: still loopback only, owner login required"
docker run -d --name "$TS_NAME" \
  -e KRELLBOT_TAILSCALE_ORIGIN=https://smoke.example-tailnet.ts.net \
  -e KRELLBOT_TAILSCALE_USER=smoke@example.com \
  "$IMAGE" >/dev/null
ts_out=""
for _ in $(seq 1 60); do
  if ts_out="$(probe "$TS_NAME" /api/v1/capabilities "$LOOPBACK_HOST" 2>/dev/null)"; then
    break
  fi
  if [ "$(docker inspect -f '{{.State.Running}}' "$TS_NAME")" != "true" ]; then
    break
  fi
  sleep 1
done
echo "GET /api/v1/capabilities -> $(head -n1 <<<"$ts_out") $(tail -n +2 <<<"$ts_out")"
if [ "$(head -n1 <<<"$ts_out")" != "403" ] || ! grep -q 'Tailscale owner login required' <<<"$ts_out"; then
  fail "with Tailscale settings, a plain loopback request was not sent to the owner login"
fi
ts_listeners="$(docker exec "$TS_NAME" python -c "$LISTENERS" | sort -u)"
echo "listening: $(tr '\n' ' ' <<<"$ts_listeners")"
if [ "$ts_listeners" != "$LOOPBACK_HOST" ]; then
  fail "with Tailscale settings, expected one listener on $LOOPBACK_HOST, got: $ts_listeners"
fi
if docker exec "$TS_NAME" /usr/local/bin/krellbot-healthcheck; then
  echo "health check: passes"
else
  fail "the health check fails with Tailscale settings"
fi

if [ "$status" -ne 0 ]; then
  echo "container smoke: FAILED" >&2
  exit 1
fi
echo "container smoke: PASSED"
