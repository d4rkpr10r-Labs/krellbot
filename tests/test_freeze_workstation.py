"""The freeze banner reports committed paper work without leaking private fields."""

import json
import os
import sqlite3
import threading
from contextlib import closing

import pytest

from krellbot.application import freeze_report, global_loss, live_gate, paper
from tests import test_m3_gui_operations_api as ops
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import HOST, call

workstation = events.workstation
PATH = "/api/v1/operations/entry-freeze/committed"
# The paper loss budget is saved as run/paper-loss-v1.json, beside the venue wallets.
LOSS_SETTINGS = {"revision": 0, "limits": {"USD": "100"}, "max_age_seconds": 300}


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
    assert body["markets"] == sorted(
        [
            {"venue": "kraken", "market": "SUIUSD", "buy_fills": 1},
            {"venue": provider, "market": config["market_id"], "buy_fills": 1},
        ],
        key=lambda row: (row["venue"], row["market"]),
    )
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


def _spot_buy_beside_loss_settings(home, wallet):
    ops._seed_paper_record(home)
    (home / "run").mkdir(exist_ok=True)
    (home / "run" / "paper-kraken.json").write_text(wallet)
    global_loss.save(home, LOSS_SETTINGS)
    assert (home / "run" / "paper-loss-v1.json").is_file()
    live_gate.engage_kill(home, reason="test", now=events.NOW // 1000)


def test_loss_settings_file_is_not_read_as_venue_activity(workstation, tmp_path):
    app, headers, _ = workstation
    _spot_buy_beside_loss_settings(tmp_path, json.dumps({"recent_fills": [{"side": "buy", "pair": "SUIUSD"}]}))
    status, _, body = call(app, PATH, headers)
    assert status == 200, body
    assert body["arms"] == 1
    assert body["markets"] == [{"venue": "kraken", "market": "SUIUSD", "buy_fills": 1}]


@pytest.mark.parametrize(
    "damaged",
    [
        "{",
        "[]",
        "{}",
        '{"recent_fills": {}}',
        '{"recent_fills": ""}',
        '{"recent_fills": [{"side": "bought", "pair": "SUIUSD"}]}',
        '{"recent_fills": [{"side": "buy", "pair": ""}]}',
    ],
)
def test_damaged_venue_file_beside_loss_settings_stays_unreadable(workstation, tmp_path, damaged):
    app, headers, _ = workstation
    _spot_buy_beside_loss_settings(tmp_path, damaged)
    status, _, response = call(app, PATH, headers)
    assert status == 503 and response["code"] == "freeze_report_unavailable"


def _event_buy_before_freeze(app, headers, home, provider):
    config = events.config(provider)
    events.command(app, headers, "arm", **config)
    events.command(app, headers, "tick", run_id=config["run_id"], request_id="before-freeze")
    live_gate.engage_kill(home, reason="test", now=events.NOW // 1000)
    status, _, body = call(app, PATH, headers)
    assert status == 200, body
    assert body["markets"] == [{"venue": provider, "market": config["market_id"], "buy_fills": 1}]
    assert (home / "run" / "prediction-runs.enabled").is_file()
    return config


def _unavailable(app, headers):
    status, _, response = call(app, PATH, headers)
    assert status == 503, response
    assert response["code"] == "freeze_report_unavailable"


@pytest.mark.parametrize("store", ["kept", "removed"])
def test_a_home_that_never_used_prediction_runs_reports_no_event_work(workstation, tmp_path, store):
    app, headers, _ = workstation
    live_gate.engage_kill(tmp_path, reason="test", now=events.NOW // 1000)
    if store == "removed":
        for name in ("ops.sqlite", "ops.sqlite-wal", "ops.sqlite-shm"):
            (tmp_path / name).unlink(missing_ok=True)
    assert not (tmp_path / "run" / "prediction-runs.enabled").exists()
    status, _, body = call(app, PATH, headers)
    assert status == 200, body
    assert body == {"generation": 1, "arms": 0, "markets": []}


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_lost_prediction_store_is_never_reported_as_no_event_work(workstation, tmp_path, provider):
    app, headers, _ = workstation
    _event_buy_before_freeze(app, headers, tmp_path, provider)
    for name in ("ops.sqlite", "ops.sqlite-wal", "ops.sqlite-shm"):
        (tmp_path / name).unlink(missing_ok=True)
    _unavailable(app, headers)


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_lost_prediction_run_table_is_never_reported_as_no_event_work(workstation, tmp_path, provider):
    app, headers, _ = workstation
    _event_buy_before_freeze(app, headers, tmp_path, provider)
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        db.execute("DROP TABLE prediction_runs")
    _unavailable(app, headers)


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_event_buys_whose_run_record_is_gone_are_never_reported_as_no_event_work(workstation, tmp_path, provider):
    app, headers, _ = workstation
    config = _event_buy_before_freeze(app, headers, tmp_path, provider)
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        assert db.execute("DELETE FROM prediction_runs WHERE id=?", (config["run_id"],)).rowcount == 1
    _unavailable(app, headers)


def _frozen_wallet(home):
    live_gate.engage_kill(home, reason="test", now=events.NOW // 1000)
    (home / "run").mkdir(exist_ok=True)
    return home / "run" / "paper-kraken.json"


def test_wallet_nested_too_deep_to_read_is_unavailable(workstation, tmp_path):
    app, headers, _ = workstation
    _frozen_wallet(tmp_path).write_text("[" * 200_000)
    _unavailable(app, headers)


def test_wallet_larger_than_the_tick_reads_is_unavailable(workstation, tmp_path, monkeypatch):
    app, headers, _ = workstation
    wallet = _frozen_wallet(tmp_path)
    raw = json.dumps({"recent_fills": [{"side": "buy", "pair": "SUIUSD"}]}).encode()
    monkeypatch.setattr(paper, "_MAX_PAPER_WALLET_BYTES", len(raw))
    wallet.write_bytes(raw)
    status, _, body = call(app, PATH, headers)
    assert status == 200, body
    assert body["markets"] == [{"venue": "kraken", "market": "SUIUSD", "buy_fills": 1}]
    wallet.write_bytes(raw + b" ")
    _unavailable(app, headers)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="this platform has no FIFOs")
def test_wallet_that_is_no_regular_file_is_unavailable_without_waiting(workstation, tmp_path):
    app, headers, _ = workstation
    wallet = _frozen_wallet(tmp_path)
    os.mkfifo(wallet)
    result = {}
    reader = threading.Thread(target=lambda: result.update(response=call(app, PATH, headers)), daemon=True)
    reader.start()
    reader.join(15)
    if reader.is_alive():
        os.close(os.open(wallet, os.O_WRONLY | os.O_NONBLOCK))  # release the blocked read
        reader.join(15)
        pytest.fail("the report waited on a named pipe")
    status, _, response = result["response"]
    assert status == 503, response
    assert response["code"] == "freeze_report_unavailable"


def test_release_and_refreeze_during_the_read_makes_the_report_obsolete(workstation, tmp_path, monkeypatch):
    app, headers, _ = workstation
    ops._seed_paper_record(tmp_path)
    live_gate.engage_kill(tmp_path, reason="test", now=events.NOW // 1000)
    read = freeze_report.event_allocations

    def release_and_refreeze(home):
        live_gate.release_kill(home)
        live_gate.engage_kill(home, reason="again", now=events.NOW // 1000)
        return read(home)

    monkeypatch.setattr(freeze_report, "event_allocations", release_and_refreeze)
    status, _, response = call(app, PATH, headers)
    assert status == 409 and response == {"code": "freeze_changed"}
    state = live_gate.freeze_state(tmp_path)
    assert state.engaged and state.generation != 1


def test_live_arms_markets_are_never_listed(workstation, tmp_path):
    app, headers, _ = workstation
    ops._seed_paper_record(tmp_path)
    ops._seed_paper_record(tmp_path, mode="live", pair="BTCUSD", pack_id="live-pack")
    ops._seed_paper_record(tmp_path, mode="live", pair="ETHUSD", pack_id="other-live-pack")
    live_gate.engage_kill(tmp_path, reason="test", now=events.NOW // 1000)
    status, _, body = call(app, PATH, headers)
    assert status == 200, body
    assert body == {"generation": 1, "arms": 1, "markets": [{"venue": "kraken", "market": "SUIUSD", "buy_fills": 0}]}
