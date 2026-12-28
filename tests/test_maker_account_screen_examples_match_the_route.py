"""The maker account panel's tests read real answers of the route, from a start to a close, and its real refusals.

One Coinbase account starts, bids, fills part of its bid, quotes both sides, is asked to close, sells part of what it
holds into a bid, finds no bid size left to sell into, and sells the rest. Beside it are a book that did not follow the
last one, a book that could not bid during a freeze, an account closed with nothing held, an account that closed itself
near its book limit (here 6 books, so the fixture stays small), and a Kraken account started under the legacy spelling
XXBTZUSD. The refusals are the route's whole answers, status and body, to commands the panel sends. Amounts are the
engine's own strings, trailing zeros included, as a person sees them.

When an answer changes on purpose, write the file again from ``answers`` with the same fixtures, as ``written`` lays it
out: each answer on a line of its own.
"""

import json
from contextlib import contextmanager
from pathlib import Path

from krellbot.application import forward, forward_maker, live_gate
from tests.test_forward_maker import NEXT, SETTINGS, URL, Desk, _damage, quoting
from tests.test_ns06_jobs import _post_json

EXAMPLES = Path(__file__).parents[1] / "frontend/src/features/paper/makerAccountExamples.json"
# The account of the main flow after each command, in order.
FLOW = ("start", "bid", "partial", "both", "closing", "selling", "no_bids", "closed")


