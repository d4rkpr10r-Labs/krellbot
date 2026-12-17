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
