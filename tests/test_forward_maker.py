"""A forward maker account carries one paper bid and offer per market from recorded book to recorded book (ADR 1012).

It is a forward paper account of its own kind: the same file, receipt, freeze snapshots, entry lock and loss limits.
Each step reads the newest book the recorder holds, through the same quoter as the one-shot replay.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import sqlite3
from contextlib import closing, contextmanager
from fractions import Fraction

import pytest

from krellbot.application import forward, forward_maker, global_loss, live_gate, market_maker, research_portfolio
from krellbot.application.exposure import paper_exposure
from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_depth import WINDOW
from tests.test_freeze_workstation import PATH as FREEZE_SUMMARY
from tests.test_maker_quote_lifecycle import NOW, STEP, _random_rows, call, observed, record, rewrite
from tests.test_markets_read_api import HOST
from tests.test_markets_read_api import call as get
from tests.test_ns06_api import TEST_PORT
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _post_json

URL = "/api/v1/paper/forward-maker"
SETTINGS = {"cash": "1000", "quantity": "2", "max_inventory": "3", "lifetime": 4, "reprice_bps": 1000}
BALANCE = ("cash", "inventory", "reserved_cash", "reserved_units")


class Desk:
    """One workstation tab on one market and the test's clock. The n-th recording slot is stamped ``base + n * STEP``.

    A Desk made with ``share`` uses the same workstation, clock and recorder, for another market.
    """

    def __init__(self, home, monkeypatch, venue="coinbase", pair="ETH-USD", share=None, base=NOW):
        self.home, self.monkeypatch, self.venue, self.pair = home, monkeypatch, venue, pair
        if share is None:
            self.restart()
            self.clock = [base]
            self.slots = {}
            monkeypatch.setattr("time.time_ns", lambda: self.clock[0] * 1_000_000)
        else:
            self.app, self.csrf, self.session = share.app, share.csrf, share.session
            self.auth, self.clock, self.slots = share.auth, share.clock, share.slots
        self.base = base
        self.receipt = None
        self.name = forward_maker._name(venue, pair)
        self.file = home / "run" / "forward-v1" / f"{self.name}.json"

    @property
    def now(self):
        return self.clock[0]

    @now.setter
    def now(self, value):
        self.clock[0] = value

    def at(self, slot):
        return self.base + slot * STEP

    def record(self, *books, numbers=None):
        """Record this market's next slots. A string is a row with no book. The clock then reads 1 s after."""
        slot = self.slots.get(self.pair, 0)
        numbers = numbers or [5_000 + slot + index for index in range(len(books))]
        record(
            self.home,
            self.monkeypatch,
            list(books),
            venue=self.venue,
            pair=self.pair,
            start=self.at(slot),
            numbers=numbers,
        )
        self.slots[self.pair] = slot + len(books)
        self.now = self.at(slot + len(books) - 1) + 1_000

    def skip(self, slots=1):
        """Let recording slots pass with nothing recorded, as a stopped recorder does."""
        self.slots[self.pair] = self.slots.get(self.pair, 0) + slots

    def restart(self):
        self.app = _build_app(self.home)
        self.csrf, self.session = _bootstrap_session(self.app)
        self.auth = _auth_headers(self.csrf, self.session)

    def post(self, action, expect=200, **fields):
        body = {"action": action, "venue": self.venue, "pair": self.pair, **fields}
        status, headers, raw, _ = _post_json(self.app, URL, body, headers=self.auth)
        assert status == expect, raw
        answer = json.loads(raw)
        if status != 403:
            assert dict(headers)["cache-control"] == "no-store"
        if status == 200:
            self.receipt = answer["receipt"]
        return answer

    def code(self, action, expect, **fields):
        return self.post(action, expect, **fields)["error"]["code"]

    def start(self, **settings):
        return self.post("start", settings={**SETTINGS, **settings})

    def advance(self, expect=200):
        answer = self.post("advance", expect, receipt=self.receipt)
        if expect == 200:  # What a step saves reads back the same, and its book's balance row is the answer's.
            assert self.read() == answer
            row = forward_maker._load(self.home, self.name)[1]["history"]["ledger"][-1]
            assert amounts(row, *BALANCE) == amounts(answer, *BALANCE)
        return answer

    def refused(self, expect, code):
        """A step refused with this code, and the account file exactly as it was."""
        before = self.file.read_bytes()
        assert self.code("advance", expect, receipt=self.receipt) == code
        assert self.file.read_bytes() == before

    def close(self):
        return self.post("close", receipt=self.receipt)

    def read(self):
        return self.post("read")

    def pool(self):
        (pool,) = [row for row in paper_exposure(self.home)["pools"] if row["pool_id"].endswith(self.name)]
        return pool


def moves(answer):
    """The step's order events: (sequence, order, side, status, reason)."""
    return [(e["sequence"], e["order"], e["side"], e["status"], e["reason"]) for e in answer["step"]["events"]]


def sales(answer):
    return [(f["side"], *map(Fraction, (f["price"], f["quantity"], f["fee"]))) for f in answer["step"]["fills"]]


def amounts(answer, *keys):
    return tuple(Fraction(answer[key]) for key in keys)


def conserved(answer, fills, cash="1000"):
    """Cash, units, reservations and open cost follow exactly from every fill, at the paper fee, oldest units first."""
    rate = Fraction(answer["fee_bps"], 10_000)
    money, units, lots = Fraction(cash), Fraction(0), []
    for fill in fills:
        price, quantity = Fraction(fill["price"]), Fraction(fill["quantity"])
        assert Fraction(fill["fee"]) == price * quantity * rate
        if fill["side"] == "buy":
            money -= price * quantity * (1 + rate)
            units += quantity
            lots.append([price, quantity])
        else:
            assert quantity <= units  # Never sells what is not held.
            money += price * quantity * (1 - rate)
            units -= quantity
            while quantity:
                used = min(lots[0][1], quantity)
                lots[0][1] -= used
                quantity -= used
                if not lots[0][1]:
                    lots.pop(0)
        assert (Fraction(fill["cash"]), Fraction(fill["inventory"])) == (money, units)
    cost = sum((price * quantity for price, quantity in lots), Fraction(0))
    assert (Fraction(answer["cash"]), Fraction(answer["inventory"])) == (money, units)
    assert Fraction(answer["open_cost"]) == cost
    assert Fraction(answer["realized_after_fees"]) == money - Fraction(cash) + cost
    quotes = {q["side"]: q for q in answer["quotes"]}
    bid, ask = quotes.get("buy"), quotes.get("sell")
    reserved = Fraction(bid["remaining"]) * Fraction(bid["price"]) * (1 + rate) if bid else 0
    assert Fraction(answer["reserved_cash"]) == reserved <= money
    assert Fraction(answer["reserved_units"]) == (Fraction(ask["remaining"]) if ask else 0) <= units


# The acceptance lifecycle: start, partial fill, restart, gap cancels, freeze and release, close, sold out.


