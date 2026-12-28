"""Read-only application views preserve useful evidence around a damaged journal line."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from krellbot import notifications
from krellbot.application import alerts, paper
from krellbot.service import supervise
from tests.test_community_pack_paper_arm import _auth, _bootstrap, _get
from tests.test_ns06_api import _build_app
from tests.test_paper_fills_export_schema import EXPORT, _post
from tests.test_paper_pnl_reconciles_with_balance import _engine_run

pytestmark = pytest.mark.usefixtures("fresh_keyring")

VENUE = "coinbase"
NOW = 1_800_000_000
DAMAGED = b'{"note":"local-private-note-\xff"}' + b"\n"
KIND = "journal_unreadable"


def _line(record: dict) -> bytes:
    return (json.dumps(record) + "\n").encode()


def _deployment(name: str, ts: int) -> bytes:
    return _line(
        {
            "kind": "deployment",
            "ts": ts,
            "detail": {"deployment_id": name, "venue": VENUE, "pair": "ETH-USD", "state": "paper"},
        }
    )


def test_one_bad_line_leaves_run_operations_and_fills_export_working(home: Path) -> None:
    _engine_run(home)
    path = home / "journal" / "incident.jsonl"
    latest = max(NOW, (supervise.last_tick_ts(home, VENUE) or 0) + 1)
    tick = _line(
        {
            "kind": "tick",
            "venue": VENUE,
            "pack": "still-readable",
            "ts": latest,
            "detail": {"pair": "ETH-USD", "mode": "paper"},
        }
    )
    wake = _line({"kind": "supervision", "venue": VENUE, "ts": latest, "detail": {"event": "wake_gap", "gap_s": 75}})
    before = _deployment("before-gap", NOW - 1)
    after = _deployment("after-gap", NOW)
    path.write_bytes(before + DAMAGED + after + tick + wake)
    snapshot = path.read_bytes()

    assert supervise.last_tick_ts(home, VENUE) == latest
    assert supervise.latest_wake_gap(home, VENUE) == 75

    app = _build_app(home)
    csrf, session = _bootstrap(app)
    headers = _auth(csrf, session)
    status, raw = _get(app, "/api/v1/paper/history", headers=headers)
    assert status == 200
    assert "still-readable" in {run["pack_id"] for run in json.loads(raw)["runs"]}
    pnl = paper.project_paper_pnl_ledger(home, venue=VENUE, pair="ETH-USD")
    assert pnl is not None and pnl["runs"]

    status, raw = _get(app, "/api/v1/operations", headers=headers)
    assert status == 200
    [warning] = [alert for alert in json.loads(raw)["alerts"] if alert["kind"] == KIND]
    assert warning["severity"] == "critical"
    assert "incident.jsonl, line 2" in warning["code"]
    assert "New buys are held for every run" in warning["code"]
    assert "Resting stops stay in place" in warning["code"]
    assert "local-private-note" not in warning["code"]

    status, raw = _get(app, "/api/v1/operations/deployments", headers=headers)
    assert status == 200
    assert [row["deployment_id"] for row in json.loads(raw)["deployments"]] == ["after-gap", "before-gap"]

    status, _, raw = _post(app, EXPORT, session=session, csrf=csrf)
    assert status == 200
    assert json.loads(raw)["fills"] > 0
    assert b"local-private-note" not in raw
    assert path.read_bytes() == snapshot


def test_journal_alert_ack_follows_the_damaged_line_and_clears_after_repair(home: Path) -> None:
    path = home / "journal" / "incident.jsonl"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(DAMAGED)

    def warnings() -> list[alerts.Alert]:
        return [alert for alert in alerts.collect(home, now=NOW) if alert.kind == KIND]

    [first] = warnings()
    alerts.acknowledge(home, first.id, now=NOW)
    with path.open("ab") as stream:
        stream.write(_deployment("later", NOW))
    [unchanged] = warnings()
    assert unchanged.id == first.id
    assert unchanged.acknowledged

    path.write_bytes(path.read_bytes().replace(b"\xff", b"\xfe"))
    [changed] = warnings()
    assert changed.id != first.id
    assert not changed.acknowledged

    path.write_bytes(_deployment("later", NOW))
    assert warnings() == []


def test_the_journal_diagnostic_does_not_duplicate_desktop_notifications(home: Path) -> None:
    path = home / "journal" / "incident.jsonl"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(DAMAGED)
    notifications.update_settings(home, {"desktop_enabled": True})
    desktop = notifications.FakeNotifier()
    operations_alerts = alerts.collect(home, now=NOW)
    assert [alert.kind for alert in operations_alerts] == [KIND]

    for incoming in (operations_alerts, [], operations_alerts):
        assert notifications.maybe_notify(home, incoming, notifier=desktop, now=NOW) == 0

    assert desktop.sent == []
