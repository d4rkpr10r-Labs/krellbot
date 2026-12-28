"""Explicitly selected historical depth, without fallback to earlier samples or paper balances."""

import json
import os
import re
import sqlite3
import stat
from contextlib import closing
from decimal import Decimal

from krellbot.application.capture import INTERVAL_MS
from krellbot.application.observation_store import _ARCHIVE, ObservationStore
from krellbot.application.spot_capture import _metadata
from krellbot.application.spot_variants import _digest
from krellbot.data.spot_books import DEPTH
from krellbot.domain.spot_fill_models import declaration
from krellbot.execution.spot_depth import walk, walk_queue
from krellbot.venues.paper import _fee_bps_for

# Only a book among the pair's latest observations can be chosen by hand.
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


def snapshots(home, venue, pair):
    """The pair's latest WINDOW recordings, oldest first, as recorded: place, time and gap kind, never a book.

    One read through the primary key, bounded by WINDOW. Times stay as recorded, so a clock that stepped
    back shows an earlier time on a later row. No sample is parsed: an unreadable book is listed and
    refuses only itself when chosen.
    """
    # As the Research check (ADR 0715): never opened unless a regular file. A pipe would block the read,
    # and a link or folder is no archive this workstation keeps. A missing archive raises here too.
    if not stat.S_ISREG(os.lstat(home / _ARCHIVE).st_mode):
        raise ValueError
    with closing(ObservationStore(home, read_only=True)._connect()) as conn:
        rows = conn.execute(
            """SELECT sequence, observed_ms, gap FROM observation_v1 WHERE provider=? AND market_id=?
               ORDER BY sequence DESC LIMIT ?""",
            (f"spot-{venue}", pair, WINDOW),
        ).fetchall()
    listed = [{"sequence": r["sequence"], "observed_ms": r["observed_ms"], "gap": r["gap"]} for r in reversed(rows)]
    # A gap kind this version does not know is listed as recorded; a place or time that is no number is damage.
    if not all(
        type(r["sequence"]) is int and type(r["observed_ms"]) is int and (r["gap"] is None or type(r["gap"]) is str)
        for r in listed
    ):
        raise ValueError
    return {"schema_version": "1", "venue": venue, "pair": pair, "snapshots": listed}


def _carried(home, jobs, research, *, venue, pair, sequence, side, quantity):
    """The row of a checked Research fill's book, and the run's fee rate (ADR 0717).

    The bar's check runs again from the run's own records: it must still compare exactly this order on
    exactly this book, for this run and receipt, or nothing is simulated. Only then is the row read, by
    its place and whatever its age, because the server found it again rather than taking it from a list.
    """
    # research_depth imports this module, so it is imported here.
    from krellbot.application import research_depth

    report, _reason = research_depth.compare(home, jobs, research["job_id"], research["bar_ts"])
    if (
        report is None
        or report["status"] != research_depth.STATUS_COMPARED
        or (report["venue"], report["pair"], report["run_id"], report["receipt_canonical_sha256"])
        != (venue, pair, research["run_id"], research["receipt_canonical_sha256"])
        or (report["order"]["side"], report["order"]["quantity"]) != (side, quantity)
        or (report["book"]["sequence"], report["book"]["book_sha256"]) != (sequence, research["book_sha256"])
    ):
        raise ValueError
    with closing(ObservationStore(home, read_only=True)._connect()) as conn:
        row = conn.execute(
            "SELECT * FROM observation_v1 WHERE provider=? AND market_id=? AND sequence=?",
            (f"spot-{venue}", pair, sequence),
        ).fetchone()
    if row is None:
        raise ValueError
    return {**row, "sample": None if row["sample"] is None else json.loads(row["sample"])}, report["fee_bps"]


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


def _delayed(home, venue, pair, start, delay_ms, inputs, origin_ms=None):
    """The first book recorded at or after ``delay_ms`` past ``origin_ms``, or None and why.

    The delay counts from the chosen row ``start`` unless ``origin_ms`` says otherwise: a Research fill's counts
    from its bar's open, after the book in force then (ADR 0717). Only rows after the chosen one are read, one at a
    time in sequence and at most WINDOW - 1 of them, and the read stops at that book, so nothing recorded after it
    can change a result. Every row up to it must follow the one before within two recording intervals, with no gap
    and a book that passes the chosen book's checks. Otherwise the delayed outcome is unknown, which is never an
    empty book. So it is when this read fails, as when the archive is still locked after the store's timeout: the
    chosen book was already read, and its estimate stands.
    """
    query = """SELECT * FROM observation_v1 WHERE provider=? AND market_id=? AND sequence>?
               ORDER BY sequence LIMIT ?"""
    target = (start["observed_ms"] if origin_ms is None else origin_ms) + delay_ms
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
                if current["observed_ms"] >= target:
                    return current, None
                previous = current
    except sqlite3.Error:
        return None, "read_failed"
    return None, "not_recorded"


def _study(options, receipt_sha256, home, venue, pair, start, inputs, quantity, queue, origin_ms):
    """Each level cap on the chosen book and on the delayed one, with the same order, fee rate and queue.

    A delayed book's recorded delay counts from ``origin_ms``, as its delay does.
    """
    delay = options["delay_ms"]
    later, reason = _delayed(home, venue, pair, start, delay, inputs, origin_ms)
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
                    "effective_delay_ms": 0 if asked == 0 else row["observed_ms"] - origin_ms,
                    "book_sha256": _digest(book),
                    "ordered_fill_sha256": _digest(fill["legs"]),
                    "ledger_delta_sha256": _digest([fill["cash_delta"], fill["quantity_delta"]]),
                    **{key: fill[key] for key in ("status", "filled", "remaining", "fee", "cash_delta")},
                }
            )
    study = {"model": options["model"], "delay_ms": delay, "baseline_sha256": receipt_sha256, "variants": variants}
    return {**study, "study_sha256": _digest(study)}


def simulate(
    home, *, venue, pair, sequence, side, quantity, limit, queue=None, sensitivity=None, research=None, jobs=None
):
    """One order on one recorded book. With ``research``, the checked Research fill on its own book (ADR 0717)."""
    if sensitivity is not None and not valid_study(sensitivity):
        raise ValueError
    if research is None:
        row, fee_bps = _chosen(home, venue, pair, sequence), _fee_bps_for(venue)
    else:
        # The route has refused a limit: the fill a check compares had none.
        found = {"venue": venue, "pair": pair, "sequence": sequence, "side": side, "quantity": quantity}
        row, fee_bps = _carried(home, jobs, research, **found)
    book = recorded_book(row)
    if research is not None and _digest(book) != research["book_sha256"]:
        # Replaced since the check found it. No other book stands in for it.
        raise ValueError
    inputs = {
        "side": side,
        "quantity": Decimal(quantity),
        "limit": None if limit is None else Decimal(limit),
        "fee_bps": fee_bps,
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
    if research is not None:
        # Inside the receipt and its digest: where the order came from is part of what was simulated.
        receipt["research"] = {key: research[key] for key in ("job_id", "bar_ts", "run_id", "receipt_canonical_sha256")}
    result = {**receipt, "receipt_sha256": _digest(receipt)}
    if sensitivity is not None:
        # Beside the receipt, never inside it: the receipt and its digest are the same with or without a study.
        origin = row["observed_ms"] if research is None else research["bar_ts"]
        study = _study(sensitivity, result["receipt_sha256"], home, venue, pair, row, inputs, quantity, queue, origin)
        result["sensitivity"] = study
    return result
