"""Local run controls compose with a home-wide freeze on every paper surface."""

import dataclasses
import functools
import json
import sqlite3
import threading
from decimal import Decimal

import pytest

from krellbot import cli, config, run
from krellbot.application import live_gate
from krellbot.application.markets import prediction_providers
from krellbot.application.paper import PaperService
from krellbot.application.prediction_runs import tick_scheduled_predictions
from krellbot.run.lock import TickLock
from tests import test_agent_confirm_tickets as tickets
from tests import test_agent_paper_change_tools as changes
from tests import test_live_kill_switch_keeps_exits_and_stops as spot
from tests import test_prediction_market_workflow as events
from tests.test_managed_paper_exits import eth, held
from tests.test_markets_read_api import PAPER, _build_app, call, session

workstation = events.workstation
states = pytest.mark.parametrize("frozen", [False, True])
providers = pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
actions = pytest.mark.parametrize("action", ["pause", "resume", "stop"])
SPOT = {"venue": spot.VENUE, "pair": spot.PAIR}
BUSY = "A paper buy or another change to your runs is being saved. Try again in a moment."


@states
@actions
@pytest.mark.parametrize("surface", ["api", "mcp", "krell"])
def test_spot_run_controls(home, fresh_keyring, surface, action, frozen):
    changes._write_policy(home, mcp_allow_pause_resume=True, mcp_allow_disarm=True)
    changes._save(home, changes._paper(home, entries_paused=action == "resume"))
    params = changes.PAPER_MARKET
    tool = {"pause": "pause_entries", "resume": "resume_entries", "stop": "disarm"}[action]
    core = changes._core(home)
    if surface == "krell":
        ticket = tickets._ticket(core.call(tickets.KRELL, tool, params))
    if frozen:
        spot._kill(home)
    if surface == "api":
        app = _build_app(home)
        request = {"schema_version": "1", "command": "paper." + tool, "payload": params}
        status, _, result = call(
            app, "/api/v1/commands", session(app), method="POST", body=json.dumps(request).encode()
        )
        assert status == 200
    elif surface == "krell":
        result = core.call(tickets.KRELL, tool, params, confirm_token=ticket)
    else:
        result = core.call(changes.CURSOR, tool, params)
    assert result["ok"] is not (frozen and action == "resume"), result
    armed = config.load_config(home).armed
    if action == "stop":
        assert not armed
        assert not PaperService(home).resume_entries(**params).ok
    else:
        assert armed[0].entries_paused is (action == "pause" or frozen)
    assert live_gate.freeze_state(home).engaged is frozen


@states
@pytest.mark.parametrize("action", ["pause", "stop"])
def test_spot_exits_still_run_after_a_pause_or_cli_stop(home, fresh_keyring, action, frozen):
    _, service, header, rows, wallet = held(home)
    if frozen:
        spot._kill(home)
    if action == "stop":
        assert cli.cmd_disarm(["--venue", "coinbase", "--pair", "ETH-USD"]) == 0
    else:
        assert service.pause_entries(venue="coinbase", pair="ETH-USD").ok
    before = len(wallet["recent_fills"])
    for n in range(19, 21):
        result = eth._engine_tick(home, header, rows[:n])
    assert Decimal(result["balances"].get("ETH", "0")) == 0
    assert len(result["recent_fills"]) == before + 1
    assert result["recent_fills"][-1]["side"] == "sell"


@pytest.mark.parametrize("method", ["pause_entries", "disarm"])
def test_a_command_committed_after_sizing_wins_before_a_spot_buy(home, monkeypatch, method):
    spot._arm(home, mode="paper")
    venue = spot._Venue()
    venue.mode = "paper"
    original = venue.order_by_coid

    def intercept(coid):
        assert getattr(PaperService(home), method)(venue=spot.VENUE, pair=spot.PAIR).ok
        return original(coid)

    monkeypatch.setattr(venue, "order_by_coid", intercept)
    assert spot._tick(home, venue, spot.ENTRY) == 0
    assert not venue.sent()
    detail = spot._tick_records(home)[-1]["detail"]
    assert detail["entries_paused"] and not detail["kill_switch"]
    assert not detail["entry_coid"]


