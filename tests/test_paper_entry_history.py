"""A revision must not turn a missing paper receipt into another buy."""

import json
import sqlite3
from decimal import Decimal

import pytest

from krellbot.pack.model import Candle
from krellbot.storage.outbox import Outbox
from tests import test_paper_apply_revision_keeps_position as t


def _closed(home):
    current = t._save(home, t._pack(cap=40))
    newer = t._save(home, t._pack(cap=40, stop_pct=40, version="1.1.0"), parent=current)
    t._arm(home, current)
    t._lose_the_entry_record(home)
    [bought] = t._buys(home)
    t._closed_by_the_person(home, t.ENTRY)
    return newer, bought


def _change_entry(home, bought, field):
    with sqlite3.connect(home / "ops.sqlite") as db:
        for i, s in db.execute("SELECT id,payload FROM ledger WHERE kind='outbox'").fetchall():
            row = json.loads(s)
            if row.get("coid") != bought["coid"]:
                continue
            body = json.loads(row["body"])
            assert body["kind"] == "entry"
            if field == "blank_venue":
                row["venue"] = ""
            elif field == "empty_body":
                body = {}
            elif field == "broken_kind":
                body["kind"] = None
            elif field == "bad_pack_id":
                body["pack_id"] = ["bad"]
            elif field == "legacy":
                for key in ("pack_id", "bar_ts", "pack_version"):
                    body.pop(key)
            elif field != "malformed":
                body.pop(field)
            row["body"] = "{" if field == "malformed" else json.dumps(body)
            db.execute("UPDATE ledger SET payload=? WHERE id=?", (json.dumps(row), i))
            return
    pytest.fail("no entry intent")


@pytest.mark.parametrize(
    "field",
    [
        "kind",
        "pair",
        "bar_ts",
        "pack_id",
        "pack_version",
        "blank_venue",
        "empty_body",
        "broken_kind",
        "bad_pack_id",
        "legacy",
        "malformed",
    ],
)
def test_partial_history_blocks_apply(home, field):
    newer, bought = _closed(home)
    _change_entry(home, bought, field)
    result = t._apply(home, newer)
    assert not result.ok
    assert result.code in ("obligations_unavailable", "entry_not_journaled")
    assert t._buys(home) == [bought]


def _assert_held(home, bought, code):
    t._paper_tick(home, t.ENTRY)
    assert t._buys(home) == [bought]
    assert any(
        row.get("kind") == "tick" and row["detail"].get("intent_refused") == code
        for row in t.kb_journal.read_records_lenient(home)
    )


def test_regressed_feed_after_later_receipt_cannot_rebuy(home):
    newer, bought = _closed(home)
    assert t._apply(home, newer).code == "entry_not_journaled"
    t._paper_tick(home, t.HOLD)
    assert t._apply(home, newer).ok
    t._resumed(home)
    _assert_held(home, bought, "entry_bar_already_seen")


@pytest.mark.parametrize("budget", ["MAX_ROWS", "MAX_RECORD_BYTES", "MAX_HISTORY_BYTES"])
def test_over_budget_never_uses_partial_history(home, monkeypatch, budget):
    from krellbot.execution import paper_history

    newer, bought = _closed(home)
    t._paper_tick(home, t.HOLD)
    assert t._apply(home, newer).ok
    t._resumed(home)
    monkeypatch.setattr(paper_history, budget, 1)
    assert paper_history.entry_history(home, pack_id="rearm-timing", pair=t.PAIR, venue=t.VENUE) is None
    _assert_held(home, bought, "obligations_unavailable")


def test_history_damaged_after_apply_blocks_paper_entry(home):
    newer, bought = _closed(home)
    t._paper_tick(home, t.HOLD)
    assert t._apply(home, newer).ok
    t._resumed(home)
    _change_entry(home, bought, "malformed")
    _assert_held(home, bought, "obligations_unavailable")


