"""Under an entry freeze, "Committed before freeze" lists each forward paper account that still holds something
or holds cash back for a resting buy, read the way the account's own commands read it."""

import json

import pytest

from krellbot import config
from krellbot.application import forward, freeze_report, global_loss, live_gate
from krellbot.run.lock import TickLock
from tests.test_forward_basket import Basket
from tests.test_forward_grid import Session
from tests.test_forward_paper_store import _damage
from tests.test_freeze_workstation import PATH
from tests.test_markets_read_api import HOST, call

# Bar 3 buys 4 SUI at level 1, and level 2's resting buy of 5 at 8 holds 40 USD back.
GRID = {
    "kind": "grid",
    "venue": "kraken",
    "markets": ["SUIUSD"],
    "status": "active",
    "holdings": [{"market": "SUIUSD", "asset": "SUI", "quantity": "4.00000000"}],
    "currency": "USD",
    "reserved": "40.00000000",
}
# Bar 3 buys both assets. A basket buys at the next open, so it holds no cash back.
BASKET = {
    "kind": "basket",
    "venue": "kraken",
    "markets": ["BTCUSD", "ETHUSD"],
    "status": "active",
    "holdings": [
        {"market": "BTCUSD", "asset": "BTC", "quantity": "49.84051036"},
        {"market": "ETHUSD", "asset": "ETH", "quantity": "59.80861244"},
    ],
    "currency": "USD",
    "reserved": "0",
}


def _frozen_grid_and_basket(home, monkeypatch):
    grid = Session(home, monkeypatch)
    grid.start()
    grid.tick(3)
    basket = Basket(home, monkeypatch, share=grid)
    basket.start()
    basket.tick(3)
    live_gate.engage_kill(home, reason="private note", now=10)
    return grid, basket


def _by_revision(*pairs):
    """Rows in the order the view lists them: by revision id."""
    return [row for _, row in sorted(pairs, key=lambda pair: pair[0])]


def _view(session, status=200):
    code, headers, body = call(session.app, PATH, [*session.auth, HOST])
    assert code == status, body
    if status == 200:
        assert headers["cache-control"] == "no-store"
    return body


def _account(session):
    return session.home / "run" / "forward-v1" / f"{session.id}.json"


def test_a_frozen_grid_and_basket_are_listed_with_their_holdings_and_the_cash_held_for_a_resting_buy(home, monkeypatch):
    grid, basket = _frozen_grid_and_basket(home, monkeypatch)
    body = _view(grid)
    # Exact amounts as the account records them. No price, cost, value or result, and nothing private.
    assert body == {
        "generation": 1,
        "arms": 0,
        "markets": [],
        "forward": _by_revision((grid.id, GRID), (basket.id, BASKET)),
    }
    text = json.dumps(body)
    assert "private" not in text and str(home) not in text and grid.id not in text and basket.id not in text


def test_an_account_that_only_holds_cash_back_for_a_resting_buy_is_listed(home, monkeypatch):
    grid = Session(home, monkeypatch)
    grid.start()
    live_gate.engage_kill(home, reason="private note", now=10)
    assert _view(grid)["forward"] == [{**GRID, "holdings": [], "reserved": "80.00000000"}]


def test_a_frozen_step_buys_nothing_and_leaves_the_holding_listed_until_a_close_sells_it(home, monkeypatch):
    grid, basket = _frozen_grid_and_basket(home, monkeypatch)
    # A close request is not an entry, so the freeze lets it through. Its sale waits for the next bar.
    basket.post({"action": "close", "receipt": basket.receipt})
    basket_closing = {**BASKET, "status": "closing"}
    assert _view(grid)["forward"] == _by_revision((grid.id, GRID), (basket.id, basket_closing))
    frozen = grid.tick(4)
    assert frozen["blocked"] and [fill["side"] for fill in frozen["result"]["fills"]] == ["buy"]
    assert _view(grid)["forward"] == _by_revision((grid.id, GRID), (basket.id, basket_closing))
    # Nothing rests after a close request.
    grid.post({"action": "close", "receipt": grid.receipt})
    grid_closing = {**GRID, "status": "closing", "reserved": "0"}
    assert _view(grid)["forward"] == _by_revision((grid.id, grid_closing), (basket.id, basket_closing))
    assert basket.tick(4)["status"] == "closed"
    assert _view(grid)["forward"] == [grid_closing]
    assert grid.tick(5)["status"] == "closed"
    # With nothing held and no cash held back, the answer is exactly the one before forward accounts existed.
    assert _view(grid) == {"generation": 1, "arms": 0, "markets": []}
    assert live_gate.freeze_state(home) == live_gate.FreezeState(1, True)


