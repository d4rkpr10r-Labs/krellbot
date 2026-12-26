"""A restored journal line that cannot be read raises the journal's alert, not a mismatch with the exchange.

When the journal cannot show what a run owns, the tick says so with
``ownership_ambiguous``, the alert any home raises for it. A restored home
holds that run's sales and stops too (``run.restored_home``), and its alert
must still say the journal cannot be read, not that the exchange does not
match the restored records: here the exchange matches them.

In-memory venues and an isolated home; ``PAPER_ONLY_RELEASE`` stays True in
source and the live release is simulated in-process (``live_capable_release``).
"""

from __future__ import annotations

from pathlib import Path

import pytest
import test_restored_home_holds_live_entries_until_confirmed as restore

from krellbot.application import alerts as alerts_app
from krellbot.application import live_gate

pytestmark = pytest.mark.usefixtures("live_capable_release", "home")

KRAKEN = restore.KRAKEN
KRAKEN_PAIR = restore.KRAKEN_PAIR


def _line_that_cannot_be_read(home: Path) -> None:
    """An old, unrelated journal line a disk error left with a byte that is not UTF-8, before the run's entry."""
    [path] = sorted((home / "journal").glob("*.jsonl"))
    path.write_bytes(b'{"kind":"tick","pack":"other","note":"\xff"}\n' + path.read_bytes())


@pytest.mark.parametrize("restored", [True, False], ids=["restored home", "home never restored"])
def test_a_journal_line_that_cannot_be_read_raises_the_journal_alert(restored, tmp_path_factory, monkeypatch):
    source = restore._saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: restore._arm(d, venue=KRAKEN)],
        records=[restore._entry_record(venue=KRAKEN)],
        setup=_line_that_cannot_be_read,
    )
    home = restore._restore(source, tmp_path_factory, monkeypatch) if restored else source
    live_gate.release_kill(home)
    restore._live(home, monkeypatch, venue=KRAKEN)
    # The account and the run's stop match what the records say the run holds.
    exchange = restore._Exchange(pair=KRAKEN_PAIR, base=restore.OWNED, stops=[restore._own_stop()])

    assert restore._tick(home, KRAKEN, exchange, restore.HOLD) == 0

    assert exchange.sent() == []
    [(hold_state, refused)] = restore._held(home, restore.HOLD)
    assert refused == "ownership_ambiguous"
    assert hold_state == ("unmatched" if restored else None), "a restored run's sales and stops still wait"
    raised = sorted((a.kind, a.code) for a in alerts_app.collect(home, now=restore.NOW) if a.kind == "intent_refused")
    assert raised == [("intent_refused", "ownership_ambiguous")], "the alert says the journal cannot be read"
    if restored:
        view = restore._compare(home, KRAKEN, exchange)
        [row] = view["arms"]
        assert row["message"] == (
            "Krellbot cannot determine this run's position from the journal. Check the journal before confirming."
        )
        assert view["can_confirm"] is False
        assert restore._hold(home, KRAKEN) is not None