def test_missing_outbox_after_apply_cannot_rebuy_a_wallet_fill(home):
    newer, bought = _closed(home)
    t._paper_tick(home, t.HOLD)
    assert t._apply(home, newer).ok
    t._resumed(home)
    with sqlite3.connect(home / "ops.sqlite") as db:
        assert db.execute("DELETE FROM ledger WHERE kind='outbox'").rowcount
    _assert_held(home, bought, "obligations_unavailable")


def _add_audit_traffic(home):
    from krellbot.execution import paper_history
    from krellbot.storage.database import OperationalStore

    with OperationalStore(home / "ops.sqlite").transaction() as db:
        db.executemany("INSERT INTO ledger(kind,payload) VALUES('audit',?)", [("{}",)] * (paper_history.MAX_ROWS + 1))


def test_full_unrelated_ledger_allows_apply_and_a_fresh_buy(home):
    current = t._save(home, t._pack(cap=40))
    newer = t._save(home, t._pack(cap=40, stop_pct=40, version="1.1.0"), parent=current)
    t._arm(home, current)
    _add_audit_traffic(home)
    assert t._apply(home, newer).ok
    t._paper_tick(home, t.ENTRY)
    assert len(t._buys(home)) == 1


def test_apply_refuses_over_budget_order_history(home, monkeypatch):
    from krellbot.execution import paper_history

    newer, bought = _closed(home)
    t._paper_tick(home, t.HOLD)
    monkeypatch.setattr(paper_history, "MAX_ROWS", 1)
    assert t._apply(home, newer).code == "obligations_unavailable"
    assert t._buys(home) == [bought]


def test_old_damaged_order_is_not_hidden_by_audit_traffic_or_index_upgrade(home):
    newer, bought = _closed(home)
    t._paper_tick(home, t.HOLD)
    _change_entry(home, bought, "malformed")
    _add_audit_traffic(home)
    with sqlite3.connect(home / "ops.sqlite") as db:
        db.execute("DROP INDEX ledger_order_history")
    assert t._apply(home, newer).code == "obligations_unavailable"
    with sqlite3.connect(home / "ops.sqlite") as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM ledger INDEXED BY ledger_order_history WHERE kind IN ('outbox','intent_resolved')"
            ).fetchone()[0]
            > 0
        )
    t._resumed(home)
    _assert_held(home, bought, "obligations_unavailable")


def _add_orders(home, count, *, venue, pair, mode="paper"):
    from krellbot.storage.database import OperationalStore

    def payloads():
        for i in range(count):
            body = {
                "kind": "entry",
                "pack_id": "another",
                "pack_version": "1.0.0",
                "pair": pair,
                "bar_ts": i + 1,
                "qty": "1",
            }
            yield (
                json.dumps(
                    {
                        "mode": mode,
                        "venue": venue,
                        "coid": f"{mode}-{venue}-{i}",
                        "sent": True,
                        "body": json.dumps(body),
                    }
                ),
            )

    with OperationalStore(home / "ops.sqlite").transaction() as db:
        db.executemany("INSERT INTO ledger(kind,payload) VALUES('outbox',?)", payloads())


def test_unrelated_order_volume_allows_first_buy_from_pre_index_home(home):
    from krellbot.execution import paper_history

    current = t._save(home, t._pack(cap=40))
    t._arm(home, current)
    _add_orders(home, paper_history.MAX_ROWS + 1, venue=t.VENUE, pair=t.OTHER_PAIR)
    _drop_history_indexes(home)
    t._paper_tick(home, t.ENTRY)
    assert len(t._buys(home)) == 1


def _drop_history_indexes(home):
    with sqlite3.connect(home / "ops.sqlite") as db:
        for (name,) in db.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'ledger_order_%'"
        ).fetchall():
            db.execute(f'DROP INDEX "{name}"')


