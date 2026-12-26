"""Forward maker accounts: one paper bid and offer per market, carried from one recorded book to the next (ADR 1012).

A maker account is a forward paper account (``application.forward``) of the kind ``maker``, one for each market:
``run/forward-v1/<account_id>.json``, where the id is the SHA-256 of the venue and the pair, with a Kraken legacy key
read as its short name, so XBTUSD and XXBTZUSD reach one account. It keeps the pair it was started with, and the base
and quote it was read as then, and reads only the books recorded under that pair. Its head, receipt, freeze
snapshots, entry lock, candidate files, loss checks and paper risk pool are the forward account's. Its body holds the
fill model it was saved under, the quoter (``market_maker.Quoter``) as it stands after the last book read, the units
still held, and every book, event, fill and balance so far, up to ``MAX_BOOKS`` books.

A step reads, read-only, the newest book the local recorder holds under the account's pair, if it is newer than the
last book the account read. It reads that book through the same quoter as the one-shot replay twice: once with the bid
withdrawn before the book is read, and, when entries may be allowed, once with it kept. Both candidates are saved as
a forward step's are, under the entry-freeze lock. Nothing here fetches a book, places an order or touches a paper
wallet.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import closing
from decimal import Decimal, localcontext

from krellbot.application import forward, live_gate, market_maker
from krellbot.application.capture import INTERVAL_MS
from krellbot.application.forward import Refusal
from krellbot.application.observation_store import ObservationStore
from krellbot.application.research_portfolio import market_identity
from krellbot.application.spot_depth import WINDOW
from krellbot.application.spot_variants import _digest
from krellbot.data.spot_books import supported
from krellbot.domain.spot_fill_models import MAKER_MODELS, declaration
from krellbot.execution.spot_depth import _DEPTH_CONTEXT
from krellbot.venues.paper import _fee_bps_for

# Every step rewrites the whole file: at about a kilobyte a book, this many books keep it near 10 MB.
MAX_BOOKS = 10_000
ZERO = Decimal(0)
_SETTINGS = {"cash", "quantity", "max_inventory", "lifetime", "reprice_bps"}
_HISTORY = ("books", "events", "fills", "ledger")
_BODY = {
    "market",
    "fill_model",
    "settings",
    "fee_bps",
    "quoter",
    "lots",
    "close_ms",
    "snapshots",
    "recent",
    "history",
    "step",
}
_OWNER = "maker-quotes"
# Kraken's legacy asset-pair key puts an X or Z before each three-character code: XXBTZUSD is XBTUSD. Fixed here with
# the account format, so an account id never moves when a shared pair reader changes.
_KRAKEN_LEGACY = re.compile("[XZ]([A-Z0-9]{3})[XZ]([A-Z0-9]{3})")


def _text(value: Decimal) -> str:
    return format(value, "f")


def _name(venue, pair) -> str:
    """The pair's account id, from the venue and the pair alone, with a Kraken legacy key read as its short name.

    It never reads the pair's base and quote, so a version that reads them differently still finds the account.
    """
    if not (isinstance(venue, str) and isinstance(pair, str) and supported(venue, pair)):
        raise Refusal("invalid_maker_command")
    legacy = _KRAKEN_LEGACY.fullmatch(pair) if venue == "kraken" else None
    return forward.digest({"kind": "maker", "venue": venue, "pair": "".join(legacy.groups()) if legacy else pair})


def _model() -> dict:
    """The fill model this version reads books under. A file saved under another is refused, never read on."""
    model = declaration("maker_book", None, MAKER_MODELS)
    return {"id": model["id"], "version": model["version"]}


def _plan(venue, pair, settings) -> dict:
    """The settings as the replay's plan from a flat start. Settings the replay would refuse raise ValueError."""
    if not isinstance(settings, dict) or set(settings) != _SETTINGS:
        raise ValueError("Not maker settings")
    plan = {**settings, "venue": venue, "pair": pair, "first": 1, "last": 2, "inventory": "0", "frozen": []}
    market_maker.validate(plan)
    return plan


def _quoter(body) -> market_maker.Quoter:
    market = body["market"]
    return market_maker.Quoter(
        _plan(market["venue"], market["pair"], body["settings"]), body["fee_bps"], body["quoter"]
    )


def _status(body) -> str:
    if body["close_ms"] is None:
        return "active"
    return "closing" if Decimal(body["quoter"]["units"]) else "closed"


