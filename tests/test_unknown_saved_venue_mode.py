"""An unrecognized mode blocks new arms only on its own exchange."""

import json

import pytest
import test_unread_paper_run_answers_already_armed as fixture
from test_web_live_arm import _bootstrap, _build_app, _post_json

from krellbot import config, run
from krellbot.application.paper import venue_mode_refusal

UNKNOWN = {**fixture.UNREAD_PAPER, "mode": "shadow", "armed_at_ts": 1, "pair": "ETHUSD"}
MESSAGE = "Krellbot cannot identify the mode of a saved run on kraken. Check config.json or use another exchange."


@pytest.mark.parametrize("mode", ["paper", "live"])
def test_unknown_mode_blocks_only_its_exchange(home, mode):
    before = fixture._store(home, UNKNOWN)
    assert config.load_config(home).armed[0].mode == "shadow"
    assert venue_mode_refusal(home, "kraken", mode) == MESSAGE
    assert venue_mode_refusal(home, "coinbase", mode) is None
    assert config.config_path(home).read_bytes() == before


def test_paper_arm_explains_mode_before_valuing_reservations(home):
    before = fixture._store(home, UNKNOWN)
    result = fixture._arm(home)
    assert not result.ok
    assert (result.code, result.message) == ("already_armed", MESSAGE)
    assert result.revision_after == result.revision_before
    assert config.config_path(home).read_bytes() == before


def test_web_arm_does_not_blame_the_requested_market(home):
    before = fixture._store(home, UNKNOWN)
    fixture._pack(home)
    app = _build_app(home)
    command = {
        "schema_version": "1",
        "command": "paper.arm",
        "correlation_id": "unknown-mode",
        "payload": {"pack_path": "same-market.json", "venue": "kraken", "mode": "paper", "paper_balance": "1000"},
    }
    status, _, body, _ = _post_json(app, "/api/v1/commands", command, headers=_bootstrap(app))
    result = json.loads(body)
    assert status == 200
    assert (result["ok"], result["code"], result["message"]) == (False, "already_armed", MESSAGE)
    assert result["revision_after"] == result["revision_before"]
    assert config.config_path(home).read_bytes() == before


@pytest.mark.parametrize("mode", ["paper", "live"])
def test_engine_refuses_before_saving_or_numbering_an_arm(home, mode, capsys):
    before = fixture._store(home, UNKNOWN)
    assert run.arm_pack(fixture._pack(home), home=home, venue="kraken", mode=mode) == 1
    assert MESSAGE in capsys.readouterr().out
    assert not (home / config.ARM_COUNT_FILENAME).exists()
    assert config.config_path(home).read_bytes() == before
