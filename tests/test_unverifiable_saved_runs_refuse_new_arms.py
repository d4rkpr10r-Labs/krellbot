"""A new arm is refused, and nothing is written, while the saved runs cannot be verified."""

import json
from decimal import Decimal

import pytest
from test_web_live_arm import VENUE, _write_pack

from krellbot import config, run
from krellbot.application.paper import venue_mode_refusal

# A cap that is not a number makes every read of config.json raise.
BAD_NUMBER = '{"armed": [{"venue": "coinbase", "pair": "BTC-USD", "cap": "abc"}]}'
MAY_CONFLICT = "Krellbot cannot read a saved run that may conflict on kraken."


def _pending_paper_arm(home):
    snapshot = config.load_config(home)
    pack = _write_pack(home)
    terms = run.read_arm_terms(pack, venue=VENUE, mode="paper")
    assert not isinstance(terms, int)
    snapshot.armed.append(
        run.armed_record(
            pack, terms, venue=VENUE, mode="paper", paper_balance=Decimal(1000), requires_license=False, armed_at_ts=1
        )
    )
    return snapshot


@pytest.mark.parametrize(
    "text", ["{not json", '{"armed": {}}', BAD_NUMBER], ids=["not-json", "not-a-list", "bad-number"]
)
def test_a_save_never_numbers_or_writes_an_arm_over_a_config_it_cannot_verify(home, text):
    pending = _pending_paper_arm(home)
    path = config.config_path(home)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(config.ConfigConflict, match="cannot verify venue modes"):
        config.save_config(home, pending)
    assert path.read_text(encoding="utf-8") == text
    assert not (home / config.ARM_COUNT_FILENAME).exists()


@pytest.mark.parametrize("mode", ["paper", "live"])
def test_the_engine_refuses_an_arm_while_a_saved_number_cannot_be_read(home, mode, capsys):
    path = config.config_path(home)
    path.write_text(BAD_NUMBER, encoding="utf-8")
    assert run.arm_pack(_write_pack(home), home=home, venue=VENUE, mode=mode, paper_balance=Decimal(1000)) == 1
    assert "Krellbot cannot read config.json to verify the saved runs." in capsys.readouterr().out
    assert path.read_text(encoding="utf-8") == BAD_NUMBER


def _unread(venue):
    return {"pack_id": "unread", "venue": venue, "pair": "ETHUSD", "mode": "paper", "armed_at_ts": "soon"}


@pytest.mark.parametrize(
    ("entry", "blocks_live"),
    [
        (_unread("ftx"), True),
        ("not a record", True),
        (None, True),
        (_unread("coinbase"), False),
        (_unread("hyperliquid"), False),
    ],
    ids=["unknown-exchange", "not-an-object", "null", "known-exchange", "public-paper-market"],
)
def test_an_unread_run_whose_exchange_cannot_be_named_blocks_a_live_start(home, entry, blocks_live, capsys):
    path = config.config_path(home)
    path.write_text(json.dumps({"armed": [entry]}), encoding="utf-8")
    before = path.read_bytes()
    assert run.arm_pack(_write_pack(home), home=home, venue=VENUE, mode="live") == 1
    assert (MAY_CONFLICT in capsys.readouterr().out) is blocks_live
    assert venue_mode_refusal(home, VENUE, "paper") is None
    assert path.read_bytes() == before