def _rows(home, venue, pair, sequence):
    """The newest row the recorder holds for the market and the row at ``sequence``, each None if absent."""
    query = "SELECT * FROM observation_v1 WHERE provider=? AND market_id=?"
    key = (f"spot-{venue}", pair)
    try:
        with closing(ObservationStore(home, read_only=True)._connect()) as conn:
            newest = conn.execute(query + " ORDER BY sequence DESC LIMIT 1", key).fetchone()
            kept = None if sequence is None else conn.execute(query + " AND sequence=?", (*key, sequence)).fetchone()
    except (OSError, sqlite3.Error):
        raise Refusal("maker_book_unavailable") from None
    return newest, kept


def _book(row):
    """The row's book as the replay reads it, or None for a row without one or a book that cannot be read."""
    if row is None:
        return None
    try:
        return market_maker._book({**row, "sample": None if row["sample"] is None else json.loads(row["sample"])})
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError):
        return None


def _follows(last, kept, row, book, recent) -> bool:
    """Whether ``book`` comes straight after the last book read, as the replay would read the two in one window.

    The row the last book came from must still hold that book: a rotated, pruned, edited or restarted recording
    does not continue it.
    """
    stored = _book(kept)
    source = book["source"]
    previous = None if last["source_sequence"] is None else int(last["source_sequence"])
    return (
        stored is not None
        and _digest(stored["sample"]) == last["book_sha256"]
        and row["sequence"] == last["sequence"] + 1
        and row["gap"] is None
        and 0 < book["observed_ms"] - last["observed_ms"] < 2 * INTERVAL_MS
        and (source is None or (previous is not None and source > previous))
        and book["sample"]["payload_sha256"] not in recent
    )


def _lots(lots, fills) -> list:
    """The units still held as ``[price, quantity]`` lots, oldest first. A sale takes the oldest units first."""
    held = [[Decimal(price), Decimal(quantity)] for price, quantity in lots]
    for fill in fills:
        price, quantity = Decimal(fill["price"]), Decimal(fill["quantity"])
        if fill["side"] == "buy":
            held.append([price, quantity])
            continue
        while quantity:
            used = min(held[0][1], quantity)
            held[0][1] -= used
            quantity -= used
            if not held[0][1]:
                held.pop(0)
    return [[_text(price), _text(quantity)] for price, quantity in held]


def _pool(name, body) -> dict:
    """The account as paper risk sees it, valued at the last book's best bid. Open cost leaves out fees."""
    market = body["market"]
    venue, pair, base, quote = market["venue"], market["pair"], market["base"], market["quote"]
    last = body["history"]["books"][-1]
    with localcontext(_DEPTH_CONTEXT):
        quoter = _quoter(body)
        cash, units = quoter.cash, quoter.units
        cost = sum((Decimal(price) * Decimal(quantity) for price, quantity in body["lots"]), ZERO)
        reserved = Decimal(quoter.reserved()["reserved_cash"])
        positions = []
        if units:
            positions.append(
                {
                    "market": pair,
                    "owner": _OWNER,
                    "side": base,
                    "quantity": _text(units),
                    "cost_basis": _text(cost),
                    "status": "open",
                    "mark": {"price": _text(Decimal(last["best_bid"])), "observed_ms": last["observed_ms"]},
                }
            )
        return {
            "pool_id": f"forward:maker:{name}",
            "venue": venue,
            "currency": quote,
            "cash": _text(cash),
            "reserved": _text(reserved),
            "available": _text(cash - reserved),
            "open_cost": _text(cost),
            "realized_after_fees": _text(cash - Decimal(body["settings"]["cash"]) + cost),
            "status": "recorded",
            "positions": positions,
        }


def _encode(name, body):
    return forward._encode(name, body, _pool(name, body), kind="maker")


def _load(home, name):
    """The verified head and body. Never repair or reset: a file that fails any check is unreadable.

    An intact file saved under another fill model is refused as such.
    """
    try:
        head, body = forward._verified(home, name)
        market, history, last = body["market"], body["history"], body["history"]["books"][-1]
        quoter = _quoter(body)
        # The pool check below also pins the kind: the head's pool id names it, and _pool's names maker.
        if (
            set(body) != _BODY
            or set(market) != {"venue", "pair", "base", "quote"}
            or _name(market["venue"], market["pair"]) != name
            or type(body["fee_bps"]) is not int
            or type(body["close_ms"]) not in (int, type(None))
            or not forward._snapshots_valid(body["snapshots"])
            or not isinstance(body["recent"], list)
            or not 1 <= len(body["recent"]) < WINDOW
            or not all(isinstance(digest, str) for digest in body["recent"])
            or set(history) != set(_HISTORY)
            or not all(isinstance(history[key], list) for key in _HISTORY)
            or not 1 <= len(history["books"]) <= MAX_BOOKS
            or type(last["sequence"]) is not int
            or type(last["observed_ms"]) is not int
            or not (last["source_sequence"] is None or re.fullmatch("[0-9]{1,20}", last["source_sequence"]))
            or not isinstance(body["step"], dict)
            # The quoter and the lots must read back exactly as saved, and hold the same units.
            or quoter.state() != body["quoter"]
            or _lots(body["lots"], []) != body["lots"]
            or sum((Decimal(quantity) for _price, quantity in body["lots"]), ZERO) != quoter.units
            or _pool(name, body) != head["pool"]
        ):
            raise ValueError("invalid body")
    except FileNotFoundError:
        raise Refusal("forward_account_not_found") from None
    except (
        Refusal,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        IndexError,
        ArithmeticError,
        RecursionError,
    ):
        raise Refusal("forward_account_unreadable") from None
    if body["fill_model"] != _model():  # Never read on under another model.
        raise Refusal("maker_fill_model_changed")
    return head, body