def test_apply_upgrades_pre_index_home_without_counting_other_venues_or_live_orders(home, monkeypatch):
    from krellbot.execution import paper_history

    current = t._save(home, t._pack(cap=40))
    newer = t._save(home, t._pack(cap=40, stop_pct=40, version="1.1.0"), parent=current)
    t._arm(home, current)
    _add_orders(home, 3, venue="coinbase", pair=t.PAIR)
    _add_orders(home, 3, venue=t.VENUE, pair=t.PAIR, mode="live")
    _drop_history_indexes(home)
    monkeypatch.setattr(paper_history, "MAX_ROWS", 2)
    assert t._apply(home, newer).ok


def test_other_markets_cannot_hide_an_unknown_order_or_exhaust_recovery(home, monkeypatch):
    from krellbot.execution import paper_history

    current = t._save(home, t._pack(cap=40))
    newer = t._save(home, t._pack(cap=40, stop_pct=40), parent=current)
    t._arm(home, current)
    t._lose_the_entry_record(home)
    [bought] = t._buys(home)
    t._closed_by_the_person(home, t.ENTRY)
    _add_orders(home, 12, venue=t.VENUE, pair=t.OTHER_PAIR)
    monkeypatch.setattr(paper_history, "MAX_ROWS", 8)
    assert t._apply(home, newer).ok
    t._resumed(home)
    t._paper_tick(home, t.ENTRY)
    assert t._buys(home) == [bought]
    with sqlite3.connect(home / "ops.sqlite") as db:
        db.execute("INSERT INTO ledger(kind,payload) VALUES('outbox','{')")
    assert paper_history.entry_history(home, pack_id="rearm-timing", pair=t.PAIR, venue=t.VENUE) is None


@pytest.mark.parametrize("key,first", [("venue", "coinbase"), ("mode", "live"), ("pair", "BTCUSD"), ("body", "{}")])
def test_conflicting_scope_must_not_hide_order_from_index(tmp_path, key, first):
    from krellbot.execution.paper_history import entry_history
    from krellbot.storage.database import OperationalStore

    def conflict(data):
        return json.dumps({key: first})[:-1] + "," + json.dumps(data)[1:]

    body = {"kind": "entry", "pair": t.PAIR, "pack_id": "p", "pack_version": "1", "bar_ts": 1}
    row = {
        "mode": "paper",
        "venue": t.VENUE,
        "coid": "order",
        "sent": True,
        "body": conflict(body) if key == "pair" else json.dumps(body),
    }
    payload = json.dumps(row) if key == "pair" else conflict(row)
    with OperationalStore(tmp_path / "ops.sqlite").transaction() as db:
        db.execute("INSERT INTO ledger(kind,payload) VALUES('outbox',?)", (payload,))
    # Reopen with the old index name present and no v2 index.
    with sqlite3.connect(tmp_path / "ops.sqlite") as db:
        db.execute("DROP INDEX ledger_order_scope_v2")
        db.execute("CREATE INDEX ledger_order_scope ON ledger(id) WHERE kind = 'outbox'")
    OperationalStore(tmp_path / "ops.sqlite").connect().close()
    assert entry_history(tmp_path, pack_id="p", pair=t.PAIR, venue=t.VENUE) is None


# ---- an entry whose outcome was resolved is still history -----------------------------


class _ProcessStopped(BaseException):
    """The process stops: no handler in the tick catches it."""


def _stopped_before_marking_sent(home, closes):
    """A check buys into the paper wallet and the process stops before the Outbox marks the entry sent.

    The entry stays committed and unresolved, and the check's tick record is lost with it.
    """
    real = Outbox._mark_sent

    def stop(_outbox, coid):
        raise _ProcessStopped(coid)

    Outbox._mark_sent = stop
    try:
        with pytest.raises(_ProcessStopped) as stopped:
            t.run.tick(
                venue=t.VENUE,
                venue_obj=t._paper_venue(home, closes),
                reader=lambda _v, _p: t._bars(closes),
                home=home,
            )
    finally:
        Outbox._mark_sent = real
    return str(stopped.value)


def _refused(home):
    return [
        (row.get("bar_ts"), row["detail"]["intent_refused"])
        for row in t.kb_journal.read_records_lenient(home)
        if row.get("kind") == "tick" and row["detail"].get("intent_refused")
    ]