def test_a_maker_account_keeps_its_quotes_through_a_partial_fill_a_restart_a_gap_a_freeze_and_a_close(
    home, monkeypatch
):
    desk = Desk(home, monkeypatch)
    fills = []
    desk.record(([("99", "3")], [("101", "2")]))
    opened = desk.start()
    assert opened["status"] == "active" and opened["inventory"] == "0" and opened["quotes"] == []
    assert opened["step"]["blocked"] and opened["books_read"] == 1  # The book read at the start places nothing.
    assert opened["fill_model"]["size"] == "observed_depth_only" and opened["mode"] == "forward_paper"

    desk.record(([("99", "1"), ("98", "4")], [("100", "5")]))
    bid = desk.advance()
    assert moves(bid) == [(2, 1, "buy", "placed", None)] and not bid["step"]["blocked"]
    assert amounts(bid, "reserved_cash") == (Fraction("200.376"),)  # 2 at 99 and the 1.2% fee, held back whole.

    # Nothing can be ahead of the bid once its price empties, and 1 of its 2 fills from the ask at 99.
    desk.record(([("98", "2")], [("99", "1"), ("100", "3")]))
    partial = desk.advance()
    fills += partial["step"]["fills"]
    assert moves(partial) == [(3, 1, "buy", "partially_filled", None)]
    assert sales(partial) == [("buy", 99, 1, Fraction("1.188"))]
    assert amounts(partial, "cash", "inventory", "reserved_cash") == (Fraction("899.812"), 1, Fraction("100.188"))
    conserved(partial, fills)

    desk.restart()
    assert desk.read() == partial

    # A read the recorder missed: the resting bid could have met size nobody saw, so it goes before the next book.
    desk.record("provider_unavailable", ([("100", "1.5"), ("99", "1")], [("101", "2")]))
    resumed = desk.advance()
    assert resumed["step"]["gap"]
    assert moves(resumed) == [
        (5, 1, "buy", "cancelled", "gap"),
        (5, 2, "buy", "placed", None),
        (5, 3, "sell", "placed", None),
    ]
    conserved(resumed, fills)

    # A freeze engaged and released since the last step: the bid goes before the book is read, the offer sells.
    live_gate.engage_kill(home, reason="stop", now=1)
    live_gate.release_kill(home)
    desk.record(([("101", "0.5"), ("100", "1")], [("102", "3")]))
    frozen = desk.advance()
    fills += frozen["step"]["fills"]
    assert frozen["step"]["blocked"]
    assert moves(frozen) == [(6, 2, "buy", "cancelled", "frozen"), (6, 3, "sell", "partially_filled", None)]
    assert sales(frozen) == [("sell", 101, Fraction("0.5"), Fraction("0.606"))]
    conserved(frozen, fills)

    # The step after the release saw the new generation, so the next book bids again.
    desk.record(([("100", "1")], [("101", "1")]))
    again = desk.advance()
    assert moves(again) == [(7, 3, "sell", "queued", None), (7, 4, "buy", "placed", None)]
    conserved(again, fills)

    closing = desk.close()
    assert closing["status"] == "closing" and closing["quotes"] == []
    assert moves(closing) == [(7, 4, "buy", "cancelled", "close"), (7, 3, "sell", "cancelled", "close")]
    assert amounts(closing, "reserved_cash", "reserved_units") == (0, 0)
    conserved(closing, fills)

    # A close sells only into bids the books show, never the same shown size twice, and never buys.
    desk.record(([("99", "0.2")], [("100", "1")]))
    part = desk.advance()
    fills += part["step"]["fills"]
    assert part["status"] == "closing" and sales(part) == [("sell", 99, Fraction("0.2"), Fraction("0.2376"))]
    desk.record(([("99", "0.2"), ("98", "1")], [("100", "1")]))
    done = desk.advance()
    fills += done["step"]["fills"]
    assert done["status"] == "closed" and sales(done) == [("sell", 98, Fraction("0.3"), Fraction("0.3528"))]
    assert amounts(done, "cash", "inventory", "realized_after_fees") == (Fraction("998.3156"), 0, Fraction("-1.6844"))
    conserved(done, fills)
    assert all(fill["side"] == "sell" for fill in part["step"]["fills"] + done["step"]["fills"])

    desk.record(([("99", "1")], [("100", "1")]))
    assert desk.code("advance", 409, receipt=desk.receipt) == "maker_account_closed"
    assert forward_maker.read(home, "coinbase", "ETH-USD") == done


# One book at a time through the matcher is the one-shot replay of the same books.


def _append(home, row):
    ObservationStore(home).append(
        row["provider"],
        row["market_id"],
        sample=row["sample"],
        observed_ms=row["observed_ms"],
        next_due_ms=row["observed_ms"] + STEP,
        expires_ms=None,
        rules_digest=None,
    )


def test_one_book_at_a_time_reads_every_book_exactly_as_the_one_shot_replay_does(tmp_path, monkeypatch):
    rng = random.Random(1012)
    clock = [NOW]
    monkeypatch.setattr("time.time_ns", lambda: clock[0] * 1_000_000)
    seen = set()
    for trial in range(40):
        home = tmp_path / f"home-{trial}"
        venue, pair = rng.choice((("coinbase", "ETH-USD"), ("kraken", "XBTUSD")))
        count = rng.randint(2, 12)
        rows = _random_rows(rng, venue, pair, count + 1)
        settings = {
            "cash": rng.choice(("0", "50", "250", "1000", "99.999999999999999999")),
            "quantity": rng.choice(("0.25", "1", "2", "0.33333333")),
            "max_inventory": rng.choice(("2", "3")),
            "lifetime": rng.randint(1, 5),
            "reprice_bps": rng.choice((0, 10, 100, 10_000)),
        }
        engaged = False
        for index, row in enumerate(rows[:count]):
            _append(home, row)
            clock[0] = row["observed_ms"] + 1_000
            if index == 0:
                receipt = forward_maker.start(home, venue, pair, settings)["receipt"]
                continue
            if engaged:
                live_gate.release_kill(home)
                engaged = False
            draw = rng.random()
            if draw < 0.3:
                live_gate.engage_kill(home, reason="stop", now=1)
                if draw < 0.15:
                    live_gate.release_kill(home)  # A new generation: this book cannot bid.
                else:
                    engaged = True  # Still frozen: neither this book nor the next can bid.
            receipt = forward_maker.advance(home, venue, pair, receipt)["receipt"]
        if engaged:
            live_gate.release_kill(home)
        _append(home, rows[count])
        history = forward_maker._load(home, forward_maker._name(venue, pair))[1]["history"]
        frozen = [row["sequence"] for row in history["ledger"] if row["frozen"]]
        plan = {**settings, "venue": venue, "pair": pair, "first": 1, "last": count + 1, "inventory": "0"}
        once = market_maker.simulate(home, {**plan, "frozen": frozen})
        for key in ("books", "events", "fills", "ledger"):
            assert history[key] == [row for row in once[key] if row["sequence"] <= count], (trial, key)
        seen |= {(event["status"], event["reason"]) for event in history["events"]}
    assert {("partially_filled", None), ("filled", None), ("cancelled", "frozen"), ("expired", None)} <= seen
    assert ("cancelled", "reprice") in seen