@pytest.mark.parametrize(
    "case", ["truncated", "empty", "foreign JSON", "head edited", "bytes appended", "a folder", "a link"]
)
def test_a_damaged_forward_account_makes_the_view_unavailable_never_shorter(home, monkeypatch, tmp_path, case):
    grid, basket = _frozen_grid_and_basket(home, monkeypatch)
    _damage(case, _account(basket), monkeypatch, tmp_path, _account(grid))
    assert _view(grid, 503) == {"code": "freeze_report_unavailable"}


def test_damage_behind_an_intact_head_makes_the_view_unavailable_even_for_a_closed_account(home, monkeypatch):
    grid, basket = _frozen_grid_and_basket(home, monkeypatch)
    basket.post({"action": "close", "receipt": basket.receipt})
    assert basket.tick(4)["status"] == "closed"
    assert _view(grid)["forward"] == [GRID]
    data = _account(basket).read_bytes()
    cut = data.index(b"\n")
    # Same length, so only the check the account's own commands make sees it.
    _account(basket).write_bytes(data[:cut] + data[cut:].replace(b'"volume":"1000"', b'"volume":"1001"', 1))
    assert basket.code({"action": "read"}, 500) == "forward_account_unreadable"
    assert _view(grid, 503) == {"code": "freeze_report_unavailable"}


def test_a_forward_folder_that_cannot_be_listed_makes_the_view_unavailable(home, monkeypatch):
    grid = Session(home, monkeypatch)
    live_gate.engage_kill(home, reason="test", now=10)
    (home / "run").mkdir(exist_ok=True)
    (home / "run" / "forward-v1").write_bytes(b"not a folder")
    assert _view(grid, 503) == {"code": "freeze_report_unavailable"}


def test_files_beside_the_accounts_that_are_not_named_as_accounts_are_not_read(home, monkeypatch):
    grid, basket = _frozen_grid_and_basket(home, monkeypatch)
    root = home / "run" / "forward-v1"
    # A step's candidate beside its account, and other names, are never accounts. The upper-case name is no
    # account's, so a file system that ignores case keeps both accounts.
    for name in ("README.txt", f"{grid.id}.1f2e3d4c5b6a7980.tmp", "A" * 64 + ".json", ".DS_Store"):
        (root / name).write_bytes(b"not an account")
    assert _view(grid)["forward"] == _by_revision((grid.id, GRID), (basket.id, BASKET))


def test_a_release_while_the_accounts_are_read_makes_the_view_obsolete(home, monkeypatch):
    grid, _basket = _frozen_grid_and_basket(home, monkeypatch)
    load = forward._load

    def release_and_refreeze(home_, revision_id):
        live_gate.release_kill(home_)
        live_gate.engage_kill(home_, reason="again", now=11)
        return load(home_, revision_id)

    monkeypatch.setattr(forward, "_load", release_and_refreeze)
    assert _view(grid, 409) == {"code": "freeze_changed"}


def _tree(home):
    return {
        path.relative_to(home).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(home.rglob("*"))
        if path.is_file()
    }


def test_reading_the_accounts_takes_no_lock_and_writes_nothing(home, monkeypatch):
    grid, basket = _frozen_grid_and_basket(home, monkeypatch)
    before = _tree(home)

    def refuse(*_args, **_kwargs):
        raise AssertionError("the committed view took a lock")

    # The freeze and entry lock, the paper command lock, the observed marks lock and every venue's tick lock.
    monkeypatch.setattr(live_gate, "home_file_lock", refuse)
    monkeypatch.setattr(config, "home_file_lock", refuse)
    monkeypatch.setattr(global_loss, "home_file_lock", refuse)
    monkeypatch.setattr(TickLock, "acquire", refuse)
    assert freeze_report.committed(home)["forward"] == _by_revision((grid.id, GRID), (basket.id, BASKET))
    assert _tree(home) == before
