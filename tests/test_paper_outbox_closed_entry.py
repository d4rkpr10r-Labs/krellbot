"""An already-sent paper entry is not evidence that its lot still exists."""

from decimal import Decimal

import pytest

from tests import test_paper_apply_revision_keeps_position as t


def start(home):
    current = t._save(home, t._pack(cap=40))
    t._arm(home, current)
    t._lose_the_entry_record(home)
    [bought] = t._buys(home)
    return current, bought


@pytest.mark.parametrize("extra", ["0", "100"])
@pytest.mark.parametrize("closed_by", ["stop", "close"])
def test_sent_entry_never_reopens_a_closed_position(home, closed_by, extra):
    current, bought = start(home)
    if closed_by == "stop":
        wallet = t._paper_venue(home, (*t.HOLD, "5"))
        assert wallet.snapshot().open_orders == []
    else:
        newer = t._save(home, t._pack(cap=30, stop_pct=40), parent=current)
        t._closed_by_the_person(home, t.ENTRY)
        assert t._apply(home, newer).ok
        t._resumed(home)
    assert t._wallet(home)["recent_fills"][-1]["side"] == "sell"
    # Extra units belonging to someone else cannot back a sold buy.
    path = home / "run" / f"paper-{t.VENUE}.json"
    t._wallet_edit(lambda state: state["balances"].update(SUI=extra))(path)
    for bars in (t.ENTRY, t.HOLD):
        t._paper_tick(home, bars)
        assert t.project_ownership(home, t.IDENTITY).attributable_qty == 0
        assert t._buys(home) == [bought]
        assert t._wallet(home)["open_orders"] == []
        assert Decimal(t._wallet(home)["balances"]["SUI"]) == Decimal(extra)


@pytest.mark.parametrize("quantity", ["0", "1"])
def test_missing_stop_and_insufficient_balance_cannot_restore_the_full_entry(home, quantity):
    _, bought = start(home)

    def edit(state):
        state["open_orders"] = []
        state["balances"]["SUI"] = quantity

    t._wallet_edit(edit)(home / "run" / f"paper-{t.VENUE}.json")
    t._paper_tick(home, t.ENTRY)
    assert t.project_ownership(home, t.IDENTITY).attributable_qty == 0
    assert t._buys(home) == [bought]


@pytest.mark.parametrize("damage", ["side", "pair", "duplicate"])
def test_recovery_needs_one_matching_purchase(home, damage):
    start(home)

    def edit(state):
        state["open_orders"] = []
        [buy] = state["recent_fills"]
        if damage == "duplicate":
            state["recent_fills"].append(dict(buy))
        else:
            buy[damage] = "sell" if damage == "side" else "ADAUSD"

    t._wallet_edit(edit)(home / "run" / f"paper-{t.VENUE}.json")
    t._paper_tick(home, t.ENTRY)
    assert t.project_ownership(home, t.IDENTITY).attributable_qty == 0


def test_another_markets_sale_does_not_hide_an_unprotected_buy(home):
    _, bought = start(home)

    def edit(state):
        state["open_orders"] = []
        state["recent_fills"].append(dict(bought, pair="ADAUSD", coid="other", id="other", side="sell"))

    t._wallet_edit(edit)(home / "run" / f"paper-{t.VENUE}.json")
    t._paper_tick(home, t.ENTRY)
    assert t.project_ownership(home, t.IDENTITY).attributable_qty == Decimal(bought["qty"])


@pytest.mark.parametrize("reverse", [False, True])
def test_linked_stop_sale_blocks_recovery_even_with_a_damaged_market(home, reverse):
    _, bought = start(home)
    assert t._paper_venue(home, (*t.HOLD, "5")).snapshot().open_orders == []

    def edit(state):
        state["balances"]["SUI"] = "100"
        sale = state["recent_fills"][-1]
        assert sale["order_coid"] == bought["coid"]
        sale["pair"] = "ADAUSD"
        if reverse:
            state["recent_fills"].reverse()

    t._wallet_edit(edit)(home / "run" / f"paper-{t.VENUE}.json")
    t._paper_tick(home, t.ENTRY)
    assert t.project_ownership(home, t.IDENTITY).attributable_qty == 0
    assert t._buys(home) == [bought]