@providers
@states
@actions
def test_event_controls_and_scheduled_buys(workstation, tmp_path, provider, action, frozen):
    app, headers, venues = workstation
    cfg = events.config(provider)
    events.command(app, headers, "arm", **cfg)
    params = {"run_id": cfg["run_id"]}
    if action == "resume":
        events.command(app, headers, "pause", **params)
    if frozen:
        spot._kill(tmp_path)
    status, _, _ = call(app, PAPER + action, headers, method="POST", body=json.dumps(params).encode())
    resumed = action == "resume" and not frozen
    assert (status == 200) == (action != "resume" or resumed)
    if action == "stop":
        assert call(app, PAPER + "resume", headers, method="POST", body=json.dumps(params).encode())[0] != 200
    if frozen:
        live_gate.release_kill(tmp_path)
    assert tick_scheduled_predictions(tmp_path, providers=prediction_providers(transport=venues)) == 0
    (row,) = call(app, PAPER + "runs", headers)[2]["runs"]
    assert row["state"] == ("armed" if resumed else "stopped" if action == "stop" else "paused")
    assert len(row["account"]["orders"]) == int(resumed)
    if not resumed:
        tick = events.command(app, headers, "tick", **params, request_id="direct")
        assert tick["last_decision"]["reason"] == "entries_" + row["state"]
        assert not tick["account"]["orders"]


@providers
@states
@pytest.mark.parametrize("action", ["pause", "stop"])
def test_event_settlement_survives_run_controls(workstation, tmp_path, provider, action, frozen):
    app, headers, venues = workstation
    cfg = events.config(provider)
    events.command(app, headers, "arm", **cfg)
    params = {"run_id": cfg["run_id"]}
    events.command(app, headers, "tick", **params, request_id="first")
    if frozen:
        spot._kill(tmp_path)
    events.command(app, headers, action, **params)
    if provider == "kalshi":
        venues.kalshi.update(status="finalized", result="yes", settlement_value_dollars="1.0000")
    else:
        venues.poly.row.update(closed=True, outcomePrices='["1","0"]', umaResolutionStatus="resolved")
    assert tick_scheduled_predictions(tmp_path, providers=prediction_providers(transport=venues)) == 0
    (row,) = call(app, PAPER + "runs", headers)[2]["runs"]
    assert row["last_decision"]["status"] == "settled"
    assert len(row["account"]["orders"]) == 1


@providers
@pytest.mark.parametrize("action", ["pause", "stop"])
def test_an_event_pause_or_stop_during_a_check_is_refused_and_changes_nothing(workstation, tmp_path, provider, action):
    app, headers, _ = workstation
    cfg = events.config(provider)
    events.command(app, headers, "arm", **cfg)
    body = json.dumps({"run_id": cfg["run_id"]}).encode()
    # A direct, scheduled or observation worker check holds this lock while it reads and commits.
    with TickLock(tmp_path, "prediction-" + cfg["run_id"]) as checking:
        assert checking
        assert call(app, PAPER + action, headers, method="POST", body=body)[0] != 200
        (row,) = call(app, PAPER + "runs", headers)[2]["runs"]
        assert row["state"] == "armed"
    assert call(app, PAPER + action, headers, method="POST", body=body)[0] == 200


@pytest.mark.parametrize("method", ["pause_entries", "disarm"])
def test_a_buy_being_saved_refuses_a_pause_or_stop_and_changes_nothing(home, monkeypatch, method):
    spot._arm(home, mode="paper")
    monkeypatch.setattr(live_gate, "home_file_lock", functools.partial(config.home_file_lock, timeout=0.2))
    holding, done = threading.Event(), threading.Event()

    def buy():
        with live_gate.entry_commit(home, 0):
            holding.set()
            done.wait(10)

    thread = threading.Thread(target=buy)
    thread.start()
    try:
        assert holding.wait(10)
        result = getattr(PaperService(home), method)(venue=spot.VENUE, pair=spot.PAIR)
    finally:
        done.set()
        thread.join()
    assert not result.ok
    assert result.message == BUSY
    (armed,) = config.load_config(home).armed
    assert not armed.entries_paused


