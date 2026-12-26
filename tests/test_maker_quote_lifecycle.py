"""Maker quotes replay through consecutive recorded books (ADR 1008).

A quote fills only from opposing size that a later book shows at or beyond its price, and it fills at its
own price. Each fill names its book. Size taken stays spent while its price is shown. Cash, units and
reservations reconcile exactly after every book. Nothing reads a wallet or writes to the home.
"""

from __future__ import annotations

import json
import random
import sqlite3
from collections import defaultdict
from contextlib import closing
from decimal import ROUND_CEILING, ROUND_FLOOR, Context, Inexact, Rounded, Subnormal, localcontext
from decimal import Decimal as D
from fractions import Fraction

import pytest

from krellbot.application import market_maker
from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_variants import _digest
from krellbot.data import spot_books
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _bootstrap_session
from tests.test_paper_vs_replay_attribution import _build_app, _tree

PATH = "/api/v1/paper/maker-replay"
NOW = 1_810_000_000_000
STEP = 15_000
PLAN = {
    "venue": "coinbase",
    "pair": "ETH-USD",
    "first": 1,
    "last": 7,
    "cash": "1000",
    "inventory": "1",
    "max_inventory": "3",
    "quantity": "2",
    "lifetime": 4,
    "reprice_bps": 1000,
    "frozen": [],
}
# (bids, asks) for each recorded book, best first.
LIFECYCLE = [
    ([("99", "3")], [("101", "2")]),
    ([("99", "1"), ("98", "4")], [("100", "5")]),
    ([("98", "2")], [("99", "1"), ("100", "3")]),
    ([("98", "2")], [("99", "1"), ("100", "3")]),
    ([("98", "2")], [("99", "2.5"), ("100", "3")]),
    ([("100", "1.5"), ("99", "1")], [("101", "2")]),
    ([("100", "1")], [("101", "1")]),
]
RECEIPT = {
    "schema_version",
    "mode",
    "venue",
    "pair",
    "fill_model",
    "fee_bps",
    "plan",
    "books",
    "events",
    "fills",
    "ledger",
    "cash",
    "inventory",
    "books_sha256",
    "ordered_events_sha256",
    "ordered_fill_sha256",
    "ledger_sha256",
    "receipt_sha256",
}


def observed(monkeypatch, bids, asks, *, number, at, venue="coinbase", pair="ETH-USD"):
    """One book as the recorder stores it, read through the real decoder."""
    if venue == "coinbase":
        wire = {"sequence": number, "bids": [[p, q, 1] for p, q in bids], "asks": [[p, q, 1] for p, q in asks]}
    else:
        side = {"bids": [[p, q, number] for p, q in bids], "asks": [[p, q, number] for p, q in asks]}
        wire = {"error": [], "result": {pair: side}}
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(wire).encode())
    sample = spot_books.observe(venue, pair)
    assert sample["status"] == "observed", sample
    return dict(sample, observed_ms=at)


def record(home, monkeypatch, books, *, venue="coinbase", pair="ETH-USD", start=NOW, numbers=None):
    """Append rows as the recorder does. A string is a row with no book; a third item is a row's gap."""
    store = ObservationStore(home)
    for index, book in enumerate(books):
        at = start + index * STEP
        if isinstance(book, str):
            sample, gap = None, book
        else:
            number = numbers[index] if numbers else 1_000 + index
            sample = observed(monkeypatch, book[0], book[1], number=number, at=at, venue=venue, pair=pair)
            gap = book[2] if len(book) > 2 else None
        store.append(
            f"spot-{venue}",
            pair,
            sample=sample,
            observed_ms=at,
            next_due_ms=at + STEP,
            expires_ms=None,
            rules_digest=None,
            gap=gap,
        )


def rewrite(home, sequence, *, text=None, edit=None, at=None, market="ETH-USD"):
    """Change one stored row in place, as damage or another writer could."""
    where = "WHERE sequence=? AND market_id=?"
    with closing(sqlite3.connect(ObservationStore(home, read_only=True).path)) as db, db:
        (stored,) = db.execute(f"SELECT sample FROM observation_v1 {where}", (sequence, market)).fetchone()
        if edit is not None:
            text = json.dumps(edit(json.loads(stored)))
        if at is not None:
            text = json.dumps(dict(json.loads(stored), observed_ms=at))
            db.execute(f"UPDATE observation_v1 SET observed_ms=? {where}", (at, sequence, market))
        db.execute(f"UPDATE observation_v1 SET sample=? {where}", (text, sequence, market))


def run(home, **changes):
    return market_maker.simulate(home, {**PLAN, **changes})


def steps(result):
    return [
        (e["sequence"], e["order"], e["side"], e["status"], e["reason"], D(e["remaining"]), D(e["queue_ahead"]))
        for e in result["events"]
    ]


def balances(result):
    return [
        (r["sequence"], r["frozen"], D(r["cash"]), D(r["inventory"]), D(r["reserved_cash"]), D(r["reserved_units"]))
        for r in result["ledger"]
    ]


