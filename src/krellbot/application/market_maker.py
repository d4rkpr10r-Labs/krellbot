"""Two-sided maker quotes replayed through consecutive recorded books, with no wallet access (ADR 1008)."""

from __future__ import annotations

import json
import re
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, localcontext

from krellbot.application.capture import INTERVAL_MS
from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_depth import WINDOW, recorded_book
from krellbot.application.spot_variants import _digest
from krellbot.data.spot_books import _AMOUNT, supported
from krellbot.domain.spot_fill_models import MAKER_MODELS, declaration
from krellbot.execution.grid import CONTEXT, LOT, Depth
from krellbot.execution.spot_depth import _DEPTH_CONTEXT, walk
from krellbot.venues.paper import _fee_bps_for

ZERO = Decimal(0)
# Fills come in whole lots of 0.00000001 (``grid.LOT``), so sizes are whole lots too.
_UNITS = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,8})?")
_FIELDS = {
    "venue",
    "pair",
    "first",
    "last",
    "cash",
    "inventory",
    "max_inventory",
    "quantity",
    "lifetime",
    "reprice_bps",
    "frozen",
}


def validate(plan) -> None:
    """Raise ValueError unless ``plan`` is a complete, bounded maker scenario."""
    if not isinstance(plan, dict) or set(plan) != _FIELDS:
        raise ValueError("Not a maker scenario")
    first, last, lifetime, reprice, frozen = (plan[k] for k in ("first", "last", "lifetime", "reprice_bps", "frozen"))
    sizes = [plan[k] for k in ("quantity", "inventory", "max_inventory")]
    if (
        any(type(v) is not int for v in (first, last, lifetime, reprice))
        or not all(
            isinstance(plan[k], str) for k in ("venue", "pair", "cash", "quantity", "inventory", "max_inventory")
        )
        or not supported(plan["venue"], plan["pair"])
        or not 1 <= first < last <= min(first + WINDOW - 1, 2**63 - 1)
        or not 1 <= lifetime < WINDOW
        or not 0 <= reprice <= 10_000
        or not _AMOUNT.fullmatch(plan["cash"])
        or not all(_UNITS.fullmatch(v) for v in sizes)
        or not isinstance(frozen, list)
        or any(type(s) is not int or not first <= s <= last for s in frozen)
        or len(set(frozen)) != len(frozen)
    ):
        raise ValueError("Not a maker scenario")
    quantity, inventory, cap = map(Decimal, sizes)
    if not ZERO < quantity <= cap or inventory > cap:
        raise ValueError("Not a maker scenario")


def simulate(home, plan) -> dict:
    """Replay ``plan`` over the pair's recorded books. Reads the archive read-only and writes nothing."""
    validate(plan)
    return replay(plan, _window(home, plan))


def _window(home, plan):
    """The plan's rows, if they are among the pair's latest WINDOW observations.

    Only rows inside the plan are parsed, so an unreadable row outside it refuses nothing.
    """
    with closing(ObservationStore(home, read_only=True)._connect()) as conn:
        rows = conn.execute(
            """SELECT * FROM (SELECT * FROM observation_v1 WHERE provider=? AND market_id=?
               ORDER BY sequence DESC LIMIT ?) WHERE sequence BETWEEN ? AND ? ORDER BY sequence""",
            (f"spot-{plan['venue']}", plan["pair"], WINDOW, plan["first"], plan["last"]),
        ).fetchall()
    try:
        return [{**row, "sample": None if row["sample"] is None else json.loads(row["sample"])} for row in rows]
    except RecursionError as exc:
        raise ValueError("A recorded book cannot be read") from exc


def replay(plan, rows) -> dict:
    """Replay ``plan`` over rows already read from the archive. Anything but an unbroken run of books raises."""
    validate(plan)
    try:
        books = _books(plan, list(rows))
    except (KeyError, TypeError, IndexError, AttributeError, RecursionError) as exc:
        raise ValueError("A recorded book cannot be read") from exc
    with localcontext(_DEPTH_CONTEXT):
        return _run(plan, books, _fee_bps_for(plan["venue"]))


