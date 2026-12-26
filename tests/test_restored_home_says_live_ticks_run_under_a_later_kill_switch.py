"""Restored home says when live ticks ask the exchange about a restored order, with a kill switch on or off.

Once the restore's own kill switch is released, a later kill switch on a
venue its restore hold holds stops only new buys: the venue's live ticks still
run, ask the exchange for the record of each restored order whose outcome is
unknown, and settle a buy the exchange's record says filled. The comparison
says so, instead of telling the person to wait for the kill switch's release.
Where the restore fence stops the ticks (a kill switch with the restore's
words, or a freeze record that cannot show the restore's kill switch was
released), it still says they wait for the release.

In-memory venues and an isolated home; ``PAPER_ONLY_RELEASE`` stays True in
source and the live release is simulated in-process (``live_capable_release``).
"""

from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
import test_restored_home_holds_live_entries_until_confirmed as restore

from krellbot.application import live_gate
from krellbot.run import restored_home
from krellbot.venues.base import OrderOutcome

pytestmark = pytest.mark.usefixtures("live_capable_release", "home")

KRAKEN = restore.KRAKEN
KRAKEN_PAIR = restore.KRAKEN_PAIR
OWNED = restore.OWNED
LOST_BUY = restore.LOST_BUY
UNDER_KILL = (
    "The kill switch is on, but here it stops only new buys, so while live ticks run on this exchange (they need a "
    "live grant for this market),"
)
UNANSWERED_UNDER_KILL = (
    "An order in the restored records has an unknown outcome. Krellbot never sends it again. "
    f"{UNDER_KILL} each live tick asks the exchange for that order's own record, and the comparison runs again once "
    "the exchange answers."
)
SETTLING_UNDER_KILL = (
    "The exchange has answered: this run's buy, not yet settled in the restored records, filled 5. "
    f"A stop rests on this market now. {UNDER_KILL} the next live tick settles the buy from the exchange's record. "
    "Krellbot never sends it again, and the comparison runs again once it is settled."
)


def _row(home: Path, venue) -> dict:
    [row] = restore._compare(home, KRAKEN, venue)["arms"]
    return row


def _kill_later(home: Path) -> None:
    live_gate.engage_kill(home, reason="operator halt", now=restore.NOW)


def _fenced(home: Path) -> bool:
    return any(r["detail"].get("reason") == "live_fenced" for r in restore._ticks(home))


def test_under_a_later_kill_switch_each_live_tick_asks_about_a_restored_order_now(tmp_path_factory, monkeypatch):
    restored = restore._restored_with_a_lost_buy(tmp_path_factory, monkeypatch)
    _kill_later(restored)
    venue = restore._Exchange(pair=KRAKEN_PAIR, base=OWNED, others=[restore._their_order()])

    assert _row(restored, venue)["message"] == UNANSWERED_UNDER_KILL

    assert restore._tick(restored, KRAKEN, venue, restore.HOLD) == 0
    assert ("order_outcome", LOST_BUY) in venue.calls, "the live tick asked under the kill switch"
    assert venue.sent() == []
    assert not _fenced(restored)
    row = _row(restored, venue)
    assert (row["message"], row["restored"]["unknown_orders"]) == (UNANSWERED_UNDER_KILL, 1), "not answered yet"


def test_under_a_later_kill_switch_the_next_live_tick_settles_a_restored_buy(tmp_path_factory, monkeypatch):
    restored = restore._restored_with_a_lost_buy(tmp_path_factory, monkeypatch)
    _kill_later(restored)
    filled = OrderOutcome(status="filled", filled_qty=OWNED, authoritative=True)
    venue = restore._Exchange(pair=KRAKEN_PAIR, base=OWNED, outcomes={LOST_BUY: filled})
    assert restore._tick(restored, KRAKEN, venue, restore.HOLD) == 0
    assert restore._held(restored, restore.HOLD) == [("unmatched", "restore_unprotected")]

    # The person protects the coins with a stop of their own at the exchange.
    venue.others.append(restore._their_order(stop=Decimal(4)))
    assert _row(restored, venue)["message"] == SETTLING_UNDER_KILL
    assert restore._tick(restored, KRAKEN, venue, restore.EXIT) == 0

    assert venue.sent() == [], "their stop is never cancelled or moved, and nothing is sold"
    assert restore._held(restored, restore.EXIT) == [("unmatched", "restore_unmatched")], "settled, then compared"
    row = _row(restored, venue)
    assert row["message"] == "The restored records say this run holds 5, but no stop of this run rests at the exchange."
    assert row["restored"]["unknown_orders"] == 0


def _forget_freeze_history(home: Path) -> None:
    path = home / "run" / "entry-freeze.json"
    record = json.loads(path.read_bytes())
    record.pop("restored")
    record.pop("released")
    path.write_text(json.dumps(record, sort_keys=True), encoding="utf-8")


@pytest.mark.parametrize(
    "fence",
    ["a kill switch with the restore's words", "a freeze record that keeps no history"],
)
def test_while_the_restore_fence_stops_the_ticks_the_text_waits_for_the_release(fence, tmp_path_factory, monkeypatch):
    restored = restore._restored_with_a_lost_buy(tmp_path_factory, monkeypatch)
    if fence.startswith("a kill switch"):
        live_gate.engage_kill(restored, reason=live_gate.RESTORE_FENCE_REASON, now=restore.NOW)
    else:
        _kill_later(restored)
        _forget_freeze_history(restored)
    venue = restore._Exchange(pair=KRAKEN_PAIR, base=OWNED, others=[restore._their_order()])

    assert _row(restored, venue)["message"] == restore.UNANSWERED_MESSAGE

    assert restore._tick(restored, KRAKEN, restore._Untouchable(), restore.HOLD) == 0
    assert _fenced(restored), "no live tick runs, so none asks"


def test_restored_buys_settling_under_a_later_kill_switch_are_told_together():
    later = restore._coid("entry", 2 * restore.H, venue=KRAKEN, pair=KRAKEN_PAIR)
    buys = (
        restore._unsettled(observed_status="filled", observed_qty=Decimal(3)),
        restore._unsettled(coid=later, bar_ts=2 * restore.H, observed_status="filled", observed_qty=Decimal(2)),
    )
    evidence = restore._evidence(buys, venue_base=Decimal(7), stop_on_pair=True, orders_on_pair=1)

    settling = restored_home.judge(Decimal(0), replace(evidence, ticks_run_under_kill=True))
    unknown = restored_home.judge(
        Decimal(0), replace(evidence, unsettled=(buys[0], restore._unsettled(coid=later)), ticks_run_under_kill=True)
    )

    assert settling.message == (
        "The exchange has answered: this run's 2 buys, not yet settled in the restored records, filled 5 in all. "
        f"A stop rests on this market now. {UNDER_KILL} the next live tick settles the buys from the exchange's "
        "records. Krellbot never sends them again, and the comparison runs again once they are settled."
    )
    assert unknown.message == UNANSWERED_UNDER_KILL