def _view(head, body) -> dict:
    quoter = body["quoter"]
    pool = head["pool"]
    return {
        "account_id": head["revision_id"],
        "venue": body["market"]["venue"],
        "pair": body["market"]["pair"],
        "status": _status(body),
        "receipt": head["receipt"],
        "mode": "forward_paper",
        "fill_model": {**declaration("maker_book", None, MAKER_MODELS), "size": "observed_depth_only"},
        "fee_bps": body["fee_bps"],
        "settings": body["settings"],
        "books_read": len(body["history"]["books"]),
        "last_book": body["history"]["books"][-1],
        "quotes": quoter["quotes"],
        "cash": quoter["cash"],
        "inventory": quoter["units"],
        "reserved_cash": pool["reserved"],
        "reserved_units": next((q["remaining"] for q in quoter["quotes"] if q["side"] == "sell"), "0"),
        "open_cost": pool["open_cost"],
        "realized_after_fees": pool["realized_after_fees"],
        "step": body["step"],
    }


def read(home, venue, pair) -> dict:
    name = _name(venue, pair)
    return _view(*_load(home, name))


def start(home, venue, pair, settings) -> dict:
    """Open the market's account on its newest recorded book, flat. That book places nothing.

    Refused while entries are frozen, with no book recorded in the last two intervals, or when the market already
    has an account, whatever its settings.
    """
    name = _name(venue, pair)
    market = market_identity(venue, pair)  # Read once, here: the account keeps it.
    if market is None:
        raise Refusal("invalid_maker_command")
    path = forward._path(home, name)
    if os.path.lexists(path):
        raise Refusal("forward_account_exists")
    try:
        plan = _plan(venue, pair, settings)
    except (ValueError, TypeError):
        raise Refusal("invalid_maker_command") from None
    row, _kept = _rows(home, venue, pair, None)
    book = _book(row)
    if book is None or not 0 <= forward._now() - book["observed_ms"] < 2 * INTERVAL_MS:
        raise Refusal("maker_book_unavailable")
    freeze = live_gate.freeze_state(home)
    quoter = market_maker.Quoter(plan, _fee_bps_for(venue))
    with localcontext(_DEPTH_CONTEXT):
        shown, events, fills, balance = quoter.read(book, frozen=True)
    body = {
        "market": {"venue": venue, "pair": pair, "base": market[0], "quote": market[1]},
        "fill_model": _model(),
        "settings": settings,
        "fee_bps": quoter.fee_bps,
        "quoter": quoter.state(),
        "lots": [],
        "close_ms": None,
        # The first snapshot: only a book recorded at or after it can bid. The guard refuses a start that was frozen.
        "snapshots": [[forward._now(), freeze.generation]],
        "recent": [book["sample"]["payload_sha256"]],
        "history": {"books": [shown], "events": events, "fills": fills, "ledger": [balance]},
        "step": {"action": "start", "book": shown, "gap": False, "blocked": True, "events": events, "fills": fills},
    }
    head, data = _encode(name, body)

    def guard():
        with live_gate.entry_decision(home, freeze.generation) as allowed:
            if not allowed:
                raise Refusal("forward_entries_frozen")

    forward._commit(home, path, None, [data], guard=guard)
    return _view(head, body)


