"""Whether a research run is development or a recorded confirmation (F20).

Every run record (M29.1) has a label, derived from the record alone by
``run_label`` whenever it is read: it is never written into the record, so
the record's bytes, its key set and its ``run_id`` stay exactly as they were,
and a record written before labels existed reads the same label a new one
does. The label never enters ``run_id``, which hashes the run's inputs only.

  * ``confirmation — holdout revealed N times`` (``1 time`` for N = 1): the
    record echoes ``request.confirmation: true`` and M29.6 recorded this run
    as a reveal (``holdout_reveal.recorded: true``) with an integer ``count``
    of at least 1. N is that count: how many times the locked holdout had
    been revealed when this run revealed it, this reveal included. The
    record's state does not matter: a reveal on record counts even when the
    job then failed (another process pinned the window first).
  * A confirmation run with no reveal on record recorded none, so it is not
    labelled a confirmation: ``confirmation refused — no reveal recorded``
    when the job failed (refused or not saved), ``confirmation cancelled —
    no reveal recorded`` when it was cancelled, and ``confirmation not
    recorded — no reveal recorded`` for any other state.
  * Every other run is ``development``: no confirmation was asked for. A
    batch member is always one, since a batch refuses ``confirmation``
    (M29.5). A job a restart interrupted keeps no request (requests are never
    persisted), so its record names no confirmation and reads development;
    it recorded no reveal either way.

Plain words only, with no path and no exception text.
"""

from __future__ import annotations

from typing import Any

LABEL_DEVELOPMENT = "development"
LABEL_CONFIRMATION_REFUSED = "confirmation refused — no reveal recorded"
LABEL_CONFIRMATION_CANCELLED = "confirmation cancelled — no reveal recorded"
LABEL_CONFIRMATION_NOT_RECORDED = "confirmation not recorded — no reveal recorded"

_STATE_FAILED = "failed"
_STATE_CANCELLED = "cancelled"


def confirmation_label(count: int) -> str:
    """The label of a confirmation run recorded as the holdout's ``count``-th reveal."""
    return f"confirmation — holdout revealed {count} time{'' if count == 1 else 's'}"


def recorded_reveal_count(record: Any) -> int | None:
    """The reveal count M29.6 recorded for this run, or ``None`` when it recorded no reveal."""
    if not isinstance(record, dict):
        return None
    request = record.get("request")
    if not isinstance(request, dict) or request.get("confirmation") is not True:
        return None
    reveal = record.get("holdout_reveal")
    if not isinstance(reveal, dict) or reveal.get("recorded") is not True:
        return None
    count = reveal.get("count")
    # ``bool`` is an ``int`` subclass and never a count.
    if type(count) is not int or count < 1:
        return None
    return count


def run_label(record: Any) -> str | None:
    """A run record's label (see the module docstring); ``None`` when ``record`` is no record."""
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
        return LABEL_CONFIRMATION_REFUSED
    if state == _STATE_CANCELLED:
        return LABEL_CONFIRMATION_CANCELLED
    return LABEL_CONFIRMATION_NOT_RECORDED


def batch_member_labels(document: Any) -> list[dict] | None:
    """``[{"index", "label"}]`` for a batch file's members, in order; ``None`` when it lists none.

    A member that never ran has no run record and so no label (``None``).
    """
    members = document.get("members") if isinstance(document, dict) else None
    if not isinstance(members, list):
        return None
    return [
        {"index": index, "label": run_label(member.get("run")) if isinstance(member, dict) else None}
        for index, member in enumerate(members)
    ]
