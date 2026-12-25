"""A pause, stop, freeze or hold that lands after a later installment is sized spends nothing and keeps the stop."""

import json

import pytest

from krellbot import run
from krellbot.application import live_gate
from krellbot.application.paper import PaperService
from tests import test_recurring_spot_orders as recurring

pytestmark = pytest.mark.usefixtures("fresh_keyring")


def _pause(home):
    return PaperService(home).pause_entries(**recurring.MARKET).ok


def _pause_and_resume(home):
    return _pause(home) and PaperService(home).resume_entries(**recurring.MARKET).ok


# What lands after the installment is sized and before its buy is sent, and the reason its receipt records.
HOLDS = {
    "pause": (_pause, "paused"),
    "pause_and_resume": (_pause_and_resume, "paused"),
    "stop": (lambda home: PaperService(home).disarm(**recurring.MARKET).ok, "stopped"),
    "freeze": (lambda home: live_gate.engage_kill(home, reason="test", now=1).engaged, "frozen"),
}


@pytest.mark.parametrize("hold", sorted(HOLDS))
def test_a_hold_after_sizing_leaves_a_later_installment_unspent_under_its_stop(home, monkeypatch, hold):
    act, reason = HOLDS[hold]
    recurring.arm(home, recurring.plan(every=1))
    first = recurring.step(home, monkeypatch, "10")
    assert first["outcome"] == "filled"
    before = recurring.fixture._wallet(home, "kraken")
    dispatch = run._dispatch_place

    def late(**kwargs):
        if json.loads(kwargs["body"])["kind"] == "entry":
            assert act(home)
        return dispatch(**kwargs)

    monkeypatch.setattr(run, "_dispatch_place", late)
    held = recurring.step(home, monkeypatch, "10", "10")
    assert (held["outcome"], held["reason"]) == ("skipped", reason)
    assert (held["allocated"], held["stop_coid"]) == (first["allocated"], first["stop_coid"])
    after = recurring.fixture._wallet(home, "kraken")
    kept = ("balances", "recent_fills", "open_orders", "installments")
    assert {key: after[key] for key in kept} == {key: before[key] for key in kept}
