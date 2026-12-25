"""Explicitly selected historical depth, without fallback to earlier samples or paper balances."""

import json
import re
import sqlite3
from contextlib import closing
from decimal import Decimal

from krellbot.application.capture import INTERVAL_MS
from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_capture import _metadata
from krellbot.application.spot_variants import _digest
from krellbot.data.spot_books import DEPTH
from krellbot.domain.spot_fill_models import declaration
from krellbot.execution.spot_depth import walk, walk_queue
from krellbot.venues.paper import _fee_bps_for

# Only a book among the pair's latest observations can be chosen.
WINDOW = 64
# A depth and delay study (ADR 0714) walks each book with these level caps, after at most this delay.
LEVEL_CAPS = (1, DEPTH)
MAX_DELAY_MS = 300_000


def _chosen(home, venue, pair, sequence):
    """The chosen row, if it is among the pair's latest WINDOW observations.

    Only that row's sample is parsed, so an unreadable row elsewhere in the window refuses nothing else.
    """
    with closing(ObservationStore(home, read_only=True)._connect()) as conn:
        row = conn.execute(
            """SELECT * FROM (SELECT * FROM observation_v1 WHERE provider=? AND market_id=?
               ORDER BY sequence DESC LIMIT ?) WHERE sequence=?""",
            (f"spot-{venue}", pair, WINDOW, sequence),
        ).fetchone()
    if row is None:
        raise ValueError
    return {**row, "sample": None if row["sample"] is None else json.loads(row["sample"])}


def recorded_book(row):
    _metadata(row)
    book = row["sample"]
    if (
        not book
        or book["schema_version"] != "1"
        or not book["asks"]
        or not book["bids"]
        or not re.fullmatch("[0-9a-f]{64}", book["payload_sha256"])
        or book["max_levels_per_side"] != DEPTH
        or type(book["truncated"]) is not bool
        or (book["venue"] == "coinbase") != (book["source_sequence"] is not None)
    ):
        raise ValueError
    return book


def valid_study(value):
    """A depth and delay study as requested: the versioned model and a whole delay of 1 ms to MAX_DELAY_MS."""
    return (
        isinstance(value, dict)
        and value.keys() == {"model", "delay_ms"}
        and value["model"] == "recorded_latency_v1"
        and type(value["delay_ms"]) is int
        and 1 <= value["delay_ms"] <= MAX_DELAY_MS
    )


def _match(book, inputs, quantity, queue):
    """One order on this book, or FIFO takers when a queue is given. Typed amounts are echoed as sent."""
    if queue is None:
        fill = walk(book, **inputs)
        fill["requested"] = quantity
    else:
        fill = walk_queue(book, **inputs, ahead=Decimal(queue["ahead"]), repeats=queue["repeats"])
        fill["queue"].update(ahead=queue["ahead"], order_quantity=quantity)
    return fill


def _delayed(home, venue, pair, start, delay_ms, inputs):
    """The first book recorded at or after ``delay_ms`` past the chosen row ``start``, or None and why.

    Only rows after the chosen one are read, one at a time in sequence and at most WINDOW - 1 of them, and
    the read stops at that book, so nothing recorded after it can change a result. Every row up to it must
    follow the one before within two recording intervals, with no gap and a book that passes the chosen
    book's checks. Otherwise the delayed outcome is unknown, which is never an empty book. So it is when
    this read fails, as when the archive is still locked after the store's timeout: the chosen book was
    already read, and its estimate stands.
    """
    query = """SELECT * FROM observation_v1 WHERE provider=? AND market_id=? AND sequence>?
               ORDER BY sequence LIMIT ?"""
    try:
        with (
            closing(ObservationStore(home, read_only=True)._connect()) as conn,
            closing(conn.execute(query, (f"spot-{venue}", pair, start["sequence"], WINDOW - 1))) as rows,
        ):
            previous = start
            for row in rows:
                try:
                    current = {**row, "sample": None if row["sample"] is None else json.loads(row["sample"])}
                    if (
                        _metadata(current)["sequence"] != previous["sequence"] + 1
                        or current["gap"] is not None
                        or not 0 < current["observed_ms"] - previous["observed_ms"] < 2 * INTERVAL_MS
                    ):
                        return None, "gap"
                    # Both whole sides, as the chosen book's are, before a level cap narrows them.
                    walk(recorded_book(current), **inputs)
                except (ValueError, KeyError, TypeError, RecursionError):
                    return None, "invalid_book"
                if current["observed_ms"] >= start["observed_ms"] + delay_ms:
                    return current, None
                previous = current
    except sqlite3.Error:
        return None, "read_failed"
    return None, "not_recorded"


def _study(options, receipt_sha256, home, venue, pair, start, inputs, quantity, queue):
    """Each level cap on the chosen book and on the delayed one, with the same order, fee rate and queue."""
    delay = options["delay_ms"]
    later, reason = _delayed(home, venue, pair, start, delay, inputs)
    variants = []
    for asked, row in ((0, start), (delay, later)):
        for levels in LEVEL_CAPS:
            scenario = {"delay_ms": asked, "levels": levels}
            if row is None:
                variants.append({**scenario, "status": "unavailable", "reason": reason})
                continue
            book = row["sample"]
            # Each variant walks its own copy of the displayed levels.
            fill = _match({side: book[side][:levels] for side in ("bids", "asks")}, inputs, quantity, queue)
            variants.append(
                {
                    **scenario,
                    "sequence": row["sequence"],
                    "effective_delay_ms": row["observed_ms"] - start["observed_ms"],
                    "book_sha256": _digest(book),
                    "ordered_fill_sha256": _digest(fill["legs"]),
                    "ledger_delta_sha256": _digest([fill["cash_delta"], fill["quantity_delta"]]),
                    **{key: fill[key] for key in ("status", "filled", "remaining", "fee", "cash_delta")},
                }
            )
    study = {"model": options["model"], "delay_ms": delay, "baseline_sha256": receipt_sha256, "variants": variants}
    return {**study, "study_sha256": _digest(study)}


def simulate(home, *, venue, pair, sequence, side, quantity, limit, queue=None, sensitivity=None):
    if sensitivity is not None and not valid_study(sensitivity):
        raise ValueError
    row = _chosen(home, venue, pair, sequence)
    book = recorded_book(row)
    inputs = {
        "side": side,
        "quantity": Decimal(quantity),
        "limit": None if limit is None else Decimal(limit),
        "fee_bps": _fee_bps_for(venue),
    }
    fill = _match(book, inputs, quantity, queue)
    model = {**declaration("depth_constrained", None), "size": "observed_depth_only"}
    receipt = {
        "schema_version": "1",
        "venue": venue,
        "pair": pair,
        "sequence": sequence,
        "observed_ms": row["observed_ms"],
        "gap": row["gap"],
        "fill_model": model,
        "book_sha256": _digest(book),
        "ordered_fill_sha256": _digest(fill["legs"]),
        "ledger_delta_sha256": _digest([fill["cash_delta"], fill["quantity_delta"]]),
        **fill,
        "limit": limit,
    }
    result = {**receipt, "receipt_sha256": _digest(receipt)}
    if sensitivity is not None:
        # Beside the receipt, never inside it: the receipt and its digest are the same with or without a study.
        study = _study(sensitivity, result["receipt_sha256"], home, venue, pair, row, inputs, quantity, queue)
        result["sensitivity"] = study
    return result