def test_a_bid_and_an_offer_live_through_queue_partial_fills_expiry_and_the_end_of_the_window(home, monkeypatch):
    record(home, monkeypatch, LIFECYCLE)
    before = _tree(home)
    result = run(home)
    assert run(home) == result
    assert _tree(home) == before
    assert set(result) == RECEIPT
    assert result["mode"] == "paper_replay" and result["plan"] == PLAN and result["fee_bps"] == 120
    model = result["fill_model"]
    assert (model["id"], model["version"], model["resolution"], model["size"]) == (
        "maker_book",
        1,
        "order_book",
        "observed_depth_only",
    )
    assert steps(result) == [
        (1, 1, "buy", "placed", None, 2, 3),
        (1, 2, "sell", "placed", None, 1, 2),
        # One unit is still shown at 99, so at most one can be ahead. 101 is past the deepest ask: unknown.
        (2, 1, "buy", "queued", None, 2, 1),
        (2, 2, "sell", "queued", None, 1, 2),
        # An ask at the bid's own price shows that the bid's level had emptied.
        (3, 1, "buy", "partially_filled", None, 1, 0),
        (3, 2, "sell", "queued", None, 1, 2),
        # The same displayed ask is already spent.
        (4, 1, "buy", "queued", None, 1, 0),
        (4, 2, "sell", "queued", None, 1, 2),
        # Only the increase to 2.5 is new size.
        (5, 1, "buy", "filled", None, 0, 0),
        (5, 2, "sell", "queued", None, 1, 2),
        (5, 2, "sell", "expired", None, 1, 2),
        (5, 3, "sell", "placed", None, 2, D("2.5")),
        (6, 3, "sell", "filled", None, 0, 0),
        (6, 4, "buy", "placed", None, 2, D("1.5")),
        (6, 5, "sell", "placed", None, 1, 2),
        (7, 4, "buy", "queued", None, 2, 1),
        (7, 5, "sell", "queued", None, 1, 1),
        (7, 4, "buy", "cancelled", "end_of_window", 2, 1),
        (7, 5, "sell", "cancelled", "end_of_window", 1, 1),
    ]
    fills = [
        (f["sequence"], f["order"], f["side"], D(f["price"]), D(f["quantity"]), D(f["fee"]), f["levels"])
        for f in result["fills"]
    ]
    assert fills == [
        (3, 1, "buy", 99, 1, D("1.188"), [["99", "1.00000000"]]),
        (5, 1, "buy", 99, 1, D("1.188"), [["99", "1.00000000"]]),
        # The offer sells at its own price, 99, into bids at 100 and 99.
        (6, 3, "sell", 99, 2, D("2.376"), [["100", "1.50000000"], ["99", "0.50000000"]]),
    ]
    assert balances(result) == [
        (1, False, 1000, 1, D("200.376"), 1),
        (2, False, 1000, 1, D("200.376"), 1),
        (3, False, D("899.812"), 2, D("100.188"), 1),
        (4, False, D("899.812"), 2, D("100.188"), 1),
        (5, False, D("799.624"), 3, 0, 2),
        (6, False, D("995.248"), 1, D("202.4"), 1),
        (7, False, D("995.248"), 1, 0, 0),
    ]
    assert D(result["cash"]) == D("995.248") and D(result["inventory"]) == 1
    assert [r["observed_ms"] for r in result["ledger"]] == [NOW + i * STEP for i in range(7)]


def test_every_fill_names_its_recorded_book_and_every_digest_binds_what_it_names(home, monkeypatch):
    record(home, monkeypatch, LIFECYCLE)
    result = run(home)
    rows = ObservationStore(home, read_only=True).history("spot-coinbase", "ETH-USD")
    books = {b["sequence"]: b for b in result["books"]}
    assert list(books) == list(range(1, 8))
    for row in rows:
        book = books[row["sequence"]]
        assert book["book_sha256"] == _digest(row["sample"])
        assert book["observed_ms"] == row["observed_ms"]
        assert book["source_sequence"] == row["sample"]["source_sequence"]
        assert (book["best_bid"], book["best_ask"]) == (row["sample"]["bids"][0][0], row["sample"]["asks"][0][0])
    for fill in result["fills"]:
        assert fill["book_sha256"] == books[fill["sequence"]]["book_sha256"]
    assert result["books_sha256"] == _digest(result["books"])
    assert result["ordered_events_sha256"] == _digest(result["events"])
    assert result["ordered_fill_sha256"] == _digest(result["fills"])
    assert result["ledger_sha256"] == _digest(result["ledger"])
    assert result["receipt_sha256"] == _digest({k: v for k, v in result.items() if k != "receipt_sha256"})
    other = run(home, reprice_bps=10)
    assert other["books_sha256"] == result["books_sha256"]
    assert other["receipt_sha256"] != result["receipt_sha256"]


@pytest.mark.parametrize(
    ("market", "digests"),
    [
        (
            {"venue": "coinbase", "pair": "ETH-USD", "last": 7},
            {
                "books_sha256": "fa6873fc20412b7d63de630d4bb170aaae2e98588174150ad0602e972a347efe",
                "ordered_events_sha256": "f8d3b7bfd0774ff8c1f08c31ab64ce6299e6bde925d3c177f7c5cddee2b651e5",
                "ordered_fill_sha256": "d931e49d9b10ac06a3dbde8d2d5c0a440243901f646a37c9c0c8ab414ea96c41",
                "ledger_sha256": "1b30c3d99ca790c1f5ec8e43bee2fb10df4580d332efdd188ceeb0c3cab90d6c",
                "receipt_sha256": "491a889f9450fb259346b5ab7f0563cb99eec43ee7031f7592ecd0ba5c3eaa8b",
            },
        ),
        (
            {"venue": "kraken", "pair": "XBTUSD", "last": 3},
            {
                "books_sha256": "ef25cb6e532b3cbfd5fbfee7a5ed7e06cfe99b87e36734433a0a00c3fa2245ab",
                "ordered_events_sha256": "2a45f6b19e1578fa7046ea7918c3a82495c9e58ad684f72d5671e7dd45123103",
                "ordered_fill_sha256": "4d675d0d37d120031e681c71cf3ba18d0c664350a0852f7112e6f2e38cfc8cd8",
                "ledger_sha256": "5b70bb44c91e20e4e7989e15756c932cb2d1196c1613c1801ff22f04fdb4c015",
                "receipt_sha256": "8f81382c776ed4bc47b80439b68d8fc17811fdbea51b75e7fc191edc81aeeecd",
            },
        ),
    ],
)
def test_the_fixture_receipts_keep_their_pinned_digests(home, monkeypatch, market, digests):
    # Any change to a receipt fails here, even one that every other assertion in this file accepts.
    record(home, monkeypatch, LIFECYCLE[: market["last"]], venue=market["venue"], pair=market["pair"])
    assert {k: v for k, v in run(home, **market).items() if k.endswith("_sha256")} == digests


