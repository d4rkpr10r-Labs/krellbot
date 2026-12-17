"""A collected activity alert must still belong to the saved watch at dispatch."""

from unittest.mock import Mock

import pytest

from krellbot import notifications
from krellbot.application import alerts
from krellbot.application.capture import CaptureService
from krellbot.application.watchlist import change_watchlist
from tests.test_capture_watch_alerts import kalshi
from tests.test_chat_alert_delivery import WATCH, _subscribe
from tests.test_observation_capture import NOW, watch


@pytest.mark.parametrize("resave", [False, True])
def test_unwatch_cancels_collected_and_failed_delivery(tmp_path, monkeypatch, resave):
    clock = NOW
    monkeypatch.setattr("time.time_ns", lambda: clock * 1000000)
    _subscribe(tmp_path, {"discord": [WATCH]})
    watch(tmp_path)

    def read(home, provider, key):
        return kalshi(key, clock, delta=10 if clock > NOW else 0)

    service = CaptureService(tmp_path, reader=read, clock_ms=lambda: clock)
    assert service.run_once({"kalshi": 1})["captured"] == 1
    clock += 15000
    assert service.run_once({"kalshi": 1})["captured"] == 1
    now = clock // 1000
    collected = alerts.collect(tmp_path, now=now)
    assert [a.kind for a in collected] == [WATCH]
    sender = Mock()
    sender.notify.side_effect = OSError("offline")
    assert notifications.maybe_notify(tmp_path, collected, notifier=sender, now=now) == 0
    sender.notify.assert_called_once()
    sender.reset_mock(side_effect=True)
    change_watchlist(tmp_path, {"action": "remove", "provider": "kalshi", "market_id": "KX-0"})
    if resave:
        watch(tmp_path)
    later = now + notifications.RETRY_SECONDS + 1
    for batch in (collected, alerts.collect(tmp_path, now=later)):
        assert notifications.maybe_notify(tmp_path, batch, notifier=sender, now=later) == 0
    sender.notify.assert_not_called()


def test_first_destination_can_remove_watch_before_second_dispatch(tmp_path, monkeypatch):
    clock = NOW
    monkeypatch.setattr("time.time_ns", lambda: clock * 1000000)
    _subscribe(tmp_path, {"discord": [WATCH], "slack": [WATCH]})
    watch(tmp_path)

    def read(home, provider, key):
        return kalshi(key, clock, delta=10 if clock > NOW else 0)

    service = CaptureService(tmp_path, reader=read, clock_ms=lambda: clock)
    assert service.run_once({"kalshi": 1})["captured"] == 1
    clock += 15000
    assert service.run_once({"kalshi": 1})["captured"] == 1
    collected = alerts.collect(tmp_path, now=clock // 1000)
    sender = Mock()

    def unwatch(**kwargs):
        change_watchlist(tmp_path, {"action": "remove", "provider": "kalshi", "market_id": "KX-0"})

    sender.notify.side_effect = unwatch
    assert notifications.maybe_notify(tmp_path, collected, notifier=sender, now=clock // 1000) == 1
    sender.notify.assert_called_once()
