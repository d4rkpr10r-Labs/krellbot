"""Batch research over fixed dates (F21).

A ``research.batch`` request runs one pack or revision over 1 to
``MAX_BATCH_MEMBERS`` members, one after another. Each member is
``{dataset_csv | dataset_id, from_ms, to_ms, venue, pair, timeframe}``: one
fixed window on one market, on a venue in the research whitelist
(``BATCH_VENUES``). What every member shares (the pack or revision, starting
cash, fee, slippage, the gap override and the holdout) is the batch's own,
named once at the top of the request (``BATCH_SHARED_KEYS``).

This module owns the batch's shape and its order; the job layer
(``krellbot.api.jobs``) owns the job, its file and its route:

  * ``batch_request_refusal`` refuses a malformed batch before any job
    exists: no strategy or two (a batch names one ``pack_path`` or one
    ``revision_id``), no members or more than eight, a missing or unknown
    member field, a window bound outside 0 to 2**53 - 1 milliseconds (what
    the screen can show exactly), a window that starts after it ends, a
    venue outside the whitelist, a dataset, window, market or window pin
    named at the top instead of in each member, or ``confirmation: true``
    (a confirmation run reveals a locked holdout once, as a single run of
    its own, M29.6). Its words are fixed text that never echoes the
    request.
  * ``run_batch`` runs the members in order through the caller's
    ``run_member``. The research job runner runs each one through
    ``ResearchService`` as it runs a single research.backtest, with a fresh
    request and identity, so no member ever sees another's inputs. It
    checks ``stop_requested`` before every member and reports the members
    done after each one, never the last (the job layer finishes progress
    when it stores the batch). A stop leaves every member not yet reached
    ``not_run``; members already done stay recorded. A member whose run
    ended after the cancel is recorded ``refused`` with code ``cancelled``:
    like a single cancelled job it keeps no result and writes no holdout
    lock, and the batch stops there.
  * Each member meets the holdout lock as a single run does (M29.6): the
    research service refuses a member that breaks it (``holdout_overlap``,
    ``holdout_lock_changed``), and a member that scores with holdout bounds
    locks its own key, written by the job layer as the worker writes a
    single job's.
  * Every member is recorded, none dropped: ``ok`` with its receipt,
    ``refused`` with its refusal code, or ``not_run``. A member that ran
    carries its run record (M29.1) and, when its run resolved its window,
    that window's coverage (M29.2). A member's ``message`` is fixed text
    chosen by its code (``member_message``), never a service or exception
    message, so no path or exception text reaches the batch.

A batch names no dataset path: a member echoes its ``dataset_id``, or null
when it named a CSV path, and its run record names the bytes it read
(``data_manifest_sha256``). Every figure is a backtest, never market
performance: the batch says so in ``basis`` and ``labels``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

BATCH_SCHEMA_VERSION = "1"

# At most this many members run in one batch job.
MAX_BATCH_MEMBERS = 8
# The research venue whitelist a member's venue must be in.
BATCH_VENUES: tuple[str, ...] = ("kraken", "coinbase")
# A batch job's progress counts the members done.
BATCH_PROGRESS_UNIT = "member"
# A member's window bounds, in milliseconds: what the workstation screen can show exactly.
MAX_WINDOW_MS = 2**53 - 1

CODE_INVALID_BATCH = "invalid_batch"
# A member whose run raised: recorded with this code and never the exception's text.
CODE_MEMBER_FAILED = "job_failed"
# A member whose run ended after the batch was cancelled: its result is not kept.
CODE_MEMBER_CANCELLED = "cancelled"

MEMBER_OK = "ok"
MEMBER_REFUSED = "refused"
MEMBER_NOT_RUN = "not_run"

# Every figure in a batch is a backtest; the label is the agent tools' own word.
BATCH_BASIS = "backtest"
BATCH_LABELS: tuple[str, ...] = ("simulated",)

MEMBER_DATASET_KEYS: tuple[str, ...] = ("dataset_csv", "dataset_id")
MEMBER_WINDOW_KEYS: tuple[str, ...] = ("from_ms", "to_ms")
MEMBER_MARKET_KEYS: tuple[str, ...] = ("venue", "pair", "timeframe")
MEMBER_KEYS: frozenset[str] = frozenset(MEMBER_DATASET_KEYS + MEMBER_WINDOW_KEYS + MEMBER_MARKET_KEYS)

# What every member of a batch runs with, read from the top of the request.
BATCH_SHARED_KEYS: tuple[str, ...] = (
    "pack_path",
    "revision_id",
    "nodes",
    "starting_cash",
    "fee_bps",
    "slippage_bps",
    "slippage_mult",
    "allow_gaps",
    "holdout_from_ms",
    "holdout_to_ms",
)
# The batch's one strategy: exactly one of these, as non-empty text.
BATCH_STRATEGY_KEYS: tuple[str, ...] = ("pack_path", "revision_id")

MEMBERS_COUNT_MESSAGE = f"A batch needs a members list of 1 to {MAX_BATCH_MEMBERS} windows."
STRATEGY_MESSAGE = "A batch runs one strategy: give a pack_path or a revision_id, not both."
TOP_LEVEL_MEMBER_FIELD_MESSAGE = "A batch names its dataset, window and market in each member, not at the top."
BATCH_PIN_MESSAGE = "A batch cannot pin a window: each member has its own window."
CONFIRMATION_MESSAGE = (
    "A batch cannot be a confirmation run. Score a locked holdout in a single run from Research, "
    "which records it as a reveal."
)

# A refused member's words, by its code. Fixed text only: never the service's
# message, which can name a file path, nor an exception's.
_MEMBER_MESSAGES: dict[str, str] = {
    "missing_pack": "The strategy's pack file was not found.",
    "invalid_pack": "The strategy's pack did not pass validation.",
    "legacy_pack_not_runnable": "Legacy packs cannot run in research.",
    "pack_has_no_market": "The strategy has no market for this member's venue and pair.",
    "pack_has_several_markets": "The strategy trades on several markets; name one.",
    "not_found": "The strategy revision was not found.",
    "revision_changed": (
        "The saved revision's file has changed since it was saved. Move <revision SHA-256>.json out of the drafts "
        "folder in the Krellbot home (keep it if you want to look at it), then save it again as a new draft and run "
        "that."
    ),
    "unknown_venue": "This venue is not a research venue.",
    "unsupported_timeframe": "This timeframe is not supported.",
    "invalid_dataset": "The dataset could not be found or read.",
    "no_dataset_and_no_fetch": "This member names no dataset.",
    "empty_dataset": "No candles fall inside this window.",
    "gapped_data": "The data for this window has gaps.",
    "invalid_holdout": "The holdout bounds must be two whole numbers, the start on or before the end.",
    "holdout_overlap": "This window overlaps the holdout.",
    # The holdout lock's codes (``research.holdout_locks``, M29.6), without its file's name.
    "holdout_lock_changed": "The holdout for this market is locked to other dates. Leave it blank or send the locked one.",
    "holdout_locks_unreadable": "Krellbot cannot read the holdout lock file, so it refuses research runs until it is restored.",
    "holdout_lock_not_saved": "Krellbot could not save this member's holdout lock, so it kept no result for it.",
    "future_data": "The strategy read a bar after the one it decided on.",
    "invalid_nodes": "The strategy's nodes are not a list.",
    "numeric_out_of_range": "The backtest left the supported numeric range.",
    "invalid_starting_cash": "Starting cash must be a number greater than zero.",
    CODE_MEMBER_FAILED: "This member failed to run.",
    CODE_MEMBER_CANCELLED: "The batch was cancelled before this member's result was kept.",
}
_MEMBER_REFUSED_MESSAGE = "This member was refused."


def member_message(code: str | None) -> str:
    """The fixed words for a refused member's ``code``."""

    return _MEMBER_MESSAGES.get(code or "", _MEMBER_REFUSED_MESSAGE)