def test_a_freeze_withdraws_the_bid_before_its_book_is_read_and_blocks_new_bids_while_offers_still_sell(
    home, monkeypatch
):
    record(home, monkeypatch, LIFECYCLE)
    result = run(home, frozen=[5, 6])
    # Book 5 shows the increase that filled the rest of the bid. Under the freeze it is never read for the bid.
    assert [(f["sequence"], f["side"], D(f["quantity"])) for f in result["fills"]] == [(3, "buy", 1), (6, "sell", 2)]
    assert [s for s in steps(result) if s[0] in (5, 6)] == [
        (5, 1, "buy", "cancelled", "frozen", 1, 0),
        (5, 2, "sell", "queued", None, 1, 2),
        (5, 2, "sell", "expired", None, 1, 2),
        (5, 3, "sell", "placed", None, 2, D("2.5")),
        (6, 3, "sell", "filled", None, 0, 0),
    ]
    assert [r["frozen"] for r in result["ledger"]] == [False] * 4 + [True, True, False]
    assert D(result["inventory"]) == 0 and D(result["cash"]) == D("1095.436")
    assert all(row[4] == 0 for row in balances(result)[4:])


def test_a_moved_market_cancels_before_it_replaces_and_a_kept_quote_waits_for_the_market(home, monkeypatch):
    books = [([(str(99 + i), "1")], [(str(101 + i), "1")]) for i in range(5)]
    record(home, monkeypatch, books)
    result = run(home, last=5, reprice_bps=10)
    assert not result["fills"]
    assert [s[1:5] for s in steps(result) if s[0] == 2] == [
        (1, "buy", "queued", None),
        (2, "sell", "queued", None),
        (1, "buy", "cancelled", "reprice"),
        (2, "sell", "cancelled", "reprice"),
        (3, "buy", "placed", None),
        (4, "sell", "placed", None),
    ]
    placed = {e["order"]: e["price"] for e in result["events"] if e["status"] == "placed"}
    assert placed == {1: "99", 2: "101", 3: "100", 4: "102", 5: "101", 6: "103", 7: "102", 8: "104"}
    # Zero follows every move. At the last book every quote ends with the window instead.
    assert [e["reason"] for e in run(home, last=5, reprice_bps=0)["events"]].count("reprice") == 6
    kept = run(home, last=5, reprice_bps=10_000)
    assert {e["order"] for e in kept["events"]} == {1, 2}
    # The kept offer at 101 sells when book 3 shows a bid at 101. The bid at 99 never fills.
    assert [(f["sequence"], f["order"], f["price"], f["quantity"]) for f in kept["fills"]] == [
        (3, 2, "101", "1.00000000")
    ]
    assert [(e["order"], e["reason"]) for e in kept["events"] if e["status"] == "cancelled"] == [(1, "end_of_window")]


def test_a_quote_due_both_to_expire_and_to_reprice_on_one_book_expires(home, monkeypatch):
    # Each book moves both best prices by about 100 bps, past a reprice threshold of 10.
    record(home, monkeypatch, [([(str(99 + i), "1")], [(str(101 + i), "1")]) for i in range(3)])

    def ended(lifetime):
        result = run(home, last=3, reprice_bps=10, lifetime=lifetime)
        return [(s[0], s[1], s[3], s[4]) for s in steps(result) if s[3] in ("expired", "cancelled")]

    assert ended(2) == [
        (2, 1, "cancelled", "reprice"),
        (2, 2, "cancelled", "reprice"),
        (3, 3, "cancelled", "end_of_window"),
        (3, 4, "cancelled", "end_of_window"),
    ]
    # At the last book all three are due, and the end of the window comes first.
    assert ended(1) == [
        (2, 1, "expired", None),
        (2, 2, "expired", None),
        (3, 3, "cancelled", "end_of_window"),
        (3, 4, "cancelled", "end_of_window"),
    ]


def test_quotes_never_overspend_cash_borrow_units_or_pass_the_inventory_limit(home, monkeypatch):
    record(home, monkeypatch, LIFECYCLE)
    # The cheapest whole bid, two units at 98 with the fee, costs 198.352. No smaller bid is placed.
    broke = run(home, cash="198.351", inventory="0")
    assert broke["events"] == [] and broke["fills"] == []
    assert {row[2:] for row in balances(broke)} == {(D("198.351"), 0, 0, 0)}
    assert run(home, cash="198.352", inventory="0")["events"][0]["sequence"] == 3
    capped = run(home, inventory="2.5")
    first = [(e["side"], D(e["remaining"])) for e in capped["events"] if e["sequence"] == 1]
    assert first == [("buy", D("0.5")), ("sell", 2)]
    assert D(capped["ledger"][0]["reserved_cash"]) == D("50.094")
    assert all(row[3] <= 3 for row in balances(capped))


def test_no_quote_is_placed_at_or_through_the_other_resting_quote(home, monkeypatch):
    books = [
        ([("100", "1")], [("101", "1")]),
        ([("102", "0.1")], [("103", "1")]),
        ([("102", "0.1")], [("103", "1")]),
    ]
    record(home, monkeypatch, books)
    result = run(home, last=3, quantity="0.2", reprice_bps=10_000, lifetime=63, frozen=[1])
    # The offer at 101 sells 0.1 into the bid at 102 and rests on. A bid at 102 would meet it.
    assert [(f["sequence"], f["side"], D(f["quantity"])) for f in result["fills"]] == [(2, "sell", D("0.1"))]
    assert {e["side"] for e in result["events"]} == {"sell"}


@pytest.mark.parametrize(
    ("bids", "sold"),
    [
        ([[("102", "2")], [("102", "2")], [("100", "1")]], "2"),  # The same displayed size is spent already.
        ([[("102", "2")], [("102", "3")], [("100", "1")]], "3"),  # Only the increase is new size.
        ([[("102", "1")], [("100", "5")], [("102", "1")]], "2"),  # A price gone inside the shown rows resets.
        ([[("102", "1")], [("102.5", "0.5")], [("102", "1")]], "1.5"),  # One past the deepest row stays spent.
    ],
)
def test_opposing_size_taken_at_one_book_stays_spent_while_its_price_is_shown(home, monkeypatch, bids, sold):
    books = [([("100", "1")], [("101", "1")])] + [(rows, [("103", "1")]) for rows in bids]
    record(home, monkeypatch, books)
    result = run(home, last=4, cash="0", inventory="5", max_inventory="5", quantity="5", reprice_bps=10_000)
    assert sum(D(f["quantity"]) for f in result["fills"]) == D(sold)
    assert {f["side"] for f in result["fills"]} == {"sell"}


