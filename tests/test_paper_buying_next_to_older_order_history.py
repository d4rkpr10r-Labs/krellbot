"""Order history from builds before v0.9.9 never holds a paper run that did not make it.

Builds before v0.9.9 committed paper orders to the Outbox without the
strategy, version and bar of the intent (v0.9.7's bodies hold kind, qty,
stop and pair; v0.9.5's rows hold no mode or venue either), and builds
before the Outbox placed paper buys that no Outbox row names. Such history
says nothing about a run started since: the run applies a revision and
buys. A run's own order stripped to that old shape is still held, because
the paper wallet shows its buy and the run's journal does not.
"""

import json
import sqlite3
from decimal import Decimal

import pytest

from krellbot.storage.database import OperationalStore
from tests import test_paper_apply_revision_keeps_position as t

OLD_BODY = json.dumps({"kind": "entry", "pair": t.PAIR, "qty": "1", "stop": "5"}, sort_keys=True, separators=(",", ":"))
# Each shape of order history an older build left on this venue and pair.
OLDER = {
    "an Outbox entry from v0.9.7": {
        "coid": "old-entry",
        "body": OLD_BODY,
        "sent": True,
        "mode": "paper",
        "venue": t.VENUE,
    },
    "an Outbox entry from v0.9.5": {"coid": "old-entry", "body": OLD_BODY, "sent": True},
    "a paper buy from before the Outbox": None,
}


def _two_revisions(home):
    current = t._save(home, t._pack(cap=40))
    newer = t._save(home, t._pack(cap=40, stop_pct=40, version="1.1.0"), parent=current)
    return current, newer


def _left_by_an_older_build(home, row, *, made_ms=1):
    """``row`` in the Outbox, if any, and its buy in the paper wallet, made at ``made_ms``: by default before any bar the run reads."""
    if row is not None:
        with OperationalStore(home / "ops.sqlite").transaction() as db:
            db.execute("INSERT INTO ledger(kind,payload) VALUES('outbox',?)", (json.dumps(row, sort_keys=True),))
    venue = t._paper_venue(home, t.ENTRY)
    venue._state["recent_fills"].append(
        {
            "id": "old-entry",
            "coid": "old-entry",
            "pair": t.PAIR,
            "side": "buy",
            "qty": Decimal(1),
            "price": Decimal(3),
            "ts_ms": made_ms,
            "fee": Decimal(0),
            "fee_asset": "USD",
        }
    )
    venue._persist()


def _refused(home):
    return [
        row["detail"]["intent_refused"]
        for row in t.kb_journal.read_records_lenient(home)
        if row.get("kind") == "tick" and row["detail"].get("intent_refused")
    ]


@pytest.mark.parametrize("older", list(OLDER))
def test_a_new_run_applies_a_revision_and_buys_next_to_older_order_history(home, older):
    current, newer = _two_revisions(home)
    _left_by_an_older_build(home, OLDER[older])
    t._arm(home, current)

    applied = t._apply(home, newer)
    t._paper_tick(home, t.ENTRY)

    assert (applied.ok, applied.code) == (True, "revision_applied")
    older_buy, entry = t._buys(home)
    assert (older_buy["coid"], entry["coid"] != "old-entry") == ("old-entry", True), "the run's own entry on bar 2"
    assert _refused(home) == []


@pytest.mark.parametrize("older", list(OLDER))
def test_an_older_builds_buy_made_since_the_bar_opened_holds_that_entry_and_no_later_one(home, older):
    current, _newer = _two_revisions(home)
    # Made half an hour after bar 2 opened: it could be a buy of bar 2, by any strategy.
    _left_by_an_older_build(home, OLDER[older], made_ms=2 * t.H + t.H // 2)
    t._arm(home, current)

    t._paper_tick(home, t.ENTRY)
    assert [buy["coid"] for buy in t._buys(home)] == ["old-entry"]
    assert _refused(home) == ["obligations_unavailable"]

    # Bar 5 opened after that buy, so the buy is none of bar 5's.
    t._paper_tick(home, t.ENTRY_AGAIN)

    older_buy, entry = t._buys(home)
    assert (older_buy["coid"], entry["coid"] != "old-entry") == ("old-entry", True), "the run's own entry on bar 5"
    assert _refused(home) == ["obligations_unavailable"]


def _strip_strategy_and_bar(home, coid):
    """The run's own entry row, as if an older build had written it: no strategy, version or bar."""
    with sqlite3.connect(home / "ops.sqlite") as db:
        for i, payload in db.execute("SELECT id,payload FROM ledger WHERE kind='outbox'").fetchall():
            row = json.loads(payload)
            if row.get("coid") != coid:
                continue
            body = json.loads(row["body"])
            for key in ("pack_id", "pack_version", "bar_ts"):
                body.pop(key)
            row["body"] = json.dumps(body)
            db.execute("UPDATE ledger SET payload=? WHERE id=?", (json.dumps(row), i))
            return
    pytest.fail("no entry intent")


def _applied(home, newer):
    assert t._apply(home, newer).ok
    t._resumed(home)


def _stopped_and_started(home, newer):
    assert t.PaperService(home=home).disarm(venue=t.VENUE, pair=t.PAIR).ok
    t._arm(home, newer)


SWITCHES = {"an applied revision": _applied, "a stop and a start": _stopped_and_started}


@pytest.mark.parametrize("switch", list(SWITCHES))
def test_a_runs_own_entry_in_the_older_shape_still_holds_its_bar(home, switch):
    current, newer = _two_revisions(home)
    t._arm(home, current)
    t._lose_the_entry_record(home)
    [bought] = t._buys(home)
    t._closed_by_the_person(home, t.ENTRY)
    t._paper_tick(home, t.HOLD)
    SWITCHES[switch](home, newer)
    _strip_strategy_and_bar(home, bought["coid"])

    # The feed serves bar 2 as the latest again, under the new version's order ids.
    t._paper_tick(home, t.ENTRY)

    assert t._buys(home) == [bought]
    assert _refused(home) == ["obligations_unavailable"]


def test_a_further_apply_is_refused_while_the_runs_own_buy_is_missing_from_its_order_history(home):
    current, newer = _two_revisions(home)
    latest = t._save(home, t._pack(cap=40, stop_pct=30, version="1.2.0"), parent=newer)
    t._arm(home, current)
    t._lose_the_entry_record(home)
    [bought] = t._buys(home)
    t._closed_by_the_person(home, t.ENTRY)
    t._paper_tick(home, t.HOLD)
    _applied(home, newer)
    _strip_strategy_and_bar(home, bought["coid"])
    before = t._on_disk(home)

    # The run bought before the first apply, which gave it a new arm time.
    result = t._apply(home, latest)

    assert (result.ok, result.code) == (False, "obligations_unavailable")
    assert t._on_disk(home) == before
    assert t._buys(home) == [bought]
