"""A revision swap is saved past the exchange mode check only while its market and mode stay as saved."""

import json
from dataclasses import replace
from decimal import Decimal

import pytest
from test_web_live_arm import VENUE, _write_pack

from krellbot import config
from krellbot.application.paper import PaperService


def _paper_run(home):
    result = PaperService(home=home).arm(_write_pack(home), venue=VENUE, mode="paper", paper_balance=Decimal(1000))
    assert result.ok, result.message
    return config.load_config(home)


def _swap(state, **changes):
    state.armed[0] = replace(state.armed[0], arm_id=config.NEW_ARM_ID, stored=None, **changes)
    return state


def _refused_without_a_write(home, state):
    path, count = config.config_path(home), home / config.ARM_COUNT_FILENAME
    before, last = path.read_bytes(), count.read_bytes()
    with pytest.raises(config.ConfigConflict, match="has a conflicting run on this exchange"):
        config.save_config(home, state)
    assert path.read_bytes() == before
    assert count.read_bytes() == last


def test_a_swap_that_turns_the_run_live_in_place_is_refused(home):
    _refused_without_a_write(home, _swap(_paper_run(home), mode="live", starting_cash=None))


def test_a_stale_swap_cannot_bring_back_a_paper_run_once_its_exchange_runs_live(home):
    stale = _swap(_paper_run(home), pack_version="2")
    live = {"pack_id": "live-run", "venue": VENUE, "pair": "ETHUSD", "mode": "live", "cap": "10", "armed_at_ts": 1}
    config.config_path(home).write_text(json.dumps({"armed": [live]}), encoding="utf-8")
    _refused_without_a_write(home, stale)
