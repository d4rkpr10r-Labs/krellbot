"""One Research fill beside the order book recorded at its bar's open (M-03b, ADR 0715).

A saved single backtest fills at a bar's open (the ``next_open`` model). This walks the first leg the
run's fills record files on one bar against the newest book this workstation recorded at or before that
open, on exactly the run's venue and pair and at most ``INTERVAL_MS`` (15 s) old: what would have filled,
what would not and why, the fee at the run's own fee rate, and the volume the order left on that side of
the book. It is one isolated order against one recorded book, with no wallet, no candle slippage and no
later bar, and never evidence of a real fill.

Only the job's own records are read. The run record must check out (its id recomputes from its inputs,
and the stored receipt has its digest and states its inputs), the trace must hold exactly one row at the
bar's time, and the fills record must name the job and hold every leg the costs record counted for this
receipt. A confirmation run and a bar inside the run's own declared holdout are refused. A stop's leg is
never compared: its time inside the bar is unknown. Nothing is written, so the backtest, its receipt, its
balances and its later bars stay as they are whatever the book shows.

The archive is read through its indexes, never scanned. The book used is the row stamped last at or
before the open. The 64 recordings on each side of it must follow one another in sequence and in time,
and the rows stamped just before and just after it must be its neighbours in sequence. Otherwise the
clock stepped near the open, or two rows share a time, and the outcome is unknown. A step further away,
or a clock that was wrong without stepping, cannot be seen. A newer row is read only for its place and
time, never for its book.
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from contextlib import closing
from decimal import Context, Decimal, Inexact, InvalidOperation, Overflow, localcontext
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING

from krellbot.api.jobs import (
    _RECEIPT_RUN_INPUT_KEYS,
    JOB_KIND_RESEARCH_BACKTEST,
    JOB_STATE_SUCCEEDED,
    JOB_STATES_TERMINAL,
    compute_run_id,
    receipt_canonical_sha256,
)
from krellbot.application.capture import INTERVAL_MS
from krellbot.application.comparison_history import _costs, _fills
from krellbot.application.observation_store import _ARCHIVE, ObservationStore
from krellbot.application.spot_capture import _metadata
from krellbot.application.spot_depth import WINDOW, recorded_book
from krellbot.application.spot_variants import _digest
from krellbot.data.spot_books import supported
from krellbot.domain.spot_fill_models import declaration
from krellbot.execution.spot_depth import _positive, walk

if TYPE_CHECKING:
    from krellbot.api.jobs import JobManager

SCHEMA_VERSION = "1"
STATUS_COMPARED = "compared"
STATUS_UNKNOWN = "unknown"

# Why a bar's fill cannot be compared: the route's 409 ``reason``.
NOT_A_BACKTEST = "not_a_backtest"
NOT_FINISHED = "not_finished"
NOT_SUCCEEDED = "not_succeeded"
RUN_UNVERIFIED = "run_unverified"
HOLDOUT = "holdout"
MARKET_UNSUPPORTED = "market_unsupported"
NO_BAR = "no_bar"
REPEATED_TIME = "repeated_time"
FILLS_UNVERIFIED = "fills_unverified"
NO_FILL = "no_fill"

# Why a compared fill's outcome is unknown: a 200 answer's ``reason``.
STOP_TIMING = "stop_timing"
ORDER_OUT_OF_RANGE = "order_out_of_range"
FEE_OUT_OF_RANGE = "fee_out_of_range"
NOT_RECORDED = "not_recorded"
STALE = "stale"
GAP = "gap"
INVALID_BOOK = "invalid_book"
READ_FAILED = "read_failed"
# The route's 409 ``reason`` when the records could not be read at all.
UNREADABLE = "unreadable"

# Recordings checked on each side of the book: as many as a depth simulation can choose from.
_CHECKED = WINDOW
# A recorded book takes about 5 KB; a sample far larger is damaged and is never parsed.
_SAMPLE_MAX_CHARS = 256 * 1024
# Each remaining level has at most 30 digits, so 72 hold their sum exactly; a rounded sum raises instead.
_EXACT = Context(prec=72, traps=[InvalidOperation, Inexact, Overflow])
_ROWS = "SELECT sequence, observed_ms, length(sample) AS size FROM observation_v1 WHERE provider=? AND market_id=?"


def _verified(receipt: object, run: object) -> dict | None:
    """The run's inputs when its id recomputes from them and the stored receipt is the one it names and states them."""
    if type(receipt) is not dict or type(run) is not dict:
        return None
    try:
        inputs = run["inputs"]
        bound = (
            compute_run_id(**inputs) == run["run_id"]
            and receipt_canonical_sha256(receipt) == run["receipt_canonical_sha256"]
            # As the revision comparison checks it: an older receipt may not state every input.
            and all(receipt[name] == inputs[name] for name in _RECEIPT_RUN_INPUT_KEYS if name in receipt)
        )
    except (TypeError, ValueError, KeyError, RecursionError, ArithmeticError):
        return None
    return inputs if bound else None