def test_the_place_in_line_only_shrinks_to_what_the_book_shows_or_to_nothing_when_the_level_empties(home, monkeypatch):
    books = [
        ([("99", "3")], [("101", "1")]),
        ([("99", "1"), ("98", "1")], [("101", "1")]),  # At most the one shown unit can be ahead.
        ([("99", "5")], [("101", "1")]),  # Size behind the quote never moves ahead of it.
        ([("101", "1"), ("100", "1")], [("102", "1")]),  # 99 is past the deepest shown bid: unknown, kept.
        ([("100", "2"), ("98", "1")], [("101", "1")]),  # 99 is missing inside the shown rows: emptied.
    ]
    record(home, monkeypatch, books)
    result = run(home, last=5, inventory="0", max_inventory="5", quantity="1", reprice_bps=10_000, lifetime=63)
    bid = [(e["status"], D(e["queue_ahead"])) for e in result["events"] if e["side"] == "buy"]
    assert bid == [("placed", 3), ("queued", 1), ("queued", 1), ("queued", 1), ("queued", 0), ("cancelled", 0)]
    assert not result["fills"]


@pytest.mark.parametrize(
    "caller",
    [
        Context(prec=3, rounding=ROUND_FLOOR, traps=[Inexact, Rounded]),
        Context(prec=5, rounding=ROUND_CEILING, Emin=0, Emax=2, traps=[Subnormal]),
        Context(prec=28, clamp=1, capitals=0, Emax=3, traps=[]),
    ],
)
def test_the_callers_decimal_context_never_changes_a_receipt_or_a_digest(home, monkeypatch, caller):
    record(home, monkeypatch, LIFECYCLE)
    plain = run(home, frozen=[4])
    with localcontext(caller) as context:
        assert run(home, frozen=[4]) == plain
        assert context.prec == caller.prec and context.traps == caller.traps and not any(context.flags.values())
    assert json.dumps(plain, sort_keys=True) == json.dumps(run(home, frozen=[4]), sort_keys=True)


def test_book_sizes_past_eight_decimals_fill_in_whole_lots_and_stay_exact(home, monkeypatch):
    wide = "999999999999.999999999999999999"
    books = [
        ([("1", "999999999999")], [(wide, "1")]),
        ([("0.000000000000000001", "1")], [("1", "0.123456789123456789")]),
        ([("0.000000000000000001", "1")], [("2", "1")]),
    ]
    record(home, monkeypatch, books)
    result = run(home, last=3, cash=wide, inventory="0", max_inventory="999999999999.99999999", quantity="7")
    (fill,) = result["fills"]
    assert fill["levels"] == [["1", "0.12345678"]] and fill["quantity"] == "0.12345678"
    assert Fraction(fill["fee"]) == Fraction("0.12345678") * 120 / 10000
    assert Fraction(result["cash"]) == Fraction(wide) - Fraction("0.12345678") * Fraction("1.012")


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (D(0), "0"),
        (D("0E-8"), "0.00000000"),
        (D("1E+3"), "1000"),
        (D("1E-18"), "0.000000000000000001"),
        (D("2.50000000"), "2.50000000"),
        (D("999999999999.999999999999999999"), "999999999999.999999999999999999"),
    ],
)
def test_receipt_amounts_are_plain_decimals_that_keep_every_digit_and_no_exponent(value, text):
    assert market_maker._text(value) == text


@pytest.mark.parametrize(
    "case",
    [
        "gap_without_a_book",
        "late_read",
        "slow_interval",
        "clock_stepped_back",
        "repeated_kraken_payload",
        "exchange_sequence_repeats",
        "exchange_sequence_falls",
        "past_the_newest_row",
        "older_than_the_latest_64",
        "unreadable_row",
        "locked_book",
        "one_sided_book",
        "unsorted_levels",
        "another_markets_book",
    ],
)
def test_a_window_without_an_unbroken_run_of_clean_books_is_refused(home, monkeypatch, case):
    plan, books, numbers, market = {"last": 3}, LIFECYCLE[:3], None, {}
    if case == "gap_without_a_book":
        books = [LIFECYCLE[0], "provider_unavailable", LIFECYCLE[2]]
    elif case == "late_read":
        books = [LIFECYCLE[0], (*LIFECYCLE[1], "missed_interval"), LIFECYCLE[2]]
    elif case == "repeated_kraken_payload":
        # Kraken books carry no exchange sequence, so only the stored payload digest shows the repeat.
        market, books, numbers = {"venue": "kraken", "pair": "XBTUSD"}, [*LIFECYCLE[:2], LIFECYCLE[0]], [5, 6, 5]
    elif case == "exchange_sequence_repeats":
        numbers = [5, 6, 6]
    elif case == "exchange_sequence_falls":
        numbers = [5, 7, 6]
    record(home, monkeypatch, books, numbers=numbers, **market)
    plan.update(market)
    if case == "slow_interval":
        rewrite(home, 3, at=NOW + 3 * STEP - 1)
        assert run(home, last=3)["ledger"][-1]["observed_ms"] == NOW + 3 * STEP - 1
        rewrite(home, 3, at=NOW + 3 * STEP)  # Two whole intervals after the book before it.
    elif case == "clock_stepped_back":
        # After the clock steps back, the recorder's next row is later in sequence but earlier in time.
        sample = observed(monkeypatch, *LIFECYCLE[3], number=2_000, at=NOW + 1)
        kwargs = {"observed_ms": NOW + 1, "next_due_ms": NOW + STEP, "expires_ms": None, "rules_digest": None}
        assert ObservationStore(home).append("spot-coinbase", "ETH-USD", sample=sample, now_ms=NOW + 1, **kwargs)
        plan = {"first": 2, "last": 4}
    elif case == "past_the_newest_row":
        plan = {"last": 4}
    elif case == "older_than_the_latest_64":
        later = [LIFECYCLE[i % 7] for i in range(62)]
        record(home, monkeypatch, later, start=NOW + 3 * STEP, numbers=list(range(5_000, 5_062)))
        # Sixty-five rows: sequence 1 is no longer among the latest 64, while 2 still is.
        assert run(home, first=2, last=3)["ledger"]
        plan = {"first": 1, "last": 2}
    elif case == "unreadable_row":
        rewrite(home, 2, text="{")
    elif case == "locked_book":
        rewrite(home, 2, edit=lambda s: dict(s, asks=[["99", "1"]]))
    elif case == "one_sided_book":
        rewrite(home, 2, edit=lambda s: dict(s, asks=[]))
    elif case == "unsorted_levels":
        rewrite(home, 2, edit=lambda s: dict(s, asks=[["100", "5"], ["99.5", "1"]]))
    elif case == "another_markets_book":
        rewrite(home, 2, edit=lambda s: dict(s, pair="BTC-USD"))
    with pytest.raises(ValueError):
        run(home, **plan)


