"""The local health view shows work requiring operator observations separately from the scheduler."""

import json

import pytest

from krellbot.application import live_gate, operations_status
from tests.test_forward_basket import Basket
from tests.test_forward_grid import H, Session
from tests.test_forward_maker import Desk, quoting
from tests.test_forward_margin import Margin
from tests.test_markets_read_api import _build_app, call, session
from tests.test_operations_status_stream import BASE


def read(home, now):
    return operations_status.snapshot(
        home, clock_ms=lambda: now, scheduler={"installed": True, "enabled": True, "kind": "container"}
    )


@pytest.mark.parametrize("kind", ["grid", "basket", "margin"])
def test_bars_due_manual_close_and_restart_are_separate_from_worker_slots(home, monkeypatch, kind):
    fixture = {"grid": Session, "margin": Margin, "basket": Basket}[kind]
    account = fixture(home, monkeypatch)
    account.start()
    account.tick(3)
    result = read(home, 4 * H)
    assert result["spot"] == [] and result["events"] == []
    assert result["schedule"]["capacity"] == 2
    report = result["manual"]
    assert not report["unavailable"] and not report["closed"]
    (row,) = report["accounts"]
    assert row == {
        "venue": account.tape["venue"],
        "kind": kind,
        "markets": sorted(account.tape["series"]) if kind == "basket" else [account.tape["pair"]],
        "state": "active",
        "last_ms": 4 * H,
        "next_ms": 5 * H,
        "health": "waiting",
        "revision": account.id[:12],
    }
    assert read(home, 5 * H)["manual"]["accounts"][0]["health"] == "due"
    assert read(home, 6 * H)["manual"]["accounts"][0]["health"] == "catch_up"
    assert read(home, 4 * H - 1)["manual"]["accounts"][0]["health"] == "clock_error"
    live_gate.engage_kill(home, reason="private", now=34)
    account.post({"action": "close", "receipt": account.receipt})
    app = _build_app(home)
    app.state.krellbot.clock = lambda: 4 * H / 1000
    status, _, body = call(app, BASE, session(app))
    assert status == 200 and body["frozen"]
    assert body["manual"]["accounts"] == [{**row, "state": "closing"}]
    assert all(secret not in json.dumps(body) for secret in ["private", account.receipt, str(home), "cash", "fills"])
    assert account.tick(4)["status"] == "closed"
    assert read(home, 5 * H)["manual"] == {"accounts": [], "closed": 1, "unavailable": False}


def test_manually_checked_maker_is_visible_without_a_scheduled_quote(home, monkeypatch):
    maker = Desk(home, monkeypatch)
    last = quoting(maker)["last_book"]["observed_ms"]
    maker.close()
    (row,) = read(home, maker.now)["manual"]["accounts"]
    assert row == {
        "venue": "coinbase",
        "markets": ["ETH-USD"],
        "kind": "maker",
        "state": "closing",
        "last_ms": last,
        "next_ms": None,
        "health": "new_book",
        "revision": None,
    }
    assert read(home, maker.now - 1)["manual"]["accounts"][0]["health"] == "clock_error"
    assert maker.post("read")["status"] == "closing"


def test_read_only_manual_projection_keeps_known_rows_and_invalidates_damaged_receipts(home, monkeypatch):
    grid = Session(home, monkeypatch)
    grid.start()
    path = home / "run" / "forward-v1" / (grid.id + ".json")
    original = path.read_bytes()
    assert read(home, 4 * H)["manual"]["accounts"]
    assert path.read_bytes() == original
    invalid = home / "run" / "forward-v1" / ("f" * 64 + ".json")
    invalid.parent.mkdir(exist_ok=True)
    invalid.write_text('{"steps":[]}')
    view = read(home, 4 * H)
    assert view["manual"]["unavailable"] and len(view["manual"]["accounts"]) == 1
    path.write_text('{"private": true}')
    assert read(home, 4 * H)["manual"] == {"accounts": [], "closed": 0, "unavailable": True}
    assert read(home, 4 * H)["spot"] == [] and read(home, 4 * H)["events"] == []


def test_repeated_health_reads_cache_only_unchanged_ledgers(home, monkeypatch):
    from krellbot.application import forward

    account = Session(home, monkeypatch)
    account.start()
    original = forward._load
    accesses = []

    def checked(root, name):
        accesses.append(name)
        return original(root, name)

    monkeypatch.setattr(forward, "_load", checked)
    assert read(home, 3 * H)["manual"]["accounts"][0]["health"] == "waiting"
    assert read(home, 4 * H)["manual"]["accounts"][0]["health"] == "due"
    assert len(accesses) == 1
    account.tick(3)
    accesses.clear()
    assert read(home, 4 * H)["manual"]["accounts"][0]["health"] == "waiting"
    assert len(accesses) == 1


@pytest.mark.parametrize("remove", ["all", "ETHUSD"])
def test_structurally_incomplete_basket_keeps_the_other_manual_accounts_visible(home, monkeypatch, remove):
    from krellbot.application import forward

    basket = Basket(home, monkeypatch)
    basket.start()
    healthy = Session(home, monkeypatch)
    healthy.start()
    head, body = forward._load(home, basket.id)
    if remove == "all":
        body["tape"]["series"] = {}
    else:
        del body["tape"]["series"][remove]
    _, committed = forward._encode(basket.id, body, head["pool"])
    path = forward._path(home, basket.id)
    path.write_bytes(committed)

    manual = read(home, 3 * H)["manual"]
    assert manual["unavailable"]
    assert [(row["kind"], row["revision"]) for row in manual["accounts"]] == [("grid", healthy.id[:12])]
    assert path.read_bytes() == committed
