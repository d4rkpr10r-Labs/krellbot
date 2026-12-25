"""A paper arm on a market an unread paper run holds is refused as already armed."""

import json
from decimal import Decimal

import pytest
from test_ns14_reservations import _write_pack
from test_web_live_arm import _bootstrap, _build_app, _post_json

from krellbot import config
from krellbot.application.paper import PaperService

# ``armed_at_ts`` is not a number, so this build keeps the record as it is and cannot value it.
UNREAD_PAPER = {
    "pack_id": "unread",
    "venue": "kraken",
    "pair": "SUIUSD",
    "mode": "paper",
    "starting_cash": "1000",
    "cap": "10",
    "armed_at_ts": "soon",
}
ALREADY_ARMED = ("already_armed", "already armed: kraken SUIUSD")
OVER_RESERVED = ("over_reserved", "combined paper reservation would exceed account cash")
MODE_UNREAD = (
    "already_armed",
    "Krellbot cannot read a saved run that may conflict on kraken. Check the saved runs or use another exchange.",
)


def _without(name):
    return {key: value for key, value in UNREAD_PAPER.items() if key != name}


def _store(home, entry):
    path = config.config_path(home)
    path.write_text(json.dumps({"armed": [entry]}), encoding="utf-8")
    return path.read_bytes()


def _pack(home):
    packs = home / "packs"
    packs.mkdir(exist_ok=True)
    return _write_pack(packs, pack_id="same-market", cap_pct=10)


def _arm(home):
    return PaperService(home=home).arm(_pack(home), venue="kraken", mode="paper", paper_balance=Decimal(1000))


@pytest.mark.parametrize("armed_at_ts", ["soon", 1], ids=["unread", "readable"])
@pytest.mark.parametrize("entry", [UNREAD_PAPER, _without("mode")], ids=["paper", "no-mode"])
def test_the_service_answers_as_for_a_readable_run_and_changes_nothing(home, entry, armed_at_ts):
    before = _store(home, {**entry, "armed_at_ts": armed_at_ts})
    result = _arm(home)
    assert not result.ok
    assert (result.code, result.message) == ALREADY_ARMED
    assert result.revision_after == result.revision_before
    assert config.config_path(home).read_bytes() == before


def test_the_web_command_answers_already_armed_and_changes_nothing(home):
    before = _store(home, UNREAD_PAPER)
    _pack(home)
    app = _build_app(home)
    command = {
        "schema_version": "1",
        "command": "paper.arm",
        "correlation_id": "unread-paper-market",
        "payload": {"pack_path": "same-market.json", "venue": "kraken", "mode": "paper", "paper_balance": "1000"},
    }
    status, _, body, _ = _post_json(app, "/api/v1/commands", command, headers=_bootstrap(app))
    result = json.loads(body)
    assert status == 200
    assert (result["ok"], result["code"], result["message"]) == (False, *ALREADY_ARMED)
    assert result["revision_after"] == result["revision_before"]
    assert config.config_path(home).read_bytes() == before


@pytest.mark.parametrize(
    ("fields", "answer"),
    [
        ({"pair": "ETHUSD"}, OVER_RESERVED),
        ({"venue": "coinbase"}, OVER_RESERVED),
        ({"mode": "live"}, MODE_UNREAD),
    ],
    ids=["another-market", "another-exchange", "another-mode"],
)
def test_an_unread_run_of_another_market_exchange_or_mode_keeps_its_answer(home, fields, answer):
    before = _store(home, {**UNREAD_PAPER, **fields})
    result = _arm(home)
    assert (result.ok, result.code, result.message) == (False, *answer)
    assert config.config_path(home).read_bytes() == before


@pytest.mark.parametrize(
    ("entry", "answer"),
    [
        (_without("venue"), OVER_RESERVED),
        ({**UNREAD_PAPER, "venue": None}, OVER_RESERVED),
        (_without("pair"), OVER_RESERVED),
        ({**UNREAD_PAPER, "pair": None}, OVER_RESERVED),
        ({**UNREAD_PAPER, "mode": None}, MODE_UNREAD),
        ({**UNREAD_PAPER, "mode": "Paper"}, MODE_UNREAD),
        ("not a record", OVER_RESERVED),
    ],
    ids=["no-venue", "null-venue", "no-pair", "null-pair", "null-mode", "unknown-mode", "not-an-object"],
)
def test_an_unread_record_without_a_known_market_or_mode_keeps_its_answer(home, entry, answer):
    before = _store(home, entry)
    result = _arm(home)
    assert (result.ok, result.code, result.message) == (False, *answer)
    assert config.config_path(home).read_bytes() == before


def test_a_strategy_without_a_market_there_is_not_called_already_armed(home):
    before = _store(home, _without("pair"))
    pack = _pack(home)
    body = json.loads(pack.read_text(encoding="utf-8"))
    body["markets"] = [{"venue": "coinbase", "pair": "SUI-USD"}]
    pack.write_text(json.dumps(body), encoding="utf-8")
    result = PaperService(home=home).arm(pack, venue="kraken", mode="paper", paper_balance=Decimal(1000))
    assert (result.ok, result.code, result.message) == (False, *OVER_RESERVED)
    assert config.config_path(home).read_bytes() == before