def _book(row):
    """One recorded row's book, its levels as Decimals, best first. A book that is not whole, sorted and uncrossed
    raises."""
    book = recorded_book(row)
    walk(book, side="buy", quantity=LOT, limit=None, fee_bps=0)  # Every level well formed, sorted, uncrossed.
    return {
        "sequence": row["sequence"],
        "observed_ms": row["observed_ms"],
        "source": None if book["source_sequence"] is None else int(book["source_sequence"]),
        "sample": book,
        "bids": [(Decimal(p), Decimal(q)) for p, q in book["bids"]],
        "asks": [(Decimal(p), Decimal(q)) for p, q in book["asks"]],
    }


def _books(plan, rows):
    """Check the rows and return each book's levels as Decimals, best first.

    Every row from ``first`` to ``last`` must hold a whole book recorded on time. Size could come and go
    unseen across a gap, a late read or a slow interval, and a repeated or out-of-order book is not new
    evidence, so any of them refuses the whole window.
    """
    if [row["sequence"] for row in rows] != list(range(plan["first"], plan["last"] + 1)):
        raise ValueError("The window is not an unbroken run of recorded books")
    if any((row["provider"], row["market_id"]) != (f"spot-{plan['venue']}", plan["pair"]) for row in rows):
        raise ValueError("A recorded book belongs to another market")
    books, seen, previous = [], set(), None
    for row in rows:
        book = _book(row)
        source = book["source"]
        if (
            row["gap"] is not None
            or book["sample"]["payload_sha256"] in seen
            or (
                previous is not None
                and (
                    not 0 < row["observed_ms"] - previous["observed_ms"] < 2 * INTERVAL_MS
                    or (source is not None and source <= previous["source"])
                )
            )
        ):
            raise ValueError("The window is not an unbroken run of recorded books")
        seen.add(book["sample"]["payload_sha256"])
        books.append(book)
        previous = books[-1]
    return books


@dataclass
class _Quote:
    order: int
    side: str
    price: Decimal
    remaining: Decimal
    placed: int
    ahead: Decimal  # At most this much recorded size can still be ahead of the quote at its price.


def _text(value: Decimal) -> str:
    return format(value, "f")


def _amounts(pairs):
    return [[_text(price), _text(qty)] for price, qty in pairs]


