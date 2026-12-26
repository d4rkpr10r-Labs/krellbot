"""Order history from builds before v0.9.9 never holds a paper run that did not make it.

Builds before v0.9.9 committed paper orders to the Outbox without the
strategy, version and bar of the intent (v0.9.7's bodies hold kind, qty,
stop and pair; v0.9.5's rows hold no mode or venue either), and builds
before the Outbox placed paper buys that no Outbox row names. Such history
says nothing about a run started since: the run applies a revision and
buys. A run's own order stripped to that old shape is still held, because
the paper wallet shows its buy and the run's journal does not. Once the
run's journal names that order, or the version that placed it decides its
bar again under the same order id, it holds nothing. A buy the paper
wallet gives no time for (none, or one that is not a JSON integer above
0) could be a buy of any bar, so it holds like a buy made since the bar
opened. Such a time stops nothing else: the wallet reads it as 0 and
keeps it, the run still sells once, buys again and has a lost stop
restored, and such a time on a sale of another pair leaves the exit and
an Apply as they are.
"""

import json
import sqlite3
from decimal import Decimal

import pytest

from krellbot.storage.database import OperationalStore
from krellbot.venues.paper import UntimedFill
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

NO_TIME = object()
# What a paper wallet fill may hold in place of the JSON integer above 0 it is stamped with.
NO_KNOWN_TIME = {
    "no time": NO_TIME,
    "null": None,
    "0": 0,
    "a negative time": -5,
    "a fraction": 1.5,
    "true": True,
    "text": "abc",
    "a number as text": "1",
    "Infinity": float("inf"),
    "-Infinity": float("-inf"),
    "NaN": float("nan"),
}


def _stamp(fill, made_ms):
    """Give ``fill`` the time ``made_ms``; ``NO_TIME`` leaves it none."""
    if made_ms is NO_TIME:
        fill.pop("ts_ms", None)
    else:
        fill["ts_ms"] = made_ms


def _times(home):
    """The time each paper wallet fill holds on disk, as JSON text; ``None`` for none."""
    return [json.dumps(fill["ts_ms"]) if "ts_ms" in fill else None for fill in t._wallet(home)["recent_fills"]]


def _edit_wallet(home, change):
    t._wallet_edit(change)(home / "run" / f"paper-{t.VENUE}.json")


def _sales(home):
    return [fill for fill in t._wallet(home)["recent_fills"] if fill["side"] == "sell" and fill["pair"] == t.PAIR]


def _two_revisions(home):
    current = t._save(home, t._pack(cap=40))
    newer = t._save(home, t._pack(cap=40, stop_pct=40, version="1.1.0"), parent=current)
    return current, newer


def _left_by_an_older_build(home, row, *, made_ms=1):
    """``row`` in the Outbox, if any, and its buy in the paper wallet, made at ``made_ms``: by default before any bar the run reads.

    ``NO_TIME`` leaves the buy without a time.
    """
    if row is not None:
        with OperationalStore(home / "ops.sqlite").transaction() as db:
            db.execute("INSERT INTO ledger(kind,payload) VALUES('outbox',?)", (json.dumps(row, sort_keys=True),))
    venue = t._paper_venue(home, t.ENTRY)
    fill = {
        "id": "old-entry",
        "coid": "old-entry",
        "pair": t.PAIR,
        "side": "buy",
        "qty": Decimal(1),
        "price": Decimal(3),
        "fee": Decimal(0),
        "fee_asset": "USD",
    }
    _stamp(fill, made_ms)
    venue._state["recent_fills"].append(fill)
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


@pytest.mark.parametrize("made", list(NO_KNOWN_TIME))
def test_a_buy_the_paper_wallet_gives_no_known_time_holds_the_entry_as_one_made_since_the_bar_opened(home, made):
    current, _newer = _two_revisions(home)
    # No order names it, and it could have been made at any time: also after bar 2 opened.
    _left_by_an_older_build(home, OLDER["a paper buy from before the Outbox"], made_ms=NO_KNOWN_TIME[made])
    t._arm(home, current)

    t._paper_tick(home, t.ENTRY)

    assert [buy["coid"] for buy in t._buys(home)] == ["old-entry"]
    assert _refused(home) == ["obligations_unavailable"]


@pytest.mark.parametrize("made", list(NO_KNOWN_TIME))
def test_an_apply_is_refused_while_the_paper_wallet_gives_no_known_time_for_a_buy_no_record_explains(home, made):
    current, newer = _two_revisions(home)
    _left_by_an_older_build(home, OLDER["a paper buy from before the Outbox"], made_ms=NO_KNOWN_TIME[made])
    t._arm(home, current)
    before = t._on_disk(home)

    # The buy may be one the run made since it started.
    result = t._apply(home, newer)

    assert (result.ok, result.code) == (False, "obligations_unavailable")
    assert t._on_disk(home) == before