def _refusal(message: str) -> dict:
    return {"code": CODE_INVALID_BATCH, "message": message}


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and value != ""


def _member_refusal(number: int, member: Any) -> dict | None:
    """Why member ``number`` (1-based) is malformed, or ``None``; fixed words, never the request's."""

    if not isinstance(member, dict):
        return _refusal(f"Member {number} must be an object with its dataset, window and market.")
    if any(key not in MEMBER_KEYS for key in member):
        return _refusal(f"Member {number} has a field a batch member does not take.")
    datasets = [key for key in MEMBER_DATASET_KEYS if member.get(key) is not None]
    if not datasets:
        return _refusal(f"Member {number} is missing its dataset: dataset_csv or dataset_id.")
    if len(datasets) > 1:
        return _refusal(f"Member {number} names both dataset_csv and dataset_id; give one.")
    for key in datasets:
        if not _is_text(member[key]):
            return _refusal(f"Member {number} {key} must be a non-empty string.")
    for key in MEMBER_WINDOW_KEYS + MEMBER_MARKET_KEYS:
        if member.get(key) is None:
            return _refusal(f"Member {number} is missing {key}.")
    for key in MEMBER_WINDOW_KEYS:
        if type(member[key]) is not int:
            return _refusal(f"Member {number} {key} must be a whole number of milliseconds.")
        if not 0 <= member[key] <= MAX_WINDOW_MS:
            return _refusal(f"Member {number} {key} must be from 0 to {MAX_WINDOW_MS} milliseconds.")
    if member["from_ms"] > member["to_ms"]:
        return _refusal(f"Member {number} starts after it ends: from_ms is later than to_ms.")
    if member["venue"] not in BATCH_VENUES:
        return _refusal(f"Member {number} venue must be {' or '.join(BATCH_VENUES)}.")
    for key in ("pair", "timeframe"):
        if not _is_text(member[key]):
            return _refusal(f"Member {number} {key} must be a non-empty string.")
    return None


