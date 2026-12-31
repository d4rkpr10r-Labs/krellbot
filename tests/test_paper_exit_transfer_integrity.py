"""A paper Stop only owns its own market's exit record."""

import json

import pytest
import test_pinned_paper_exits as paper
import test_unread_paper_run_answers_already_armed as arm_fixture

from krellbot import config
from krellbot.application.paper import PaperService

pytestmark = pytest.mark.usefixtures("fresh_keyring")
OTHER = {"venue": "coinbase", "pair": "ETH-USD", "pack_id": "other", "mode": "paper"}
DAMAGED = {**OTHER, "armed_at_ts": "soon"}
DUPLICATE = [OTHER, {**OTHER, "pack_id": "second"}]


def _store(home, entries):
    path = config.config_path(home)
    raw = json.loads(path.read_bytes()) if path.exists() else {"armed": []}
    raw["paper_exits_v1"] = entries
    path.write_text(json.dumps(raw), encoding="utf-8")
    return path.read_bytes()


@pytest.mark.parametrize("others", [[DAMAGED], DUPLICATE, [{**OTHER, "mode": "shadow"}]])
def test_stop_preserves_other_markets_and_the_held_position_still_exits(home, monkeypatch, others):
    paper.arm(home, paper.rules_pack())
    paper.tick(home, monkeypatch, "11")
    assert paper.fills(home) == ["buy"]
    _store(home, others)
    assert PaperService(home=home).disarm(**paper.MARKET).ok
    saved = json.loads(config.config_path(home).read_bytes())["paper_exits_v1"]
    assert saved[:-1] == others
    assert saved[-1]["pack_id"] == "exits-sui"
    sold = paper.tick(home, monkeypatch, "11", "10.6")
    assert (sold["reason"], sold["intent_refused"]) == ("exit", None)
    assert paper.fills(home) == ["buy", "sell"]


@pytest.mark.parametrize(
    "entries",
    [
        None,
        {},
        [None],
        [{**DAMAGED, **paper.MARKET}],
        [{**OTHER, **paper.MARKET, "mode": "live"}],
        [{**row, **paper.MARKET} for row in DUPLICATE],
    ],
)
def test_stop_refuses_an_ambiguous_transfer_without_changing_the_run(home, entries):
    paper.arm(home, paper.rules_pack())
    before = _store(home, entries)
    result = PaperService(home=home).disarm(**paper.MARKET)
    assert (result.ok, result.code) == (False, "invalid_request")
    assert "paper_exits_v1" in result.message
    assert result.revision_before == result.revision_after
    assert config.config_path(home).read_bytes() == before


@pytest.mark.parametrize("entries", [DUPLICATE, [{**OTHER, "mode": "live"}], [{}]])
def test_new_arms_cannot_silently_drop_or_combine_exit_records(home, entries):
    before = _store(home, entries)
    result = arm_fixture._arm(home)
    assert not result.ok and "paper_exits_v1" in result.message
    assert config.config_path(home).read_bytes() == before
    assert not (home / config.ARM_COUNT_FILENAME).exists()


@pytest.mark.parametrize("held", [False, True])
def test_stop_never_replaces_another_strategys_manager_on_the_same_market(home, monkeypatch, held):
    paper.arm(home, paper.rules_pack())
    if held:
        paper.tick(home, monkeypatch, "11")
        assert paper.fills(home) == ["buy"]
    before = _store(home, [{**OTHER, **paper.MARKET}])
    result = PaperService(home=home).disarm(**paper.MARKET)
    assert (result.ok, result.code) == (False, "invalid_request")
    assert "paper_exits_v1" in result.message
    assert result.revision_after == result.revision_before
    assert config.config_path(home).read_bytes() == before