def test_a_buy_being_saved_refuses_an_engine_stop_of_a_run_an_in_memory_wallet_holds(home, monkeypatch, capsys):
    """That run's exits stay with the wallet, so its stop retires no record and has to take the lock itself."""
    from tests import test_entitlement_disclosure_matches_gate as memory

    memory._arm(home, memory._write_pack(home, "own", "one"))
    wallet = memory._Venue()
    assert memory._tick(home, wallet, memory.ENTRY_BARS) == 0
    assert wallet.held() > 0
    monkeypatch.setattr(live_gate, "home_file_lock", functools.partial(config.home_file_lock, timeout=0.2))
    holding, done = threading.Event(), threading.Event()

    def buy():
        with live_gate.entry_commit(home, 0):
            holding.set()
            done.wait(10)

    thread = threading.Thread(target=buy)
    thread.start()
    try:
        assert holding.wait(10)
        capsys.readouterr()
        stopped = run.disarm_pack(home=home, venue="kraken", pair=memory.PAIR)
    finally:
        done.set()
        thread.join()
    assert stopped == 1
    assert capsys.readouterr().out == f"not disarmed: {BUSY}\n"
    assert [armed.pack_id for armed in config.load_config(home).armed] == ["one"]


@pytest.mark.parametrize("command, reason", [("pause", "paused"), ("stop", "stopped"), ("freeze", "frozen")])
def test_a_hold_after_sizing_skips_a_scheduled_buy_with_its_reason(home, fresh_keyring, monkeypatch, command, reason):
    from krellbot import run
    from tests import test_recurring_spot_orders as recurring

    recurring.arm(home, recurring.plan(every=1))
    service = PaperService(home)
    act = {
        "pause": lambda: service.pause_entries(**recurring.MARKET).ok,
        "stop": lambda: service.disarm(**recurring.MARKET).ok,
        "freeze": lambda: live_gate.engage_kill(home, reason="test", now=1).engaged,
    }[command]
    dispatch = run._dispatch_place

    def late(**kwargs):
        if json.loads(kwargs["body"])["kind"] == "entry":
            assert act()
        return dispatch(**kwargs)

    monkeypatch.setattr(run, "_dispatch_place", late)
    receipt = recurring.step(home, monkeypatch, "10")
    assert (receipt["outcome"], receipt["reason"], receipt["allocated"]) == ("skipped", reason, "0")
    assert not recurring.fixture._wallet(home, "kraken").get("recent_fills")


def test_a_pause_and_resume_between_signal_and_commit_cannot_revive_that_signal(home, monkeypatch):
    spot._arm(home, mode="paper")
    venue = spot._Venue()
    venue.mode = "paper"
    original = venue.order_by_coid

    def intercept(coid):
        assert PaperService(home).pause_entries(venue=spot.VENUE, pair=spot.PAIR).ok
        assert PaperService(home).resume_entries(venue=spot.VENUE, pair=spot.PAIR).ok
        return original(coid)

    monkeypatch.setattr(venue, "order_by_coid", intercept)
    assert spot._tick(home, venue, spot.ENTRY) == 0
    assert not venue.sent()
    assert not config.load_config(home).armed[0].entries_paused
    assert live_gate.freeze_state(home).generation == 0


def _paper_venue():
    venue = spot._Venue()
    venue.mode = "paper"
    return venue


