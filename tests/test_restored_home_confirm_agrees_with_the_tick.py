"""The restored home's comparison, and so Confirm, agree with the tick about a run's sales.

The tick holds a sale on the run's market that the exchange cannot link to an
order only while the journal shows the run holding something
(``run._hold_unlinked_sells``, and Close does the same). A flat run's tick
lets such a sale be and agrees with the exchange, so the comparison the person
confirms must agree too, or nothing in the product could ever clear the
restore's hold. A fill of a stop an operator resolved without fill ids is held
by the tick at any position (``run._hold_asserted_stop_fills``), so it keeps
even a flat run from being confirmed until it is resolved in Operations.

In-memory venues and an isolated home; ``PAPER_ONLY_RELEASE`` stays True in
source and the live release is simulated in-process (``live_capable_release``).
"""

from __future__ import annotations

from decimal import Decimal

import pytest
import test_restored_home_holds_live_entries_until_confirmed as restore

from krellbot import run
from krellbot.application import live_gate
from krellbot.config import load_config
from krellbot.venues.base import Fill

pytestmark = pytest.mark.usefixtures("live_capable_release", "home")

KRAKEN = restore.KRAKEN
KRAKEN_PAIR = restore.KRAKEN_PAIR


def _sale(pair: str, *, order_unknown: bool = True, order_coid: str | None = None, fill_id: str = "T-SALE-1") -> Fill:
    """A sale of one unit on ``pair``: one the exchange cannot link, or one naming ``order_coid``."""
    return Fill(
        id=fill_id,
        coid=fill_id,
        pair=pair,
        side="sell",
        qty=Decimal(1),
        price=Decimal(12),
        ts_ms=3 * restore.H,
        order_coid=order_coid,
        order_unknown=order_unknown,
    )


@restore.VENUES
@pytest.mark.parametrize("held", ["0", "2"], ids=["account holds none", "account holds the persons own coins"])
def test_a_flat_run_beside_a_sale_the_exchange_cannot_link_can_be_confirmed(venue, held, tmp_path_factory, monkeypatch):
    pair = restore.PAIRS[venue]
    source = restore._saved_home(tmp_path_factory, monkeypatch, arms=[lambda d: restore._arm(d, venue=venue)])
    restored = restore._restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    restore._live(restored, monkeypatch, venue=venue)
    # The restored records hold nothing for this run; a sale on its market names no
    # order the exchange can find (the person's own stop-loss, for example).
    exchange = restore._Exchange(pair=pair, base=Decimal(held), fills=[_sale(pair)])

    assert restore._tick(restored, venue, exchange, restore.HOLD) == 0
    assert restore._held(restored, restore.HOLD) == [("unconfirmed", "restore_unconfirmed")], "the tick agrees"

    view = restore._compare(restored, venue, exchange)
    [row] = view["arms"]
    assert row["agrees"] is True, row["message"]
    assert row["message"] == (
        "The restored records say this run holds nothing, and no stop of this run rests at the exchange."
    )
    assert view["can_confirm"] is True
    result = restore._confirm(restored, venue, exchange, token=view["confirm_token"])
    assert (result.ok, result.code) == (True, "restore_confirmed"), result
    assert restore._hold(restored, venue) is None
    assert [a.entries_paused for a in load_config(restored).armed] == [False]
    assert exchange.sent() == [], "nothing is sold, placed or cancelled"


def _asserted_stop_record(stop_coid: str) -> dict:
    """What an operator's resolve journals for a repaired stop it says executed the whole position, no fill id named."""
    return {
        "ts": 2,
        "kind": "tick",
        "venue": KRAKEN,
        "pack": restore.PACK,
        "bar_ts": restore.ENTRY_BAR,
        "detail": {
            "pair": KRAKEN_PAIR,
            "mode": "live",
            "reason": run.RECONCILED_REASON,
            "resolved_coid": stop_coid,
            "entry_qty": "0",
            "exit_qty": "0",
            "stop_qty": str(restore.OWNED),
            "entry_coid": stop_coid,
        },
    }


def test_a_fill_of_a_stop_resolved_without_fill_ids_keeps_a_flat_restored_run_from_being_confirmed(
    tmp_path_factory, monkeypatch
):
    stop_coid = restore._coid("stop", restore.ENTRY_BAR, venue=KRAKEN, pair=KRAKEN_PAIR)
    # Saved after an operator said the run's repaired stop sold its whole position: the journal is flat.
    source = restore._saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: restore._arm(d, venue=KRAKEN)],
        records=[restore._entry_record(venue=KRAKEN), _asserted_stop_record(stop_coid)],
    )
    restored = restore._restore(source, tmp_path_factory, monkeypatch)
    # The exchange lists a fill of that stop: it may be one the operator already counted, or a new one.
    exchange = restore._Exchange(
        pair=KRAKEN_PAIR, fills=[_sale(KRAKEN_PAIR, order_unknown=False, order_coid=stop_coid, fill_id="T-STOP-1")]
    )

    view = restore._compare(restored, KRAKEN, exchange)

    [row] = view["arms"]
    assert row["restored"]["position"] == "0"
    assert row["agrees"] is False
    assert row["message"] == "Krellbot is still checking a sale or a stop of this run against the exchange's records."
    result = restore._confirm(restored, KRAKEN, exchange, token=view["confirm_token"])
    assert (result.ok, result.code) == (False, "restore_unmatched")

    # The tick holds that fill for the operator at any position, and so holds the run.
    live_gate.release_kill(restored)
    restore._live(restored, monkeypatch, venue=KRAKEN)
    assert restore._tick(restored, KRAKEN, exchange, restore.HOLD) == 0
    assert restore._held(restored, restore.HOLD) == [("unmatched", "restore_unmatched")]
    view = restore._compare(restored, KRAKEN, exchange)
    assert view["can_confirm"] is False
    assert restore._hold(restored, KRAKEN) is not None
    assert exchange.sent() == []
