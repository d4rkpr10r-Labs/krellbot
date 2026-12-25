"""A saved backtest's receipt with the exact window it scored, for export (ADR 0718).

The canonical receipt names its window by two UTC dates (``from``, ``to``),
so a run over part of a day cannot be repeated from it. Its bytes and their
digest are evidence that the run record and every check reading it bind, so
they never change. This module builds a separate document instead: the stored
receipt with ``export_schema``, ``from_ms`` and ``to_ms`` added, the opens of
the first and last bars the run scored, in UTC milliseconds.

The two times come only from the job's own stored evidence, and only when all
of it agrees. The run id recomputes from the record's inputs. The stored
receipt has the record's digest and states the record's inputs. The coverage
record names the receipt's market, data and bar count, and the decision
trace's first and last bars. The receipt's dates are those bars' UTC dates,
and the bars lie inside the window the request asked for. No request, clock
or other file supplies a time.

A confirmation run is never exported, nor a run whose bars its declared
holdout or a holdout lock now covers. The lock store is read, and refused
whole when it cannot be read. Nothing is written.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from krellbot.api.jobs import (
    _RECEIPT_RUN_INPUT_KEYS,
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

CODE_WINDOW_UNAVAILABLE = "export_window_unavailable"
CODE_WINDOW_HOLDOUT = "export_window_holdout"
WINDOW_UNAVAILABLE_MESSAGE = (
    "This result's exact window does not check out against its saved run record, so it is not exported. "
    "Export result still downloads the saved receipt."
)
WINDOW_HOLDOUT_MESSAGE = (
    "This run scored bars of a holdout, so its exact window is not exported. "
    "Export result still downloads the saved receipt."
)
CODE_INVALID_REQUEST = "invalid_request"
QUERY_REFUSED_MESSAGE = "This download takes no query parameters."
NO_RESULT_MESSAGE = "This job has no saved backtest result to export."
# The download route's refusals past its session gate: each code's status and
# fixed words. None names a path or a time.
REFUSALS: dict[str, tuple[int, str]] = {
    CODE_INVALID_REQUEST: (400, QUERY_REFUSED_MESSAGE),
    JOB_ERROR_RESULT_UNAVAILABLE: (404, NO_RESULT_MESSAGE),
    CODE_WINDOW_UNAVAILABLE: (409, WINDOW_UNAVAILABLE_MESSAGE),
    CODE_WINDOW_HOLDOUT: (409, WINDOW_HOLDOUT_MESSAGE),
    CODE_HOLDOUT_LOCKS_UNREADABLE: (409, HOLDOUT_LOCKS_UNREADABLE_MESSAGE),
}

# 9999-12-31T23:59:59.999Z: the last millisecond whose UTC date has four digits.
_LAST_MS = 253_402_300_799_999
_EPOCH = date(1970, 1, 1)
# What the coverage record and the receipt both state.
_COVERAGE_RECEIPT_KEYS = ("venue", "pair", "tf", "data_manifest_sha256")


def _utc_date(ms: int) -> str:
    """The UTC date of ``ms`` as a receipt writes it, without the platform's clock functions."""
    return (_EPOCH + timedelta(milliseconds=ms)).isoformat()


def _int(value: object) -> bool:
    return type(value) is int


def _overlaps(first: int, last: int, low: int, high: int) -> bool:
    """Whether the scored bars ``[first, last]`` share a time with the holdout ``[low, high]``."""
    try:
        assert_disjoint(first, last, low, high)
    except HoldoutOverlap:
        return True
    return False


def _is_confirmation(run: dict) -> bool:
    request = run.get("request")
    return "holdout_reveal" in run or (isinstance(request, dict) and request.get("confirmation") is True)


