"""A future file time must neither flood Operations nor hide a new failure."""

import os

import pytest

from krellbot import license as kb_license
from krellbot import notifications
from krellbot.application import alerts
from tests.test_stale_alert_notifies_once_per_occurrence import _write_last_error

NOW = 1_700_000_000


def _write(home, kind, when):
    if kind == alerts.KIND_TICK_FAILURE:
        _write_last_error(home, "tick exited rc=1", written_at=when)
    else:
        path = kb_license.cache_path(home)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"{")
        os.utime(path, (when, when))


@pytest.mark.parametrize("kind", [alerts.KIND_TICK_FAILURE, alerts.KIND_LICENSE_CACHE_BROKEN])
def test_future_write_notifies_once_and_acknowledges_only_that_write(home, kind):
    notifications.update_settings(home, {"desktop_enabled": True})
    notifier = notifications.FakeNotifier()

    def poll(now):
        rows = alerts.collect(home, now=now)
        notifications.maybe_notify(home, rows, notifier=notifier, now=now)
        return next(row for row in rows if row.kind == kind)

    _write(home, kind, NOW - 100)
    old = poll(NOW - 50)
    alerts.acknowledge(home, old.id, now=NOW - 40)
    _write(home, kind, NOW + 3600)
    current = poll(NOW)
    assert not current.acknowledged
    assert current.first_ts == current.last_ts == 0
    assert poll(NOW + 5) == current
    alerts.acknowledge(home, current.id, now=NOW + 10)
    assert poll(NOW + 15).acknowledged
    _write(home, kind, NOW + 7200)
    later = poll(NOW + 20)
    assert not later.acknowledged
    assert poll(NOW + 25) == later
    assert [item["alert_id"] for item in notifier.sent] == [old.id, current.id, later.id]
    assert len({old.id, current.id, later.id}) == 3


@pytest.mark.parametrize("kind", [alerts.KIND_TICK_FAILURE, alerts.KIND_LICENSE_CACHE_BROKEN])
def test_unavailable_time_does_not_inherit_a_dated_ack(home, monkeypatch, kind):
    from krellbot.application import entitlements
    from krellbot.service import supervise

    _write(home, kind, NOW - 100)
    old = next(row for row in alerts.collect(home, now=NOW) if row.kind == kind)
    alerts.acknowledge(home, old.id, now=NOW)
    if kind == alerts.KIND_TICK_FAILURE:
        monkeypatch.setattr(supervise, "last_error_ts", lambda home: None)
    else:
        fault = entitlements.LicenseCacheFault(file=old.code, changed_at=None)
        monkeypatch.setattr(entitlements, "license_cache_fault", lambda home: fault)
    unknown = next(row for row in alerts.collect(home, now=NOW + 5) if row.kind == kind)
    assert not unknown.acknowledged
    assert unknown.last_ts == 0
    alerts.acknowledge(home, unknown.id, now=NOW + 10)
    assert next(row for row in alerts.collect(home, now=NOW + 15) if row.kind == kind).acknowledged