@pytest.mark.parametrize("made", list(NO_KNOWN_TIME))
def test_the_paper_wallet_reads_a_fill_with_no_known_time_as_made_at_0_and_keeps_what_it_holds(home, made):
    _left_by_an_older_build(home, None, made_ms=NO_KNOWN_TIME[made])
    wallet = home / "run" / f"paper-{t.VENUE}.json"
    stored = wallet.read_bytes()

    [fill] = t._paper_venue(home, t.ENTRY).snapshot().recent_fills

    assert (isinstance(fill, UntimedFill), fill.ts_ms) == (True, 0)
    assert wallet.read_bytes() == stored


@pytest.mark.parametrize("made", list(NO_KNOWN_TIME))
def test_a_run_whose_buy_has_no_known_time_sells_it_once_and_buys_again(home, made):
    t._arm(home, t._save(home, t._pack(cap=40)))
    t._paper_tick(home, t.ENTRY)
    [bought] = t._buys(home)
    _edit_wallet(home, lambda state: _stamp(state["recent_fills"][0], NO_KNOWN_TIME[made]))
    stored = _times(home)

    for closes in (t.HOLD, t.EXIT):
        t._paper_tick(home, closes)
    [sale] = _sales(home)
    # Bar 5: the entry rule, flat after the exit.
    t._paper_tick(home, t.ENTRY_AGAIN)

    assert Decimal(sale["qty"]) == Decimal(bought["qty"])
    first, entry = t._buys(home)
    assert (first["coid"], entry["coid"] != bought["coid"]) == (bought["coid"], True), "the run's own entry on bar 5"
    assert _refused(home) == []
    assert _times(home)[: len(stored)] == stored, "the wallet keeps the time it held"


@pytest.mark.parametrize("made", list(NO_KNOWN_TIME))
def test_a_lost_stop_is_restored_next_to_a_buy_with_no_known_time(home, made):
    t._arm(home, t._save(home, t._pack(cap=40)))
    t._paper_tick(home, t.ENTRY)
    [bought] = t._buys(home)

    def lose_the_stop(state):
        _stamp(state["recent_fills"][0], NO_KNOWN_TIME[made])
        state["open_orders"] = []

    _edit_wallet(home, lose_the_stop)

    t._paper_tick(home, t.HOLD)

    [restored] = t._wallet(home)["open_orders"]
    # Rested again at the stop bar 3 asks for: 50% below its close of 13.
    assert (restored["pair"], restored["side"], Decimal(restored["qty"]), Decimal(restored["stop_price"])) == (
        t.PAIR,
        "sell",
        Decimal(bought["qty"]),
        Decimal("6.5"),
    )


def _a_sale_on_another_pair(made_ms):
    """A sale on another pair of the venue, made at ``made_ms``."""

    def add(state):
        fill = {
            "id": "other-sale",
            "coid": "other-sale",
            "pair": t.OTHER_PAIR,
            "side": "sell",
            "qty": "1",
            "price": "3",
            "fee": "0",
            "fee_asset": "USD",
        }
        _stamp(fill, made_ms)
        state["recent_fills"].append(fill)

    return add


@pytest.mark.parametrize("made", list(NO_KNOWN_TIME))
def test_a_sale_on_another_pair_with_no_known_time_leaves_the_exit_as_it_is(home, made):
    t._arm(home, t._save(home, t._pack(cap=40)))
    t._paper_tick(home, t.ENTRY)
    [bought] = t._buys(home)
    _edit_wallet(home, _a_sale_on_another_pair(NO_KNOWN_TIME[made]))

    for closes in (t.HOLD, t.EXIT):
        t._paper_tick(home, closes)

    [sale] = _sales(home)
    assert Decimal(sale["qty"]) == Decimal(bought["qty"])
    assert t.project_ownership(home, t.IDENTITY).attributable_qty == 0


@pytest.mark.parametrize("made", list(NO_KNOWN_TIME))
def test_a_sale_on_another_pair_with_no_known_time_leaves_an_apply_as_it_is(home, made):
    current, newer = _two_revisions(home)
    t._arm(home, current)
    t._paper_tick(home, t.ENTRY)
    _edit_wallet(home, _a_sale_on_another_pair(NO_KNOWN_TIME[made]))

    result = t._apply(home, newer)

    assert (result.ok, result.code) == (True, "revision_applied")