def test_the_saved_quoter_restores_every_amount_and_the_spent_size_exactly(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    desk.record(([("99", "3")], [("101", "2")]))
    desk.start()
    desk.record(([("99", "1"), ("98", "4")], [("100", "5")]))
    desk.advance()
    desk.record(([("98", "2")], [("99", "1"), ("100", "3")]))
    desk.advance()
    _head, body = forward_maker._load(home, desk.name)
    quoter = forward_maker._quoter(body)
    assert quoter.state() == body["quoter"]
    # The ask at 99 that filled the bid stays spent while 99 is shown.
    assert body["quoter"]["depth"]["buy"]["spent"] == [["99", "1.00000000"], ["100", "0"]]


# Continuity: the account reads a book as the next one only where the replay would; anything else is a gap.

# The resting offer at 101 would sell 1 into this book's bid if the book came straight after the last one.
NEXT = ([("101", "1")], [("102", "1")])


def quoting(desk):
    """An account with a bid of 1 at 99 and an offer of 1 at 101 resting after its fourth book."""
    desk.record(([("99", "3")], [("101", "2")]))
    desk.start()
    desk.record(([("99", "1"), ("98", "4")], [("100", "5")]))
    desk.advance()
    desk.record(([("98", "2")], [("99", "1"), ("100", "3")]))
    desk.advance()
    desk.record(([("100", "1.5"), ("99", "1")], [("101", "2")]))
    resting = desk.advance()
    quotes = [(q["side"], Fraction(q["price"]), Fraction(q["remaining"])) for q in resting["quotes"]]
    assert quotes == [("buy", 99, 1), ("sell", 101, 1)]
    return resting


def _archive(home):
    return ObservationStore(home, read_only=True).path


def _forget_archive(home):
    path = _archive(home)
    for suffix in ("", "-wal", "-shm", "-journal"):
        if os.path.lexists(f"{path}{suffix}"):
            os.remove(f"{path}{suffix}")


def _prune(home, sequence):
    with closing(sqlite3.connect(_archive(home))) as db, db:
        db.execute("DELETE FROM observation_v1 WHERE sequence=?", (sequence,))


def _between(desk):
    """A book recorded between the last one read and the newest, half an interval after the last."""
    half = desk.at(3) + STEP // 2
    ObservationStore(desk.home).append(
        "spot-coinbase",
        "ETH-USD",
        sample=observed(desk.monkeypatch, *NEXT, number=5_100, at=half),
        observed_ms=half,
        next_due_ms=half + STEP,
        expires_ms=None,
        rules_digest=None,
    )
    desk.record(NEXT)


GAPS = {
    "a book recorded between the two": _between,
    "a row with no book": lambda desk: desk.record("provider_unavailable", NEXT),
    "a late read": lambda desk: desk.record((*NEXT, "missed_interval")),
    "two intervals or more since the last book": lambda desk: (desk.skip(), desk.record(NEXT)),
    "an exchange sequence that did not rise": lambda desk: desk.record(NEXT, numbers=[5_003]),
    "a recorder that started a new archive": lambda desk: (_forget_archive(desk.home), desk.record(NEXT)),
    "a pruned recording": lambda desk: (_prune(desk.home, 4), desk.record(NEXT)),
    "an edited recording": lambda desk: (
        rewrite(desk.home, 4, edit=lambda sample: {**sample, "bids": [["100", "1.6"], ["99", "1"]]}),
        desk.record(NEXT),
    ),
}


@pytest.mark.parametrize("case", GAPS)
def test_a_book_that_does_not_follow_the_last_one_withdraws_both_quotes_before_it_is_read(home, monkeypatch, case):
    desk = Desk(home, monkeypatch)
    before = quoting(desk)
    GAPS[case](desk)
    after = desk.advance()
    sequence = after["last_book"]["sequence"]
    assert after["step"]["gap"] and after["step"]["fills"] == []
    assert moves(after)[:2] == [(sequence, 1, "buy", "cancelled", "gap"), (sequence, 2, "sell", "cancelled", "gap")]
    # The book itself is current, so it places new quotes at its own best prices.
    assert [(q["side"], q["price"]) for q in after["quotes"]] == [("buy", "101"), ("sell", "102")]
    assert (after["cash"], after["inventory"]) == (before["cash"], before["inventory"])


def test_the_same_book_straight_after_the_last_one_fills_the_offer(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    desk.record(NEXT)
    after = desk.advance()
    assert not after["step"]["gap"]
    assert sales(after) == [("sell", 101, 1, Fraction("1.212"))]


def test_a_book_repeated_by_the_exchange_is_a_gap_even_without_an_exchange_sequence(home, monkeypatch):
    desk = Desk(home, monkeypatch, venue="kraken", pair="XBTUSD")
    quoting(desk)
    desk.record(([("100", "1.5"), ("99", "1")], [("101", "2")]), numbers=[5_003])  # The same reply as the last.
    after = desk.advance()
    assert after["step"]["gap"] and after["step"]["fills"] == []
    assert [status for _s, _o, _side, status, _r in moves(after)[:2]] == ["cancelled", "cancelled"]


def test_a_reply_repeated_by_the_exchange_after_a_gap_is_still_a_gap(home, monkeypatch):
    desk = Desk(home, monkeypatch, venue="kraken", pair="XBTUSD")
    desk.record(([("99", "3")], [("101", "2")]))
    desk.start()
    desk.record(([("99", "1")], [("100", "2")]))
    desk.advance()
    desk.skip()
    desk.record(([("100", "1")], [("101", "1")]))
    gap = desk.advance()
    assert gap["step"]["gap"] and [(q["side"], q["price"]) for q in gap["quotes"]] == [("buy", "100")]
    # The second book's reply again, byte for byte, level times included. Its asks would fill the bid at 100.
    desk.record(([("99", "1")], [("100", "2")]), numbers=[5_001])
    after = desk.advance()
    assert after["step"]["gap"] and after["step"]["fills"] == []


def test_a_reply_repeated_within_one_replay_window_is_a_gap_and_one_further_back_is_not(home, monkeypatch):
    desk = Desk(home, monkeypatch, venue="kraken", pair="XBTUSD")
    book = ([("99", "1")], [("101", "1")])  # Each reply differs only in its level times, 5,000 plus its slot.
    desk.record(book)
    desk.start()
    for _slot in range(1, WINDOW):
        desk.record(book)
        assert not desk.advance()["step"]["gap"]
    desk.record(book, numbers=[5_000])  # The start's reply, 64 books back: no replay window holds both.
    assert not desk.advance()["step"]["gap"]
    desk.record(book, numbers=[5_002])  # The third book's reply, 63 books back: one window holds both.
    assert desk.advance()["step"]["gap"]


def test_books_across_a_day_boundary_follow_each_other(home, monkeypatch):
    midnight = NOW - NOW % 86_400_000
    desk = Desk(home, monkeypatch, base=midnight - 2 * STEP)
    desk.record(([("99", "3")], [("101", "2")]))
    desk.start()
    desk.record(([("99", "1"), ("98", "4")], [("100", "5")]))
    assert moves(desk.advance()) == [(2, 1, "buy", "placed", None)]
    desk.record(([("98", "2")], [("99", "1"), ("100", "3")]))  # Recorded at 00:00:00 UTC.
    after = desk.advance()
    assert after["last_book"]["observed_ms"] == midnight and not after["step"]["gap"]
    assert moves(after) == [(3, 1, "buy", "partially_filled", None)]


UNAVAILABLE = {
    "no newer book": (lambda desk: None, "maker_no_new_book"),
    "a newer row with no book": (lambda desk: desk.record("provider_unavailable"), "maker_book_unavailable"),
    "a newer book that cannot be read": (
        lambda desk: (desk.record(NEXT), rewrite(desk.home, 5, text="[" * 100_000 + "]" * 100_000)),
        "maker_book_unavailable",
    ),
    "a newer book of another market": (
        lambda desk: (desk.record(NEXT), rewrite(desk.home, 5, edit=lambda sample: {**sample, "pair": "BTC-USD"})),
        "maker_book_unavailable",
    ),
    "a book stamped ahead of this computer's clock": (
        lambda desk: (desk.record(NEXT), setattr(desk, "now", desk.now - 2_000)),
        "maker_book_unavailable",
    ),
    "a book stamped before the last one after the recorder's clock stepped back": (
        lambda desk: _stepped_back(desk),
        "maker_no_new_book",
    ),
    "no recording at all": (lambda desk: _forget_archive(desk.home), "maker_book_unavailable"),
    "only another market's books": (lambda desk: _other_market(desk), "maker_no_new_book"),
}


def _other_market(desk):
    other = Desk(desk.home, desk.monkeypatch, "kraken", "XBTUSD", share=desk)
    other.skip(4)
    other.record(NEXT)  # Recorded when this market's next book was due.


def _stepped_back(desk):
    last = desk.at(3)
    ObservationStore(desk.home).append(
        "spot-coinbase",
        "ETH-USD",
        sample=observed(desk.monkeypatch, *NEXT, number=6_000, at=last - 5_000),
        observed_ms=last - 5_000,
        next_due_ms=last + STEP,
        expires_ms=None,
        rules_digest=None,
        now_ms=last - 4_000,
    )
    desk.now = last - 4_000


@pytest.mark.parametrize("case", UNAVAILABLE)
def test_a_step_without_a_newer_readable_book_changes_nothing(home, monkeypatch, case):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    setup, code = UNAVAILABLE[case]
    setup(desk)
    desk.refused(409, code)


# Freeze and admission: the bid needs current evidence, an unchanged freeze generation and clear loss limits.

LIMIT = {"revision": 0, "limits": {"USD": "0.1"}, "max_age_seconds": 7200}


def _blocked_but_selling(answer):
    """The bid went before the book was read, and the offer still sold into the book's bid."""
    sequence = answer["last_book"]["sequence"]
    assert answer["step"]["blocked"] and not answer["step"]["gap"]
    assert moves(answer)[:2] == [(sequence, 1, "buy", "cancelled", "frozen"), (sequence, 2, "sell", "filled", None)]
    assert sales(answer) == [("sell", 101, 1, Fraction("1.212"))]
    assert all(quote["side"] != "buy" for quote in answer["quotes"])


BLOCKS = {
    "a book two intervals old": lambda desk: setattr(desk, "now", desk.now - 1_000 + 2 * STEP),
    "entries frozen": lambda desk: live_gate.engage_kill(desk.home, reason="stop", now=1),
    "a freeze engaged and released since the last step": lambda desk: (
        live_gate.engage_kill(desk.home, reason="stop", now=1),
        live_gate.release_kill(desk.home),
    ),
    "a loss limit already reached": lambda desk: global_loss.save(desk.home, LIMIT),
}


@pytest.mark.parametrize("case", BLOCKS)
def test_the_bid_never_fills_or_returns_without_entries_and_the_offer_still_sells(home, monkeypatch, case):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    desk.record(NEXT)
    BLOCKS[case](desk)
    _blocked_but_selling(desk.advance())


def test_after_a_release_the_bid_returns_from_the_book_after_the_next_step(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    live_gate.engage_kill(home, reason="stop", now=1)
    desk.record(NEXT)
    assert desk.advance()["step"]["blocked"]
    live_gate.release_kill(home)
    desk.record(([("101", "1")], [("103", "1")]))
    assert desk.advance()["step"]["blocked"]  # Its snapshot is the step that saw entries frozen.
    desk.record(([("101", "1")], [("103", "1")]))
    resumed = desk.advance()
    assert not resumed["step"]["blocked"] and moves(resumed) == [(7, 3, "buy", "placed", None)]


CHANGES_DURING_THE_SAVE = {
    "the book goes stale": lambda desk: setattr(desk, "now", desk.now - 1_000 + 2 * STEP),
    "entries are frozen": lambda desk: live_gate.engage_kill(desk.home, reason="stop", now=1),
    "a freeze comes and goes": lambda desk: (
        live_gate.engage_kill(desk.home, reason="stop", now=1),
        live_gate.release_kill(desk.home),
    ),
    "a loss limit is reached": lambda desk: global_loss.save(desk.home, LIMIT),
}


@pytest.mark.parametrize("case", CHANGES_DURING_THE_SAVE)
def test_entries_are_checked_again_when_the_step_is_saved(home, monkeypatch, case):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    desk.record(NEXT)
    original = live_gate.entry_lock
    changed = []

    @contextmanager
    def late(lock_home):
        if not changed:  # After both candidates were prepared with entries allowed.
            changed.append(CHANGES_DURING_THE_SAVE[case](desk))
        with original(lock_home) as acquired:
            yield acquired

    monkeypatch.setattr(live_gate, "entry_lock", late)
    _blocked_but_selling(desk.advance())


def test_a_bid_that_reaches_a_loss_limit_freezes_entries_after_its_step(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    global_loss.save(home, {**LIMIT, "limits": {"USD": "2.5"}})
    # Without its bid the account would be 2.188 down at this book's bid of 98. The bid buys 1 more at 99.
    desk.record(([("98", "1")], [("99", "1"), ("100", "1")]))
    filled = desk.advance()
    assert not filled["step"]["blocked"] and sales(filled) == [("buy", 99, 1, Fraction("1.188"))]
    assert Fraction(desk.pool()["valuation"]["net_after_fees"]) == Fraction("-4.376")
    assert live_gate.freeze_state(home).engaged
    desk.record(([("101", "1")], [("103", "1")]))
    assert desk.advance()["step"]["blocked"]


def test_a_book_older_than_a_loss_limits_price_age_bids_nothing(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    desk.record(([("99", "3")], [("101", "2")]))
    desk.start()
    desk.record(([("99", "1"), ("98", "4")], [("100", "5")]))
    assert moves(desk.advance()) == [(2, 1, "buy", "placed", None)]
    global_loss.save(home, {"revision": 0, "limits": {"USD": "1000"}, "max_age_seconds": 10})
    desk.record(([("98", "2")], [("99", "1"), ("100", "3")]))  # Its ask would fill the bid at 99.
    desk.now += 19_000  # Current enough to quote, too old for the limit to value what the bid would buy.
    after = desk.advance()
    assert after["step"]["blocked"] and after["step"]["fills"] == []
    assert moves(after) == [(3, 1, "buy", "cancelled", "frozen")]
    assert not live_gate.freeze_state(home).engaged


def test_a_close_cancels_both_quotes_at_once_and_quotes_nothing_while_it_sells(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    closing_ = desk.close()
    assert closing_["status"] == "closing" and closing_["quotes"] == []
    assert moves(closing_) == [(4, 1, "buy", "cancelled", "close"), (4, 2, "sell", "cancelled", "close")]
    desk.record(([("99", "0.5")], [("100", "5")]))  # Too little bid size for the whole unit.
    partly = desk.advance()
    assert partly["status"] == "closing" and partly["quotes"] == [] and partly["step"]["events"] == []
    assert sales(partly) == [("sell", 99, Fraction("0.5"), Fraction("0.594"))]
    desk.record(([("99", "0.5"), ("98", "1")], [("100", "5")]))  # The 0.5 at 99 is the size already taken.
    done = desk.advance()
    assert done["status"] == "closed" and done["quotes"] == [] and done["step"]["events"] == []
    assert sales(done) == [("sell", 98, Fraction("0.5"), Fraction("0.588"))]


def test_bid_size_a_close_took_beyond_the_shown_rows_stays_taken_across_steps(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    desk.record(([("99", "3")], [("101", "2")]))
    desk.start()
    desk.record(([("99", "1"), ("98", "4")], [("100", "5")]))
    desk.advance()
    desk.record(([("98", "2")], [("99", "2"), ("100", "3")]))
    bought = desk.advance()["step"]["fills"]
    assert [(f["side"], Fraction(f["price"]), Fraction(f["quantity"])) for f in bought] == [("buy", 99, 2)]
    desk.close()
    desk.record(([("100", "0.5")], [("101", "1")]))
    assert [sale[:3] for sale in sales(desk.advance())] == [("sell", 100, Fraction("0.5"))]
    desk.record(([("101", "0.1")], [("102", "1")]))  # 100 is past the shown rows: what was taken there stays taken.
    assert [sale[:3] for sale in sales(desk.advance())] == [("sell", 101, Fraction("0.1"))]
    desk.record(([("100", "0.5")], [("101", "1")]))  # The 0.5 at 100 the first sale took.
    again = desk.advance()
    assert again["step"]["fills"] == [] and Fraction(again["inventory"]) == Fraction("1.4")


def test_a_closing_sale_across_several_bids_books_one_fill_per_bid_at_its_own_price(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    desk.close()
    desk.record(([("100", "0.25"), ("99", "0.5"), ("98", "1")], [("101", "1")]))
    sold = desk.advance()
    rows = [
        (f["order"], f["price"], [[Fraction(p), Fraction(q)] for p, q in f["levels"]]) for f in sold["step"]["fills"]
    ]
    assert sold["status"] == "closed" and rows == [
        (None, "100", [[100, Fraction("0.25")]]),
        (None, "99", [[99, Fraction("0.5")]]),
        (None, "98", [[98, Fraction("0.25")]]),
    ]


START_REFUSALS = {
    "entries frozen": (
        lambda desk: (desk.record(NEXT), live_gate.engage_kill(desk.home, reason="stop", now=1)),
        "maker_entries_frozen",
    ),
    "no recording": (lambda desk: None, "maker_book_unavailable"),
    "a book two intervals old": (
        lambda desk: (desk.record(NEXT), setattr(desk, "now", desk.now - 1_000 + 2 * STEP)),
        "maker_book_unavailable",
    ),
    "a book stamped ahead of the clock": (
        lambda desk: (desk.record(NEXT), setattr(desk, "now", desk.now - 2_000)),
        "maker_book_unavailable",
    ),
    "only a row with no book": (lambda desk: desk.record("provider_unavailable"), "maker_book_unavailable"),
}


@pytest.mark.parametrize("case", START_REFUSALS)
def test_a_start_needs_open_entries_and_a_current_book(home, monkeypatch, case):
    desk = Desk(home, monkeypatch)
    setup, code = START_REFUSALS[case]
    setup(desk)
    assert desk.code("start", 409, settings=SETTINGS) == code
    assert not desk.file.parent.exists() or os.listdir(desk.file.parent) == []


def test_a_start_is_checked_again_under_the_lock(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    desk.record(NEXT)
    original = live_gate.entry_lock

    @contextmanager
    def late(lock_home):
        live_gate.engage_kill(home, reason="stop", now=1)
        with original(lock_home) as acquired:
            yield acquired

    monkeypatch.setattr(live_gate, "entry_lock", late)
    assert desk.code("start", 409, settings=SETTINGS) == "maker_entries_frozen"
    assert os.listdir(desk.file.parent) == []


# Persistence: read back only as written, replaced whole under the freeze lock, never reset.


def test_one_account_per_market_whose_settings_cannot_be_replaced(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    desk.record(NEXT)
    first = desk.start()
    before = desk.file.read_bytes()
    assert desk.code("start", 409, settings={**SETTINGS, "cash": "5"}) == "maker_account_exists"
    assert desk.code("start", 409, settings=SETTINGS) == "maker_account_exists"
    assert desk.file.read_bytes() == before and desk.read() == first
    other = Desk(home, monkeypatch, "kraken", "XBTUSD", share=desk)
    other.record(NEXT)
    assert other.start()["fee_bps"] == 40 and other.file != desk.file
    assert sorted(os.listdir(desk.file.parent)) == sorted([desk.file.name, other.file.name])
    # A draft revision's forward route never reaches a market's account.
    with pytest.raises(forward.Refusal, match="forward_account_not_found"):
        forward.read(home, desk.name)


@pytest.mark.parametrize(("first", "second"), [("XBTUSD", "XXBTZUSD"), ("XXBTZUSD", "XBTUSD"), ("ETHUSD", "XETHZUSD")])
def test_either_kraken_spelling_of_a_market_reaches_its_one_account(home, monkeypatch, first, second):
    desk = Desk(home, monkeypatch, "kraken", first)
    other = Desk(home, monkeypatch, "kraken", second, share=desk)
    assert other.file == desk.file
    decoy = ([("50", "1")], [("51", "1")])  # The recorder may keep books under both spellings.
    other.record(decoy)
    desk.record(([("99", "3")], [("101", "2")]))
    started = desk.start()
    assert other.code("start", 409, settings=SETTINGS) == "maker_account_exists"
    assert other.read() == started and started["pair"] == first
    other.record(decoy)
    desk.record(([("99", "1"), ("98", "4")], [("100", "5")]))
    stepped = other.advance()  # It reads the books recorded under the spelling the account started with.
    assert not stepped["step"]["gap"] and moves(stepped) == [(2, 1, "buy", "placed", None)]
    assert desk.read() == stepped
    closed = other.close()
    assert closed["status"] == "closed" and desk.read() == closed
    assert os.listdir(desk.file.parent) == [desk.file.name]


def test_a_pair_reader_that_learns_a_new_quote_never_moves_or_strands_an_account(home, monkeypatch):
    desk = Desk(home, monkeypatch, "kraken", "XBTUSDG")
    desk.record(([("99", "3")], [("101", "2")]))
    started = desk.start()
    # A later version reads XBTUSDG as BTC/USDG rather than XBTU/SDG.
    monkeypatch.setattr(research_portfolio, "_USD_QUOTES", ("USDG", *research_portfolio._USD_QUOTES))
    assert research_portfolio.market_identity("kraken", "XBTUSDG") == ("BTC", "USDG")
    assert desk.read() == started and desk.pool()["currency"] == "SDG"  # Read once, at the start.
    assert desk.code("start", 409, settings=SETTINGS) == "maker_account_exists"
    desk.record(([("99", "1"), ("98", "4")], [("100", "5")]))
    assert moves(desk.advance()) == [(2, 1, "buy", "placed", None)]
    assert desk.close()["status"] == "closed"
    assert os.listdir(desk.file.parent) == [desk.file.name]


def test_account_ids_are_fixed_digests_of_the_venue_and_the_spelling(home, monkeypatch):
    btc, eth = (
        "127f607e5969e7f3c6abfc080d93476569210e3f8842879f20f44b8f8290ab42",
        "00b0faacd5d2acc2e288a12ab058f58ba38804923124cdd076f8ea3135cd6491",
    )
    ids = {
        ("coinbase", "ETH-USD"): "bee8b5585c40ab3875f5535e5de686b82dd92adafd754fca98fba19185497461",
        ("kraken", "XBTUSD"): btc,
        ("kraken", "XXBTZUSD"): btc,  # Kraken's legacy key reads as its short name.
        ("kraken", "ETHUSD"): eth,
        ("kraken", "XETHZUSD"): eth,
        ("kraken", "XBTUSDG"): "faf5f8b913b44111410868a7cef7dbaf70123113b29adedfb805acc89008227b",
        # Only an X or Z, always there, marks a legacy key: neither of these reads as a short name.
        ("kraken", "USDTZUSD"): "2397cbf4e0a8bb90ddf83ca7f380b28168d902052c9d3479a87c151bd0621393",
        ("kraken", "XBTZUSD"): "fd9f51d932303509ccaf08c35c343cfe264034622a025e2e6aff8e41d76a83ce",
    }
    assert {market: forward_maker._name(*market) for market in ids} == ids


def test_a_command_repeated_after_its_answer_was_lost_changes_nothing(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    stale = desk.receipt
    desk.record(NEXT)
    lost = desk.advance()
    desk.receipt = stale
    desk.refused(409, "maker_receipt_stale")
    assert desk.read() == lost
    closed = desk.close()
    assert desk.code("close", 409, receipt=desk.receipt) == "maker_close_requested"
    assert desk.read() == closed


def test_two_tabs_sending_one_receipt_change_the_account_once(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    desk.record(NEXT)
    original = live_gate.entry_lock
    first = []

    @contextmanager
    def racing(lock_home):
        if not first:  # The other tab saves the same step first.
            first.append(None)
            first.append(desk.post("advance", receipt=desk.receipt))
        with original(lock_home) as acquired:
            yield acquired

    stale = desk.receipt
    monkeypatch.setattr(live_gate, "entry_lock", racing)
    assert desk.code("advance", 409, receipt=stale) == "maker_receipt_stale"
    assert desk.read() == first[1] and sales(first[1]) == [("sell", 101, 1, Fraction("1.212"))]


def test_two_starts_for_one_market_open_one_account(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    desk.record(NEXT)
    original = live_gate.entry_lock
    first = []

    @contextmanager
    def racing(lock_home):
        if not first:
            first.append(None)
            first.append(desk.start(cash="5"))
        with original(lock_home) as acquired:
            yield acquired

    monkeypatch.setattr(live_gate, "entry_lock", racing)
    assert desk.code("start", 409, settings=SETTINGS) == "maker_account_exists"
    assert desk.read() == first[1] and first[1]["settings"]["cash"] == "5"
    assert os.listdir(desk.file.parent) == [desk.file.name]


def test_a_busy_freeze_lock_answers_retry_after_and_changes_nothing(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    desk.record(NEXT)

    @contextmanager
    def busy(lock_home):
        yield False

    monkeypatch.setattr(live_gate, "entry_lock", busy)
    before = desk.file.read_bytes()
    status, headers, raw, _ = _post_json(
        desk.app,
        URL,
        {"action": "advance", "venue": "coinbase", "pair": "ETH-USD", "receipt": desk.receipt},
        headers=desk.auth,
    )
    assert (status, json.loads(raw)["error"]["code"], dict(headers)["retry-after"]) == (409, "maker_busy", "1")
    assert desk.file.read_bytes() == before


@pytest.mark.parametrize("failure", ["writing a candidate", "saving the step", "adding the bid"])
def test_a_failed_write_leaves_the_account_as_it_was_or_saved_without_its_bid(home, monkeypatch, failure):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    desk.record(([("98", "1")], [("99", "1"), ("100", "1")]))  # The bid at 99 would buy 1.
    before = desk.read()
    original_stage, original_rename = forward._stage, forward._rename
    calls = []

    def stage(path, data, staged):
        if failure == "writing a candidate":
            raise OSError("disk full")
        original_stage(path, data, staged)

    def rename(tmp, path):
        calls.append(tmp)
        if (failure, len(calls)) in (("saving the step", 1), ("adding the bid", 2)):
            raise OSError("cut off")
        original_rename(tmp, path)

    monkeypatch.setattr(forward, "_stage", stage)
    monkeypatch.setattr(forward, "_rename", rename)
    if failure == "adding the bid":
        saved = desk.post("advance", receipt=desk.receipt)
        assert saved["step"]["blocked"] and saved["step"]["fills"] == []
        assert moves(saved)[0] == (5, 1, "buy", "cancelled", "frozen")
        assert desk.read() == saved
    else:
        assert desk.code("advance", 500, receipt=desk.receipt) == "maker_account_unwritable"
        assert desk.read() == before
    assert os.listdir(desk.file.parent) == [desk.file.name]  # No candidate is left beside the account.


def _damage(case, path):
    data = path.read_bytes()
    cut = data.index(b"\n")
    if case == "truncated":
        path.write_bytes(data[:-10])
    elif case == "head line only":
        path.write_bytes(data[: cut + 1])
    elif case == "head edited":
        path.write_bytes(data.replace(b'"cash":"', b'"cash":"1', 1))
    elif case == "body edited":  # Same length, so only the body's digest shows it.
        path.write_bytes(data[:cut] + data[cut:].replace(b'"lifetime":4', b'"lifetime":5', 1))
    elif case == "bytes appended":
        path.write_bytes(data + b"\n")


@pytest.mark.parametrize("case", ["truncated", "head line only", "head edited", "body edited", "bytes appended"])
def test_a_damaged_account_is_refused_by_every_command_and_never_rewritten(home, monkeypatch, case):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    desk.record(NEXT)
    _damage(case, desk.file)
    before = desk.file.read_bytes()
    readable_head = case == "body edited"
    assert paper_exposure(home)["sources"]["forward"] == ("available" if readable_head else "unavailable")
    for action, fields in (("read", {}), ("advance", {"receipt": desk.receipt}), ("close", {"receipt": desk.receipt})):
        assert desk.code(action, 500, **fields) == "maker_account_unreadable"
    assert desk.code("start", 409, settings=SETTINGS) == "maker_account_exists"
    assert desk.file.read_bytes() == before


def test_a_head_that_prices_the_account_differently_from_its_body_is_refused(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    head, body = forward_maker._load(home, desk.name)
    desk.file.write_bytes(forward._encode(desk.name, body, {**head["pool"], "cash": "1"}, kind="maker")[1])
    assert desk.pool()["cash"] == "1"  # Paper risk reads the head alone.
    assert desk.code("read", 500) == "maker_account_unreadable"


RESIGNED = {
    "lots that do not hold the units": lambda body: body["lots"].append(["100", "1"]),
    "another market's account": lambda body: body["market"].update(venue="kraken", pair="XBTUSD", base="BTC"),
    "a quoter that does not read back as saved": lambda body: body["quoter"].update(cash="8.99812E+2"),
    "more recent payloads than one window": lambda body: body.update(recent=["0" * 64] * 64),
    "snapshots out of order": lambda body: body.update(snapshots=[[2, 1], [1, 1]]),
    "lots that do not hold the units, under another fill model": lambda body: (
        body["lots"].append(["100", "1"]),
        body["fill_model"].update(version=2),
    ),
}


@pytest.mark.parametrize("case", RESIGNED)
def test_an_edited_account_saved_with_fresh_digests_is_still_refused(home, monkeypatch, case):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    _head, body = forward_maker._load(home, desk.name)
    RESIGNED[case](body)
    desk.file.write_bytes(forward._encode(desk.name, body, forward_maker._pool(desk.name, body), kind="maker")[1])
    assert desk.code("read", 500) == "maker_account_unreadable"


def test_an_account_saved_under_another_fill_model_version_is_refused_and_never_continued(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    _head, body = forward_maker._load(home, desk.name)
    assert body["fill_model"] == {"id": "maker_book", "version": 1}
    body["fill_model"]["version"] = 2
    desk.file.write_bytes(forward._encode(desk.name, body, forward_maker._pool(desk.name, body), kind="maker")[1])
    desk.record(NEXT)
    assert desk.code("read", 409) == "maker_fill_model_changed"
    desk.refused(409, "maker_fill_model_changed")


def test_the_book_bound_closes_the_account_first_and_then_refuses_plainly(home, monkeypatch):
    monkeypatch.setattr(forward_maker, "MAX_BOOKS", 6)  # Within 1% of it means from 5 books.
    desk = Desk(home, monkeypatch)
    quoting(desk)
    desk.record(([("100", "0.4")], [("102", "1")]))
    near = desk.advance()
    assert near["status"] == "closing" and near["books_read"] == 5 and near["quotes"] == []
    assert moves(near) == [
        (5, 1, "buy", "cancelled", "frozen"),
        (5, 2, "sell", "queued", None),
        (5, 2, "sell", "cancelled", "history_limit"),
    ]
    desk.record(([("100", "0.4")], [("102", "1")]))
    last = desk.advance()
    assert last["books_read"] == 6 and sales(last) == [("sell", 100, Fraction("0.4"), Fraction("0.48"))]
    desk.record(([("100", "1")], [("102", "1")]))
    desk.refused(409, "maker_history_full")


# Paper risk: one pool per account, valued at the last book's bid, a closed loss kept.


def test_paper_risk_values_the_account_once_at_its_last_bid_and_keeps_a_closed_loss(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    global_loss.save(home, {"revision": 0, "limits": {"USD": "1000"}, "max_age_seconds": 60})
    exposure = paper_exposure(home)
    assert exposure["sources"] == {"spot": "available", "events": "available", "forward": "available"}
    (pool,) = exposure["pools"]
    assert (pool["pool_id"], pool["venue"], pool["currency"]) == ("forward:maker:" + desk.name, "coinbase", "USD")
    (position,) = pool["positions"]
    assert (position["market"], position["owner"], position["side"]) == ("ETH-USD", "maker-quotes", "ETH")
    assert [Fraction(pool[key]) for key in ("cash", "reserved", "available", "open_cost")] == [
        Fraction("899.812"),
        Fraction("100.188"),  # The bid of 1 at 99 holds back its cost and fee.
        Fraction("799.624"),
        99,
    ]
    assert position["mark"] == {"price": "100", "observed_ms": desk.at(3)}  # The last book's best bid.
    assert position["valuation"]["source"] == "held_bid" and position["valuation"]["state"] == "fresh"
    assert Fraction(pool["valuation"]["net_after_fees"]) == Fraction("-0.188")
    usage = global_loss.report(home)["usage"]["USD"]
    assert usage["state"] == "clear" and Fraction(usage["loss"]) == Fraction("0.188")  # Counted once.
    # Its books never reach the shared marks the paper wallets read.
    assert global_loss.read_mark(home, "coinbase", "ETH-USD", "spot", now_ms=desk.now, age=300)[0] == "unknown"
    desk.now += 60_000
    assert desk.pool()["valuation"]["state"] == "stale"
    assert global_loss.report(home)["usage"]["USD"] == {"state": "stale", "loss": None}
    # A closed account has no position, and its loss still counts.
    desk.now -= 60_000
    desk.close()
    desk.record(([("90", "5")], [("100", "1")]))
    closed = desk.advance()
    assert closed["status"] == "closed" and desk.pool()["positions"] == []
    loss = -Fraction(closed["realized_after_fees"])
    assert loss == Fraction("1.188") + 9 + Fraction("1.08")  # Its fees and the sale 9 under the price paid.
    assert Fraction(global_loss.report(home)["usage"]["USD"]["loss"]) == loss


def test_one_maker_accounts_gain_never_offsets_another_accounts_loss(home, monkeypatch):
    winner = Desk(home, monkeypatch, "kraken", "XBTUSD")
    loser = Desk(home, monkeypatch, share=winner)
    quoting(winner)
    quoting(loser)
    winner.record(NEXT)  # Its offer sells the unit at 101.
    winner.advance()
    loser.record(([("90", "5")], [("100", "1")]))  # Its unit is now worth 90.
    loser.advance()
    global_loss.save(home, {"revision": 0, "limits": {"USD": "1000"}, "max_age_seconds": 60})
    gain = Fraction(winner.pool()["valuation"]["net_after_fees"])
    loss = -Fraction(loser.pool()["valuation"]["net_after_fees"])
    assert (gain, loss) == (Fraction("1.2"), Fraction("10.188"))
    usage = global_loss.report(home)["usage"]["USD"]
    assert usage["state"] == "clear" and Fraction(usage["loss"]) == loss


def test_an_account_valued_only_from_its_own_books_reads_unknown_without_a_price_age(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    monkeypatch.setattr(global_loss, "_policy", lambda home: (_ for _ in ()).throw(ValueError("unreadable")))
    pool = desk.pool()
    assert pool["valuation"] == {"state": "unknown", "open_value": None, "net_after_fees": None}
    assert pool["positions"][0]["valuation"]["state"] == "unknown"


def test_a_maker_accounts_loss_figure_lasts_only_until_the_last_book_of_the_units_it_holds_ages_out(home, monkeypatch):
    bid = Desk(home, monkeypatch, "coinbase", "BTC-USD")
    bid.record(([("99", "3")], [("101", "2")]))
    bid.start()
    bid.record(([("99", "1"), ("98", "4")], [("100", "5")]))
    bid.advance()  # Holds nothing, and its bid of 2 at 99 holds cash back.
    global_loss.save(home, {"revision": 0, "limits": {"USD": "1000"}, "max_age_seconds": 60})
    assert global_loss.report(home)["fresh_for_ms"] == {"USD": None}  # Nothing it holds can age out.
    desk = Desk(home, monkeypatch, share=bid)
    quoting(desk)  # Holds 1 ETH, valued at the best bid of the book it read 1 s ago.
    assert global_loss.report(home)["fresh_for_ms"] == {"USD": 59_000}
    desk.close()  # Closing, it holds the unit until a later book sells it.
    assert global_loss.report(home)["fresh_for_ms"] == {"USD": 59_000}
    desk.now += 59_001
    report = global_loss.report(home)
    assert report["usage"]["USD"] == {"state": "stale", "loss": None} and report["fresh_for_ms"] == {"USD": 0}
    desk.record(([("100", "1")], [("102", "1")]))
    assert desk.advance()["status"] == "closed"  # Sold out: what it realized never ages out.
    assert global_loss.report(home)["fresh_for_ms"] == {"USD": None}


# Under an entry freeze, "Committed before freeze" lists a maker account as it lists every forward account.


def _summary(desk, status=200):
    """The freeze summary as the workstation reads it."""
    code, _headers, body = get(desk.app, FREEZE_SUMMARY, [*desk.auth, HOST])
    assert code == status, body
    return body


def _exact(row):
    """A summary row with its amounts as exact fractions."""
    holdings = [{**held, "quantity": Fraction(held["quantity"])} for held in row["holdings"]]
    return {**row, "holdings": holdings, "reserved": Fraction(row["reserved"])}


def _row(desk, status, units, reserved):
    asset = desk.pair.split("-")[0]
    return {
        "kind": "maker",
        "venue": desk.venue,
        "markets": [desk.pair],
        "status": status,
        "holdings": [{"market": desk.pair, "asset": asset, "quantity": Fraction(units)}] if Fraction(units) else [],
        "currency": "USD",
        "reserved": Fraction(reserved),
    }


def test_the_freeze_summary_lists_each_maker_account_that_holds_units_or_cash_back_for_its_bid(home, monkeypatch):
    both = Desk(home, monkeypatch)
    quoting(both)  # Holds 1 ETH, and its bid of 1 at 99 holds cash back.
    bid = Desk(home, monkeypatch, "coinbase", "BTC-USD", share=both)
    bid.record(([("99", "3")], [("101", "2")]))
    bid.start()
    bid.record(([("99", "1"), ("98", "4")], [("100", "5")]))
    bid.advance()  # Holds nothing, and its bid of 2 at 99 holds cash back.
    closing = Desk(home, monkeypatch, "coinbase", "SOL-USD", share=both)
    quoting(closing)
    closing.close()  # Holds 1 SOL and quotes nothing.
    closed = Desk(home, monkeypatch, "coinbase", "ADA-USD", share=both)
    quoting(closed)
    closed.close()
    closed.record(([("99", "1")], [("100", "1")]))
    assert closed.advance()["status"] == "closed"
    frozen = Desk(home, monkeypatch, "coinbase", "LTC-USD", share=both)
    quoting(frozen)
    live_gate.engage_kill(home, reason="stop", now=1)
    frozen.record(([("100", "1")], [("102", "1")]))
    step = frozen.advance()  # The freeze cancels its bid, and no bid meets its offer at 101.
    assert step["step"]["blocked"] and amounts(step, "inventory", "reserved_cash") == (1, 0)
    rows = {
        both.name: _row(both, "active", "1", "100.188"),
        bid.name: _row(bid, "active", "0", "200.376"),
        closing.name: _row(closing, "closing", "1", "0"),
        frozen.name: _row(frozen, "active", "1", "0"),
    }
    # The summary lists accounts by file name, so by account id. A closed account holds nothing to list.
    assert [_exact(row) for row in _summary(both)["forward"]] == [rows[name] for name in sorted(rows)]


@pytest.mark.parametrize("case", ["lots that do not hold the units", "another fill model"])
def test_a_maker_account_its_own_commands_refuse_makes_the_freeze_summary_unavailable(home, monkeypatch, case):
    desk = Desk(home, monkeypatch)
    quoting(desk)
    _head, body = forward_maker._load(home, desk.name)
    if case == "another fill model":
        body["fill_model"]["version"] = 2
    else:
        RESIGNED[case](body)
    desk.file.write_bytes(forward._encode(desk.name, body, forward_maker._pool(desk.name, body), kind="maker")[1])
    live_gate.engage_kill(home, reason="stop", now=1)
    assert _summary(desk, 503) == {"code": "freeze_report_unavailable"}


# The route: the workstation's session, CSRF, origin and host checks, fixed codes, no-store, off the event loop.


def test_the_route_keeps_the_session_csrf_origin_and_host_checks(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    desk.record(NEXT)
    csrf, session = desk.csrf, desk.session
    body = json.dumps({"action": "start", "venue": "coinbase", "pair": "ETH-USD", "settings": SETTINGS}).encode()
    for denied in (
        {"csrf": None},
        {"csrf": "x" * len(csrf)},
        {"session": None},
        {"session": "invented"},
        {"origin": None},
        {"origin": "http://evil.example"},
        {"host": f"evil.example:{TEST_PORT}"},
    ):
        status, _, raw = call(desk.app, body, **{"csrf": csrf, "session": session, "path": URL, **denied})
        assert status == 403 and b"receipt" not in raw, denied
    assert not desk.file.parent.exists()
    status, headers, raw = call(desk.app, body, csrf=csrf, session=session, path=URL)
    assert status == 200 and headers["cache-control"] == "no-store"


def test_a_read_only_tailscale_session_is_refused_before_any_account_is_read(tmp_path, monkeypatch):
    from tests.test_tailnet_session_read_only_scope import _code, _serve, _tailnet_session

    home = tmp_path / "home"
    reads = []
    for name in ("start", "read", "advance", "close"):
        monkeypatch.setattr(forward_maker, name, lambda *args, name=name: reads.append(name))
    with _serve(tmp_path, home, tailnet=True) as server:
        status, _, raw = _tailnet_session(server).send(
            "POST", URL, {"action": "read", "venue": "coinbase", "pair": "ETH-USD"}
        )
    assert (status, _code(raw)) == (403, "remote_read_only")
    assert reads == []


@pytest.mark.parametrize(
    ("payload", "opts", "status", "code"),
    [
        (b"{" + b" " * 4096 + b"}", {}, 413, "maker_request_too_large"),
        (b"", {}, 400, "invalid_maker_command"),
        (b"\xff\xfe", {}, 400, "invalid_maker_command"),
        (b"[" * 4000, {}, 400, "invalid_maker_command"),
        (
            b'{"action": "read", "action": "read", "venue": "coinbase", "pair": "ETH-USD"}',
            {},
            400,
            "invalid_maker_command",
        ),
        ({"action": "read", "venue": "coinbase"}, {}, 400, "invalid_maker_command"),
        ({"action": "read", "venue": "coinbase", "pair": "ETH-USD", "receipt": "x"}, {}, 400, "invalid_maker_command"),
        ({"action": "replace", "venue": "coinbase", "pair": "ETH-USD"}, {}, 400, "invalid_maker_command"),
        ({"action": "read", "venue": "binance", "pair": "ETH-USD"}, {}, 400, "invalid_maker_command"),
        ({"action": "read", "venue": "coinbase", "pair": "ETH/USD"}, {}, 400, "invalid_maker_command"),
        ({"action": "read", "venue": "coinbase", "pair": None}, {}, 400, "invalid_maker_command"),
        (
            {"action": "start", "venue": "kraken", "pair": "SHIBUSD", "settings": SETTINGS},
            {},
            400,
            "invalid_maker_command",
        ),
        (
            {"action": "start", "venue": "coinbase", "pair": "ETH-USD", "settings": {**SETTINGS, "lifetime": 64}},
            {},
            400,
            "invalid_maker_command",
        ),
        (
            {"action": "start", "venue": "coinbase", "pair": "ETH-USD", "settings": {**SETTINGS, "inventory": "1"}},
            {},
            400,
            "invalid_maker_command",
        ),
        (
            {"action": "start", "venue": "coinbase", "pair": "ETH-USD", "settings": {**SETTINGS, "cash": "NaN"}},
            {},
            400,
            "invalid_maker_command",
        ),
        (
            {"action": "read", "venue": "coinbase", "pair": "ETH-USD"},
            {"content_type": "text/plain"},
            400,
            "invalid_request",
        ),
        (
            {"action": "read", "venue": "coinbase", "pair": "ETH-USD"},
            {"path": URL + "?pair=ETH-USD"},
            400,
            "invalid_request",
        ),
        ({"action": "read", "venue": "coinbase", "pair": "ETH-USD"}, {}, 404, "maker_account_not_found"),
        (
            {"action": "advance", "venue": "coinbase", "pair": "ETH-USD", "receipt": "x"},
            {},
            404,
            "maker_account_not_found",
        ),
    ],
)
def test_the_route_refuses_bad_commands_with_fixed_words_and_writes_nothing(
    home, monkeypatch, payload, opts, status, code
):
    desk = Desk(home, monkeypatch)
    desk.record(NEXT)
    csrf, session = desk.csrf, desk.session
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    answer, headers, raw = call(desk.app, body, **{"csrf": csrf, "session": session, "path": URL, **opts})
    refusal = json.loads(raw)
    assert (answer, refusal["error"]["code"]) == (status, code) and set(refusal) == {"error"}
    assert set(refusal["error"]) == {"code", "message"} and str(home) not in refusal["error"]["message"]
    assert headers["cache-control"] == "no-store"
    assert not desk.file.parent.exists()


def test_a_command_of_4096_bytes_is_read_and_one_of_4097_is_refused(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    desk.record(NEXT)
    csrf, session = desk.csrf, desk.session
    body = json.dumps({"action": "start", "venue": "coinbase", "pair": "ETH-USD", "settings": SETTINGS}).encode()
    status, _, raw = call(desk.app, body.ljust(4097), csrf=csrf, session=session, path=URL)
    assert (status, json.loads(raw)["error"]["code"]) == (413, "maker_request_too_large")
    status, _, raw = call(desk.app, body.ljust(4096), csrf=csrf, session=session, path=URL)
    assert status == 200 and json.loads(raw)["status"] == "active"


def test_every_command_runs_off_the_event_loop(home, monkeypatch):
    desk = Desk(home, monkeypatch)
    desk.record(NEXT)
    loops = []
    for name in ("start", "read", "advance", "close"):
        original = getattr(forward_maker, name)

        def watched(*args, original=original):
            try:
                asyncio.get_running_loop()
                loops.append("event loop")
            except RuntimeError:
                loops.append("worker")
            return original(*args)

        monkeypatch.setattr(forward_maker, name, watched)
    desk.start()
    desk.record(NEXT)
    desk.post("advance", receipt=desk.receipt)
    desk.read()
    desk.close()
    assert loops == ["worker"] * 4


def test_cash_units_reservations_and_fees_conserve_exactly_through_gaps_freezes_and_a_close(tmp_path, monkeypatch):
    rng = random.Random(10120)
    clock = [NOW]
    monkeypatch.setattr("time.time_ns", lambda: clock[0] * 1_000_000)
    seen = set()
    for trial in range(30):
        home = tmp_path / f"home-{trial}"
        venue, pair = rng.choice((("coinbase", "ETH-USD"), ("kraken", "XBTUSD")))
        rows = _random_rows(rng, venue, pair, 40)
        settings = {
            "cash": rng.choice(("50", "250", "1000")),
            "quantity": rng.choice(("0.25", "1", "2", "0.33333333")),
            "max_inventory": rng.choice(("2", "3")),
            "lifetime": rng.randint(1, 5),
            "reprice_bps": rng.choice((0, 10, 100, 10_000)),
        }
        _append(home, rows[0])
        clock[0] = rows[0]["observed_ms"] + 1_000
        answer = forward_maker.start(home, venue, pair, settings)
        close_at = rng.randint(3, 30)
        for index, row in enumerate(rows[1:], start=1):
            draw = rng.random()
            if draw < 0.1:
                continue  # The recorder missed this slot: the next book is two intervals on.
            if draw < 0.15:
                ObservationStore(home).append(
                    row["provider"],
                    pair,
                    sample=None,
                    observed_ms=row["observed_ms"] - 1,
                    next_due_ms=0,
                    expires_ms=None,
                    rules_digest=None,
                    gap="read_failed",
                )
            _append(home, row)
            clock[0] = row["observed_ms"] + (2 * STEP if 0.15 <= draw < 0.2 else 1_000)
            if 0.2 <= draw < 0.3:
                live_gate.engage_kill(home, reason="stop", now=1)
                live_gate.release_kill(home)
            if index == close_at and answer["status"] == "active":
                answer = forward_maker.close(home, venue, pair, answer["receipt"])
            if answer["status"] == "closed":
                break
            answer = forward_maker.advance(home, venue, pair, answer["receipt"])
            history = forward_maker._load(home, forward_maker._name(venue, pair))[1]["history"]
            conserved(answer, history["fills"], cash=settings["cash"])
            if answer["status"] != "active":
                assert all(fill["side"] == "sell" for fill in answer["step"]["fills"])
                assert answer["quotes"] == []
            seen |= {
                (answer["status"], answer["step"]["gap"], answer["step"]["blocked"], bool(answer["step"]["fills"]))
            }
    statuses = {status for status, *_ in seen}
    assert statuses == {"active", "closing", "closed"}
    assert {gap for _, gap, *_ in seen} == {True, False} and {blocked for *_, blocked, _ in seen} == {True, False}
