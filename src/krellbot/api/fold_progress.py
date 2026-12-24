"""Trial checkpoints for one fold of an expanded walk-forward (ADR 0710).

A fold of the opt-in ``expanded_v1`` profile can hold 256 trials. Rewriting
the whole ledger and folds document after each trial would write both files
hundreds of times. So after each trial the job writes one small progress file
instead: the block of at most ``WIDTH`` trials that the trial belongs to,
``progress-<fold>-<first index>.json``, with the repo's atomic write. A full
save at a fold boundary writes the ledger and the folds document whole. Then
the job deletes the progress files that save now holds.

``recover`` reads it back. It extends the last full save with the progress
files of the one fold in flight. A file is used whole or not at all. It must
pass every check first: its size, its format, its digest, its job, fold and
position, and each row against the trial the plan put there, the row the full
save already holds and the ledger record already kept. A file that fails is
ignored. Rows are used only as a gap-free run from the first trial, so the
fold reads as an uninterrupted run had recorded it at its last good trial. A
bad file never raises, never replaces a recorded trial and never adds one
twice.

Nothing here runs, scores, selects or reveals anything, and nothing resumes
a job.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from krellbot.application.research_walk_forward import EXPANDED_FOLDS, EXPANDED_TRIALS
from krellbot.paths import atomic_write

# The progress format. A file in any other format is ignored.
FORMAT = "krellbot.walk_forward_progress.v1"
# Trials per progress file.
WIDTH = 16
# A progress file's size cap, written and read. 16 rows of a run record each
# measure about 30 KB; a block too large to write falls back to a full save.
MAX_BYTES = 1024 * 1024

_TERMINAL = ("succeeded", "failed", "cancelled")
_NOT_RUN = "not_run"
# What the plan fixes for a trial before it runs; a recorded row must keep it.
_PLANNED = (
    "trial_id",
    "index",
    "parameters",
    "grid_position",
    "cost_scenario",
    "fee_bps",
    "slippage_bps",
    "pack_sha256",
    "config_sha256",
)


def progress_path(directory: Path, fold: int, offset: int) -> Path:
    """The progress file of fold ``fold``'s block starting at trial index ``offset``. Both are whole numbers."""

    if type(fold) is not int or type(offset) is not int or fold < 1 or offset < 0:
        raise ValueError("invalid progress position")
    return directory / f"progress-{fold}-{offset}.json"


def _canonical(value: Any) -> str:
    # Compared as text, so a NaN metric equals itself.
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _digest(block: dict) -> str:
    return hashlib.sha256(_canonical(block).encode("utf-8")).hexdigest()


def checkpoint(directory: Path, job_id: str, fold: int, ledger: dict, results: dict) -> Path:
    """Write the block of the trial just recorded, from the start of its block; the file written.

    Raises ``ValueError`` (or ``OSError`` from the write) when the block cannot
    be written whole. The caller then makes a full save instead.
    """

    last = ledger["records"][-1]["trial_id"]
    index = results["trials"][last]["index"]
    offset = index - index % WIDTH
    records = ledger["records"][-(index - offset + 1) :]
    rows = [results["trials"][record["trial_id"]] for record in records]
    if [row["index"] for row in rows] != list(range(offset, index + 1)):
        raise ValueError("the ledger's last records are not this block's trials")
    block = {
        "job_id": job_id,
        "fold": fold,
        "offset": offset,
        "records": records,
        "rows": rows,
        "coverage": results.get("coverage"),
    }
    encoded = json.dumps({"format": FORMAT, "sha256": _digest(block), "block": block}).encode("utf-8")
    if len(encoded) > MAX_BYTES:
        raise ValueError("progress block too large")
    path = progress_path(directory, fold, offset)
    atomic_write(path, encoded)
    return path


def discard(paths: Iterable[Path]) -> None:
    """Delete progress files a full save now holds. A file left behind is harmless: ``recover`` checks it."""

    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _read(path: Path) -> dict | None:
    """A progress file's block when it is within the cap, in this format and matches its digest."""

    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
    except OSError:
        return None
    if len(data) > MAX_BYTES:
        return None
    try:
        wrapper = json.loads(data)
    except (ValueError, RecursionError):
        return None
    if (
        not isinstance(wrapper, dict)
        or set(wrapper) != {"format", "sha256", "block"}
        or wrapper["format"] != FORMAT
        or not isinstance(wrapper["block"], dict)
    ):
        return None
    try:
        if wrapper["sha256"] != _digest(wrapper["block"]):
            return None
    except (TypeError, ValueError, RecursionError):
        return None
    return wrapper["block"]