def test_an_unreadable_row_outside_the_window_refuses_nothing(home, monkeypatch):
    record(home, monkeypatch, LIFECYCLE)
    expected = run(home, first=3, last=7)
    for damaged in ("{", "[" * 100_000 + "]" * 100_000):
        rewrite(home, 1, text=damaged)
        rewrite(home, 2, text=damaged)
        assert run(home, first=3, last=7) == expected
        with pytest.raises(ValueError):
            run(home, first=2, last=7)


@pytest.mark.parametrize(
    ("venue", "pair", "provider"),
    [
        ("kraken", "XBTUSD", "spot-kraken"),
        ("coinbase", "BTC-USD", "spot-coinbase"),
        ("coinbase", "ETH-USD", "beta-coinbase"),  # Each book names the plan's market. Only the row's provider differs.
    ],
)
def test_replay_refuses_rows_recorded_for_another_provider_or_market(venue, pair, provider):
    plan = {**PLAN, "last": 3}
    assert market_maker.replay(plan, _random_rows(random.Random(1008), "coinbase", "ETH-USD", 3))["ledger"]
    rows = [dict(row, provider=provider) for row in _random_rows(random.Random(1008), venue, pair, 3)]
    with pytest.raises(ValueError, match="another market"):
        market_maker.replay(plan, rows)


@pytest.mark.parametrize("at", [0, 1, 2])
@pytest.mark.parametrize("change", [{"provider": "spot-kraken"}, {"market_id": "BTC-USD"}, {"market_id": None}])
def test_one_row_from_another_market_refuses_the_whole_window(at, change):
    plan, rows = {**PLAN, "last": 3}, _random_rows(random.Random(1008), "coinbase", "ETH-USD", 3)
    assert market_maker.replay(plan, rows)["ledger"]
    rows[at] = dict(rows[at], **change)
    with pytest.raises(ValueError, match="another market"):
        market_maker.replay(plan, rows)


def test_rows_read_from_an_iterator_replay_like_a_list():
    plan, rows = {**PLAN, "last": 3}, _random_rows(random.Random(1008), "coinbase", "ETH-USD", 3)
    assert market_maker.replay(plan, iter(rows)) == market_maker.replay(plan, rows)
    with pytest.raises(ValueError, match="another market"):
        market_maker.replay({**plan, "venue": "kraken", "pair": "XBTUSD"}, iter(rows))


@pytest.mark.parametrize(("field", "decimals"), [("cash", 18), ("inventory", 8), ("max_inventory", 8), ("quantity", 8)])
def test_amounts_hold_twelve_digits_before_the_point_and_a_fixed_number_after_it(field, decimals):
    plan = {**PLAN, "inventory": "0", "max_inventory": "9" * 12, "quantity": "0.00000001"}
    for accepted in ("9" * 12, "0" * 11 + "1", "1." + "0" * (decimals - 1) + "1"):
        market_maker.validate({**plan, field: accepted})
    for refused in ("1" * 13, "0" * 12 + "1", "1." + "0" * decimals + "1", "1.", ".5", "+1", "-1", "1e3", " 1", "1\n"):
        with pytest.raises(ValueError):
            market_maker.validate({**plan, field: refused})


@pytest.mark.parametrize(
    ("damage", "cause"),
    [
        (lambda row: {k: v for k, v in row.items() if k != "gap"}, KeyError),
        (lambda row: dict(row, sample={k: v for k, v in row["sample"].items() if k != "bids"}), KeyError),
        (lambda row: dict(row, sample=[row["sample"]]), TypeError),
        (lambda row: dict(row, sample=dict(row["sample"], payload_sha256=None)), TypeError),
        (lambda row: None, TypeError),
    ],
    ids=["row_without_its_gap", "book_without_bids", "book_in_a_list", "digest_not_text", "no_row"],
)
def test_a_missing_key_or_a_wrong_type_in_a_row_is_refused_as_an_unreadable_book(damage, cause):
    plan, rows = {**PLAN, "last": 3}, _random_rows(random.Random(1008), "coinbase", "ETH-USD", 3)
    assert market_maker.replay(plan, rows)["ledger"]
    rows[1] = damage(rows[1])
    with pytest.raises(ValueError, match="A recorded book cannot be read") as refused:
        market_maker.replay(plan, rows)
    assert type(refused.value.__cause__) is cause


@pytest.mark.parametrize(
    "change",
    [
        {"first": True},
        {"first": 0, "last": 2},
        {"last": 1},
        {"last": 65},
        {"first": 2**63 - 1, "last": 2**63},
        {"lifetime": 0},
        {"lifetime": 64},
        {"lifetime": 4.0},
        {"reprice_bps": -1},
        {"reprice_bps": 10_001},
        {"quantity": "0"},
        {"quantity": "0.000000001"},
        {"quantity": "4"},
        {"inventory": "3.00000001"},
        {"max_inventory": "1e3"},
        {"cash": "1e3"},
        {"cash": "-1"},
        {"cash": 1000},
        {"cash": "1.0000000000000000001"},
        {"frozen": [1, 1]},
        {"frozen": [8]},
        {"frozen": [True]},
        {"frozen": [[1]]},
        {"frozen": "1"},
        {"venue": "binance"},
        {"pair": "eth-usd"},
        {"venue": ["coinbase"]},
        {"mode": "live"},
        {"frozen": None},
    ],
)
def test_a_plan_outside_its_bounds_is_refused_before_any_book_is_read(home, change):
    plan = {k: v for k, v in {**PLAN, **change}.items() if v is not None}
    with pytest.raises(ValueError):
        market_maker.validate(plan)
    with pytest.raises(ValueError):
        market_maker.simulate(home, plan)
    assert not ObservationStore.exists(home)


