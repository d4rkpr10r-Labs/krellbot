"""Whether a research run is development or a recorded confirmation (F20).

Every run record (M29.1) has a label, derived whenever it is read from the
record and, for a failed job, the error code its job file stores beside it
(``run_label``). It is never written into the record, so the record's bytes,
its key set and its ``run_id`` stay exactly as they were, and a record
written before labels existed reads the same label a new one does. The label
never enters ``run_id``, which hashes the run's inputs only.

  * ``confirmation — holdout revealed N times`` (``1 time`` for N = 1):
    M29.6 recorded this run as a reveal (``holdout_reveal.recorded: true``)
    with an integer ``count`` of at least 1, whatever its request echoes, so
    a reveal on record is never hidden. N is that count: how many times the
    locked holdout had been revealed when this run revealed it, this reveal
    included. The record's state does not matter either: a reveal on record
    counts even when the job then failed (another process pinned the window
    first).
  * A run that asked for confirmation (``request.confirmation`` is the
    literal ``true``) and has no reveal on record is not labelled a
    confirmation. A failed one reads ``confirmation refused — no reveal
    recorded`` when its job was refused (any error code but those in
    ``FAILURE_CODES``) and ``confirmation failed — no reveal recorded``
    otherwise: the runner raised, the reveal could not be saved, or no code
    is known. A cancelled one reads ``confirmation cancelled — no reveal
    recorded``, and any other state ``confirmation not recorded — no reveal
    recorded``.
  * Every other run is ``development``. A batch member is always one, since
    a batch refuses ``confirmation`` (M29.5).

A job a restart interrupted keeps no request (requests are never persisted),
so its record names no confirmation and it reads development. If the process
stopped after a confirmation run's reveal reached the holdout lock store and
before its job file was saved, the lock store still holds that reveal under
the job's id: the holdout-locks route
(``GET /api/v1/research/holdout-locks/{strategy_id}``) is the source for
reveals, and this label only reads what the run record kept.

Plain words only, with no path and no exception text.
"""

from __future__ import annotations

from typing import Any

LABEL_DEVELOPMENT = "development"
LABEL_CONFIRMATION_REFUSED = "confirmation refused — no reveal recorded"
LABEL_CONFIRMATION_FAILED = "confirmation failed — no reveal recorded"
LABEL_CONFIRMATION_CANCELLED = "confirmation cancelled — no reveal recorded"
LABEL_CONFIRMATION_NOT_RECORDED = "confirmation not recorded — no reveal recorded"

_STATE_FAILED = "failed"
_STATE_CANCELLED = "cancelled"

# A failed job's error codes that are not a refusal of the request: the runner
# raised (``job_failed``), returned no result (``missing_result_ref``), or the
# holdout lock or reveal could not be saved (``holdout_lock_not_saved``). Every
# other code names a refusal (``api.jobs`` and ``research.holdout_locks``).
FAILURE_CODES = frozenset({"job_failed", "missing_result_ref", "holdout_lock_not_saved"})


def confirmation_label(count: int) -> str:
    """The label of a confirmation run recorded as the holdout's ``count``-th reveal."""
    return f"confirmation — holdout revealed {count} time{'' if count == 1 else 's'}"


def recorded_reveal_count(record: Any) -> int | None:
    """The reveal count M29.6 recorded for this run, or ``None`` when it recorded no reveal.

    Read from ``holdout_reveal`` alone, whatever the request echoes: a reveal
    on record is never hidden.
    """
    if not isinstance(record, dict):
        return None
    reveal = record.get("holdout_reveal")
    if not isinstance(reveal, dict) or reveal.get("recorded") is not True:
        return None
    count = reveal.get("count")
    # ``bool`` is an ``int`` subclass and never a count.
    if type(count) is not int or count < 1:
        return None
    return count


def run_label(record: Any, *, error_code: Any = None) -> str | None:
    """A run record's label (see the module docstring); ``None`` when ``record`` is no record.

    ``error_code`` is the failed job's error code, stored in its job file
    beside the record (``job.error.code``); it only tells a refused
    confirmation from a failed one. ``None`` reads as failed.
    """
    if not isinstance(record, dict):
        return None
    count = recorded_reveal_count(record)
    if count is not None:
        return confirmation_label(count)
    request = record.get("request")
    if not isinstance(request, dict) or request.get("confirmation") is not True:
        return LABEL_DEVELOPMENT
    state = record.get("state")
    if state == _STATE_FAILED:
        refused = isinstance(error_code, str) and bool(error_code) and error_code not in FAILURE_CODES
        return LABEL_CONFIRMATION_REFUSED if refused else LABEL_CONFIRMATION_FAILED
    if state == _STATE_CANCELLED:
        return LABEL_CONFIRMATION_CANCELLED
    return LABEL_CONFIRMATION_NOT_RECORDED


def batch_member_labels(document: Any) -> list[dict] | None:
    """``[{"index", "label"}]`` for a batch file's members, in order; ``None`` when it lists none.

    A member that never ran has no run record and so no label (``None``).
    A refused member's ``code`` is its error code.
    """
    members = document.get("members") if isinstance(document, dict) else None
    if not isinstance(members, list):
        return None
    return [
        {
            "index": index,
            "label": run_label(member.get("run"), error_code=member.get("code")) if isinstance(member, dict) else None,
        }
        for index, member in enumerate(members)
    ]
