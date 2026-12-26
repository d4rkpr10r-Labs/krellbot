"""A saved backtest's receipt with the exact window it scored, for export (ADR 0718).

The canonical receipt names its window by two UTC dates, and its bytes are
evidence the run record binds, so they never change. The export is a separate
document: the stored receipt with ``export_schema``, ``from_ms`` and ``to_ms``
added, the opens of the first and last bars the run scored. The two times come
only from the job's own stored records, and only when all of them agree (see
``_scored``). A run that scored holdout bars is never exported. The lock store
is read; nothing is written.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from krellbot.api.jobs import (
    _RECEIPT_RUN_INPUT_KEYS,
    JOB_ERROR_NOT_FOUND,
    JOB_ERROR_RESULT_UNAVAILABLE,
    canonical_receipt_bytes,
    compute_run_id,
    receipt_canonical_sha256,
)
from krellbot.research.holdout import HoldoutOverlap, assert_disjoint
from krellbot.research.holdout_locks import (
    CODE_HOLDOUT_LOCKS_UNREADABLE,
    HOLDOUT_LOCKS_UNREADABLE_MESSAGE,
    HoldoutLocksUnreadable,
    read_holdout_locks,
)

EXPORT_SCHEMA = "krellbot.research-window.v1"
# The keys the export adds to the receipt. A receipt that already has one is not exported.
ADDED_KEYS = ("export_schema", "from_ms", "to_ms")

CODE_INVALID_REQUEST = "invalid_request"
CODE_WINDOW_UNRECORDED = "export_window_unrecorded"
CODE_WINDOW_UNAVAILABLE = "export_window_unavailable"
CODE_WINDOW_HOLDOUT = "export_window_holdout"
_STILL = "Export result still downloads the saved receipt."
_RERUN = f"Run the backtest again to export it. {_STILL}"
# Each refusal the route makes once its session gate has passed: the code's
# status and fixed words, the same for every job. None names a time, and only
# the lock store's names a file, by its name alone.
REFUSALS: dict[str, tuple[int, str]] = {
    CODE_INVALID_REQUEST: (400, "This download takes no query parameters. Request it again without them."),
    JOB_ERROR_NOT_FOUND: (404, "Krellbot keeps no job with this ID. Reload the page and open the result again."),
    JOB_ERROR_RESULT_UNAVAILABLE: (
        404,
        "This job keeps no backtest result, so it has no exact window to export. Open a finished backtest instead.",
    ),
    CODE_WINDOW_UNRECORDED: (
        409,
        f"This result was saved before Krellbot kept the records that confirm an exact window. {_RERUN}",
    ),
    CODE_WINDOW_UNAVAILABLE: (
        409,
        f"This result's saved records do not agree, so its exact window cannot be confirmed. {_RERUN}",
    ),
    CODE_WINDOW_HOLDOUT: (409, f"This run scored bars of a holdout, so its exact window is not exported. {_STILL}"),
    CODE_HOLDOUT_LOCKS_UNREADABLE: (409, HOLDOUT_LOCKS_UNREADABLE_MESSAGE),
}

_EPOCH = date(1970, 1, 1)
# What the coverage record and the receipt both state.
_COVERAGE_RECEIPT_KEYS = ("venue", "pair", "tf", "data_manifest_sha256")


def _utc_date(ms: int) -> str:
    """The UTC date of ``ms`` as a receipt writes it, before 1970 too; OverflowError outside years 1 to 9999."""
    return (_EPOCH + timedelta(milliseconds=ms)).isoformat()


def _overlaps(first: int, last: int, low: int, high: int) -> bool:
    """Whether the scored bars ``[first, last]`` share a time with the holdout ``[low, high]``."""
    try:
        assert_disjoint(first, last, low, high)
    except HoldoutOverlap:
        return True
    return False


def _scored(receipt: object, trace: object, run: object, coverage: object) -> tuple[int, int] | None:
    """The first and last bar times the run scored, when every stored record agrees on them; else ``None``.

    No request, clock or other file supplies a time.
    """
    if type(receipt) is not dict or type(run) is not dict or type(coverage) is not dict:
        return None
    if type(trace) is not list or not trace or any(key in receipt for key in ADDED_KEYS):
        return None
    try:
        inputs = run["inputs"]
        first, last = trace[0]["bar_ts"], trace[-1]["bar_ts"]
        agree = (
            compute_run_id(**inputs) == run["run_id"]
            and receipt_canonical_sha256(receipt) == run["receipt_canonical_sha256"]
            # The run inputs a receipt states itself must be the record's.
            and all(receipt[name] == inputs[name] for name in _RECEIPT_RUN_INPUT_KEYS)
            and all(coverage.get(name) == receipt[name] for name in _COVERAGE_RECEIPT_KEYS)
            and type(first) is int
            and type(last) is int
            and first <= last
            # The coverage record was made from the same bars as the trace.
            and (coverage.get("first_bar_ms"), coverage.get("last_bar_ms"), coverage.get("bar_count"))
            == (first, last, len(trace))
            # No receipt can date a bar outside years 1 to 9999: the date overflows.
            and (receipt.get("from"), receipt.get("to")) == (_utc_date(first), _utc_date(last))
        )
    except (TypeError, ValueError, KeyError, RecursionError, ArithmeticError):
        return None
    if not agree:
        return None
    # The run id checked out, so every bound is an int or null, a bound the request did not send.
    lower, upper = inputs["from_ms"], inputs["to_ms"]
    if (lower is not None and first < lower) or (upper is not None and last > upper):
        return None
    return first, last


def exact_window(home: Path, result: object, run: object, coverage: object) -> tuple[bytes | None, str | None]:
    """``(body, None)``: the receipt with its exact window, as canonical bytes; else ``(None, code)``.

    The arguments are a succeeded research.backtest's stored records, ``None``
    for one the job never kept; they are only read. ``code`` is a key of
    ``REFUSALS``. It reads the lock store, so an ``async`` caller runs it off
    its event loop.
    """
    if run is None or coverage is None:
        # Results saved before the v0.9.9 release keep neither record.
        return None, CODE_WINDOW_UNRECORDED
    receipt = result.get("legacy_receipt") if type(result) is dict else None
    trace = result.get("trace") if type(result) is dict else None
    scored = _scored(receipt, trace, run, coverage)
    if scored is None:
        return None, CODE_WINDOW_UNAVAILABLE
    # ``_scored`` checked the run record and its inputs.
    first, last = scored
    inputs = run["inputs"]
    request = run.get("request")
    declared = (inputs["holdout_from_ms"], inputs["holdout_to_ms"])
    if not isinstance(request, dict) or (declared[0] is None) != (declared[1] is None):
        # Every run record echoes its request, and the runner refuses half a holdout.
        return None, CODE_WINDOW_UNAVAILABLE
    if "holdout_reveal" in run or request.get("confirmation") is True:
        return None, CODE_WINDOW_HOLDOUT
    if declared[0] is not None and _overlaps(first, last, *declared):
        return None, CODE_WINDOW_HOLDOUT
    try:
        locks = read_holdout_locks(home)
    except (HoldoutLocksUnreadable, RecursionError):
        # A store that cannot be read refuses the export, as it refuses every run. JSON nested
        # too deeply to decode raises RecursionError rather than the store's own refusal.
        return None, CODE_HOLDOUT_LOCKS_UNREADABLE
    # A lock is keyed by the pack's id and timeframe. The record never names the pack's timeframe,
    # and names no id when the run scored other pack bytes than the job layer read. So a lock on
    # this market counts on any timeframe, and for any strategy when the record names none.
    strategy_id = request.get("strategy_id")
    if not isinstance(strategy_id, str) or not strategy_id:
        strategy_id = None
    for key, lock in locks.items():
        if (
            (key.venue, key.pair) == (inputs["venue"], inputs["pair"])
            and strategy_id in (None, key.strategy_id)
            and _overlaps(first, last, lock.holdout_from_ms, lock.holdout_to_ms)
        ):
            return None, CODE_WINDOW_HOLDOUT
    document = {**receipt, "export_schema": EXPORT_SCHEMA, "from_ms": first, "to_ms": last}
    return canonical_receipt_bytes(document), None
