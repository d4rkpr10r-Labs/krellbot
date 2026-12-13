"""The freeze banner reports committed paper work without leaking private fields."""

import json

import pytest

from krellbot.application import live_gate
from tests import test_m3_gui_operations_api as ops
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import HOST, call

workstation = events.workstation
PATH = "/api/v1/operations/entry-freeze/committed"


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_freeze_report_includes_only_committed_paper_work(workstation, tmp_path, provider):
    app, headers, _ = workstation
    config = events.config(provider, source="private forecast source")
    events.command(app, headers, "arm", **config)
    events.command(app, headers, "tick", run_id=config["run_id"], request_id="before-freeze")
    ops._seed_paper_record(tmp_path)
    ops._seed_paper_record(tmp_path, mode="live", pair="BTCUSD", pack_id="private-live")
    (tmp_path / "run" / "paper-kraken.json").write_text(
        json.dumps({"recent_fills": [{"side": "buy", "pair": "SUIUSD"}, {"side": "sell", "pair": "SUIUSD"}]})
    )
    live_gate.engage_kill(tmp_path, reason="private note", now=events.NOW // 1000)
    assert call(app, PATH, [HOST])[0] == 403
    status, _, body = call(app, PATH, headers)
    assert status == 200 and body["generation"] == 1
    assert "private" not in json.dumps(body) and str(tmp_path) not in json.dumps(body)
    assert body["arms"] == 2
    assert {row["venue"]: row["buy_fills"] for row in body["markets"]} == {"kraken": 1, provider: 1}
    live_gate.release_kill(tmp_path)
    assert call(app, PATH, headers)[0] == 409


def test_busy_freeze_lock_is_distinct_from_invalid_input(workstation, monkeypatch):
    from contextlib import nullcontext

    app, headers, _ = workstation
    monkeypatch.setattr(live_gate, "home_file_lock", lambda *_: nullcontext(False))
    payload = {"schema_version": "1", "command": "operations.kill", "payload": {"reason": "private"}}
    status, _, response = call(app, "/api/v1/commands", headers, method="POST", body=json.dumps(payload).encode())
    assert status == 200
    assert response["ok"] is False and response["code"] == "freeze_lock_busy"


@pytest.mark.parametrize("broken", ["{", '{"armed":[null]}', '{"armed":{}}'])
def test_unreadable_paper_history_never_looks_empty(workstation, tmp_path, broken):
    app, headers, _ = workstation
    live_gate.engage_kill(tmp_path, reason="test", now=events.NOW // 1000)
    (tmp_path / "config.json").write_text(broken)
    status, _, response = call(app, PATH, headers)
    assert status == 503 and response["code"] == "freeze_report_unavailable"