def batch_request_refusal(payload: Any) -> dict | None:
    """Why ``payload`` is not a batch that can run, as ``{"code", "message"}``, or ``None``.

    The API calls this before a job exists and answers 400 with it. The
    message is fixed text with at most a member number and a field name in
    it, never a value from the request.
    """

    if not isinstance(payload, dict):
        return _refusal(MEMBERS_COUNT_MESSAGE)
    if any(payload.get(key) is not None for key in MEMBER_KEYS):
        return _refusal(TOP_LEVEL_MEMBER_FIELD_MESSAGE)
    if payload.get("pin_id") is not None:
        return _refusal(BATCH_PIN_MESSAGE)
    if payload.get("confirmation") is True:
        return _refusal(CONFIRMATION_MESSAGE)
    if sum(_is_text(payload.get(key)) for key in BATCH_STRATEGY_KEYS) != 1:
        return _refusal(STRATEGY_MESSAGE)
    members = payload.get("members")
    if not isinstance(members, list) or not 1 <= len(members) <= MAX_BATCH_MEMBERS:
        return _refusal(MEMBERS_COUNT_MESSAGE)
    for number, member in enumerate(members, start=1):
        refusal = _member_refusal(number, member)
        if refusal is not None:
            return refusal
    return None


def batch_members(payload: Any) -> list[dict] | None:
    """The members of a well-formed batch request, each with only its own fields; ``None`` otherwise."""

    if batch_request_refusal(payload) is not None:
        return None
    return [
        {key: member[key] for key in sorted(MEMBER_KEYS) if member.get(key) is not None}
        for member in payload["members"]
    ]


def member_request(payload: dict, member: dict) -> dict:
    """The research request one member runs: the batch's shared fields and the member's own.

    A new dict for every member, so no member's request carries another's
    dataset, window or market.
    """

    request = {key: payload[key] for key in BATCH_SHARED_KEYS if key in payload}
    request.update(member)
    return request