def _scored(receipt: object, trace: object, run: object, coverage: object) -> tuple[int, int] | None:
    """The first and last bar times the run scored, when every stored record agrees on them; else ``None``."""
    if type(receipt) is not dict or type(run) is not dict or type(coverage) is not dict:
        return None
    if type(trace) is not list or not trace or any(key in receipt for key in ADDED_KEYS):
        return None
    try:
        inputs = run["inputs"]
        bound = (
            compute_run_id(**inputs) == run["run_id"]
            and receipt_canonical_sha256(receipt) == run["receipt_canonical_sha256"]
            # The run inputs a receipt states itself must be the record's.
            and all(receipt[name] == inputs[name] for name in _RECEIPT_RUN_INPUT_KEYS)
            and all(coverage.get(name) == receipt[name] for name in _COVERAGE_RECEIPT_KEYS)
        )
        first, last = trace[0]["bar_ts"], trace[-1]["bar_ts"]
    except (TypeError, ValueError, KeyError, RecursionError, ArithmeticError):
        return None
    if not bound or not _int(first) or not _int(last) or not 0 <= first <= last <= _LAST_MS:
        return None
    # The coverage record was made from the same bars as the trace.
    if not all(_int(coverage.get(name)) for name in ("first_bar_ms", "last_bar_ms", "bar_count")):
        return None
    if (coverage["first_bar_ms"], coverage["last_bar_ms"], coverage["bar_count"]) != (first, last, len(trace)):
        return None
    if (receipt.get("from"), receipt.get("to")) != (_utc_date(first), _utc_date(last)):
        return None
    # The run id checked out, so every bound is an int or null, a bound the request did not send.
    lower, upper = inputs["from_ms"], inputs["to_ms"]
    if (lower is not None and first < lower) or (upper is not None and last > upper):
        return None
    return first, last


def exact_window(home: Path, result: object, run: object, coverage: object) -> tuple[bytes | None, str | None]:
    """``(body, None)``: the receipt with its exact window, as canonical bytes; else ``(None, code)``.

    ``result``, ``run`` and ``coverage`` are a succeeded research.backtest's
    stored result, run record and coverage record; they are only read.
    ``code`` is a key of ``REFUSALS``. The holdout lock store is read, so an
    ``async`` caller runs this off its event loop.
    """
    receipt = result.get("legacy_receipt") if type(result) is dict else None
    trace = result.get("trace") if type(result) is dict else None
    scored = _scored(receipt, trace, run, coverage)
    if scored is None:
        return None, CODE_WINDOW_UNAVAILABLE
    # ``_scored`` read both as dicts.
    first, last = scored
    inputs = run["inputs"]
    request = run.get("request")
    strategy_id = request.get("strategy_id") if isinstance(request, dict) else None
    declared = (inputs["holdout_from_ms"], inputs["holdout_to_ms"])
    if not isinstance(strategy_id, str) or not strategy_id or (declared[0] is None) != (declared[1] is None):
        # No strategy to look its locks up by, or half a holdout: no run that succeeded records either.
        return None, CODE_WINDOW_UNAVAILABLE
    if _is_confirmation(run) or (declared[0] is not None and _overlaps(first, last, *declared)):
        return None, CODE_WINDOW_HOLDOUT
    try:
        locks = read_holdout_locks(home)
    except (HoldoutLocksUnreadable, RecursionError):
        # A store that cannot be read refuses the export, as it refuses every run. JSON nested
        # too deeply to decode raises RecursionError rather than the store's own refusal.
        return None, CODE_HOLDOUT_LOCKS_UNREADABLE
    # A lock is keyed by the pack's own timeframe, which the run record does not state,
    # so a lock of this strategy and market on any timeframe counts.
    market = (strategy_id, inputs["venue"], inputs["pair"])
    for key, lock in locks.items():
        if (key.strategy_id, key.venue, key.pair) == market and _overlaps(
            first, last, lock.holdout_from_ms, lock.holdout_to_ms
        ):
            return None, CODE_WINDOW_HOLDOUT
    document = {**receipt, "export_schema": EXPORT_SCHEMA, "from_ms": first, "to_ms": last}
    return canonical_receipt_bytes(document), None
