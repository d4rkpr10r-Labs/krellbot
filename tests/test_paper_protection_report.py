"""The dashboard identifies the exact spot run checked by the paper engine."""

import json
from pathlib import Path

import pytest

from krellbot import config
from tests import test_daily_loss_limit_holds_entries as fixture
from tests.test_markets_read_api import HOST, _build_app, call, session
from tests.test_spot_protections import FLIP, RULES, UNREADABLE, UNVERIFIED, _lose_record, flipping, pack

PATH = "/api/v1/paper/protections"


def _row(home):
    app = _build_app(home)
    status, _, body = call(app, PATH, session(app))
    assert status == 200
    (row,) = body["runs"]
    return row


def test_local_gate_read_only_and_unavailable_config(home):
    app = _build_app(home)
    headers = session(app)
    assert call(app, PATH, [HOST])[0] == 403
    assert call(app, PATH + "?pair=bad", headers)[0] == 400
    assert call(app, PATH, headers)[2] == {"schema_version": 1, "runs": []}
    config.config_path(home).write_text("broken")
    assert call(app, PATH, headers)[0] == 503


@pytest.mark.parametrize("name", sorted(RULES))
def test_real_guard_status_expires_on_a_checked_bar_and_never_moves_to_another_arm(home, name):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(pack(**{name: RULES[name]})))
    app = _build_app(home)
    headers = session(app)

    def read():
        status, meta, body = call(app, PATH, headers)
        assert status == 200 and "no-store" in str(meta)
        assert str(home) not in json.dumps(body)
        (row,) = body["runs"]
        return row

    assert read()["status"] == "unknown"
    closes = ("10", "12", "12", "5", "12", "10", "12", "12")
    for i in range(1, 7):
        paper = fixture._Paper(home)
        paper.tick(*closes[: i + 1], at=fixture.T0 + i * 3600)
        if i == 4:
            row = read()
            assert row["status"] == "locked" and row["pair"] == fixture.PAIR
            assert row["locks"] == [{"rule": name, "resume_ms": 6 * fixture.H}]
            assert row["bar_ms"] == 4 * fixture.H
    assert read()["status"] == "clear"
    new = config.load_config(home)
    new.armed[0].arm_id = "999"
    config.save_config(home, new)
    assert read()["status"] == "unknown"


def test_unprotected_spot_run_and_missing_pack_are_distinct(home):
    arm = fixture._arm(home)
    app = _build_app(home)
    headers = session(app)
    assert call(app, PATH, headers)[2]["runs"][0]["status"] == "not_configured"
    Path(arm.pack_path).unlink()
    assert call(app, PATH, headers)[2]["runs"][0]["status"] == "unknown"


@pytest.mark.parametrize(
    "change",
    [{"version": True}, {"version": 1.0}, {"version": "1"}, {"version": None}, {"version": 2}, {"until": 1}],
)
def test_a_receipt_outside_the_supported_shape_stays_unknown(home, change):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(pack(**RULES)))
    fixture._Paper(home).tick("10", "12", at=fixture.T0 + 3600)
    assert _row(home)["status"] == "clear"
    (path,) = (home / "journal").glob("*.jsonl")
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        record = json.loads(line)
        if "protections" in record.get("detail", {}):
            record["detail"]["protections"].update(change)
            line = json.dumps(record) + "\n"
        lines.append(line)
    path.write_text("".join(lines), encoding="utf-8")
    assert _row(home)["status"] == "unknown"


def test_a_lock_on_an_unverified_close_reads_as_held_with_its_reason(home):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(flipping()))
    for i in range(1, 4):
        fixture._Paper(home).tick(*FLIP[: i + 1], at=fixture.T0 + i * 3600)
        if i == 2:
            _lose_record(home, 2)  # The wallet kept the exit; the journal lost its record.
    assert fixture._bar_record(home, 3)["protections"]["reason"] == UNVERIFIED
    row = _row(home)
    assert (row["status"], row["bar_ms"], row["reason"]) == ("locked", 3 * fixture.H, UNVERIFIED)
    assert row["locks"] == [{"rule": "cooldown", "resume_ms": 6 * fixture.H, "reason": UNVERIFIED}]


def test_a_check_that_could_not_read_its_evidence_reads_as_unknown_with_its_bar(home):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(flipping()))
    paper = fixture._Paper(home)
    paper.tick(*FLIP[:2], at=fixture.T0 + 3600)
    (home / "run" / "daily-loss-kraken.json").write_bytes(b"{not json")
    paper.tick(*FLIP[:3], at=fixture.T0 + 2 * 3600)
    paper.tick(*FLIP[:4], at=fixture.T0 + 3 * 3600)
    assert fixture._bar_record(home, 3)["protections"]["status"] == "unknown"
    row = _row(home)
    assert (row["status"], row["bar_ms"], row["reason"], row["locks"]) == ("unknown", 3 * fixture.H, UNREADABLE, [])


def test_a_journal_month_that_cannot_be_read_never_shows_an_earlier_clear_check(home):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(pack(**RULES)))
    fixture._Paper(home).tick("10", "12", at=fixture.T0 + 3600)
    assert _row(home)["status"] == "clear"
    unreadable = home / "journal" / "2023-10.jsonl"
    unreadable.mkdir()  # Read as a journal month, and no read of it succeeds.
    row = _row(home)
    assert (row["status"], row["bar_ms"], row["locks"]) == ("unknown", None, [])
    unreadable.rmdir()
    assert _row(home)["status"] == "clear"


@pytest.mark.parametrize("rules", [{}, None])
def test_an_empty_protection_entry_reads_as_unprotected_as_the_tick_treats_it(home, rules):
    arm = fixture._arm(home)
    data = pack(**RULES)
    data["risk"]["protections"] = rules
    Path(arm.pack_path).write_text(json.dumps(data))
    fixture._Paper(home).tick("10", "12", at=fixture.T0 + 3600)
    assert "protections" not in fixture._bar_record(home, 1)
    assert _row(home)["status"] == "not_configured"


def test_changed_rules_never_show_the_check_of_the_rules_before_them(home):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(pack(cooldown={"lock_bars": 2})))
    closes = ("10", "12", "12", "5", "12", "10", "12", "12")
    for i in range(1, 5):
        fixture._Paper(home).tick(*closes[: i + 1], at=fixture.T0 + i * 3600)
    assert _row(home)["locks"] == [{"rule": "cooldown", "resume_ms": 6 * fixture.H}]
    Path(arm.pack_path).write_text(json.dumps(pack(cooldown={"lock_bars": 3})))
    row = _row(home)
    assert (row["status"], row["bar_ms"], row["locks"]) == ("unknown", None, [])
    fixture._Paper(home).tick(*closes[:6], at=fixture.T0 + 5 * 3600)
    row = _row(home)
    assert (row["status"], row["bar_ms"]) == ("locked", 5 * fixture.H)
    assert row["locks"] == [{"rule": "cooldown", "resume_ms": 7 * fixture.H}]