# The keys each older build wrote no value for in an order's Outbox row.
LEFT_OUT = {"v0.9.7": (), "v0.9.5": ("mode", "venue")}


def _strip_strategy_and_bar(home, coid, *, built_by="v0.9.7"):
    """The run's own entry row, as if ``built_by`` had written it: no strategy, version or bar (v0.9.5: no mode or venue)."""
    with sqlite3.connect(home / "ops.sqlite") as db:
        for i, payload in db.execute("SELECT id,payload FROM ledger WHERE kind='outbox'").fetchall():
            row = json.loads(payload)
            if row.get("coid") != coid:
                continue
            body = json.loads(row["body"])
            for key in ("pack_id", "pack_version", "bar_ts"):
                body.pop(key)
            row["body"] = json.dumps(body)
            for key in LEFT_OUT[built_by]:
                row.pop(key)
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


@pytest.mark.parametrize("built_by", list(LEFT_OUT))
def test_the_same_version_recovers_its_own_entry_in_an_older_shape_through_the_outbox(home, built_by):
    current = t._save(home, t._pack(cap=40))
    t._arm(home, current)
    t._lose_the_entry_record(home)
    [bought] = t._buys(home)
    # The stop no longer rests either: nothing shows the run its position.
    t._wallet_edit(lambda state: state.update(open_orders=[]))(home / "run" / f"paper-{t.VENUE}.json")
    _strip_strategy_and_bar(home, bought["coid"], built_by=built_by)
    assert t.project_ownership(home, t.IDENTITY).attributable_qty == 0

    # Bar 2 again, under the version that bought: the buy is under this bar's own order id,
    # which the Outbox finds already sent and never sends again.
    t._paper_tick(home, t.ENTRY)

    assert t._buys(home) == [bought]
    assert _refused(home) == []
    assert t.project_ownership(home, t.IDENTITY).attributable_qty == Decimal(bought["qty"])


def test_a_buy_no_record_explains_holds_the_entry_even_when_the_outbox_holds_its_own_order(home):
    current = t._save(home, t._pack(cap=40))
    t._arm(home, current)
    t._lose_the_entry_record(home)
    [bought] = t._buys(home)
    t._wallet_edit(lambda state: state.update(open_orders=[]))(home / "run" / f"paper-{t.VENUE}.json")
    _strip_strategy_and_bar(home, bought["coid"])
    # Made half an hour after bar 2 opened, and no order names it.
    _left_by_an_older_build(home, OLDER["a paper buy from before the Outbox"], made_ms=2 * t.H + t.H // 2)

    # The Outbox answers for bar 2's own order id, and for no other buy.
    t._paper_tick(home, t.ENTRY)

    assert [buy["coid"] for buy in t._buys(home)] == [bought["coid"], "old-entry"]
    assert _refused(home) == ["obligations_unavailable"]
    assert t.project_ownership(home, t.IDENTITY).attributable_qty == 0


def _a_journaled_entry_whose_row_an_older_build_wrote(home, built_by):
    """The run buys on bar 2 and journals it; its Outbox row then reads as ``built_by`` wrote it."""
    current, newer = _two_revisions(home)
    t._arm(home, current)
    t._paper_tick(home, t.ENTRY)
    [bought] = t._buys(home)
    _strip_strategy_and_bar(home, bought["coid"], built_by=built_by)
    return newer, bought


@pytest.mark.parametrize("built_by", list(LEFT_OUT))
def test_a_run_whose_journal_names_its_own_entry_in_an_older_shape_applies_a_revision(home, built_by):
    newer, bought = _a_journaled_entry_whose_row_an_older_build_wrote(home, built_by)

    # No Outbox row places the buy on a strategy and a bar, but the run's journal names its order id.
    result = t._apply(home, newer)

    assert (result.ok, result.code) == (True, "revision_applied")
    assert t._buys(home) == [bought]


@pytest.mark.parametrize("built_by", list(LEFT_OUT))
def test_a_run_whose_journal_names_its_own_entry_in_an_older_shape_buys_on_a_later_bar(home, built_by):
    _newer, bought = _a_journaled_entry_whose_row_an_older_build_wrote(home, built_by)

    # Sold on bar 4; the bar 2 buy was stamped after bar 5 opened, as the tick reads these bars.
    for closes in (t.HOLD, t.EXIT, t.ENTRY_AGAIN):
        t._paper_tick(home, closes)

    first, entry = t._buys(home)
    assert (first, entry["coid"] != bought["coid"]) == (bought, True), "the run's own entry on bar 5"
    assert _refused(home) == []
