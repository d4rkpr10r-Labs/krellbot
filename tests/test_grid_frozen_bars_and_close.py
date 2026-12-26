"""Frozen bars place no new buy but still sell. A close sells each holding from the first bar at or after it."""

from decimal import Decimal

from krellbot.execution.grid import replay_grid
from tests.test_grid_replay import booked, pack, recording

H = 3600000


def fills(result):
    return [
        (fill["bar"], fill["level"], fill["side"], fill["reason"], Decimal(fill["price"])) for fill in result["fills"]
    ]


def test_without_frozen_bars_or_a_close_a_replay_is_unchanged():
    for plan, tape in ((pack(), recording()), (pack("depth_constrained"), booked())):
        assert replay_grid(plan, tape, frozen=frozenset(), close_ms=None) == replay_grid(plan, tape)


def test_a_frozen_bar_places_no_buy_but_its_sales_still_fill():
    result = replay_grid(pack(), recording(), frozen=frozenset({4 * H, 5 * H}))
    assert fills(result) == [(3, 1, "buy", "limit", 10), (5, 1, "sell", "limit", 12), (6, 1, "buy", "limit", 10)]


def test_a_close_sells_every_holding_at_the_first_open_from_it_and_rests_no_buy():
    result = replay_grid(pack(), recording(), close_ms=5 * H)
    assert fills(result) == [
        (3, 1, "buy", "limit", 10),
        (4, 2, "buy", "limit", 8),
        (5, 1, "sell", "manual_exit", 11),
        (5, 2, "sell", "manual_exit", 11),
    ]
    assert all(level["resting"] is None for level in result["levels"])


def test_a_close_after_the_last_bar_shows_the_exit_due_and_changes_no_fill():
    plain = replay_grid(pack(), recording())
    closing = replay_grid(pack(), recording(), close_ms=7 * H)
    assert closing["fills"] == plain["fills"] and closing["cash"] == plain["cash"]
    assert [(level["pending_exit"], level["resting"]) for level in closing["levels"]] == [
        ("manual_exit", None),
        (None, None),
    ]


def test_a_stop_triggered_before_a_close_keeps_its_reason_and_cap():
    tape = booked()
    tape["frames"][3]["book"]["asks"] = [["9", "3"]]
    tape["frames"][4]["low"] = "6"  # Through the stop at 7, with no bid to sell into.
    tape["frames"][5]["book"]["bids"] = [["12", "3"]]
    result = replay_grid(pack("depth_constrained"), tape, frozen=frozenset({4 * H, 5 * H}), close_ms=5 * H)
    assert fills(result)[-1] == (5, 1, "sell", "stop", 7)
