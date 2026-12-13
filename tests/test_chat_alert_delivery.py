"""Opted-in messages go only to their provider. Every HTTP call is faked."""

import json
from unittest.mock import MagicMock

import pytest

from krellbot import notifications
from krellbot.application import alerts

SECRET = "seeded-secret"
WATCH = "watchlist_unusual_activity"
EVENT = {"kind": WATCH, "id": "event1", "code": "private-note", "first_ts": 1}
KILL = {"kind": "kill_switch", "id": "kill", "first_ts": 2}


@pytest.fixture
def https(monkeypatch):
    monkeypatch.setenv("KRELLBOT_TELEGRAM_BOT_TOKEN", f"123:{SECRET}")
    monkeypatch.setenv("KRELLBOT_TELEGRAM_CHAT_ID", "-456")
    monkeypatch.setenv("KRELLBOT_DISCORD_WEBHOOK", f"https://discord.com/api/webhooks/123/{SECRET}")
    monkeypatch.setenv("KRELLBOT_SLACK_WEBHOOK", f"https://hooks.slack.com/services/T1/B2/{SECRET}")
    connections = {}

    def connect(host, *, timeout):
        assert 0 < timeout <= 5
        if host in connections:
            return connections[host]
        connection = connections[host] = MagicMock()
        response = connection.getresponse.return_value
        response.status = 204 if host == "discord.com" else 200
        response.read.return_value = b'{"ok":true}' if host == "api.telegram.org" else b"ok"
        return connection

    monkeypatch.setattr("http.client.HTTPSConnection", connect)
    return connections


def test_channel_selection_payloads_and_deduplication(home, https):
    rows = [EVENT, KILL]
    assert notifications.maybe_notify(home, rows) == 0
    subscriptions = {"telegram": [WATCH], "discord": ["kill_switch"], "slack": [WATCH]}
    settings = notifications.update_settings(home, {"chat_events": subscriptions})
    assert settings["chat_events"] == subscriptions
    assert notifications.maybe_notify(home, rows) == 3
    assert notifications.maybe_notify(home, rows) == 0
    for host, key, kind in [
        ("api.telegram.org", "text", WATCH),
        ("discord.com", "content", "kill_switch"),
        ("hooks.slack.com", "text", WATCH),
    ]:
        request = https[host].request
        request.assert_called_once()
        assert request.call_args.args[0] == "POST"
        payload = json.loads(request.call_args.kwargs["body"])
        assert kind.replace("_", " ") in payload[key].lower()
        assert "private-note" not in str(payload)
        if host == "api.telegram.org":
            assert payload["chat_id"] == "-456"
        https[host].close.assert_called_once()
    assert SECRET not in str(settings)


def test_no_redirects_no_retries_after_opt_out_and_no_credentials_in_logs(home, https, caplog):
    subscriptions = {"slack": [WATCH], "telegram": [WATCH]}
    notifications.update_settings(home, {"chat_events": subscriptions})
    assert notifications.maybe_notify(home, [KILL], now=1) == 0
    assert not https
    assert notifications.maybe_notify(home, [EVENT], now=2) == 2
    https["hooks.slack.com"].request.side_effect = OSError(SECRET)
    https["api.telegram.org"].request.side_effect = ValueError(SECRET)
    new = dict(EVENT, first_ts=3)
    assert notifications.maybe_notify(home, [new], now=3) == 0
    status = notifications.delivery_status(home)
    assert status["chat_channels"]["slack"]["pending"] == 1
    assert status["chat_channels"]["telegram"]["last_failure"]["code"] == "chat_delivery_failed"
    assert notifications.maybe_notify(home, [new], now=4) == 0
    notifications.update_settings(home, {"chat_events": {"slack": [], "telegram": []}})
    assert not notifications.delivery_enabled(home)
    assert notifications.maybe_notify(home, [new], now=200) == 0
    for connection in https.values():
        assert connection.request.call_count == 2
    assert SECRET not in caplog.text + str(status) + "".join(p.read_text() for p in home.rglob("*.json"))


@pytest.mark.parametrize("status", [302, 429, 500])
def test_redirects_and_errors_are_failures(home, https, status):
    notifications.update_settings(home, {"chat_events": {"discord": [WATCH]}})
    assert notifications.maybe_notify(home, [EVENT]) == 1
    connection = https["discord.com"]
    connection.getresponse.return_value.status = status
    assert notifications.maybe_notify(home, [dict(EVENT, first_ts=3)]) == 0
    assert connection.request.call_count == 2
    assert notifications.delivery_status(home)["chat_channels"]["discord"]["last_failure"]


def test_invalid_settings_and_foreign_endpoints_fail_closed(home, https, monkeypatch):
    monkeypatch.setenv("KRELLBOT_DISCORD_WEBHOOK", "https://discord.com.evil/api/webhooks/123/abc")
    for bad in [{"telegram": WATCH}, {"discord": ["secret"]}, {"webhook": []}, {"slack": [1]}]:
        with pytest.raises(ValueError):
            notifications.update_settings(home, {"chat_events": bad})
    notifications.update_settings(home, {"chat_events": {"discord": [WATCH]}})
    assert not notifications.get_settings(home)["chat_configured"]["discord"]
    assert notifications.maybe_notify(home, [EVENT]) == 0
    assert not https


def test_operation_freeze_uses_selected_destinations(home, https):
    from krellbot.application import live_gate

    live_gate.engage_kill(home, reason="private", now=1000)
    notifications.update_settings(home, {"chat_events": {"telegram": ["kill_switch"], "slack": [WATCH]}})
    assert notifications.maybe_notify(home, alerts.collect(home, now=1001)) == 1
    assert list(https) == ["api.telegram.org"]


def test_watched_market_needs_two_matching_ordered_observations(home, https):
    from krellbot.application.watch_activity import record_watch_activity

    notifications.update_settings(home, {"chat_events": {"discord": [WATCH]}})
    prior = {
        "provider": "kalshi",
        "market_id": "KXTEST",
        "observed_at_ms": 1000,
        "yes_bids": [{"price": "0.45", "quantity": "2"}],
        "yes_asks": [{"price": "0.55", "quantity": "1"}],
    }
    latest = {
        **prior,
        "observed_at_ms": 2000,
        "yes_bids": [{"price": "0.55", "quantity": "1"}],
        "yes_asks": [{"price": "0.65", "quantity": "1"}],
    }
    for invalid in (
        dict(latest, market_id="other"),
        dict(latest, yes_bids=[]),
        prior,
        dict(prior, observed_at_ms=2000),
    ):
        record_watch_activity(home, "kalshi", "KXTEST", prior, invalid)
    assert not alerts.collect(home, now=2)
    record_watch_activity(home, "kalshi", "KXTEST", prior, latest)
    collected = alerts.collect(home, now=2)
    assert collected[0].kind == WATCH
    assert collected[0].pair == "KXTEST"
    assert notifications.maybe_notify(home, collected) == 1
    alerts.acknowledge(home, collected[0].id, now=2)
    assert notifications.maybe_notify(home, alerts.collect(home, now=3)) == 0
    assert not alerts.collect(home, now=86403)