@pytest.mark.parametrize(
    "plan",
    [None, 1, [], {}, {**PLAN, "frozen": None}, {**PLAN, "first": None}, {**PLAN, "pair": None}],
)
def test_a_plan_with_a_missing_key_or_a_wrong_type_is_refused_as_not_a_scenario(plan):
    for read in (market_maker.validate, lambda p: market_maker.replay(p, [])):
        with pytest.raises(ValueError, match="Not a maker scenario"):
            read(plan)


# The route: the same session, CSRF, origin and host checks as its neighbours, fixed refusals, no writes.


def call(app, body, *, csrf, session, host=f"127.0.0.1:{TEST_PORT}", origin=f"http://127.0.0.1:{TEST_PORT}", **opts):
    headers = [
        ("Host", host),
        ("Content-Type", opts.get("content_type", "application/json")),
        ("Content-Length", str(len(body))),
    ]
    headers += [(k, v) for k, v in (("Origin", origin), ("X-Krellbot-CSRF", csrf)) if v is not None]
    if session is not None:
        headers.append(("Cookie", f"krellbot_session={session}"))
    status, answer, raw, _ = asgi_call(app, method="POST", path=opts.get("path", PATH), body=body, headers=headers)
    return status, dict(answer), raw


@pytest.fixture
def maker(home, monkeypatch):
    record(home, monkeypatch, LIFECYCLE)
    record(home, monkeypatch, LIFECYCLE[:3], venue="kraken", pair="XBTUSD")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    def post(payload=PLAN, **opts):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return call(app, body, **{"csrf": csrf, "session": session, **opts})

    post.csrf = csrf
    return post


def test_the_route_answers_with_the_receipt_behind_the_session_csrf_origin_and_host_checks(home, maker):
    before = _tree(home)
    status, headers, raw = maker()
    assert status == 200 and headers["cache-control"] == "no-store"
    assert json.loads(raw) == run(home)
    assert maker(content_type="application/json; charset=utf-8")[2] == raw
    with localcontext(Context(prec=3, rounding=ROUND_FLOOR, traps=[Inexact, Rounded])):
        assert maker()[2] == raw
    kraken = json.loads(maker({**PLAN, "venue": "kraken", "pair": "XBTUSD", "last": 3})[2])
    assert kraken["fee_bps"] == 40 and {b["source_sequence"] for b in kraken["books"]} == {None}
    assert [(f["sequence"], D(f["fee"])) for f in kraken["fills"]] == [(3, D("0.396"))]
    for denied in (
        {"csrf": ""},
        {"csrf": None},
        {"csrf": "x" * len(maker.csrf)},
        {"session": None},
        {"session": "invented"},
        {"origin": None},
        {"origin": "http://evil.example"},
        {"origin": f"http://localhost.evil.example:{TEST_PORT}"},
        {"host": f"evil.example:{TEST_PORT}"},
    ):
        status, _, raw = maker(**denied)
        assert status == 403 and b"receipt" not in raw, denied
    assert _tree(home) == before


@pytest.mark.parametrize(
    ("payload", "opts", "status", "code"),
    [
        (b"{" + b" " * 4096 + b"}", {}, 413, "maker_request_too_large"),
        ({**PLAN, "pair": "X" * 4096}, {}, 413, "maker_request_too_large"),
        (b"", {}, 400, "invalid_maker_scenario"),
        (b"\xff\xfe", {}, 400, "invalid_maker_scenario"),
        (b"null", {}, 400, "invalid_maker_scenario"),
        (b"[" * 4000, {}, 400, "invalid_maker_scenario"),
        (b'{"venue": "coinbase", "venue": "coinbase"}', {}, 400, "invalid_maker_scenario"),
        (json.dumps(PLAN).replace('"first": 1', '"first": 1, "first": 1').encode(), {}, 400, "invalid_maker_scenario"),
        ({**PLAN, "mode": "live"}, {}, 400, "invalid_maker_scenario"),
        ({**PLAN, "cash": "NaN"}, {}, 400, "invalid_maker_scenario"),
        (PLAN, {"content_type": "text/plain"}, 400, "invalid_maker_scenario"),
        (PLAN, {"path": PATH + "?first=1"}, 400, "invalid_maker_scenario"),
        ({**PLAN, "last": 8}, {}, 409, "maker_books_unavailable"),
        ({**PLAN, "venue": "kraken", "pair": "XBTUSD"}, {}, 409, "maker_books_unavailable"),
        ({**PLAN, "pair": "BTC-USD"}, {}, 409, "maker_books_unavailable"),
    ],
)
def test_the_route_refuses_bad_requests_and_missing_books_with_fixed_answers(home, maker, payload, opts, status, code):
    before = _tree(home)
    answer, headers, raw = maker(payload, **opts)
    assert (answer, json.loads(raw)) == (status, {"code": code})
    assert headers["cache-control"] == "no-store"
    assert _tree(home) == before


def test_the_route_reads_a_body_of_4096_bytes_and_refuses_one_of_4097(home, maker):
    body = json.dumps(PLAN).encode()
    status, _, raw = maker(body.ljust(4096))
    assert status == 200 and json.loads(raw) == run(home)
    status, _, raw = maker(body.ljust(4097))
    assert (status, json.loads(raw)) == (413, {"code": "maker_request_too_large"})


def test_without_an_archive_the_route_refuses_and_creates_nothing(home):
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    before = _tree(home)
    status, _, raw = call(app, json.dumps(PLAN).encode(), csrf=csrf, session=session)
    assert (status, json.loads(raw)) == (409, {"code": "maker_books_unavailable"})
    assert not ObservationStore.exists(home) and _tree(home) == before