class Quoter:
    """One bid and one offer on one market, their cash and units, read one recorded book at a time.

    The one-shot replay reads every book of its window through one quoter. A forward maker account
    (``application.forward_maker``) saves a quoter's ``state()`` between steps and restores it, so a book read in a
    later step meets exactly the quotes, balances and spent size the replay carries to it. Run it in the depth
    walk's decimal context: every amount stays exact or raises.
    """

    def __init__(self, plan, fee_bps, state=None):
        self.fee_bps = fee_bps
        self.rate = Decimal(fee_bps) / 10000
        self.lot, self.cap = Decimal(plan["quantity"]), Decimal(plan["max_inventory"])
        self.lifetime, self.reprice = plan["lifetime"], plan["reprice_bps"]
        self.cash, self.units = Decimal(plan["cash"]), Decimal(plan["inventory"])
        # Opposing size each side can take: asks for the bid, bids for the offer.
        self.depth = {"buy": Depth(asks=True), "sell": Depth(asks=False)}
        self.number = 0  # The last order number given.
        self.quotes: dict[str, _Quote] = {}
        if state is not None:
            self.cash, self.units, self.number = Decimal(state["cash"]), Decimal(state["units"]), state["number"]
            for q in state["quotes"]:
                self.quotes[q["side"]] = _Quote(
                    q["order"],
                    q["side"],
                    Decimal(q["price"]),
                    Decimal(q["remaining"]),
                    q["placed"],
                    Decimal(q["ahead"]),
                )
            for side, saved in state["depth"].items():
                self.depth[side].spent = {Decimal(p): Decimal(q) for p, q in saved["spent"]}
                self.depth[side].beyond = [(Decimal(p), Decimal(q)) for p, q in saved["beyond"]]

    def state(self) -> dict:
        """Everything the next book needs, as JSON. Amounts are plain decimals that restore exactly."""
        return {
            "cash": _text(self.cash),
            "units": _text(self.units),
            "number": self.number,
            "quotes": [
                {
                    "order": q.order,
                    "side": q.side,
                    "price": _text(q.price),
                    "remaining": _text(q.remaining),
                    "placed": q.placed,
                    "ahead": _text(q.ahead),
                }
                for q in self.quotes.values()
            ],
            "depth": {
                side: {"spent": _amounts(depth.spent.items()), "beyond": _amounts(depth.beyond)}
                for side, depth in self.depth.items()
            },
        }

    @staticmethod
    def _event(sequence, quote, status, reason=None):
        return {
            "sequence": sequence,
            "order": quote.order,
            "side": quote.side,
            "price": _text(quote.price),
            "status": status,
            "reason": reason,
            "remaining": _text(quote.remaining),
            "queue_ahead": _text(quote.ahead),
        }

    def cancel(self, sequence, reason) -> list:
        """Cancel every resting quote at once, the bid first. Returns the events."""
        return [
            self._event(sequence, self.quotes.pop(side), "cancelled", reason)
            for side in ("buy", "sell")
            if side in self.quotes
        ]

    def _fill(self, sequence, order, side, price, quantity, taken, digest) -> dict:
        """Book ``quantity`` at ``price`` from the levels ``taken``, with the exact fee. Returns the fill's row."""
        notional = quantity * price
        fee = notional * self.fee_bps / 10000
        if side == "buy":
            self.cash -= notional + fee
            self.units += quantity
        else:
            self.cash += notional - fee
            self.units -= quantity
        return {
            "sequence": sequence,
            "order": order,
            "side": side,
            "price": _text(price),
            "quantity": _text(quantity),
            "fee": _text(fee),
            "cash": _text(self.cash),
            "inventory": _text(self.units),
            "levels": _amounts(taken),
            "book_sha256": digest,
        }

    def read(self, book, *, frozen=False, last=False, gap=False, closing=False):
        """Read one book. Returns its row for the receipt's books, its events, its fills and its ledger row.

        The replay passes only ``frozen`` and ``last``. An account passes ``gap`` for a book that does not follow
        the last one it read, and ``closing`` once its close has cancelled every quote: the book then only sells
        what the account holds into the bids it shows.
        """
        sequence, bids, asks = book["sequence"], book["bids"], book["asks"]
        digest = _digest(book["sample"])
        events, fills = [], []
        shown = {
            "sequence": sequence,
            "observed_ms": book["observed_ms"],
            "source_sequence": book["sample"]["source_sequence"],
            "best_bid": book["sample"]["bids"][0][0],
            "best_ask": book["sample"]["asks"][0][0],
            "book_sha256": digest,
        }
        quotes, depth, rate = self.quotes, self.depth, self.rate
        with localcontext(CONTEXT):
            depth["buy"].show(asks)
            depth["sell"].show(bids)
        # Size could have come and gone unseen since the last book, so a gap withdraws both quotes before it is read.
        if gap:
            events += self.cancel(sequence, "gap")
        # A frozen book withdraws the bid before the book is read.
        if frozen and "buy" in quotes:
            events.append(self._event(sequence, quotes.pop("buy"), "cancelled", "frozen"))
        for side in ("buy", "sell"):
            quote = quotes.get(side)
            if quote is None:
                continue
            own = bids if side == "buy" else asks
            size = dict(own).get(quote.price)
            deepest = own[-1][0]
            if size is not None:
                quote.ahead = min(quote.ahead, size)
            elif (quote.price > deepest) if side == "buy" else (quote.price < deepest):
                # The price is inside the shown rows but holds nothing, so its level emptied.
                quote.ahead = ZERO
            taken = []
            if not quote.ahead:
                # Books are never crossed or locked, so opposing size at or beyond the price
                # also shows that nothing was left ahead of the quote.
                with localcontext(CONTEXT):
                    taken = depth[side].take(quote.remaining, quote.price)
            if not taken:
                events.append(self._event(sequence, quote, "queued"))
                continue
            quantity = sum((qty for _, qty in taken), ZERO)
            fills.append(self._fill(sequence, quote.order, side, quote.price, quantity, taken, digest))
            quote.remaining -= quantity
            events.append(self._event(sequence, quote, "partially_filled" if quote.remaining else "filled"))
            if not quote.remaining:
                del quotes[side]
        best = {"buy": bids[0][0], "sell": asks[0][0]}
        for side in ("buy", "sell"):
            quote = quotes.get(side)
            if quote is None:
                continue
            moved = abs(quote.price - best[side])
            if last:
                events.append(self._event(sequence, quotes.pop(side), "cancelled", "end_of_window"))
            elif sequence - quote.placed >= self.lifetime:
                events.append(self._event(sequence, quotes.pop(side), "expired"))
            elif moved and moved * 10000 >= quote.price * self.reprice:
                events.append(self._event(sequence, quotes.pop(side), "cancelled", "reprice"))
        if closing:
            # A close sells what is held into the bids this book shows, best first, at their own prices, and buys
            # nothing. Size taken stays spent while its price is shown, as for a quote.
            with localcontext(CONTEXT):
                taken = depth["sell"].take(self.units) if self.units else []
            for price, quantity in taken:
                fills.append(self._fill(sequence, None, "sell", price, quantity, [(price, quantity)], digest))
        elif not last:
            for side in ("buy", "sell"):
                price, other = best[side], quotes.get("sell" if side == "buy" else "buy")
                if side == "buy":
                    size = min(self.lot, self.cap - self.units)
                    # The whole bid and its fee must be funded. No quote meets its own other side.
                    blocked = (
                        frozen or size * price * (1 + rate) > self.cash or (other is not None and price >= other.price)
                    )
                else:
                    size = min(self.lot, self.units)
                    blocked = other is not None and price <= other.price
                if side in quotes or size <= 0 or blocked:
                    continue
                self.number += 1
                quotes[side] = _Quote(self.number, side, price, size, sequence, (bids if side == "buy" else asks)[0][1])
                events.append(self._event(sequence, quotes[side], "placed"))
        balance = {
            "sequence": sequence,
            "observed_ms": book["observed_ms"],
            "frozen": frozen,
            "cash": _text(self.cash),
            "inventory": _text(self.units),
            **self.reserved(),
        }
        return shown, events, fills, balance

    def reserved(self) -> dict:
        """What the resting quotes hold back: the bid's whole cost and fee, and the units the offer would sell."""
        bid, ask = self.quotes.get("buy"), self.quotes.get("sell")
        return {
            "reserved_cash": _text(bid.remaining * bid.price * (1 + self.rate) if bid else ZERO),
            "reserved_units": _text(ask.remaining if ask else ZERO),
        }


def _run(plan, books, fee_bps):
    quoter = Quoter(plan, fee_bps)
    frozen = set(plan["frozen"])
    shown, events, fills, ledger = [], [], [], []
    for index, book in enumerate(books):
        row, moved, filled, balance = quoter.read(book, frozen=book["sequence"] in frozen, last=index == len(books) - 1)
        shown.append(row)
        events.extend(moved)
        fills.extend(filled)
        ledger.append(balance)
    receipt = {
        "schema_version": "1",
        "mode": "paper_replay",
        "venue": plan["venue"],
        "pair": plan["pair"],
        "fill_model": {**declaration("maker_book", None, MAKER_MODELS), "size": "observed_depth_only"},
        "fee_bps": fee_bps,
        "plan": {**plan, "frozen": list(plan["frozen"])},
        "books": shown,
        "events": events,
        "fills": fills,
        "ledger": ledger,
        "cash": _text(quoter.cash),
        "inventory": _text(quoter.units),
        "books_sha256": _digest(shown),
        "ordered_events_sha256": _digest(events),
        "ordered_fill_sha256": _digest(fills),
        "ledger_sha256": _digest(ledger),
    }
    return {**receipt, "receipt_sha256": _digest(receipt)}
