"""Exercise the actual watch producer and both production alert representations."""

import json
from unittest.mock import Mock

import pytest

from krellbot import notifications
from krellbot.application import alerts, operations, watchlist
from krellbot.application.capture import CaptureService
from tests.test_capture_watch_alerts import kalshi
from tests.test_chat_alert_delivery import WATCH, _subscribe
from tests.test_observation_capture import NOW, watch


@pytest.mark.parametrize("missing", ["watchlist", "marker", "legacy"])
def test_capture_binds_generation_and_both_delivery_paths_fail_closed(tmp_path, monkeypatch, missing):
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
    (marker,) = (tmp_path / "run" / "watch-activity").glob("*.json")
    raw = json.loads(marker.read_bytes())
    assert raw == ["kalshi", "KX-0", clock, NOW]
    assert type(raw[3]) is int
    if missing == "legacy":
        marker.write_text(json.dumps(raw[:3]))
    collected = alerts.collect(tmp_path, now=now)
    operations_rows = operations.operations_view(tmp_path, now=now)["alerts"]
    assert [row.to_dict() for row in collected] == operations_rows
    (row,) = operations_rows
    assert (row["kind"], row["venue"], row["pair"]) == (WATCH, "kalshi", "KX-0")
    if missing == "watchlist":
        watchlist.watch_path(tmp_path).unlink()
    elif missing == "marker":
        marker.unlink()
    for batch in (collected, operations_rows):
        sender = Mock()
        assert notifications.maybe_notify(tmp_path, batch, now=now, notifier=sender) == 0
        sender.notify.assert_not_called()