def _after(name, body, book, *, gap, entries, close_ms, snapshots):
    """The account after reading ``book``, its bid kept only with ``entries``, and its file."""
    closing_ = body["close_ms"] is not None
    quoter = _quoter(body)
    with localcontext(_DEPTH_CONTEXT):
        shown, events, fills, balance = quoter.read(book, frozen=not entries, gap=gap, closing=closing_)
        if close_ms is not None and not closing_:
            events += quoter.cancel(book["sequence"], "history_limit")
            balance = {**balance, **quoter.reserved()}  # The book's balance row holds back nothing it cancelled.
        lots = _lots(body["lots"], fills)
    payload = book["sample"]["payload_sha256"]
    history = body["history"]
    new = {
        **body,
        "quoter": quoter.state(),
        "lots": lots,
        "close_ms": close_ms,
        "snapshots": snapshots,
        # A reply repeated within one replay window is no new book, across a gap too.
        "recent": body["recent"][-(WINDOW - 2) :] + [payload],
        "history": {
            "books": [*history["books"], shown],
            "events": [*history["events"], *events],
            "fills": [*history["fills"], *fills],
            "ledger": [*history["ledger"], balance],
        },
        "step": {
            "action": "advance",
            "book": shown,
            "gap": gap,
            "blocked": not entries,
            "events": events,
            "fills": fills,
        },
    }
    return new, *_encode(name, new)


def advance(home, venue, pair, receipt) -> dict:
    """Read the newest recorded book. Its bid stays only if entries are still allowed when the step is saved.

    Entries are allowed for a book recorded in the last two intervals, before any close, while the freeze generation
    is still the one a snapshot taken at or before the book saw with entries open, and with every paper loss limit
    clear. Otherwise the bid is withdrawn before the book is read, and the offer still sells. A book that does not
    follow the last one withdraws both quotes before it is read.
    """
    name = _name(venue, pair)
    head, body = _load(home, name)
    if receipt != head["receipt"]:
        raise Refusal("forward_receipt_stale")
    if _status(body) == "closed":
        raise Refusal("forward_account_closed")
    books = body["history"]["books"]
    if len(books) >= MAX_BOOKS:
        raise Refusal("forward_history_full")
    last = books[-1]
    # Only the recording of the spelling the account started with continues it, whichever spelling the command used.
    row, kept = _rows(home, venue, body["market"]["pair"], last["sequence"])
    book = _book(row)
    now = forward._now()
    if book is None or book["observed_ms"] > now:
        raise Refusal("maker_book_unavailable")
    if book["observed_ms"] <= last["observed_ms"]:
        raise Refusal("maker_no_new_book")
    observed = book["observed_ms"]
    gap = not _follows(last, kept, row, book, body["recent"])
    # Within 1% of the bound the account closes itself: this book bids nothing, and later books sell.
    near = body["close_ms"] is None and len(books) + 1 >= MAX_BOOKS * 99 // 100
    close_ms = now if near else body["close_ms"]
    basis = forward._basis(body["snapshots"], observed)
    freeze = live_gate.freeze_state(home)
    snapshots = forward._snapshot(
        body["snapshots"], forward._now(), None if freeze.engaged else freeze.generation, observed
    )
    # A closing account never bids. The other checks only spare a second candidate that upgrade() would refuse.
    eligible = (
        close_ms is None
        and basis is not None
        and not freeze.engaged
        and freeze.generation == basis
        and 0 <= now - observed < 2 * INTERVAL_MS
    )
    steps = [_after(name, body, book, gap=gap, entries=False, close_ms=close_ms, snapshots=snapshots)]
    if eligible:
        steps.append(_after(name, body, book, gap=gap, entries=True, close_ms=None, snapshots=snapshots))
    currency = steps[0][1]["pool"]["currency"]

    def upgrade():
        # The book's sales are saved by now, so the limits count them. Only a book still current may add exposure.
        with live_gate.entry_decision(home, basis) as allowed:
            return (
                allowed
                and 0 <= forward._now() - observed < 2 * INTERVAL_MS
                and forward._fresh(home, currency, observed)
            )

    saved = forward._commit(home, forward._path(home, name), receipt, [step[2] for step in steps], upgrade=upgrade)
    forward._check_loss(home)
    new, head, _data = steps[saved]
    return _view(head, new)


def close(home, venue, pair, receipt) -> dict:
    """Cancel both quotes now. Each later book sells what is held into the bids it shows, and nothing is bought."""
    name = _name(venue, pair)
    head, body = _load(home, name)
    if receipt != head["receipt"]:
        raise Refusal("forward_receipt_stale")
    if body["close_ms"] is not None:
        raise Refusal("forward_close_requested")
    quoter = _quoter(body)
    events = quoter.cancel(body["history"]["books"][-1]["sequence"], "close")
    history = body["history"]
    new = {
        **body,
        "quoter": quoter.state(),
        "close_ms": forward._now(),
        "history": {**history, "events": [*history["events"], *events]},
        "step": {"action": "close", "book": None, "gap": False, "blocked": True, "events": events, "fills": []},
    }
    head, data = _encode(name, new)
    forward._commit(home, forward._path(home, name), receipt, [data])
    return _view(head, new)
