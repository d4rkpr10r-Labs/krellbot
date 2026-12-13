"""Consecutive saved public captures drive opt-in delivery. No live services."""

import pytest

from krellbot import notifications
from krellbot.application import alerts, observation_scheduler, watch_activity
from krellbot.application.capture import CaptureService
from krellbot.application.watchlist import change_watchlist
from krellbot.predictions.replay import capture
from tests.test_chat_alert_delivery import WATCH, _subscribe
from tests.test_observation_capture import NOW, sample, watch
from tests.test_polymarket_public_binary_markets import Transport


def kalshi(key, at, *, revision="rules v1", delta=10):
    data = sample(key, at, rules=revision)
    data["source"] = "Kalshi public data"
    raw = data["observations"][0]
    raw["market"]["open_ts_ms"] = NOW - 1000
    for name, price in (
        ("yes_bids", 40 - delta),
        ("yes_asks", 50 - delta),
        ("no_bids", 50 + delta),
        ("no_asks", 60 + delta),
    ):
        raw["book"][name][0]["price"] = f"0.{price:02d}"
    return data


def test_public_capture_drives_one_scoped_alert_across_restart(tmp_path, monkeypatch):
    clock = NOW
    monkeypatch.setattr("time.time_ns", lambda: clock * 1000000)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("krellbot.paths.home", lambda: tmp_path)
    _subscribe(tmp_path, {"discord": [WATCH]})
    watch(tmp_path)
    sent = []

    def send(self, **kwargs):
        sent.append(kwargs)

    def read(self, home, provider, key):
        return kalshi(key, clock, delta=10 if clock > NOW else 0)

    monkeypatch.setattr(observation_scheduler.ObservationScheduler, "_capture", read)
    monkeypatch.setattr(notifications, "default_notifier", lambda _: type("Fake", (), {"notify": send})())
    monkeypatch.setattr(observation_scheduler.time, "time", lambda: clock / 1000)
    assert observation_scheduler.main(["--once"]) == 0
    assert not sent
    clock += 15000
    assert observation_scheduler.main(["--once"]) == 0
    (alert,) = (a for a in alerts.collect(tmp_path, now=clock // 1000) if a.kind == WATCH)
    assert alert.pair == "KX-0"
    assert [msg["channel"] for msg in sent] == ["discord"]
    assert observation_scheduler.main(["--once"]) == 0
    assert len(sent) == 1


def test_poly_uses_native_book_time_and_never_sends_from_capture(tmp_path, monkeypatch):
    now = NOW
    monkeypatch.setattr("time.time_ns", lambda: now * 1000000)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    change_watchlist(tmp_path, {"provider": "polymarket", "action": "save", "market_id": "123", "title": "Local"})
    transport = Transport()
    service = CaptureService(tmp_path, reader=lambda *args: capture(*args, transport=transport))
    assert service.run_once({"polymarket": 1})["captured"] == 1
    now += 15000
    transport.yes["timestamp"] = str(now - 25)
    transport.no["timestamp"] = str(now - 300)
    transport.yes["bids"][1]["price"] = "0.35"
    transport.yes["asks"][1]["price"] = "0.42"
    assert service.run_once({"polymarket": 1})["captured"] == 1
    assert list(watch_activity.recent_activity(tmp_path, now // 1000)) == [("polymarket", "123", (now - 300) // 1000)]


@pytest.mark.parametrize(
    "case",
    [
        "scan_only",
        "resaved",
        "removed_during_read",
        "replaced_during_read",
        "gap",
        "terms",
        "small",
        "fixture",
        "identical",
        "unavailable",
    ],
)
def test_only_adjacent_comparable_watched_quotes_count(tmp_path, monkeypatch, case):
    clock = NOW
    monkeypatch.setattr("time.time_ns", lambda: clock * 1000000)
    keys = [("kalshi", "KX-0")] if case == "scan_only" else None
    if not keys:
        watch(tmp_path)

    def read(home, provider, key):
        if case in ("removed_during_read", "replaced_during_read") and clock > NOW:
            change_watchlist(home, {"action": "remove", "provider": provider, "market_id": key})
            if case == "replaced_during_read":
                watch(home)
        changed = case == "terms" and clock > NOW
        data = kalshi(
            key,
            clock,
            revision="changed" if changed else "rules v1",
            delta=0 if clock == NOW else 9 if case == "small" else 10,
        )
        if case == "fixture":
            data["source"] = "Fixture"
        if case == "identical":
            data["observations"][0]["book"]["observed_at_ms"] = NOW
        return data

    svc = CaptureService(tmp_path, reader=read, clock_ms=lambda: clock)
    assert svc.run_once({"kalshi": 1}, keys=keys)["captured"] == 1
    clock += 30000 if case == "gap" else 15000
    if case == "resaved":
        change_watchlist(tmp_path, {"action": "remove", "provider": "kalshi", "market_id": "KX-0"})
        watch(tmp_path)
    if case == "unavailable":
        (tmp_path / "run" / "watch-activity").write_text("not a directory")
    assert svc.run_once({"kalshi": 1}, keys=keys)["captured"] == 1
    assert not list(watch_activity.recent_activity(tmp_path, clock // 1000))