def _held(run: dict, inputs: dict, bar_ts: int) -> bool | None:
    """Whether the bar is one this reading never shows; ``None`` when the record cannot say.

    A confirmation run is never compared, as it is never exported or compared with other revisions, and a
    bar inside the run's own declared holdout never is, as the paper comparison never shows one.
    """
    request = run.get("request")
    low, high = inputs["holdout_from_ms"], inputs["holdout_to_ms"]
    if not isinstance(request, dict) or (low is None) != (high is None):
        # Every run record echoes its request, and the runner refuses half a holdout.
        return None
    if "holdout_reveal" in run or request.get("confirmation") is True:
        return True
    return low is not None and low <= bar_ts <= high


def _rows_at(trace: object, bar_ts: int) -> int | None:
    """How many trace rows the bar's time names; ``None`` for a trace that is not a list."""
    if type(trace) is not list:
        return None
    return sum(
        1 for row in trace if isinstance(row, dict) and type(row.get("bar_ts")) is int and row["bar_ts"] == bar_ts
    )


def _book_at(home: Path, provider: str, market_id: str, at_ms: int) -> tuple[dict | None, dict | None, str | None]:
    """The book in force at ``at_ms``: ``(where, book, None)``, else ``(where or None, None, reason)``.

    ``where`` is the chosen row's sequence, time and age at ``at_ms``. All reads share one read transaction.
    """
    try:
        info = os.lstat(home / _ARCHIVE)
    except FileNotFoundError:
        return None, None, NOT_RECORDED
    except (OSError, ValueError):
        return None, None, READ_FAILED
    if not stat.S_ISREG(info.st_mode):
        # Never opened: a pipe would block the read, and a link or folder is no archive this workstation keeps.
        return None, None, READ_FAILED
    key = (provider, market_id)
    try:
        store = ObservationStore(home, read_only=True)
        with closing(store._connect()) as conn:
            conn.execute("BEGIN")
            # Times are unique in a series, so these reads follow its time index; the sequence only breaks ties
            # in an archive kept without that rule.
            before = conn.execute(
                _ROWS + " AND observed_ms<=? ORDER BY observed_ms DESC, sequence DESC LIMIT 2", (*key, at_ms)
            ).fetchall()
            if not before:
                return None, None, NOT_RECORDED
            after = conn.execute(
                _ROWS + " AND observed_ms>? ORDER BY observed_ms, sequence LIMIT 1", (*key, at_ms)
            ).fetchall()
            chosen = before[0]
            sequence = chosen["sequence"]
            if type(sequence) is not int or type(chosen["observed_ms"]) is not int:
                return None, None, INVALID_BOOK
            window = conn.execute(
                _ROWS + " AND sequence BETWEEN ? AND ? ORDER BY sequence",
                (*key, sequence - _CHECKED, sequence + _CHECKED),
            ).fetchall()
            if not all(
                type(r["sequence"]) is int and type(r["observed_ms"]) is int for r in (*before, *after, *window)
            ):
                return None, None, INVALID_BOOK
            earlier = before[1]["sequence"] if len(before) > 1 else None
            later = after[0]["sequence"] if after else None
            if (
                # The recordings on each side of the book follow one another in time, and no two share a time ...
                any(b["observed_ms"] <= a["observed_ms"] for a, b in pairwise(window))
                # ... and the rows stamped just before it and just after the open are its neighbours in sequence.
                or earlier != (sequence - 1 if sequence > 1 else None)
                or later != (sequence + 1 if window[-1]["sequence"] > sequence else None)
            ):
                return None, None, GAP
            where = {
                "sequence": sequence,
                "observed_ms": chosen["observed_ms"],
                "age_ms": at_ms - chosen["observed_ms"],
            }
            # A row with no sample (its length is NULL) is never named as a book: at any age it is a gap, below.
            if where["age_ms"] > INTERVAL_MS and chosen["size"] is not None:
                return where, None, STALE
            if chosen["size"] is not None and chosen["size"] > _SAMPLE_MAX_CHARS:
                return where, None, INVALID_BOOK
            full = conn.execute(
                "SELECT * FROM observation_v1 WHERE provider=? AND market_id=? AND sequence=?", (*key, sequence)
            ).fetchone()
    except (OSError, ValueError, ArithmeticError, LookupError, sqlite3.Error):
        # A sequence too large for SQLite, too, is damage this check refuses rather than reads past.
        return None, None, READ_FAILED
    try:
        row = {**full, "sample": None if full["sample"] is None else json.loads(full["sample"])}
        if row["sample"] is None:
            # A failed or invalid read at the open: an older book never stands in for it.
            _metadata(row)
            return None, None, GAP
        return where, recorded_book(row), None
    except (ValueError, KeyError, TypeError, RecursionError):
        return where, None, INVALID_BOOK


