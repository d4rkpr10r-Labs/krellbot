# Krellbot workstation image (paper only).
#
# The workstation listens on 127.0.0.1:8765 inside the container and nowhere
# else. There is no EXPOSE and no --host. Reach it from the same network
# namespace: a Tailscale container that shares it (Tailscale Serve, read-only
# by default), or an SSH tunnel to a host that runs it with host networking.
#
# Optional settings, both or neither:
#   KRELLBOT_TAILSCALE_ORIGIN  your machine's HTTPS origin, e.g. https://box.your-tailnet.ts.net
#   KRELLBOT_TAILSCALE_USER    your exact Tailscale login, e.g. you@example.com
# When both are set, the entrypoint passes them as --tailscale-origin and
# --tailscale-user. When only one is set, it refuses to start.
#
# Data lives in the /data volume (KRELLBOT_HOME=/data). The image runs as
# uid:gid 10001:10001. A bind-mounted /data must be owned by 10001, mode 0700.
# KRELLBOT_ENABLE_LIVE is 0, and the entrypoint keeps it 0.
#
# The health check reads GET /api/v1/capabilities on 127.0.0.1:8765, the
# workstation's session-free loopback read: 200 with "live_orders": false.
# With the Tailscale options set, every request needs the Tailscale owner
# login, so there the healthy answer is the workstation's own 403.
#
# Scheduled ticks: run a second container from this image on the same /data
# volume, with its command set to `krellbot service run --container`. It ticks
# paper runs hourly at :01 UTC and runs the 15-minute heartbeat.
#
# Build with BuildKit (the default since Docker 23):  docker build -t krellbot .

FROM node:24.22.3-bookworm-slim@sha256:873f586f3794f52281bd039bf02c048a0be08fde619338f9941bad1eb6b34530 AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --include=dev --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13.18-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS engine
COPY --from=ghcr.io/astral-sh/uv:0.11.32@sha256:df4cae8f3a96d175e2e5f992e597550000edbe78fdc2594d5cd8de1a217f504c /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.13
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src/ ./src/
# The project installs editable from /app/src, so the workstation finds its
# shell at /app/frontend/dist by default and needs no --dist.
RUN uv sync --frozen --no-dev && python -m compileall -q src

FROM python:3.13.18-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
RUN groupadd --system --gid 10001 krellbot \
    && useradd --system --uid 10001 --gid 10001 --home-dir /data --no-create-home --shell /usr/sbin/nologin krellbot \
    && install -d -o 10001 -g 10001 -m 0700 /data
COPY --from=engine /app /app
COPY --from=frontend /build/frontend/dist /app/frontend/dist
COPY --chmod=0755 <<'EOF' /usr/local/bin/krellbot-entrypoint
#!/bin/sh
# Start the workstation on 127.0.0.1:8765, paper only. Extra arguments are ignored.
set -eu
export KRELLBOT_ENABLE_LIVE=0
origin="${KRELLBOT_TAILSCALE_ORIGIN:-}"
user="${KRELLBOT_TAILSCALE_USER:-}"
if [ -n "$origin" ] && [ -n "$user" ]; then
  exec krellbot workstation --port 8765 --tailscale-origin "$origin" --tailscale-user "$user"
fi
if [ -n "$origin" ] || [ -n "$user" ]; then
  echo "Set both KRELLBOT_TAILSCALE_ORIGIN and KRELLBOT_TAILSCALE_USER, or neither." >&2
  exit 2
fi
exec krellbot workstation --port 8765
EOF
COPY --chmod=0755 <<'EOF' /usr/local/bin/krellbot-healthcheck
#!/usr/local/bin/python3
"""Exit 0 when the workstation answers on 127.0.0.1:8765, else 1."""
import http.client
import json
import os
import sys

try:
    conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=4)
    conn.request("GET", "/api/v1/capabilities")
    resp = conn.getresponse()
    body = resp.read()
except OSError:
    sys.exit(1)
if os.environ.get("KRELLBOT_TAILSCALE_ORIGIN") and os.environ.get("KRELLBOT_TAILSCALE_USER"):
    sys.exit(0 if resp.status == 403 and b"Tailscale owner login required" in body else 1)
try:
    sys.exit(0 if resp.status == 200 and json.loads(body).get("live_orders") is False else 1)
except ValueError:
    sys.exit(1)
EOF
ENV PATH=/app/.venv/bin:$PATH \
    HOME=/data \
    KRELLBOT_HOME=/data \
    KRELLBOT_ENABLE_LIVE=0 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
VOLUME ["/data"]
USER 10001:10001
WORKDIR /data
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["/usr/local/bin/krellbot-healthcheck"]
CMD ["/usr/local/bin/krellbot-entrypoint"]