def test_an_unreadable_book_inside_the_window_refuses_through_the_route(home, maker):
    rewrite(home, 4, text="[" * 100_000 + "]" * 100_000)
    assert maker()[0] == 409
    assert maker({**PLAN, "last": 3})[0] == 200


def test_hostile_requests_never_fail_the_route_or_write_to_the_home(home, maker):
    rng = random.Random(1008)
    hostile = [
        None,
        True,
        -1,
        0,
        2**63,
        10**4000,
        1.5,
        float("inf"),
        "",
        "0",
        "1" * 13,
        "0." + "1" * 19,
        "-0",
        " 1",
        "1 ",
        "\uff11",
        "\u0000",
        [],
        [1, 1],
        {},
        {"$ref": "x"},
        "coinbase",
        "ETH-USD",
        "../../etc",
    ]
    before = _tree(home)
    for _ in range(300):
        plan = dict(PLAN)
        for key in rng.sample(sorted(PLAN), rng.randint(1, 3)):
            plan[key] = rng.choice(hostile)
        if rng.random() < 0.1:
            plan[rng.choice(["extra", "Venue", "frozen "])] = 1
        if rng.random() < 0.1:
            plan.pop(rng.choice(sorted(PLAN)))
        try:
            body = json.dumps(plan).encode()
        except ValueError:
            continue
        try:
            market_maker.validate(plan)
            valid = True
        except ValueError:
            valid = False
        status, _, raw = maker(body)
        if len(body) > 4096:
            assert status == 413
        elif valid:
            assert status in (200, 409)
        else:
            assert (status, json.loads(raw)) == (400, {"code": "invalid_maker_scenario"}), plan
    assert _tree(home) == before


# Randomized reconciliation: every invariant below is checked from the receipt and the books alone.


def _random_rows(rng, venue, pair, count):
    rows = []
    mid = D(100)
    sizes = ("0.1", "0.25", "0.5", "1", "1.5", "2", "3", "0.123456789", "2.000000001")
    for index in range(count):
        mid += D(rng.choice((-2, -1, -1, 0, 1, 1, 2))) / 2
        spread = D(rng.choice((1, 2, 3))) / 2
        bids = [(format(mid - spread / 2 - D("0.5") * i, "f"), rng.choice(sizes)) for i in range(rng.randint(1, 4))]
        asks = [(format(mid + spread / 2 + D("0.5") * i, "f"), rng.choice(sizes)) for i in range(rng.randint(1, 4))]
        if venue == "coinbase":
            wire = {"sequence": 10 + index, "bids": [[p, q, 1] for p, q in bids], "asks": [[p, q, 1] for p, q in asks]}
        else:
            levels = {"bids": [[p, q, 10 + index] for p, q in bids], "asks": [[p, q, 10 + index] for p, q in asks]}
            wire = {"error": [], "result": {pair: levels}}
        at = NOW + index * STEP
        decoded = spot_books._decode(venue, pair, json.dumps(wire).encode())
        sample = {"schema_version": "1", "venue": venue, "pair": pair, "observed_ms": at, "max_levels_per_side": 50}
        rows.append(
            {
                "provider": f"spot-{venue}",
                "market_id": pair,
                "sequence": 1 + index,
                "observed_ms": at,
                "gap": None,
                "sample": {**sample, **decoded},
            }
        )
    return rows


