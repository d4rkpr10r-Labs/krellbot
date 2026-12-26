"""The forward paper panel's tests read real answers of the route: a grid on bar crossings, a grid on recorded books, a
basket and a margin account from start to close, a recorded-book close still waiting for bids, and a basket closed before
it held anything. Beside them are the route's whole refusals of a next bar it can't take: a grid bar of another pair, a
basket bar missing a market and a margin bar without the rate due at its open.

When an answer changes on purpose, write the file again from ``answers`` with the same fixtures, as ``written`` lays it
out: each plan and each answer on a line of its own.
"""

import json
from pathlib import Path

from krellbot.application import live_gate
from tests.test_forward_basket import Basket
from tests.test_forward_grid import H, Session
from tests.test_forward_margin import Margin, tape
from tests.test_grid_replay import booked, pack

EXAMPLES = Path(__file__).parents[1] / "frontend/src/features/strategies/forwardPaperExamples.json"


def _compact(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def written(found):
    """The examples file: each kind's saved plan, named answers and named refusals, one compact JSON value a line, keys
    sorted."""
    kinds = []
    for kind in sorted(found):
        parts = []
        for key, value in sorted(found[kind].items()):
            if key == "plan":
                parts.append(f'    "plan": {_compact(value)}')
                continue
            rows = ",\n".join(f"      {_compact(name)}: {_compact(row)}" for name, row in sorted(value.items()))
            parts.append(f"    {_compact(key)}: {{\n{rows}\n    }}")
        kinds.append(f"  {_compact(kind)}: {{\n" + ",\n".join(parts) + "\n  }")
    return "{\n" + ",\n".join(kinds) + "\n}\n"


def _closing(session):
    return session.post({"action": "close", "receipt": session.receipt})


def _kind(session, rows, refused=None):
    found = {"plan": session.drafts.get(session.id)["pack"], "answers": rows}
    return found if refused is None else {**found, "refused": refused}


def _refusal(session, observation):
    """The route's whole answer, status and body, to a next bar it refuses once bar 3 has closed. Nothing changes."""
    session.now = 4 * H
    answer = session.post({"action": "advance", "receipt": session.receipt, "observation": observation}, 400)
    return {"status": 400, "answer": answer}


def answers(root, monkeypatch):
    """Each kind's saved plan and answers in order, each account in a home of its own."""
    found = {}

    grid = Session(root / "grid", monkeypatch)
    start = grid.start()
    refused = {"another_pair": _refusal(grid, {**grid.sample(3), "pair": "ETHUSD"})}
    rows = {"start": start, "bought": grid.tick(3), "closing": _closing(grid), "closed": grid.tick(4)}
    found["grid"] = _kind(grid, rows, refused)

    books = booked()
    books["frames"][3]["book"]["asks"] = [["9", "3"]]
    books["frames"][4]["low"] = "6"  # Through the stop at 7, with no bid to sell into: the stop waits.
    books["frames"][5]["book"]["bids"] = [["12", "3"]]
    depth = Session(root / "depth", monkeypatch, pack("depth_constrained"), books)
    rows = {"start": depth.start(), "bought": depth.tick(3), "stopped": depth.tick(4)}
    rows["closing"] = _closing(depth)
    rows["closed"] = depth.tick(5)
    found["depth"] = _kind(depth, rows)

    calm = booked()
    calm["frames"][3]["book"]["asks"] = [["9", "3"]]
    waiting = Session(root / "waiting", monkeypatch, pack("depth_constrained"), calm)
    waiting.start()
    waiting.tick(3)
    _closing(waiting)
    rows["waiting"] = waiting.tick(4)  # Above the stop, with no bid to sell into: the close waits for bids.

    basket = Basket(root / "basket", monkeypatch)
    rows = {"start": basket.start()}
    lacking = basket.sample(3)
    del lacking["series"]["ETHUSD"]
    refused = {"missing_market": _refusal(basket, lacking)}
    rows["bought"] = basket.tick(3)
    # Under a freeze the bar that would sell BTC and buy ETH only sells. A close is still taken.
    live_gate.engage_kill(basket.home, reason="stop", now=11)
    rows["frozen"] = basket.tick(4)
    rows["closing"] = _closing(basket)
    rows["closed"] = basket.tick(5)
    found["basket"] = _kind(basket, rows, refused)

    flat = Basket(root / "flat", monkeypatch)
    flat.start()
    # Its starting bars never buy, so it closes at once, never having held anything.
    rows["nothing_held"] = _closing(flat)

    margin = Margin(root / "margin", monkeypatch)
    start = margin.start()
    assert margin.sample(3)["rates"]  # A rate is due at bar 3's open.
    refused = {"no_rate": _refusal(margin, {**margin.sample(3), "rates": []})}
    rows = {
        "start": start,
        "opened": margin.tick(3),
        "held": margin.tick(4),
        "closing": _closing(margin),
        "closed": margin.tick(5),
    }
    found["margin"] = _kind(margin, rows, refused)

    gapped = tape()
    gapped["marks"][5].update(open="130", high="130", low="130", close="130")  # The trades never move.
    liquidated = Margin(root / "liquidated", monkeypatch, gapped)
    liquidated.start()
    liquidated.tick(3)
    liquidated.tick(4)
    # The mark gaps past the collateral: the loss beyond it is uncovered, and the account stays open.
    rows["liquidated"] = liquidated.tick(5)
    return found


def test_the_panels_examples_are_the_routes_answers_from_start_to_close(tmp_path, monkeypatch):
    found = answers(tmp_path, monkeypatch)
    grid, depth, basket, margin = (found[kind]["answers"] for kind in ("grid", "depth", "basket", "margin"))
    assert [row["status"] for row in grid.values()] == ["active", "active", "closing", "closed"]
    assert grid["closed"]["result"]["fills"][-1]["reason"] == "manual_exit"
    assert depth["stopped"]["result"]["model"]["resolution"] == "order_book"
    assert depth["stopped"]["result"]["levels"][0]["pending_exit"] == "stop"
    assert depth["closed"]["status"] == "closed" and depth["closed"]["result"]["fills"][-1]["reason"] == "stop"
    waits = depth["waiting"]
    assert waits["status"] == "closing" and waits["result"]["levels"][0]["pending_exit"] == "manual_exit"
    assert basket["frozen"]["result"]["decisions"][-1]["reason"] == "frozen"
    assert basket["closed"]["result"]["decisions"][-1]["reason"] == "close"
    assert {fill["reason"] for fill in basket["closed"]["result"]["fills"][-2:]} == {"manual_exit"}
    assert basket["nothing_held"]["status"] == "closed" and basket["nothing_held"]["result"]["fills"] == []
    assert margin["closed"]["result"]["fills"][-1]["reason"] == "manual_exit"
    assert margin["closed"]["result"]["decisions"][-1]["reason"] == "close"
    assert margin["liquidated"]["status"] == "active" and margin["liquidated"]["result"]["uncovered"] != "0"
    for kind, name in (("grid", "another_pair"), ("basket", "missing_market"), ("margin", "no_rate")):
        assert found[kind]["refused"][name]["answer"]["error"]["code"] == "invalid_forward_observation"
    text = EXAMPLES.read_text(encoding="utf-8")
    assert json.loads(text) == found and text == written(found)
