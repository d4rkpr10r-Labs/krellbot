"""Chat receives only predefined event labels. Destination credentials stay in the environment."""

from __future__ import annotations

import http.client
import json
import os
import re
from contextlib import closing

EVENTS = {
    "watchlist_unusual_activity": "Watchlist unusual activity",
    "kill_switch": "Kill switch engaged",
    "tick_failure": "Scheduled check failed",
    "scheduler_stale": "Scheduled check overdue",
    "feed_stale": "Stale feed",
    "entry_skipped": "Entry skipped",
    "rate_limited": "Venue rate limited",
    "needs_reconcile": "Reconciliation required",
    "unresolved_order_aging": "Order unresolved",
    "stop_price_unavailable": "Stop price unavailable",
    "restore_fence": "Restored home fenced",
    "store_fault": "Storage fault",
    "store_refused": "Storage refused",
    "intent_refused": "Order intent refused",
    "live_refused": "Live action refused",
    "metadata_refusal": "Market metadata refused",
}
CHANNELS = ("telegram", "discord", "slack")


def subscriptions(raw: object) -> dict[str, list[str]]:
    if not isinstance(raw, dict) or set(raw).difference(CHANNELS):
        raise ValueError("Invalid chat channels")
    selected = {}
    for name in CHANNELS:
        kinds = raw.get(name, [])
        if (
            not isinstance(kinds, list)
            or len(kinds) > len(EVENTS)
            or any(not isinstance(k, str) or k not in EVENTS for k in kinds)
        ):
            raise ValueError("Invalid chat event")
        selected[name] = list(dict.fromkeys(kinds))
    return selected


def _destination(channel: str) -> tuple[str, str, str] | None:
    if channel == "telegram":
        token = os.getenv("KRELLBOT_TELEGRAM_BOT_TOKEN", "")
        chat = os.getenv("KRELLBOT_TELEGRAM_CHAT_ID", "")
        if re.fullmatch(r"[0-9]+:[\w-]+", token, re.ASCII) and re.fullmatch(r"-?[0-9]+|@\w+", chat, re.ASCII):
            return "api.telegram.org", f"/bot{token}/sendMessage", chat
    if channel == "discord":
        url = os.getenv("KRELLBOT_DISCORD_WEBHOOK", "")
        match = re.fullmatch(r"https://discord\.com(/api/webhooks/[0-9]+/[\w.-]+)", url, re.ASCII)
        if match:
            return "discord.com", match[1], ""
    if channel == "slack":
        url = os.getenv("KRELLBOT_SLACK_WEBHOOK", "")
        match = re.fullmatch(r"https://hooks\.slack\.com(/services/[\w-]+/[\w-]+/[\w-]+)", url, re.ASCII)
        if match:
            return "hooks.slack.com", match[1], ""
    return None


def configured(channel: str) -> bool:
    return _destination(channel) is not None


def send(channel: str, label: str) -> bool:
    """HTTPS only. No redirects, proxy forwarding, URL logging or raw provider errors."""
    target = _destination(channel)
    if target is None or label not in EVENTS.values():
        return False
    host, path, chat = target
    text = f"Krellbot · {label}. Review in Operations."
    payload = {"content" if channel == "discord" else "text": text}
    if chat:
        payload["chat_id"] = chat
    with closing(http.client.HTTPSConnection(host, timeout=4)) as client:
        client.request("POST", path, body=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        response = client.getresponse()
        if channel == "discord":
            return response.status == 204
        if response.status != 200:
            return False
        body = response.read(16384)
        if channel == "slack":
            return body.strip() == b"ok"
        return json.loads(body).get("ok") is True