def _check(plan, rows, result):
    fee = Fraction(result["fee_bps"], 10_000)
    books = {b["sequence"]: b for b in result["books"]}
    sequences = [r["sequence"] for r in rows]
    assert [r["sequence"] for r in result["ledger"]] == sequences == list(books)
    cash, units = Fraction(plan["cash"]), Fraction(plan["inventory"])
    lot, cap = Fraction(plan["quantity"]), Fraction(plan["max_inventory"])
    frozen = set(plan["frozen"])
    resting = {}  # order -> [side, price, remaining, placed at, queue bound]
    life = defaultdict(list)
    taken = defaultdict(Fraction)  # (side, price) -> taken since the price was last missing from its side
    allowed = defaultdict(Fraction)  # (side, price) -> first shown size plus every later increase
    last_size = {}
    events, fills = defaultdict(list), defaultdict(list)
    for event in result["events"]:
        events[event["sequence"]].append(event)
    for fill in result["fills"]:
        fills[fill["sequence"]].append(fill)
    for position, row in enumerate(rows):
        sequence, sample = row["sequence"], row["sample"]
        end = position == len(rows) - 1
        assert books[sequence]["book_sha256"] == _digest(sample)
        best = {"buy": Fraction(sample["bids"][0][0]), "sell": Fraction(sample["asks"][0][0])}
        for name, side in (("asks", "buy"), ("bids", "sell")):
            levels = {Fraction(p): Fraction(q) for p, q in sample[name]}
            for key in [k for k in last_size if k[0] == side and k[1] not in levels]:
                del last_size[key]
                taken.pop(key, None)
                allowed.pop(key, None)
            for price, size in levels.items():
                key = (side, price)
                allowed[key] += size if key not in last_size else max(Fraction(0), size - last_size[key])
                last_size[key] = size
        book_fills = {f["order"]: f for f in fills[sequence]}
        for event in events[sequence]:
            order, status, side = event["order"], event["status"], event["side"]
            life[order].append(status)
            price, ahead = Fraction(event["price"]), Fraction(event["queue_ahead"])
            own = {Fraction(p): Fraction(q) for p, q in sample["bids" if side == "buy" else "asks"]}
            if status == "placed":
                assert not end and order not in resting and side not in {r[0] for r in resting.values()}
                best_level = sample["bids" if side == "buy" else "asks"][0]
                assert (Fraction(best_level[0]), Fraction(best_level[1])) == (price, ahead)
                remaining = Fraction(event["remaining"])
                if side == "buy":
                    assert sequence not in frozen
                    assert remaining == min(lot, cap - units) and remaining * price * (1 + fee) <= cash
                else:
                    assert remaining == min(lot, units)
                other = [r for r in resting.values() if r[0] != side]
                assert not other or (price < other[0][1] if side == "buy" else price > other[0][1])
                resting[order] = [side, price, remaining, sequence, ahead]
                continue
            _, quoted, remaining, placed, bound = resting[order]
            assert price == quoted and ahead <= bound
            if price in own and not (status == "cancelled" and event["reason"] == "frozen"):
                assert ahead <= own[price]
            if status in ("partially_filled", "filled"):
                fill = book_fills.pop(order)
                assert sequence > placed and ahead == 0 and Fraction(fill["price"]) == price
                quantity = Fraction(fill["quantity"])
                assert quantity > 0 and quantity * 10**8 == int(quantity * 10**8)
                opposing = {Fraction(p): Fraction(q) for p, q in sample["asks" if side == "buy" else "bids"]}
                assert sum(Fraction(q) for _, q in fill["levels"]) == quantity <= remaining
                for level_price, level_qty in fill["levels"]:
                    at, size = Fraction(level_price), Fraction(level_qty)
                    assert at in opposing and size <= opposing[at]
                    assert at <= price if side == "buy" else at >= price
                    taken[(side, at)] += size
                    assert taken[(side, at)] <= allowed[(side, at)], "displayed size reused"
                assert Fraction(fill["fee"]) == quantity * price * fee
                assert fill["book_sha256"] == books[sequence]["book_sha256"]
                if side == "buy":
                    cash -= quantity * price * (1 + fee)
                    units += quantity
                else:
                    cash += quantity * price * (1 - fee)
                    units -= quantity
                assert Fraction(fill["cash"]) == cash and Fraction(fill["inventory"]) == units
                remaining -= quantity
                assert Fraction(event["remaining"]) == remaining and (remaining == 0) == (status == "filled")
            elif status == "queued":
                assert sequence > placed and Fraction(event["remaining"]) == remaining
            else:
                assert status in ("cancelled", "expired") and Fraction(event["remaining"]) == remaining > 0
                moved = abs(price - best[side])
                if event["reason"] == "frozen":
                    assert side == "buy" and sequence in frozen
                elif event["reason"] == "end_of_window":
                    assert end
                elif status == "expired":
                    assert event["reason"] is None and sequence - placed >= plan["lifetime"]
                else:
                    assert event["reason"] == "reprice" and moved and moved * 10_000 >= price * plan["reprice_bps"]
            resting[order][2], resting[order][4] = remaining, ahead
            if status in ("filled", "cancelled", "expired"):
                del resting[order]
        assert not book_fills, "a fill without a lifecycle event"
        for side, price, remaining, placed, _ in resting.values():
            # Whatever still rests was due for no expiry and no reprice, and no bid rests on a frozen book.
            moved = abs(price - best[side])
            assert sequence - placed < plan["lifetime"] and not (side == "buy" and sequence in frozen)
            assert placed == sequence or not moved or moved * 10_000 < price * plan["reprice_bps"]
        sides = {r[0]: r for r in resting.values()}
        if not end and "buy" not in sides:
            size = min(lot, cap - units)
            ask = sides.get("sell")
            assert (
                sequence in frozen
                or size <= 0
                or size * best["buy"] * (1 + fee) > cash
                or (ask is not None and best["buy"] >= ask[1])
            ), "a bid that could rest was not placed"
        if not end and "sell" not in sides:
            bid = sides.get("buy")
            assert units <= 0 or (bid is not None and best["sell"] <= bid[1]), "an offer that could rest was not placed"
        ledger = result["ledger"][position]
        reserved_cash = sum((r[2] * r[1] * (1 + fee) for r in resting.values() if r[0] == "buy"), Fraction(0))
        reserved_units = sum((r[2] for r in resting.values() if r[0] == "sell"), Fraction(0))
        assert Fraction(ledger["cash"]) == cash and Fraction(ledger["inventory"]) == units
        assert Fraction(ledger["reserved_cash"]) == reserved_cash
        assert Fraction(ledger["reserved_units"]) == reserved_units
        assert 0 <= reserved_cash <= cash and 0 <= reserved_units <= units <= cap
        assert ledger["frozen"] == (sequence in frozen) and ledger["observed_ms"] == row["observed_ms"]
    assert not resting
    for statuses in life.values():
        assert statuses[0] == "placed" and statuses[-1] in ("filled", "cancelled", "expired")
        assert all(s in ("queued", "partially_filled") for s in statuses[1:-1])
    assert sorted(life) == list(range(1, len(life) + 1))
    assert Fraction(result["cash"]) == cash and Fraction(result["inventory"]) == units


def test_random_windows_reconcile_cash_units_reservations_and_queue_after_every_book():
    rng = random.Random(1008)
    statuses = set()
    for trial in range(300):
        venue, pair = rng.choice((("coinbase", "ETH-USD"), ("kraken", "XBTUSD")))
        count = rng.randint(2, 12)
        rows = _random_rows(rng, venue, pair, count)
        plan = {
            "venue": venue,
            "pair": pair,
            "first": 1,
            "last": count,
            "cash": rng.choice(("0", "50", "250", "1000", "99.999999999999999999")),
            "inventory": rng.choice(("0", "0.5", "1", "2")),
            "max_inventory": rng.choice(("2", "3")),
            "quantity": rng.choice(("0.25", "1", "2", "0.33333333")),
            "lifetime": rng.randint(1, 5),
            "reprice_bps": rng.choice((0, 10, 100, 10_000)),
            "frozen": sorted(rng.sample(range(1, count + 1), rng.randint(0, min(3, count)))),
        }
        result = market_maker.replay(plan, rows)
        assert market_maker.replay(plan, rows) == result, trial
        _check(plan, rows, result)
        statuses |= {(e["status"], e["reason"]) for e in result["events"]}
    # Every lifecycle state was reached.
    assert statuses == {
        ("placed", None),
        ("queued", None),
        ("partially_filled", None),
        ("filled", None),
        ("expired", None),
        ("cancelled", "reprice"),
        ("cancelled", "frozen"),
        ("cancelled", "end_of_window"),
    }
