"""A revision must not turn a missing paper receipt into another buy."""

import json
import sqlite3

import pytest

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