def _compact(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def written(found):
    """The examples file: named answers and named refusals, one compact JSON value a line, keys sorted."""
    parts = []
    for key, rows in sorted(found.items()):
        lines = ",\n".join(f"    {_compact(name)}: {_compact(row)}" for name, row in sorted(rows.items()))
        parts.append(f"  {_compact(key)}: {{\n{lines}\n  }}")
    return "{\n" + ",\n".join(parts) + "\n}\n"


def _refused(desk, action, status, **fields):
    """The route's whole answer to a command it refuses, and the account file exactly as it was."""
    before = desk.file.read_bytes() if desk.file.exists() else None
    answer = desk.post(action, status, **fields)
    assert (desk.file.read_bytes() if desk.file.exists() else None) == before
    return {"status": status, "answer": answer}


def answers(root, monkeypatch):
    """The named answers and refusals, each account in a home of its own."""
    rows, refused = {}, {}

    desk = Desk(root / "flow", monkeypatch)
    refused["not_found"] = _refused(desk, "read", 404)
    refused["book_unavailable"] = _refused(desk, "start", 409, settings=SETTINGS)
    status, _headers, raw, _ = _post_json(
        desk.app, URL, {"action": "read", "venue": "coinbase", "pair": "ETHUSD"}, headers=desk.auth
    )
    refused["invalid_command"] = {"status": status, "answer": json.loads(raw)}
    desk.record(([("99", "3")], [("101", "2")]))
    rows["start"] = desk.start()
    refused["exists"] = _refused(desk, "start", 409, settings=SETTINGS)
    refused["no_new_book"] = _refused(desk, "advance", 409, receipt=desk.receipt)
    desk.record(([("99", "1"), ("98", "4")], [("100", "5")]))
    rows["bid"] = desk.advance()
    refused["receipt_stale"] = _refused(desk, "advance", 409, receipt=rows["start"]["receipt"])
    desk.record(([("98", "2")], [("99", "1"), ("100", "3")]))
    rows["partial"] = desk.advance()
    desk.record(([("100", "1.5"), ("99", "1")], [("101", "2")]))
    rows["both"] = desk.advance()
    rows["closing"] = desk.close()
    refused["close_requested"] = _refused(desk, "close", 409, receipt=desk.receipt)
    desk.record(([("99", "0.5")], [("100", "5")]))
    rows["selling"] = desk.advance()
    desk.record(([("99", "0.5")], [("100", "5")]))  # The 0.5 at 99 is the size the last sale took.
    rows["no_bids"] = desk.advance()
    desk.record(([("99", "0.5"), ("98", "1")], [("100", "5")]))
    rows["closed"] = desk.advance()
    desk.record(([("99", "1")], [("100", "1")]))
    refused["closed"] = _refused(desk, "advance", 409, receipt=desk.receipt)

    gap = Desk(root / "gap", monkeypatch)
    quoting(gap)
    gap.record("provider_unavailable", NEXT)
    rows["gap"] = gap.advance()
    gap.record(([("101", "1")], [("103", "1")]))
    original = live_gate.entry_lock

    @contextmanager
    def busy(lock_home):
        yield False

    monkeypatch.setattr(live_gate, "entry_lock", busy)
    refused["busy"] = _refused(gap, "advance", 409, receipt=gap.receipt)
    monkeypatch.setattr(live_gate, "entry_lock", original)

    blocked = Desk(root / "blocked", monkeypatch)
    quoting(blocked)
    blocked.record(NEXT)
    live_gate.engage_kill(blocked.home, reason="stop", now=1)
    rows["blocked"] = blocked.advance()

    frozen = Desk(root / "frozen", monkeypatch)
    frozen.record(NEXT)
    live_gate.engage_kill(frozen.home, reason="stop", now=1)
    refused["entries_frozen"] = _refused(frozen, "start", 409, settings=SETTINGS)

    flat = Desk(root / "flat", monkeypatch)
    flat.record(([("99", "3")], [("101", "2")]))
    flat.start()
    rows["closed_flat"] = flat.close()

    kraken = Desk(root / "kraken", monkeypatch, "kraken", "XXBTZUSD")
    kraken.record(([("99", "3")], [("101", "2")]))
    rows["kraken_start"] = kraken.start()
    kraken.record(([("99", "1"), ("98", "4")], [("100", "5")]))
    rows["kraken_bid"] = kraken.advance()

    model = Desk(root / "model", monkeypatch)
    quoting(model)
    _head, body = forward_maker._load(model.home, model.name)
    body["fill_model"]["version"] = 2
    model.file.write_bytes(forward._encode(model.name, body, forward_maker._pool(model.name, body), kind="maker")[1])
    refused["fill_model_changed"] = _refused(model, "read", 409)

    damaged = Desk(root / "damaged", monkeypatch)
    quoting(damaged)
    _damage("truncated", damaged.file)
    refused["unreadable"] = _refused(damaged, "read", 500)

    near = Desk(root / "near", monkeypatch)
    monkeypatch.setattr(forward_maker, "MAX_BOOKS", 6)  # Within 1% of it means from 5 books.
    quoting(near)
    near.record(([("100", "0.4")], [("102", "1")]))
    rows["near_limit"] = near.advance()
    near.record(([("100", "0.4")], [("102", "1")]))
    near.advance()
    near.record(([("100", "1")], [("102", "1")]))
    refused["history_full"] = _refused(near, "advance", 409, receipt=near.receipt)
    return {"answers": rows, "refused": refused}


def test_the_panels_examples_are_the_routes_answers_from_start_to_close(home, monkeypatch):
    found = answers(home, monkeypatch)
    rows, refused = found["answers"], found["refused"]
    assert [rows[name]["status"] for name in FLOW] == ["active"] * 4 + ["closing"] * 3 + ["closed"]
    assert [rows[name]["step"]["action"] for name in FLOW] == ["start", "advance", "advance", "advance", "close"] + [
        "advance"
    ] * 3
    assert [[quote["side"] for quote in rows[name]["quotes"]] for name in ("bid", "partial", "both")] == [
        ["buy"],
        ["buy"],
        ["buy", "sell"],
    ]
    assert [fill["side"] for fill in rows["partial"]["step"]["fills"]] == ["buy"]
    assert rows["partial"]["inventory"] != "0"
    # The engine's amounts in full: the bid of 1 left at 99 holds back its cost and the 1.2% fee.
    assert rows["both"]["reserved_cash"] == "100.18800000000"
    sales = rows["selling"]["step"]["fills"] + rows["closed"]["step"]["fills"]
    assert [(fill["order"], fill["price"]) for fill in sales] == [(None, "99"), (None, "98")]
    assert rows["no_bids"]["step"]["fills"] == [] and rows["no_bids"]["inventory"] != "0"
    assert rows["gap"]["step"]["gap"] and not rows["gap"]["step"]["blocked"]
    assert rows["blocked"]["step"]["blocked"] and rows["blocked"]["step"]["events"][0]["reason"] == "frozen"
    assert rows["near_limit"]["status"] == "closing"
    assert rows["near_limit"]["step"]["events"][-1]["reason"] == "history_limit"
    assert (rows["closed_flat"]["status"], rows["closed_flat"]["step"]["action"]) == ("closed", "close")
    assert rows["kraken_start"]["pair"] == "XXBTZUSD" and rows["kraken_bid"]["last_book"]["source_sequence"] is None
    assert {name: (row["status"], row["answer"]["error"]["code"]) for name, row in refused.items()} == {
        "book_unavailable": (409, "maker_book_unavailable"),
        "busy": (409, "maker_busy"),
        "close_requested": (409, "maker_close_requested"),
        "closed": (409, "maker_account_closed"),
        "entries_frozen": (409, "maker_entries_frozen"),
        "exists": (409, "maker_account_exists"),
        "fill_model_changed": (409, "maker_fill_model_changed"),
        "history_full": (409, "maker_history_full"),
        "invalid_command": (400, "invalid_maker_command"),
        "no_new_book": (409, "maker_no_new_book"),
        "not_found": (404, "maker_account_not_found"),
        "receipt_stale": (409, "maker_receipt_stale"),
        "unreadable": (500, "maker_account_unreadable"),
    }
    text = EXAMPLES.read_text(encoding="utf-8")
    assert json.loads(text) == found and text == written(found)