def test_a_pause_started_after_the_buy_read_its_run_waits_for_that_buy(home, monkeypatch):
    """The buy reads its run under the entry lock, so a pause cannot land between that read and the commit."""
    spot._arm(home, mode="paper")
    monkeypatch.setattr(live_gate, "home_file_lock", functools.partial(config.home_file_lock, timeout=0.3))
    venue = _paper_venue()
    dispatch, load = run._dispatch_place, config.load_config
    buying, asked = threading.Event(), threading.Event()
    pauses = []

    def entry(**kwargs):
        if json.loads(kwargs["body"])["kind"] == "entry":
            buying.set()
        return dispatch(**kwargs)

    def read(home_arg):
        loaded = load(home_arg)
        if buying.is_set() and not asked.is_set():
            asked.set()  # the buy has just read its run: a pause from elsewhere now
            worker = threading.Thread(target=lambda: pauses.append(PaperService(home).pause_entries(**SPOT)))
            worker.start()
            worker.join(10)
        return loaded

    monkeypatch.setattr(run, "_dispatch_place", entry)
    monkeypatch.setattr(config, "load_config", read)
    assert spot._tick(home, venue, spot.ENTRY) == 0
    (pause,) = pauses
    assert [call[0] for call in venue.sent()] == ["entry"]
    assert (pause.ok, pause.message) == (False, BUSY)


def test_a_new_run_armed_after_sizing_does_not_take_the_stopped_runs_buy(home, monkeypatch):
    spot._arm(home, mode="paper")
    (stopped,) = config.load_config(home).armed
    venue = _paper_venue()
    sizing = venue.order_by_coid

    def stop_and_arm_again(coid):
        assert PaperService(home).disarm(**SPOT).ok
        loaded = config.load_config(home)
        loaded.armed.append(dataclasses.replace(stopped, armed_at_ts=stopped.armed_at_ts + 1, stored=None))
        config.save_config(home, loaded)
        return sizing(coid)

    monkeypatch.setattr(venue, "order_by_coid", stop_and_arm_again)
    assert spot._tick(home, venue, spot.ENTRY) == 0
    assert not venue.sent()
    detail = spot._tick_records(home)[-1]["detail"]
    assert detail["entries_paused"] and not detail["kill_switch"] and not detail["entry_coid"]
    (armed,) = config.load_config(home).armed
    assert armed.armed_at_ts == stopped.armed_at_ts + 1


def test_a_buy_that_finds_the_entry_lock_busy_records_no_hold_or_freeze(home, monkeypatch):
    spot._arm(home, mode="paper")
    monkeypatch.setattr(live_gate, "home_file_lock", functools.partial(config.home_file_lock, timeout=0.2))
    venue = _paper_venue()
    holding, done = threading.Event(), threading.Event()

    def other_buy():
        with live_gate.entry_commit(home, 0):
            holding.set()
            done.wait(10)

    thread = threading.Thread(target=other_buy)
    thread.start()
    try:
        assert holding.wait(10)
        assert spot._tick(home, venue, spot.ENTRY) == 0
    finally:
        done.set()
        thread.join()
    assert not venue.sent()
    detail = spot._tick_records(home)[-1]["detail"]
    assert not detail["kill_switch"] and not detail["entries_paused"] and not detail["entry_coid"]


@pytest.mark.parametrize("method", ["pause_entries", "disarm"])
def test_a_refused_pause_or_stop_does_not_wait_for_the_config_save_lock(home, monkeypatch, method):
    spot._arm(home, mode="paper")
    monkeypatch.setattr(live_gate, "home_file_lock", functools.partial(config.home_file_lock, timeout=0.2))
    monkeypatch.setattr(config, "SAVE_LOCK_TIMEOUT_S", 1.0)
    holding, done = threading.Event(), threading.Event()

    def buy_and_save():
        with live_gate.entry_commit(home, 0), config._save_lock(home):
            holding.set()
            done.wait(10)

    thread = threading.Thread(target=buy_and_save)
    thread.start()
    try:
        assert holding.wait(10)
        result = getattr(PaperService(home), method)(**SPOT)
    finally:
        done.set()
        thread.join()
    assert (result.ok, result.message) == (False, BUSY)
    (armed,) = config.load_config(home).armed
    assert not armed.entries_paused


def _stored_record(home):
    (record,) = json.loads(config.config_path(home).read_text(encoding="utf-8"))["armed"]
    return record


def _store_hold_generation(home, value):
    path = config.config_path(home)
    raw = json.loads(path.read_text(encoding="utf-8"))
    if value is _ABSENT:
        raw["armed"][0].pop("hold_generation", None)
    else:
        raw["armed"][0]["hold_generation"] = value
    path.write_text(json.dumps(raw, sort_keys=True) + "\n", encoding="utf-8")