def test_an_entry_resolved_in_operations_still_holds_its_bar_for_another_version(home):
    current = t._save(home, t._pack(cap=40))
    newer = t._save(home, t._pack(cap=40, stop_pct=40, version="1.1.0"), parent=current)
    t._arm(home, current)
    coid = _stopped_before_marking_sent(home, t.ENTRY)
    [bought] = t._buys(home)
    assert t._apply(home, newer).code == "unresolved_order"
    resolved = t.run.resolve_order_by_operator(
        coid=coid, outcome="executed", executed_qty=bought["qty"], confirmation=coid, home=home
    )
    assert resolved.ok, resolved
    t._closed_by_the_person(home, t.ENTRY)

    applied = t._apply(home, newer)

    # The resolution settled the order's outcome; the entry and its bar are still on record.
    assert (applied.ok, applied.code) == (False, "entry_not_journaled")
    t._resumed(home)
    t._paper_tick(home, t.ENTRY)
    assert t._buys(home) == [bought]


def test_an_entry_a_later_check_resolved_still_holds_its_bar_when_the_feed_goes_back(home):
    current = t._save(home, t._pack(cap=40))
    newer = t._save(home, t._pack(cap=40, stop_pct=40, version="1.1.0"), parent=current)
    t._arm(home, current)
    _stopped_before_marking_sent(home, t.ENTRY)
    [bought] = t._buys(home)
    # The check of bar 3 finds the entry filled in the paper wallet, resolves it and journals it.
    t._paper_tick(home, t.HOLD)
    assert not t.kb_obligations.read_obligations(home).unresolved
    t._closed_by_the_person(home, t.HOLD)
    assert t._apply(home, newer).ok
    t._resumed(home)

    # The feed serves bar 2 as the latest again.
    t._paper_tick(home, t.ENTRY)

    assert t._buys(home) == [bought]
    assert _refused(home) == [(2 * t.H, "entry_bar_already_seen")]


def test_a_feed_that_goes_back_past_a_later_entry_does_not_buy_the_earlier_bar_again(home):
    current = t._save(home, t._pack(cap=40))
    newer = t._save(home, t._pack(cap=40, stop_pct=40, version="1.1.0"), parent=current)
    t._arm(home, current)
    t._lose_the_entry_record(home)
    t._closed_by_the_person(home, t.ENTRY)
    t._paper_tick(home, t.HOLD)
    t._resumed(home)
    t._paper_tick(home, t.EXIT)
    # Bar 5's entry is on record, and bar 5 opened after bar 2 had closed.
    t._paper_tick(home, t.ENTRY_AGAIN)
    bought = t._buys(home)
    assert len(bought) == 2
    t._closed_by_the_person(home, t.ENTRY_AGAIN)
    assert t._apply(home, newer).ok
    t._resumed(home)

    # The feed serves bar 2 as the latest again, under the new version's order ids.
    t._paper_tick(home, t.ENTRY)

    assert t._buys(home) == bought
    assert _refused(home) == [(2 * t.H, "entry_bar_already_seen")]


def test_a_stop_and_a_start_onto_another_version_does_not_buy_a_bar_whose_entry_record_was_lost(home):
    current = t._save(home, t._pack(cap=40))
    newer = t._save(home, t._pack(cap=40, stop_pct=40, version="1.1.0"), parent=current)
    t._arm(home, current)
    t._lose_the_entry_record(home)
    [bought] = t._buys(home)
    t._closed_by_the_person(home, t.ENTRY)
    assert t.PaperService(home=home).disarm(venue=t.VENUE, pair=t.PAIR).ok
    t._arm(home, newer)

    # Bar 2 is still the latest, and the new version's entry on it would get another order id.
    t._paper_tick(home, t.ENTRY)

    assert t._buys(home) == [bought]
    assert _refused(home) == [(2 * t.H, "entry_bar_already_seen")]


# ---- the bar rule follows the timeframe ---------------------------------------------------


