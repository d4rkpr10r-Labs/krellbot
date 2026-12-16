"""The dashboard identifies the exact spot run checked by the paper engine."""

import json
from pathlib import Path

import pytest

from krellbot import config
from tests import test_daily_loss_limit_holds_entries as fixture
from tests.test_markets_read_api import HOST, _build_app, call, session
from tests.test_spot_protections import RULES, pack

PATH = "/api/v1/paper/protections"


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


@pytest.mark.parametrize("version", [True, 1.0, "1", None])
def test_unsupported_receipt_version_stays_unknown(home, monkeypatch, version):
    from krellbot import journal

    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(pack(**RULES)))
    fixture._Paper(home).tick("10", "12", at=fixture.T0 + 3600)
    rows = journal.read_records_lenient(home)
    tick = next(row for row in rows if "protections" in row.get("detail", {}))
    assert tick["detail"]["protections"]["status"] == "clear"
    tick["detail"]["protections"]["version"] = version
    monkeypatch.setattr(journal, "read_records_lenient", lambda _: rows)
    app = _build_app(home)
    assert call(app, PATH, session(app))[2]["runs"][0]["status"] == "unknown"
