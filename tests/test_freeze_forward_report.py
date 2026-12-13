"""Read the retained commitments of every paper account after a freeze."""

import json

import pytest

from krellbot.application import live_gate
from tests.test_basket import basket, recording
from tests.test_forward_grid import Session
from tests.test_forward_maker import Maker
from tests.test_freeze_workstation import PATH
from tests.test_margin_replay import pack, tape
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app


def restarted(home, status=200):
    app = _build_app(home)
    auth = session(app)
    code, _, response = call(app, PATH, auth)
    assert code == status, response
    return response


def test_loss_policy_never_appears_as_a_paper_wallet(home, monkeypatch):
    maker = Maker(home, monkeypatch)
    maker.observe(1)
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USD": "1"}, "max_age_seconds": 30})
    maker.post("start")
    maker.observe(2)
    maker.post("advance")
    assert live_gate.freeze_state(home).engaged
    assert restarted(home)["markets"] == []


@pytest.mark.parametrize("kind", ["grid", "basket", "margin"])
def test_frozen_restart_shows_entries_and_distinguishes_a_short_cover(home, monkeypatch, kind):
    config = {"grid": (), "margin": (pack(), tape()), "basket": (basket(), recording())}
    account = Session(home, monkeypatch, *config[kind])
    account.start()
    account.tick(3)
    live_gate.engage_kill(home, reason="private reason", now=10)
    report = restarted(home)
    assert str(home) not in json.dumps(report) and "private" not in json.dumps(report)
    (row,) = report["forward"]
    assert row == {
        "kind": kind,
        "venue": account.tape["venue"],
        "markets": sorted(account.tape["series"]) if kind == "basket" else [account.tape["pair"]],
        "state": "active",
        "entry_fills": 2 if kind == "basket" else 1,
        "direction": "short" if kind == "margin" else "long",
    }
    account.post({"action": "close", "receipt": account.receipt})
    assert restarted(home)["forward"] == [{**row, "state": "closing"}]
    account.tick(4)
    assert restarted(home)["forward"] == [{**row, "state": "closed"}]


def test_maker_partial_entries_are_distinct_from_its_remaining_bid(home, monkeypatch):
    maker = Maker(home, monkeypatch)
    maker.observe(1)
    maker.post("start")
    maker.observe(2)
    maker.post("advance")
    live_gate.engage_kill(home, reason="stop", now=31)
    (row,) = restarted(home)["forward"]
    assert row == {
        "kind": "maker",
        "venue": "coinbase",
        "markets": ["ETH-USD"],
        "state": "active",
        "entry_fills": 1,
        "direction": "long",
    }
    maker.post("close")
    assert restarted(home)["forward"] == [{**row, "state": "closing"}]


def test_damaged_account_is_unavailable_not_empty(home):
    path = home / "run" / "maker-v1" / "bad.json"
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text('{"steps":[]}')
    live_gate.engage_kill(home, reason="stop", now=31)
    assert restarted(home, 503)["code"] == "freeze_report_unavailable"