def _paper_tick_every(home, closes, step):
    bars = [
        Candle(
            ts_ms=i * step,
            open=Decimal(c),
            high=Decimal(c) + 1,
            low=Decimal(c) - 1,
            close=Decimal(c),
            volume=Decimal(100),
        )
        for i, c in enumerate(closes)
    ]
    venue = t.PaperVenue(
        t.VENUE,
        rules_provider=t.default_rules,
        candle_reader=lambda _v, _p: bars,
        home=home,
        starting_cash=Decimal(1000),
    )
    assert t.run.tick(venue=t.VENUE, venue_obj=venue, reader=lambda _v, _p: bars, home=home) == 0


def test_a_coarser_timeframe_after_stop_and_start_enters_on_a_bar_that_spans_the_earlier_entry(home):
    hourly = t._save(home, t._pack(cap=40))
    four_hourly = t._save(home, t._pack(cap=40, timeframe="4h", version="1.1.0"), parent=hourly)
    t._arm(home, hourly)
    entry = ("10",) * 9 + ("12",)
    # Bought on the hourly bar that opens at 9h, sold on the one that opens at 10h.
    _paper_tick_every(home, entry, t.H)
    _paper_tick_every(home, (*entry, "10"), t.H)
    assert len(t._buys(home)) == 1
    assert t.PaperService(home=home).disarm(venue=t.VENUE, pair=t.PAIR).ok
    t._arm(home, four_hourly)

    # The 4h bar that opens at 8h closes at 12h, after both: a new decision, not the 9h bar again.
    _paper_tick_every(home, ("10", "10", "12"), 4 * t.H)

    assert len(t._buys(home)) == 2
    assert _refused(home) == []


# ---- the hold is paper-only and keeps the original order id's recovery ---------------------


def test_the_same_version_recovers_its_entry_through_the_outbox_instead_of_holding_the_bar(home):
    current = t._save(home, t._pack(cap=40))
    t._arm(home, current)
    t._lose_the_entry_record(home)
    [bought] = t._buys(home)
    # The stop no longer rests either: nothing shows the run its position.
    t._wallet_edit(lambda state: state.update(open_orders=[]))(home / "run" / f"paper-{t.VENUE}.json")
    assert t.project_ownership(home, t.IDENTITY).attributable_qty == 0

    # Bar 2 again, under the version that bought: the Outbox finds its entry already sent.
    t._paper_tick(home, t.ENTRY)

    assert t._buys(home) == [bought]
    assert _refused(home) == []
    assert t.project_ownership(home, t.IDENTITY).attributable_qty == Decimal(bought["qty"])


def test_the_same_version_holds_its_entry_once_the_outbox_has_lost_the_order(home):
    current = t._save(home, t._pack(cap=40))
    t._arm(home, current)
    t._lose_the_entry_record(home)
    [bought] = t._buys(home)
    t._wallet_edit(lambda state: state.update(open_orders=[]))(home / "run" / f"paper-{t.VENUE}.json")
    with sqlite3.connect(home / "ops.sqlite") as db:
        assert db.execute("DELETE FROM ledger WHERE kind='outbox'").rowcount

    # Bar 2 again, under the version that bought: no Outbox row holds its order id any more, so
    # sending that id again would credit what the entry sizes to now, not what was bought.
    t._paper_tick(home, t.ENTRY)

    assert t._buys(home) == [bought]
    assert _refused(home) == [(2 * t.H, "obligations_unavailable")]
    assert t.project_ownership(home, t.IDENTITY).attributable_qty == 0