def _member_entry(index: int, member: dict) -> dict:
    """A member as the batch lists it before it runs: its window and market, no path."""

    dataset_id = member.get("dataset_id")
    return {
        "index": index,
        "dataset_id": dataset_id if isinstance(dataset_id, str) else None,
        "venue": member["venue"],
        "pair": member["pair"],
        "timeframe": member["timeframe"],
        "from_ms": member["from_ms"],
        "to_ms": member["to_ms"],
        "status": MEMBER_NOT_RUN,
        "code": None,
        "message": None,
        "receipt": None,
        "run": None,
        "coverage": None,
    }


def new_batch_document(job_id: str, members: list[dict]) -> dict:
    """The batch file for ``members`` before any of them has run: every member ``not_run``."""

    return {
        "schema_version": BATCH_SCHEMA_VERSION,
        "job_id": job_id,
        "basis": BATCH_BASIS,
        "labels": list(BATCH_LABELS),
        "member_count": len(members),
        "members": [_member_entry(index, member) for index, member in enumerate(members)],
    }


@dataclass(frozen=True)
class MemberOutcome:
    """What one member's run left: its receipt when it was scored, else its refusal code.

    ``run`` is the member's run record and ``coverage`` its window's coverage
    manifest, each ``None`` when the run never resolved it.
    """

    ok: bool
    code: str | None = None
    receipt: dict | None = None
    run: dict | None = None
    coverage: dict | None = None


def _recorded_member(index: int, member: dict, outcome: MemberOutcome) -> dict:
    entry = _member_entry(index, member)
    scored = outcome.ok and isinstance(outcome.receipt, dict)
    code = None if scored else (outcome.code if _is_text(outcome.code) else CODE_MEMBER_FAILED)
    entry.update(
        {
            "status": MEMBER_OK if scored else MEMBER_REFUSED,
            "code": code,
            "message": None if scored else member_message(code),
            "receipt": outcome.receipt if scored else None,
            "run": outcome.run if isinstance(outcome.run, dict) else None,
            "coverage": outcome.coverage if isinstance(outcome.coverage, dict) else None,
        }
    )
    return entry


@dataclass(frozen=True)
class BatchRun:
    """A batch's document as the run left it, and whether a stop cut it short."""

    document: dict
    stopped: bool


def run_batch(
    payload: dict,
    *,
    job_id: str,
    run_member: Callable[[dict], MemberOutcome],
    stop_requested: Callable[[], bool] | None = None,
    report: Callable[[int, int], Any] | None = None,
    on_member: Callable[[dict, int], Any] | None = None,
) -> BatchRun:
    """Run a batch's members in order and record every one.

    ``run_member`` runs one member's request (see ``member_request``) and
    returns its ``MemberOutcome``; one that raises is recorded as refused
    with ``CODE_MEMBER_FAILED``. ``stop_requested`` is checked before every
    member: once it is true no further member starts, and the members not
    reached stay ``not_run``. A member ``run_member`` reports as
    ``CODE_MEMBER_CANCELLED`` (its run ended after the cancel) is recorded,
    and the batch stops there too. ``report(done, total)`` is called before the
    first member and after each member but the last; finishing progress is
    the caller's, when it stores the batch. ``on_member(document, index)``
    is called once member ``index`` is recorded, with the whole document.

    Raises ``ValueError`` for a request ``batch_request_refusal`` refuses.
    """

    members = batch_members(payload)
    if members is None:
        raise ValueError("not a well-formed batch request")
    document = new_batch_document(job_id, members)
    total = len(members)
    if report is not None:
        report(0, total)
    for index, member in enumerate(members):
        if stop_requested is not None and stop_requested():
            return BatchRun(document=document, stopped=True)
        try:
            outcome = run_member(member_request(payload, member))
        except Exception:  # noqa: BLE001 — recorded with a closed code, never its text
            outcome = MemberOutcome(ok=False, code=CODE_MEMBER_FAILED)
        document["members"][index] = _recorded_member(index, member, outcome)
        if on_member is not None:
            on_member(document, index)
        if not outcome.ok and outcome.code == CODE_MEMBER_CANCELLED:
            # The cancel came while this member ran: it is on record, and no further member starts.
            return BatchRun(document=document, stopped=True)
        if report is not None and index + 1 < total:
            report(index + 1, total)
    return BatchRun(document=document, stopped=False)
