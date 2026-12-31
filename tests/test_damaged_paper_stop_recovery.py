"""A damaged resting paper stop cannot establish a sale or a safe new cursor."""

import json

import pytest

from krellbot.venues.paper import PaperWalletUnreadable
from tests import test_paper_apply_revision_keeps_position as paper
from tests import test_public_paper_market_failure_never_stops_other_venues as markets


@pytest.mark.parametrize(
    "change",
    [
        {"stop_price": "NaN"},
        {"stop_price": "Infinity"},
        {"stop_price": "bad"},
        {"stop_price": "-1"},
        {"qty": "NaN"},
        {"qty": "Infinity"},
        {"qty": "-1"},
        {"qty": "0"},
        {"pair": None},
        {"side": None},
        {"stop_price": None},
        {"stop_price": "0"},
    ],
)
def test_damage_is_refused_before_cursor_migration_or_execution(home, change):
    paper._arm(home, paper._save(home, paper._pack(stop_pct=50)))
    paper._paper_tick(home, paper.ENTRY)
    path = home / "run" / f"paper-{paper.VENUE}.json"
    original = path.read_bytes()
    state = json.loads(original)
    state["open_orders"][0].update(change)
    del state["last_applied_ts_by_pair"], state["last_applied_ts"]
    damaged = json.dumps(state).encode()
    path.write_bytes(damaged)
    with pytest.raises(PaperWalletUnreadable):
        paper._paper_venue(home, paper.ENTRY)
    assert path.read_bytes() == damaged
    path.write_bytes(original)
    assert paper._resting(paper._paper_venue(home, paper.ENTRY))


@pytest.mark.parametrize("damage", ["container", "row", "price", "quantity", "buy", "missing"])
def test_later_venue_exits_and_original_stop_settles_once_after_repair(home, fresh_keyring, monkeypatch, damage):
    markets._bought(home, monkeypatch, ["hollaex", "kraken"])
    path = home / "run" / "paper-hollaex.json"
    original = path.read_bytes()
    state = json.loads(original)
    [stop] = state["open_orders"]
    if damage == "container":
        state["open_orders"] = {}
    elif damage == "row":
        state["open_orders"] = [None]
    elif damage == "price":
        stop["stop_price"] = "Infinity"
    elif damage == "buy":
        stop["side"] = "buy"
    elif damage == "missing":
        del stop["stop_price"]
    else:
        stop["qty"] = "bad"
    damaged = json.dumps(state).encode()
    path.write_bytes(damaged)

    markets._at(monkeypatch, markets.LATER)
    assert markets._tick() == 1
    assert path.read_bytes() == damaged
    assert markets._sides(home, "kraken") == ["buy", "sell"]
    failure = markets._ticks(home, "hollaex")[-1]
    assert (failure["reason"], failure["exception"]) == ("check_incomplete", "PaperWalletUnreadable")

    path.write_bytes(original)
    assert markets._tick() == 0
    assert markets._tick() == 0
    assert markets._sides(home, "hollaex") == ["buy", "sell"]
    wallet = markets._wallet(home, "hollaex")
    assert not wallet["open_orders"]
    assert wallet["recent_fills"][-1]["order_coid"] == stop["coid"]