def compare(home: Path, jobs: JobManager, job_id: str, bar_ts: int) -> tuple[dict | None, str | None]:
    """``(report, None)`` for a bar whose opening fill can be compared, else ``(None, reason)``.

    ``job_id`` names a known job. Reads in this thread and blocks on the disk: the API runs it in a worker.
    """
    snap = jobs.get(job_id)
    if snap is None or snap.kind != JOB_KIND_RESEARCH_BACKTEST:
        return None, NOT_A_BACKTEST
    if snap.state not in JOB_STATES_TERMINAL:
        return None, NOT_FINISHED
    if snap.state != JOB_STATE_SUCCEEDED:
        return None, NOT_SUCCEEDED
    stored = jobs.window_evidence(job_id)
    result, run = (stored[0], stored[1]) if stored is not None else (None, None)
    inputs = _verified(result.get("legacy_receipt") if type(result) is dict else None, run)
    if inputs is None:
        return None, RUN_UNVERIFIED
    held = _held(run, inputs, bar_ts)
    if held is None:
        return None, RUN_UNVERIFIED
    if held:
        return None, HOLDOUT
    venue, pair = inputs["venue"], inputs["pair"]
    if not supported(venue, pair):
        return None, MARKET_UNSUPPORTED
    rows = _rows_at(result.get("trace"), bar_ts)
    if rows is None:
        return None, RUN_UNVERIFIED
    if rows != 1:
        return None, NO_BAR if rows == 0 else REPEATED_TIME
    fills, costs = jobs.depth_side_cars(job_id)
    read = _fills(fills, frozenset((bar_ts,)))
    counted = _costs(costs, run["receipt_canonical_sha256"])[1]
    if read is None or fills.get("job_id") != job_id or read[1] != counted:
        # Main's rule for a complete fills record (comparison_history): it names the job and holds
        # every leg the costs record counted for this receipt.
        return None, FILLS_UNVERIFIED
    legs = read[0].get(bar_ts)
    if not legs:
        return None, NO_FILL
    leg, fee_bps = legs[0], inputs["fee_bps"]
    report = {
        "schema_version": SCHEMA_VERSION,
        "job_id": job_id,
        "bar_ts": bar_ts,
        "venue": venue,
        "pair": pair,
        "run_id": run["run_id"],
        "receipt_canonical_sha256": run["receipt_canonical_sha256"],
        "fee_bps": fee_bps,
        "order": {"side": leg["side"], "quantity": leg["qty"], "price": leg["price"]},
        # A stop later on the bar is never compared, and its quantity stays the backtest's.
        "stop_excluded": any(later["is_stop"] for later in legs[1:]),
        "fill_model": {**declaration("depth_constrained", None), "size": "observed_depth_only"},
        "status": STATUS_UNKNOWN,
        "reason": None,
        "book": None,
        "fill": None,
        "unused": None,
    }
    if leg["is_stop"]:
        return {**report, "reason": STOP_TIMING}, None
    quantity = Decimal(leg["qty"])
    # Sizes and fee rates the depth walk takes; anything else would be refused there.
    if not _positive(quantity):
        return {**report, "reason": ORDER_OUT_OF_RANGE}, None
    if not 0 <= fee_bps <= 10_000:
        return {**report, "reason": FEE_OUT_OF_RANGE}, None
    where, book, why = _book_at(home, f"spot-{venue}", pair, bar_ts)
    if book is None:
        return {**report, "reason": why, "book": where if why == STALE else None}, None
    taken = "asks" if leg["side"] == "buy" else "bids"
    try:
        fill = walk(book, side=leg["side"], quantity=quantity, limit=None, fee_bps=fee_bps)
        with localcontext(_EXACT):
            unused = sum((Decimal(size) for _price, size in fill["remaining_depth"][taken]), Decimal(0))
    except (ValueError, ArithmeticError):
        # The order and fee are within the walk's range, so its levels are what it refused.
        return {**report, "reason": INVALID_BOOK}, None
    shown = ("status", "requested", "filled", "remaining", "unfilled_because", "fee", "notional", "legs")
    return {
        **report,
        "status": STATUS_COMPARED,
        "book": {**where, "truncated": book["truncated"], "book_sha256": _digest(book)},
        "fill": {name: fill[name] for name in shown},
        "unused": format(unused, "f"),
    }, None