def _checked(
    block: dict, *, job_id: str, fold: int, offset: int, slots: list[dict], kept: dict[str, Any]
) -> list[tuple[dict, dict]] | None:
    """The block's ``(row, record)`` pairs when every one belongs where it claims; ``None`` otherwise."""

    if set(block) != {"job_id", "fold", "offset", "records", "rows", "coverage"}:
        return None
    if block["job_id"] != job_id or block["fold"] != fold or block["offset"] != offset:
        return None
    rows, records = block["rows"], block["records"]
    if not isinstance(rows, list) or not isinstance(records, list) or not 1 <= len(rows) <= WIDTH:
        return None
    if len(rows) != len(records) or offset + len(rows) > len(slots):
        return None
    if block["coverage"] is not None and not isinstance(block["coverage"], dict):
        return None
    pairs = []
    for index, (row, record) in enumerate(zip(rows, records, strict=True), offset):
        slot = slots[index]
        if not isinstance(row, dict) or set(row) != set(slot):
            return None
        if any(_canonical(row[key]) != _canonical(slot[key]) for key in _PLANNED) or row["state"] not in _TERMINAL:
            return None
        if slot["state"] != _NOT_RUN and _canonical(row) != _canonical(slot):
            return None
        expected = {
            "experiment_id": job_id,
            "trial_id": row["trial_id"],
            "state": row["state"],
            "config_sha256": row["config_sha256"],
        }
        if record != expected or kept.get(row["trial_id"], record) != record:
            return None
        pairs.append((row, record))
    return pairs


def recover(directory: Path, ledger: dict, document: dict) -> None:
    """Extend the last full save (``ledger``, ``document``) in place with the fold in flight's progress files.

    The fold in flight is the first whose sweep is not complete and whose
    out-of-sample run has not run: every fold before it was fully saved, and
    none after it has started. A document this cannot read raises, as a
    malformed full save would. A progress file never does.
    """

    job_id = document["job_id"]
    for fold in document["folds"]:
        sweep = fold["sweep"]
        if sweep.get("complete") is True or fold["out_of_sample_result"]["status"] != _NOT_RUN:
            continue
        _extend(directory, ledger, job_id, fold)
        return


def _extend(directory: Path, ledger: dict, job_id: str, fold: dict) -> None:
    number, sweep = fold["fold"], fold["sweep"]
    trials, count = sweep["trials"], sweep["trial_count"]
    if type(number) is not int or not 1 <= number <= EXPANDED_FOLDS:
        return
    if type(count) is not int or not 1 <= count <= EXPANDED_TRIALS or not isinstance(trials, dict):
        return
    slots = sorted(trials.values(), key=lambda entry: entry["index"])
    if len(slots) != count or [slot["index"] for slot in slots] != list(range(count)):
        return
    # How many trials the full save already holds, from the first.
    frontier = next((index for index, slot in enumerate(slots) if slot["state"] == _NOT_RUN), count)
    kept = {record["trial_id"]: record for record in ledger["records"]}
    coverage = sweep.get("coverage")
    staged: list[tuple[dict, dict]] = []
    for offset in range(0, count, WIDTH):
        if offset > frontier:
            break
        block = _read(progress_path(directory, number, offset))
        pairs = None
        if block is not None:
            try:
                pairs = _checked(block, job_id=job_id, fold=number, offset=offset, slots=slots, kept=kept)
            except (TypeError, ValueError, KeyError, RecursionError):
                pairs = None
        # A file that adds no trial is not used. One that does was written after every trial before it, so it
        # carries the coverage already known, once any trial had one.
        if pairs is None or offset + len(pairs) <= frontier:
            continue
        if coverage is not None and _canonical(block["coverage"]) != _canonical(coverage):
            continue
        # Rows before the frontier match the full save (``_checked``); the rest are new.
        staged.extend(pairs[frontier - offset :])
        frontier = offset + len(pairs)
        coverage = block["coverage"]
    # Every staged row passed; only now is anything changed.
    for row, record in staged:
        trials[row["trial_id"]] = row
        if row["trial_id"] not in kept:
            ledger["records"].append(record)
    if staged:
        sweep["coverage"] = coverage
