"""Corrupt numeric records remain recoverable while healthy runs stay managed."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config, run
from krellbot.application import alerts, live_gate
from krellbot.storage import home_backup
from tests import test_broken_license_cache_keeps_exits_and_free_packs as fake
from tests import test_close_position_sells_only_owned_qty as positions
from tests.test_community_pack_paper_arm import _auth, _bootstrap, _get
from tests.test_ns06_api import _build_app

BAD = "damaged_run"
GOOD = "healthy"
BAD_PAIR = "ADAUSD"
GOOD_PAIR = "SUIUSD"
RECORD_ALERT = "run_record_unreadable"
FILE_ALERT = "config_unreadable"


@pytest.fixture
def two_arms(home: Path) -> dict:
    arms = [
        positions._armed(home, venue=fake.VENUE, pair=pair, mode="paper", pack=pack)
        for pack, pair in [(BAD, BAD_PAIR), (GOOD, GOOD_PAIR)]
    ]
    config.save_config(home, config.Config(armed=arms))
    return json.loads(config.config_path(home).read_bytes())


def _operations_alerts(home: Path, kind: str) -> list[dict]:
    app = _build_app(home)
    status, body = _get(app, "/api/v1/operations", headers=_auth(*_bootstrap(app)))
    assert status == 200, body
    return [alert for alert in json.loads(body)["alerts"] if alert["kind"] == kind]


def _write(home: Path, payload: dict) -> None:
    config.config_path(home).write_text(json.dumps(payload), encoding="utf-8")


@pytest.mark.parametrize("field", ["cap", "stop", "starting_cash", "owned_qty"])
@pytest.mark.parametrize("bad_value", ["not-a-number", "NaN", "sNaN", "Infinity", "-Infinity"])
def test_nonfinite_values_quarantine_only_the_damaged_record(home, two_arms, field, bad_value):
    bad, good = two_arms["armed"]
    bad.update({field: bad_value, "unknown_field": {"keep": [1, "two"]}})
    _write(home, two_arms)

    cfg = config.load_config(home)

    assert [arm.pack_id for arm in cfg.armed] == [GOOD]
    assert cfg.unread == [bad]
    assert config.unread_market(cfg, fake.VENUE, BAD_PAIR)
    [healthy] = cfg.armed
    healthy.entries_paused = True
    config.save_config(home, cfg)
    written = {entry["pack_id"]: entry for entry in json.loads(config.config_path(home).read_bytes())["armed"]}
    assert written == {BAD: bad, GOOD: {**good, "entries_paused": True}}


def test_an_overflowing_timestamp_quarantines_only_its_run(home, two_arms):
    two_arms["armed"][0]["armed_at_ts"] = "overflow"
    config.config_path(home).write_text(json.dumps(two_arms).replace('"overflow"', "1e400"), encoding="utf-8")

    cfg = config.load_config(home)

    assert [arm.pack_id for arm in cfg.armed] == [GOOD]
    assert cfg.unread[0]["pack_id"] == BAD
    cfg.armed[0].entries_paused = True
    config.save_config(home, cfg)

    raw = json.loads(config.config_path(home).read_bytes(), parse_float=str)
    (unread,) = [a for a in raw["armed"] if a["pack_id"] == BAD]
    assert unread["armed_at_ts"] == "1e400"
    assert config.load_config(home).unread == cfg.unread


@pytest.mark.parametrize("phase", ["hold", "exit"])
def test_healthy_run_repairs_its_stop_and_exits_with_a_damaged_neighbor(home, two_arms, phase):
    bad = two_arms["armed"][0]
    bad["cap"] = "NaN"
    _write(home, two_arms)
    for pack, pair in [(BAD, BAD_PAIR), (GOOD, GOOD_PAIR)]:
        positions._seed_owned(home, venue=fake.VENUE, pair=pair, mode="paper", qty=fake.OWNED, pack=pack)
    stops = {BAD_PAIR: fake.ENTRY_STOP}
    if phase == "exit":
        stops[GOOD_PAIR] = fake.ENTRY_STOP
    venue = fake._Venue(held={BAD_PAIR: fake.OWNED, GOOD_PAIR: fake.OWNED}, stops=stops)
    venue.mode = "paper"
    candles = fake._bars(fake.PHASES[phase])

    rc = run.tick(venue=fake.VENUE, venue_obj=venue, reader=lambda _v, _p: candles, clock=lambda: fake.NOW, home=home)

    assert rc == 0
    assert venue.sent(BAD_PAIR) == []
    assert BAD_PAIR in venue.stops
    calls = venue.sent(GOOD_PAIR)
    if phase == "hold":
        assert [call[0] for call in calls] == ["stop"]
        assert calls[0][2] == fake.OWNED
        assert calls[0][3] > 0
    else:
        assert [call[0] for call in calls] == ["cancel_stops", "exit"]
        assert calls[-1][2] == fake.OWNED
    assert config.load_config(home).unread == [bad]
    [warning] = _operations_alerts(home, RECORD_ALERT)
    assert (warning["severity"], warning["venue"], warning["pair"]) == ("warning", fake.VENUE, BAD_PAIR)
    assert BAD in warning["code"]
    assert "stays in place" in warning["code"]


@pytest.mark.parametrize("mode,severity", [("paper", "warning"), ("live", "critical"), ("unknown", "critical")])
def test_alert_names_the_run_and_keeps_ack_only_for_unchanged_record(home, two_arms, mode, severity):
    bad, good = two_arms["armed"]
    bad.update({"mode": mode, "stop": "NaN", "unrelated": "local-secret"})
    _write(home, two_arms)

    def warnings():
        return [a for a in alerts.collect(home, now=fake.NOW) if a.kind == RECORD_ALERT]

    [first] = warnings()
    assert (first.venue, first.pair, first.severity) == (fake.VENUE, BAD_PAIR, severity)
    assert BAD in first.code
    assert "local-secret" not in first.code
    alerts.acknowledge(home, first.id, now=fake.NOW)
    good["cap"] = "42"
    _write(home, two_arms)
    [unchanged] = warnings()
    assert unchanged.id == first.id
    assert unchanged.acknowledged is True

    bad["stop"] = "not-a-number"
    _write(home, two_arms)
    [changed] = warnings()
    assert changed.id != first.id
    assert changed.acknowledged is False

    bad["stop"] = "10"
    _write(home, two_arms)
    assert warnings() == []


@pytest.mark.parametrize("raw", [b'["armed"]', b"null", b"{invalid", b"\xff", b'{"armed":{}}'])
def test_a_save_leaves_unreadable_config_in_place_and_operations_names_it(home, two_arms, raw):
    loaded_before_damage = config.load_config(home)
    path = config.config_path(home)
    path.write_bytes(raw)

    assert config.load_config(home).armed == []
    for stale in (loaded_before_damage, config.load_config(home), config.Config()):
        with pytest.raises(OSError):
            config.save_config(home, stale)
        assert path.read_bytes() == raw
    [warning] = _operations_alerts(home, FILE_ALERT)
    assert warning["severity"] == "critical"
    assert "config.json" in warning["code"]


def test_saving_healthy_updates_keeps_a_concurrently_damaged_record(home, two_arms):
    cfg = config.load_config(home)
    bad, good = two_arms["armed"]
    bad["owned_qty"] = "not-a-number"
    _write(home, two_arms)
    cfg.armed[0].owned_qty = Decimal(2)  # This stale tick no longer owns this record.
    cfg.armed[1].owned_qty = Decimal(3)

    config.save_config(home, cfg)

    written = json.loads(config.config_path(home).read_bytes())["armed"]
    assert written == [bad, {**good, "owned_qty": "3"}]
    assert [arm.pack_id for arm in cfg.armed] == [GOOD]
    assert cfg.unread == [bad]


def test_a_quarantined_arm_does_not_wake_its_older_exit_manager(home, two_arms):
    bad, _ = two_arms["armed"]
    two_arms["paper_exits_v1"] = [bad.copy()]
    bad["cap"] = "NaN"
    _write(home, two_arms)
    positions._seed_owned(home, venue=fake.VENUE, pair=BAD_PAIR, mode="paper", qty=fake.OWNED, pack=BAD)

    assert [arm.pack_id for arm in config.tick_records(home)] == [GOOD]


def test_a_damaged_exit_manager_is_named_without_removing_it_during_a_save(home, two_arms):
    bad, _ = two_arms["armed"]
    del two_arms["armed"][0]
    bad["stop"] = "NaN"
    two_arms["paper_exits_v1"] = [bad]
    _write(home, two_arms)

    cfg = config.load_config(home)
    [healthy] = cfg.armed
    healthy.entries_paused = True
    config.save_config(home, cfg)

    assert [arm.pack_id for arm in config.tick_records(home)] == [GOOD]
    assert json.loads(config.config_path(home).read_bytes())["paper_exits_v1"] == [bad]
    [warning] = _operations_alerts(home, RECORD_ALERT)
    assert BAD in warning["code"]
    assert warning["pair"] == BAD_PAIR


def test_an_unread_snapshot_cannot_replace_a_repaired_file(home, two_arms):
    path = config.config_path(home)
    path.write_bytes(b'["armed"]')
    stale = config.load_config(home)
    _write(home, two_arms)
    repaired = path.read_bytes()

    with pytest.raises(OSError):
        config.save_config(home, stale)

    assert path.read_bytes() == repaired


def test_repeated_saves_keep_readable_and_unread_rows_with_the_same_market(home, two_arms):
    bad, good = two_arms["armed"]
    bad.update({"pair": good["pair"], "owned_qty": "unreadable"})
    _write(home, two_arms)
    cfg = config.load_config(home)
    cfg.armed[0].owned_qty = Decimal(1)

    config.save_config(home, cfg)
    config.save_config(home, cfg)

    assert json.loads(config.config_path(home).read_bytes())["armed"] == [{**good, "owned_qty": "1"}, bad]
    assert [arm.pack_id for arm in config.load_config(home).armed] == [GOOD]


def test_a_concurrently_quarantined_arm_is_not_rewritten_by_paid_provenance(home, two_arms):
    stale, healthy = config.load_config(home).armed
    bad, _ = two_arms["armed"]
    bad["cap"] = "NaN"
    _write(home, two_arms)

    saved = config.save_paid_provenance(home, [stale, healthy])

    assert saved == {(fake.VENUE, GOOD_PAIR)}
    assert config.load_config(home).unread == [bad]
    [arm] = config.load_config(home).armed
    assert arm.requires_license is True


@pytest.mark.parametrize("named", [True, False], ids=["known-venue", "unidentified-venue"])
@pytest.mark.parametrize("interrupted", [False, True], ids=["complete-holds", "hold-write-failed"])
def test_a_restored_quarantined_live_run_cannot_escape_the_venue_hold(home, two_arms, monkeypatch, named, interrupted):
    bad, healthy = two_arms["armed"]
    bad.update({"mode": "live", "stop": "NaN"})
    if not named:
        bad.pop("venue")
    _write(home, two_arms)
    before = config.config_path(home).read_bytes()

    with monkeypatch.context() as patches:
        if interrupted:

            def refuse_hold(_home, _hold):
                raise OSError("failed to write venue hold")

            patches.setattr(live_gate, "write_restore_hold", refuse_hold)
            with pytest.raises(OSError, match="failed to write venue hold"):
                home_backup._fence_restored_home(home, now=fake.NOW)
        else:
            home_backup._fence_restored_home(home, now=fake.NOW)
            assert live_gate.restore_hold(home, fake.VENUE) is not None
            assert (live_gate.restore_hold(home, "coinbase") is None) is named

    assert config.config_path(home).read_bytes() == before
    assert live_gate.kill_state(home).engaged
    assert live_gate.restore_fence_path(home).exists() is interrupted
    if interrupted:
        with pytest.raises(ValueError, match="the config cannot show"):
            live_gate.release_kill(home)
        path = config.config_path(home)
        path.unlink()
        with pytest.raises(FileNotFoundError):
            live_gate.release_kill(home)
        assert live_gate.kill_state(home).engaged
        assert live_gate.restore_fence_path(home).exists()

    bad.update({"venue": fake.VENUE, "stop": "10"})
    _write(home, two_arms)
    assert not live_gate.release_kill(home).engaged
    assert not live_gate.restore_fence_path(home).exists()
    hold = live_gate.restore_hold(home, fake.VENUE)
    assert hold is not None
    assert (hold.journal is None) is interrupted
    assert config.load_config(home).armed[0].entries_paused is False
    assert healthy["mode"] == "paper"


def test_a_quarantined_paper_run_does_not_leave_a_live_restore_fence(home, two_arms):
    two_arms["armed"][0]["stop"] = "NaN"
    _write(home, two_arms)
    home_backup._fence_restored_home(home, now=fake.NOW)

    assert not live_gate.restore_fence_path(home).exists()
    assert live_gate.restore_hold(home, fake.VENUE) is None
    assert not live_gate.release_kill(home).engaged


def test_a_failed_fence_write_still_holds_live_venues_beside_a_quarantined_run(home, two_arms, monkeypatch):
    damaged, healthy = two_arms["armed"]
    damaged.update({"venue": "coinbase", "mode": "live", "stop": "NaN"})
    healthy["mode"] = "live"
    _write(home, two_arms)
    write = live_gate.atomic_write

    def refuse_pending_fence(path, *args, **kwargs):
        if path.name == live_gate.RESTORE_FENCE_FILE:
            raise OSError("failed to record fence progress")
        return write(path, *args, **kwargs)

    monkeypatch.setattr(live_gate, "atomic_write", refuse_pending_fence)
    with pytest.raises(OSError, match="failed to record fence progress"):
        home_backup._fence_restored_home(home, now=fake.NOW)

    assert live_gate.kill_state(home).engaged
    assert not live_gate.restore_fence_path(home).exists()
    assert live_gate.restore_hold(home, fake.VENUE) is not None
    assert live_gate.restore_hold(home, "coinbase") is not None
    assert config.load_config(home).unread == [damaged]


def test_invalid_quantity_with_a_bad_timestamp_still_holds_the_restored_venue(home, two_arms, live_capable_release):
    damaged, healthy = two_arms["armed"]
    damaged.update({"mode": "live", "owned_qty": "NaN", "armed_at_ts": "soon"})
    _write(home, two_arms)
    before = config.config_path(home).read_bytes()

    home_backup._fence_restored_home(home, now=fake.NOW)
    assert config.config_path(home).read_bytes() == before
    assert live_gate.kill_state(home).engaged
    assert live_gate.restore_hold(home, fake.VENUE) is not None
    assert [arm.pack_id for arm in config.load_config(home).armed] == [healthy["pack_id"]]

    damaged.update({"owned_qty": "0", "armed_at_ts": fake.NOW})
    _write(home, two_arms)
    assert not live_gate.release_kill(home).engaged
    result = live_gate.check_live_send(home, venue=fake.VENUE, pair=BAD_PAIR)
    assert result.code == live_gate.CODE_RESTORE_UNCONFIRMED
    assert not result.ok


@pytest.mark.parametrize("overflow", [False, True], ids=["plain-json", "overflowing-number"])
@pytest.mark.parametrize("shape", ["list", "object"])
def test_deeply_nested_invalid_cap_survives_a_healthy_run_save(home, two_arms, overflow, shape):
    damaged, _ = two_arms["armed"]
    # This document parses as JSON. Only the record's cap has the wrong type.
    invalid_cap = "nonnumeric"
    for _ in range(600):
        invalid_cap = [invalid_cap] if shape == "list" else {"inner": invalid_cap}
    damaged["cap"] = invalid_cap
    if overflow:
        damaged["owned_qty"] = "overflow-token"
    path = config.config_path(home)
    serialized = json.dumps(two_arms).replace('"overflow-token"', "1e400")
    path.write_text(serialized, encoding="utf-8")

    loaded = config.load_config(home)
    assert loaded.unread_numbers
    [quarantined] = loaded.unread
    assert quarantined["cap"] == invalid_cap
    assert quarantined["pack_id"] == BAD
    [diagnostic] = _operations_alerts(home, RECORD_ALERT)
    assert BAD in diagnostic["code"]
    [healthy] = loaded.armed
    assert healthy.pack_id == GOOD
    healthy.entries_paused = True
    config.save_config(home, loaded)

    after = config.load_config(home)
    assert after.unread == [quarantined]
    assert [(arm.pack_id, arm.entries_paused) for arm in after.armed] == [(GOOD, True)]
    if overflow:
        assert '"owned_qty": 1e400' in path.read_text(encoding="utf-8")
