"""The strategy review log: the decisions an operator records about one paper strategy.

The operator reads what the comparison of a paper run shows
(``project_replay_compare``: the counts since the arm, and the linked research
run's stored backtest) and records keep, pause entries or retire, with a
reason. Each decision is one line in a private, append-only log under
``<home>/strategy-reviews/``: one file per armed venue, pair and pack revision,
the canonical pack digest recomputed from the armed pack file. A line holds
the time, the decision, the reason and what the comparison showed: the arm,
the replayed dataset, the linked run and its receipt digest, the backtest's
summary and window when one is stored, and the counts and window since the
arm. ``review_key`` is the digest of that evidence.

Recording a decision writes that line and nothing else. It never pauses,
retires, arms or changes a paper run, a pack, the journal or a research
record. Pause entries and retire point to the existing commands
(``paper.pause_entries``, ``paper.disarm``); the operator runs those apart.

Rules:

* The evidence is recomputed before a decision is written. A decision is
  refused unless the evidence still has the key the operator was shown, so a
  new tick, a new backtest or another arm in between asks for a fresh look.
* Lines are appended and fsynced one at a time under the ``strategy-review``
  lock, never the venue's tick lock: a paper tick and a decision never wait on
  each other. The same decision sent again on the same evidence adds nothing.
* A last line without its newline was cut off before the write returned, so
  it was never acknowledged: it is not shown, and the next decision drops it
  before appending. Any other line that does not read back, or a file over
  ``LOG_MAX_BYTES``, makes the history unreadable: nothing is shown and
  nothing is written until it is repaired.
* Times are the clock's own, kept as they are. A clock set back can give a
  later line an earlier time; the order of the lines is the order of record.
* The reason stays in this log. It is never echoed in an error, and no journal
  line, diagnostic report or pack export carries it. A home backup copies the
  log with the rest of the home, so a reason that looks like a private key or
  a license key is refused instead of stored, as a backup would refuse it.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from collections.abc import Callable
from pathlib import Path

from krellbot import config as kb_config
from krellbot.api.jobs import receipt_canonical_sha256
from krellbot.application.paper_replay_compare import (
    BASIS,
    LABEL,
    MODE,
    SCHEMA_VERSION,
    STATUS_COMPARED,
    _paper_arm,
    project_replay_compare,
)
from krellbot.application.strategy import _read_regular_file
from krellbot.run.lock import TickLock
from krellbot.storage.home_backup import _detect_secret

DECISIONS = ("keep", "pause_entries", "retire")
COMMANDS = {"pause_entries": "paper.pause_entries", "retire": "paper.disarm"}
EFFECT = "Recording a decision only adds it to this log. It does not pause, retire, arm or change the paper run."
REASON_MAX = 600
LOG_DIR = "strategy-reviews"
LOG_MAX_BYTES = 4 * 1024 * 1024
LOCK_NAME = "strategy-review"
ENTRY_VERSION = 1

_IS_WINDOWS = os.name == "nt"
_SHA = re.compile(r"[0-9a-f]{64}")
_DAY = re.compile(r"\d{4}-\d\d-\d\d")
# The card shows times as dates; a JavaScript date reaches 8.64e15 ms either side of 1970.
_MS_MAX = 8_640_000_000_000_000
_EVIDENCE_KEYS = frozenset(
    {
        "venue",
        "pair",
        "pack_sha256",
        "pack_file_sha256",
        "arm_id",
        "armed_at_ts",
        "data_manifest_sha256",
        "run_id",
        "receipt_sha256",
        "expected",
        "observed",
        "window",
    }
)
_ENTRY_KEYS = _EVIDENCE_KEYS | {"version", "recorded_ms", "decision", "reason", "review_key"}

RunsReader = Callable[..., list]
HistoryReader = Callable[[str], "dict | None"]


class ReviewRefused(Exception):
    """A read or a decision that cannot go ahead: an HTTP status, a code and a fixed message."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def _key(evidence: dict) -> str:
    return hashlib.sha256(_canonical(evidence)).hexdigest()