_ABSENT = object()
malformed = pytest.mark.parametrize("value", [True, False, "1", -1, 1.5, None, []], ids=repr)


@malformed
def test_a_malformed_hold_generation_holds_paper_buys_until_a_resume_saves_a_valid_one(home, value):
    spot._arm(home, mode="paper")
    _store_hold_generation(home, value)
    venue = _paper_venue()
    assert spot._tick(home, venue, spot.ENTRY) == 0
    assert not venue.sent()
    assert spot._tick_records(home)[-1]["detail"]["entries_paused"]
    assert PaperService(home).resume_entries(**SPOT).ok
    stored = _stored_record(home)
    assert (stored["hold_generation"], stored["entries_paused"]) == (1, False)
    (armed,) = config.load_config(home).armed
    assert (armed.entries_paused, armed.hold_generation) == (False, 1)


@malformed
def test_a_malformed_hold_generation_leaves_a_live_record_as_it_was(home, value):
    spot._arm(home, mode="live")
    _store_hold_generation(home, value)
    (armed,) = config.load_config(home).armed
    assert (armed.entries_paused, armed.hold_generation) == (False, 0)


def test_a_changed_save_of_a_record_from_before_hold_generations_adds_none(home):
    spot._arm(home, mode="paper")
    _store_hold_generation(home, _ABSENT)
    assert PaperService(home).pause_entries(**SPOT).ok
    loaded = config.load_config(home)
    loaded.armed[0].owned_qty = Decimal(1)
    config.save_config(home, loaded)
    stored = _stored_record(home)
    assert "hold_generation" not in stored
    assert (stored["entries_paused"], stored["owned_qty"]) == (True, "1")


def _save_event_state(home, run_id, state):
    """Leave ``state`` in the saved run, as another build or a damaged row could."""
    db = sqlite3.connect(home / "ops.sqlite")
    try:
        (payload,) = db.execute("SELECT payload FROM prediction_runs WHERE id=?", (run_id,)).fetchone()
        saved = {**json.loads(payload), "state": state}
        db.execute("UPDATE prediction_runs SET payload=? WHERE id=?", (json.dumps(saved), run_id))
        db.commit()
    finally:
        db.close()


@pytest.mark.parametrize("state", ["suspended", None, ["armed"]], ids=["unknown", "null", "list"])
@pytest.mark.parametrize("action", ["pause", "stop"])
def test_an_event_run_with_an_unreadable_state_buys_nothing_and_can_only_be_paused_or_stopped(
    workstation, tmp_path, state, action
):
    app, headers, venues = workstation
    cfg = events.config("kalshi")
    events.command(app, headers, "arm", **cfg)
    params = {"run_id": cfg["run_id"]}
    _save_event_state(tmp_path, cfg["run_id"], state)
    assert tick_scheduled_predictions(tmp_path, providers=prediction_providers(transport=venues)) == 0
    assert not events.command(app, headers, "tick", **params, request_id="direct")["account"]["orders"]
    status, _, body = call(app, PAPER + "resume", headers, method="POST", body=json.dumps(params).encode())
    assert status == 400
    assert body["error"]["message"] == "This run's saved state is not recognized, so it cannot resume."
    assert events.command(app, headers, action, **params)["state"] == {"pause": "paused", "stop": "stopped"}[action]


def test_an_event_run_with_an_unreadable_state_never_stops_the_scheduled_pass_for_the_others(workstation, tmp_path):
    app, headers, venues = workstation
    unreadable, readable = events.config("kalshi"), events.config("polymarket")
    events.command(app, headers, "arm", **unreadable)
    events.command(app, headers, "arm", **readable)
    _save_event_state(tmp_path, unreadable["run_id"], ["armed"])
    assert tick_scheduled_predictions(tmp_path, providers=prediction_providers(transport=venues)) == 0
    runs = {row["run_id"]: row for row in call(app, PAPER + "runs", headers)[2]["runs"]}
    assert len(runs[readable["run_id"]]["account"]["orders"]) == 1
    assert not runs[unreadable["run_id"]]["account"]["orders"]
