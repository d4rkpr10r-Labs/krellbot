"""An arm cannot safely transfer exit managers it cannot read."""

import json
from decimal import Decimal

import pytest
import test_live_pause_and_resume_new_buys as pause
import test_unread_paper_run_answers_already_armed as paper_fixture
from fakes.live_grant import write_grant
from test_web_live_arm import PAIR, VENUE, _bootstrap, _build_app, _live_arm_payload, _post_json, _write_pack

from krellbot import config, run

managing = pause.managing
no_network = pause.no_network

BAD = [{"venue": "coinbase", "mode": "paper", "pair": "ETH-USD", "armed_at_ts": "soon"}]
MESSAGE = "Krellbot cannot read the saved paper exits. Check paper_exits_v1 in config.json before starting a run."


def _damage(home, records):
    path = config.config_path(home)
    path.write_text(json.dumps({"armed": [], "paper_exits_v1": records}), encoding="utf-8")
    return path.read_bytes()


def _unchanged(home, before):
    assert config.config_path(home).read_bytes() == before
    assert not (home / config.ARM_COUNT_FILENAME).exists()


@pytest.mark.parametrize("records", [BAD, {"unexpected": "shape"}, None])
def test_paper_web_arm_waits_for_exit_repair(home, records):
    before = _damage(home, records)
    app = _build_app(home)
    pack = paper_fixture._pack(home)
    command = {
        "schema_version": "1",
        "command": "paper.arm",
        "correlation_id": "bad-exits",
        "payload": {"pack_path": pack.name, "venue": VENUE, "mode": "paper", "paper_balance": "1000"},
    }
    headers = _bootstrap(app)
    status, _, body, _ = _post_json(app, "/api/v1/commands", command, headers=headers)
    result = json.loads(body)
    assert status == 200
    assert (result["ok"], result["code"], result["message"]) == (False, "already_armed", MESSAGE)
    assert result["revision_after"] == result["revision_before"]
    _unchanged(home, before)

    _damage(home, [])
    assert run.arm_pack(pack, home=home, venue=VENUE, mode="paper", paper_balance=Decimal(1000)) == 0


def test_live_web_arm_refuses_before_key_probe_or_marker(home, live_capable_release, monkeypatch):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue=VENUE, pair=PAIR)
    before = _damage(home, BAD)
    app = _build_app(home)
    monkeypatch.setattr("krellbot.api.app._live_arm_key_probe", lambda *a: pytest.fail("key probe"))
    monkeypatch.setattr(run.live_marker, "raise_marker", lambda *a: pytest.fail("marker"))
    status, _, body, _ = _post_json(
        app, "/api/v1/commands", _live_arm_payload(_write_pack(home)), headers=_bootstrap(app)
    )
    result = json.loads(body)
    assert status == 403 and result["code"] == "live_arm_refused"
    assert result["message"] == result["detail"] == MESSAGE
    _unchanged(home, before)


def test_exit_damage_arriving_during_validation_blocks_numbering(home, monkeypatch, capsys):
    writes = []

    def damage(*args):
        writes.append(_damage(home, BAD))

    monkeypatch.setattr(run, "paper_cash_refusal", damage)
    assert run.arm_pack(_write_pack(home), home=home, mode="paper", venue=VENUE, paper_balance=Decimal(1000)) == 1
    assert MESSAGE in capsys.readouterr().out
    _unchanged(home, writes[0])


def test_resume_does_not_transfer_another_exchanges_exit_managers(home, monkeypatch, managing, no_network):

    pause._arm(home, monkeypatch)
    pause._pause(home)
    path = config.config_path(home)
    data = json.loads(path.read_bytes())
    data["paper_exits_v1"] = BAD
    path.write_text(json.dumps(data), encoding="utf-8")
    assert pause._resume(home).ok
    assert json.loads(path.read_bytes())["paper_exits_v1"] == BAD
    assert no_network == []