def _finite(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _summary(receipt: dict, same_dataset: bool) -> dict | None:
    """The backtest's window and headline figures from its stored receipt; ``None`` if one cannot be read."""
    metrics = receipt.get("metrics")
    start, end = receipt.get("from"), receipt.get("to")
    if not isinstance(metrics, dict) or not all(isinstance(day, str) and _DAY.fullmatch(day) for day in (start, end)):
        return None
    trades = metrics.get("trade_count")
    total = metrics.get("total_return_pct")
    drawdown = metrics.get("max_drawdown_pct")
    if type(trades) is not int or trades < 0 or not _finite(total) or not _finite(drawdown):
        return None
    return {
        "from": start,
        "to": end,
        "same_dataset": same_dataset,
        "trade_count": trades,
        "total_return_pct": total,
        "max_drawdown_pct": drawdown,
    }


def _expected(
    link: dict | None, identity: str, read_runs: RunsReader | None, read_history: HistoryReader | None
) -> tuple[str | None, str | None, dict | None]:
    """The linked run, its receipt digest and its summary, read from the job the comparison's backtest lane reads.

    That job is ``read_history``'s (``JobManager.stored_backtest``): it verifies
    the run id and the receipt digest. Its receipt is the stored one with that
    digest. With no linked run, no verified job or no readable receipt, all
    three are ``None``: the backtest is unknown.
    """
    if link is None or read_runs is None or read_history is None:
        return None, None, None
    run_id = link["run_id"]
    stored = read_history(run_id)
    if not isinstance(stored, dict) or stored.get("verified") is not True:
        return None, None, None
    digest = stored.get("receipt_canonical_sha256")
    for row in read_runs(pack_sha256=identity):
        run = row.get("run") if isinstance(row, dict) else None
        receipt = row.get("receipt") if isinstance(row, dict) else None
        if not isinstance(run, dict) or not isinstance(receipt, dict):
            continue
        if run.get("run_id") != run_id or run.get("receipt_canonical_sha256") != digest:
            continue
        if receipt_canonical_sha256(receipt) != digest:
            continue
        summary = _summary(receipt, link.get("same_dataset") is True)
        if summary is not None:
            return run_id, digest, summary
    return None, None, None


def _arm(armed: kb_config.ArmedPack) -> tuple:
    return (armed.arm_id, armed.armed_at_ts, armed.pack_path, armed.pack_sha256, armed.starting_cash)


def _evidence(
    home: Path, venue: str, pair: str, read_runs: RunsReader | None, read_history: HistoryReader | None
) -> dict:
    """What the comparison of the paper run on ``venue``/``pair`` shows now, bound to its arm and digests."""
    before = _paper_arm(home, venue, pair)
    body = project_replay_compare(home, venue=venue, pair=pair, read_runs=read_runs, read_history=read_history)
    if before is None or body is None:
        raise ReviewRefused(404, "no_paper_arm", "No paper run is armed on this market.")
    if body["status"] != STATUS_COMPARED:
        unavailable = body["unavailable"]
        raise ReviewRefused(409, unavailable["code"], unavailable["message"])
    after = _paper_arm(home, venue, pair)
    if after is None or _arm(after) != _arm(before):
        raise ReviewRefused(409, "review_changed", "The paper run changed while it was read. Read the review again.")
    replay = body["replay"]
    run_id, receipt, expected = _expected(body["research_run"], replay["pack_sha256"], read_runs, read_history)
    return {
        "venue": before.venue,
        "pair": before.pair,
        "pack_sha256": replay["pack_sha256"],
        "pack_file_sha256": before.pack_sha256,
        "arm_id": before.arm_id,
        "armed_at_ts": before.armed_at_ts,
        "data_manifest_sha256": replay["data_manifest_sha256"],
        "run_id": run_id,
        "receipt_sha256": receipt,
        "expected": expected,
        "observed": dict(body["counts"]),
        "window": dict(body["window"]),
    }


def log_path(home: Path, venue: str, pair: str, pack_sha256: str) -> Path:
    """The log of one armed venue, pair and canonical pack digest."""
    return Path(home) / LOG_DIR / f"{venue}-{pair}-{pack_sha256}.jsonl"


def _unreadable() -> ReviewRefused:
    return ReviewRefused(
        409, "review_log_unreadable", "The review log of this strategy cannot be read. It was left as it is."
    )


def _no_constant(_name: str) -> None:
    raise ValueError


def _unique(pairs: list) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def _stored_reason(value: object) -> bool:
    """A stored reason, checked the same way on every Python version this runs on."""
    return (
        isinstance(value, str)
        and 1 <= len(value) <= REASON_MAX
        and not any(ord(c) < 32 or 127 <= ord(c) < 160 or 0xD800 <= ord(c) <= 0xDFFF for c in value)
    )


def _entry(line: bytes, evidence: dict) -> dict | None:
    """One complete line read back, or ``None`` when it is not a decision this log can show."""
    try:
        entry = json.loads(line.decode("ascii"), object_pairs_hook=_unique, parse_constant=_no_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(entry, dict) or set(entry) != _ENTRY_KEYS:
        return None
    recorded = entry["recorded_ms"]
    run_id = entry["run_id"]
    if (
        entry["version"] != ENTRY_VERSION
        or type(entry["version"]) is not int
        or type(recorded) is not int
        or not -_MS_MAX <= recorded <= _MS_MAX
        or entry["decision"] not in DECISIONS
        or not _stored_reason(entry["reason"])
        or not (run_id is None or (isinstance(run_id, str) and _SHA.fullmatch(run_id)))
        or any(entry[name] != evidence[name] for name in ("venue", "pair", "pack_sha256"))
    ):
        return None
    if entry["review_key"] != _key({name: entry[name] for name in _EVIDENCE_KEYS}):
        return None
    return entry


def _read_log(path: Path, evidence: dict) -> tuple[bytes, int, list[dict]]:
    """The log's bytes, the length of its acknowledged lines, and its decisions, oldest first."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return b"", 0, []
    except OSError as exc:
        raise _unreadable() from exc
    data = _read_regular_file(path, LOG_MAX_BYTES)
    if data is None:
        raise _unreadable()
    complete = data.rfind(b"\n") + 1
    entries = []
    for line in data[:complete].split(b"\n")[:-1]:
        entry = _entry(line, evidence)
        if entry is None:
            raise _unreadable()
        entries.append(entry)
    return data, complete, entries


def _append(path: Path, data: bytes, complete: int, line: bytes) -> None:
    """Append one line and fsync it, first dropping a cut-off last line that was never acknowledged."""
    folder = path.parent
    folder.mkdir(parents=True, exist_ok=True)
    if not _IS_WINDOWS:
        os.chmod(folder, 0o700)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
    try:
        if complete < len(data):
            os.ftruncate(fd, complete)
        if os.write(fd, line) != len(line):
            raise OSError("the review line was not written whole")
        os.fsync(fd)
    finally:
        os.close(fd)
    if not _IS_WINDOWS:
        os.chmod(path, 0o600)


def _answer(evidence: dict, entries: list[dict]) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": MODE,
        "basis": BASIS,
        "label": LABEL,
        **evidence,
        "review_key": _key(evidence),
        "decisions": list(DECISIONS),
        "commands": dict(COMMANDS),
        "effect": EFFECT,
        "history": entries,
    }


def review(
    home: Path,
    venue: str,
    pair: str,
    *,
    read_runs: RunsReader | None = None,
    read_history: HistoryReader | None = None,
) -> dict:
    """The evidence now, its ``review_key``, and the decisions recorded on this revision. Writes nothing."""
    home = Path(home)
    evidence = _evidence(home, venue, pair, read_runs, read_history)
    _data, _complete, entries = _read_log(log_path(home, venue, pair, evidence["pack_sha256"]), evidence)
    return _answer(evidence, entries)


def _reason(value: object) -> str:
    reason = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(reason) <= REASON_MAX or not reason.isprintable():
        raise ReviewRefused(
            400,
            "invalid_review_reason",
            "Give a reason of 1 to 600 characters on one line, without control characters.",
        )
    if _detect_secret(json.dumps(reason).encode("ascii")):
        raise ReviewRefused(
            400,
            "review_reason_refused",
            "The reason looks like a private key or a license key. Keep keys out of the review log.",
        )
    return reason


def record(
    home: Path,
    venue: str,
    pair: str,
    *,
    review_key: str,
    decision: str,
    reason: str,
    read_runs: RunsReader | None = None,
    read_history: HistoryReader | None = None,
) -> dict:
    """Append one decision on the evidence ``review_key`` names; the review afterwards, with ``appended``.

    ``appended`` is false when the last decision already is this one, on this
    evidence, with this reason: a repeated submit adds nothing.
    """
    home = Path(home)
    if not isinstance(review_key, str) or not _SHA.fullmatch(review_key) or decision not in DECISIONS:
        raise ReviewRefused(
            400, "invalid_review_request", "Send a review key from the review and keep, pause_entries or retire."
        )
    reason = _reason(reason)
    with TickLock(home, LOCK_NAME) as locked:
        if not locked:
            raise ReviewRefused(409, "review_busy", "Another decision is being recorded. Try again in a moment.")
        evidence = _evidence(home, venue, pair, read_runs, read_history)
        if _key(evidence) != review_key:
            raise ReviewRefused(
                409,
                "review_changed",
                "What the comparison shows changed since the review was read. Read it again before deciding.",
            )
        path = log_path(home, venue, pair, evidence["pack_sha256"])
        data, complete, entries = _read_log(path, evidence)
        last = entries[-1] if entries else None
        appended = last is None or (last["review_key"], last["decision"], last["reason"]) != (
            review_key,
            decision,
            reason,
        )
        if appended:
            entry = {
                "version": ENTRY_VERSION,
                "recorded_ms": _now_ms(),
                "decision": decision,
                "reason": reason,
                "review_key": review_key,
                **evidence,
            }
            line = _canonical(entry) + b"\n"
            if complete + len(line) > LOG_MAX_BYTES:
                raise ReviewRefused(
                    409, "review_log_full", "The review log of this strategy is full. It was left as it is."
                )
            _append(path, data, complete, line)
            entries.append(entry)
    return {**_answer(evidence, entries), "appended": appended}
