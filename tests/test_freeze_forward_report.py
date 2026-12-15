"""Read the retained commitments of every paper account after a freeze."""

import json

import pytest

from krellbot.application import live_gate
from krellbot.backtest.receipt import pack_sha256
from tests.test_basket import basket, recording
from tests.test_forward_grid import Session
from tests.test_forward_maker import MARKET, Maker
from tests.test_freeze_workstation import PATH
from tests.test_grid_replay import pack as grid_pack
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
        "account_id": account.id,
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
        "account_id": pack_sha256(MARKET),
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


@pytest.mark.parametrize("store", ["forward-v1", "maker-v1"])
def test_unreadable_store_does_not_report_zero_accounts(home, store):
    live_gate.engage_kill(home, reason="stop", now=31)
    assert restarted(home)["forward"] == []
    path = home / "run" / store
    path.write_text("private")
    assert restarted(home, 503) == {"code": "freeze_report_unavailable"}


def test_distinct_revisions_on_one_market_have_stable_public_ids(home, monkeypatch):
    first = Session(home, monkeypatch)
    first.start()
    plan = grid_pack()
    plan["risk"]["max_account_pct"] = 15
    second = Session(home, monkeypatch, plan)
    second.start()
    live_gate.engage_kill(home, reason="stop", now=31)
    rows = restarted(home)["forward"]
    assert len(rows) == 2
    assert rows[0]["markets"] == rows[1]["markets"]
    assert {row["account_id"] for row in rows} == {first.id, second.id}
    assert first.id != second.id


def test_damaged_hidden_ledger_is_not_silently_ignored(home):
    live_gate.engage_kill(home, reason="stop", now=31)
    path = home / "run" / "forward-v1" / ".json"
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text("{}")
    assert restarted(home, 503) == {"code": "freeze_report_unavailable"}