def test_paper_order_history_never_holds_a_live_entry(home, live_capable_release, monkeypatch):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    t._grant(home, t.PAIR)
    t.secrets.store(t.VENUE, t.KRAKEN_KEY, t.KRAKEN_SECRET)
    running = t._save(home, t._pack())
    assert (
        t.run.arm_pack(
            t._path(home, running),
            venue=t.VENUE,
            mode="live",
            key_check=t._trade_only,
            home=home,
            skip_confirm=True,
            read_loss_basis=lambda _venue, _pair: Decimal(1000),
        )
        == 0
    )
    # A paper entry of the same strategy on this venue and pair, on a later bar and under another version.
    body = {"kind": "entry", "pair": t.PAIR, "pack_id": "rearm-timing", "pack_version": "0.9.0", "bar_ts": 5 * t.H}
    row = {"coid": "paper-later", "mode": "paper", "venue": t.VENUE, "sent": True, "body": json.dumps(body)}
    with t.OperationalStore(home / "ops.sqlite").transaction() as db:
        db.execute("INSERT INTO ledger(kind,payload) VALUES('outbox',?)", (json.dumps(row),))
    venue = t._Venue(mode="live")

    t._tick(home, venue, t.ENTRY)

    assert [call[0] for call in venue.placed()] == ["entry"]
    assert _refused(home) == []


# ---- a blank venue or pair is damage, never another market ---------------------------------


def _blank(home, bought, field):
    with sqlite3.connect(home / "ops.sqlite") as db:
        for i, s in db.execute("SELECT id,payload FROM ledger WHERE kind='outbox'").fetchall():
            row = json.loads(s)
            if row.get("coid") != bought["coid"]:
                continue
            if field == "venue":
                row["venue"] = " "
            else:
                body = json.loads(row["body"])
                body["pair"] = " "
                row["body"] = json.dumps(body)
            db.execute("UPDATE ledger SET payload=? WHERE id=?", (json.dumps(row), i))
            return
    pytest.fail("no entry intent")


@pytest.mark.parametrize("field", ["venue", "pair"])
def test_an_order_whose_venue_or_pair_is_blank_holds_the_apply(home, field):
    newer, bought = _closed(home)
    _blank(home, bought, field)

    result = t._apply(home, newer)

    assert (result.ok, result.code) == (False, "obligations_unavailable")
    assert t._buys(home) == [bought]


@pytest.mark.parametrize("field", ["venue", "pair"])
def test_an_order_whose_venue_or_pair_is_blank_holds_paper_entries(home, field):
    newer, bought = _closed(home)
    t._paper_tick(home, t.HOLD)
    assert t._apply(home, newer).ok
    t._resumed(home)
    _blank(home, bought, field)

    _assert_held(home, bought, "obligations_unavailable")


@pytest.mark.parametrize("field", ["venue", "pair"])
def test_a_blank_venue_or_pair_holds_the_bar_of_an_entry_the_journal_names(home, field):
    current = t._save(home, t._pack(cap=40))
    newer = t._save(home, t._pack(cap=40, stop_pct=40, version="1.1.0"), parent=current)
    t._arm(home, current)
    _stopped_before_marking_sent(home, t.ENTRY)
    [bought] = t._buys(home)
    # The check of bar 3 resolves the entry and journals its order id: the wallet's buy is explained,
    # but no tick record of bar 2 holds that bar, so only the entry's order record does.
    t._paper_tick(home, t.HOLD)
    t._closed_by_the_person(home, t.HOLD)
    assert t._apply(home, newer).ok
    t._resumed(home)
    _blank(home, bought, field)

    # The feed serves bar 2 as the latest again.
    t._paper_tick(home, t.ENTRY)

    assert t._buys(home) == [bought]
    assert _refused(home) == [(2 * t.H, "obligations_unavailable")]


def test_opening_the_store_drops_the_order_scope_index_an_earlier_draft_left(tmp_path):
    from krellbot.storage.database import OperationalStore

    OperationalStore(tmp_path / "ops.sqlite").connect().close()
    with sqlite3.connect(tmp_path / "ops.sqlite") as db:
        db.execute("CREATE INDEX ledger_order_scope ON ledger(id) WHERE kind = 'outbox'")

    OperationalStore(tmp_path / "ops.sqlite").connect().close()

    with sqlite3.connect(tmp_path / "ops.sqlite") as db:
        names = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert names == {"ledger_order_history", "ledger_order_scope_v2"}
