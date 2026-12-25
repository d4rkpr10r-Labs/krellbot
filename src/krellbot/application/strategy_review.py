"""The strategy review log: the decisions an operator records about one paper strategy.

The operator reads what the comparison of a paper run shows
(``project_replay_compare``) and records keep, pause entries or retire, with a
reason. Each decision is one line in a private, append-only log under
``<home>/strategy-reviews/``: one file per armed venue, pair and pack revision,
the canonical pack digest recomputed from the armed pack file. A line holds the
time, the decision, the reason and ``evidence``, what the comparison showed:
the arm, the replayed dataset, the linked run, its stored backtest's summary
(``expected``) when one can be read, and the counts and window since the arm
(``observed``). ``review_key`` is the digest of that evidence.

Recording a decision writes that line and nothing else. It never pauses,
retires, arms or changes a paper run, a pack, the journal or a research record.
Pause entries and retire point to the existing commands (``paper.pause_entries``,
``paper.disarm``); the operator runs those apart.

Rules:

* The review shows the history whenever the armed pack file still has its arm's
  bytes, even when the comparison cannot run; the evidence is then ``None`` and
  the comparison's own reason is given. When the comparison fails outright,
  the reason is ``replay_compare_unavailable`` and the failure is logged by its
  type, never its text. Recording needs evidence, so it is refused then.
* The evidence is recomputed before a decision is written, and a decision is
  refused unless it still has the key the operator was shown.
* ``expected`` comes from the linked run's newest stored job
  (``JobManager.stored_backtest``), the job the Backtest lane reads when the run
  used the replayed dataset. When it cannot be read, ``expected`` is ``None``
  and ``expected_reason`` uses the lane's reasons. The run id is kept whenever a
  stored record of it recomputes from its inputs.
* Lines are appended and fsynced one at a time under the ``strategy-review``
  lock, never the venue's tick lock: a paper tick and a decision never wait on
  each other. The same decision sent again on the same evidence adds nothing,
  even once the log is full, though not while it is damaged.
* A last line without its newline that does not parse was cut off before the
  write returned, so it was never acknowledged: it is not shown, and the next
  decision drops it. A cut-off write never parses. A last line that reads back
  whole lost only its line break: it is shown, and the next decision adds the
  line break before its own line. Any other line that does not read back,
  including a last line that parses but is not a decision this log can show,
  leaves only the lines that do shown, marked damaged. A file that cannot be
  read at all, or within ``LINE_MAX_BYTES`` of ``LOG_MAX_BYTES``, is shown as
  unreadable or full. In all three cases no new decision is added until the
  file is moved aside, and the file is left as it is.
* Times are the clock's own, kept as they are when they fit the range the log
  reads back. A clock set back can give a later line an earlier time; the order
  of the lines is the order of record.
* The reason stays in this log. It is never echoed in an error, and no journal
  line, diagnostic report or pack export carries it. A home backup copies the
  log with the rest of the home, so a reason that looks like a private key or a
  license key is refused instead of stored, as a backup would refuse it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import stat
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from krellbot import config as kb_config
from krellbot.api.jobs import compute_run_id, receipt_canonical_sha256
from krellbot.application.comparison_history import (
    REASON_NO_RESEARCH_RUN,
    REASON_NO_STORED_TRACE,
    REASON_RUNS_NOT_READ,
    REASON_UNREADABLE,
    REASON_UNVERIFIED,
)
from krellbot.application.paper_replay_compare import (
    BASIS,
    LABEL,
    MODE,
    SCHEMA_VERSION,
    STATUS_COMPARED,
    STATUS_UNAVAILABLE,
    _paper_arm,
    project_replay_compare,
)
from krellbot.application.strategy import _read_regular_file
from krellbot.backtest.receipt import pack_sha256 as receipt_pack_sha256
from krellbot.run.lock import TickLock
from krellbot.storage.home_backup import _detect_secret
from krellbot.strategy_ir.v1 import strip_editor

DECISIONS = ("keep", "pause_entries", "retire")
COMMANDS = {"pause_entries": "paper.pause_entries", "retire": "paper.disarm"}
EFFECT = "Recording a decision only adds it to this log. It does not pause, retire, arm or change the paper run."
REASON_MAX = 600
LOG_DIR = "strategy-reviews"
LOG_MAX_BYTES = 4 * 1024 * 1024
# Room kept for one more line. The longest line, a 600-character reason of escaped emoji with its evidence, is under 9 KiB.
LINE_MAX_BYTES = 16 * 1024
LOCK_NAME = "strategy-review"
ENTRY_VERSION = 1
# The comparison failed outright: the code and words the comparison's own route answers then.
COMPARISON_FAILED = {
    "code": "replay_compare_unavailable",
    "message": "Krellbot could not compare this paper run.",
    "refusal_code": None,
}

HISTORY_COMPLETE = "complete"
HISTORY_FULL = "full"
HISTORY_DAMAGED = "damaged"
HISTORY_UNREADABLE = "unreadable"
HISTORY_UNAVAILABLE = "unavailable"

_IS_WINDOWS = os.name == "nt"
_SHA = re.compile(r"[0-9a-f]{64}")
_DAY = re.compile(r"\d{4}-\d\d-\d\d")
# The card shows times as dates; a JavaScript date reaches 8.64e15 ms either side of 1970.
_MS_MAX = 8_640_000_000_000_000
# Soft hyphen and the zero-width joiners that emoji and some scripts need; other formatting characters are refused.
_FORMAT_KEPT = frozenset({"\u00ad", "\u200c", "\u200d"})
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
        "expected_reason",
        "observed",
        "window",
    }
)
_ENTRY_KEYS = frozenset({"version", "recorded_ms", "decision", "reason", "review_key", "evidence"})

RunsReader = Callable[..., list]
HistoryReader = Callable[[str], "dict | None"]


class ReviewRefused(Exception):
    """A read or a decision that cannot go ahead: an HTTP status, a code and a message."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message


@dataclass
class _Review:
    armed: kb_config.ArmedPack
    revision: str | None
    status: str
    unavailable: dict | None
    evidence: dict | None


@dataclass
class _Log:
    file: str | None
    path: Path | None
    data: bytes
    complete: int
    entries: list[dict] | None
    status: str
    problem: dict | None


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


def _recomputes(row: dict, run_id: str) -> bool:
    """Whether this stored run record names ``run_id`` and its inputs recompute it."""
    run = row.get("run")
    try:
        return run.get("run_id") == run_id and compute_run_id(**run["inputs"]) == run_id
    except Exception:  # noqa: BLE001 — a damaged record never vouches for a run id
        return False


def _expected(
    link: dict | None, identity: str, read_runs: RunsReader | None, read_history: HistoryReader | None
) -> tuple[str | None, str | None, dict | None, str | None]:
    """The linked run, its receipt digest, its summary, and why the summary is unknown.

    The summary comes from the linked run's newest stored job
    (``read_history``, ``JobManager.stored_backtest``, which verifies its run id
    and receipt digest): the stored receipt with that digest. Without it the
    summary is ``None`` with the Backtest lane's reason. The run id is kept
    whenever a stored record of it recomputes from its inputs, as a run only a
    batch holds does.
    """
    if read_runs is None or read_history is None:
        return None, None, None, REASON_RUNS_NOT_READ
    if link is None:
        return None, None, None, REASON_NO_RESEARCH_RUN
    run_id = link["run_id"]
    try:
        rows = [row for row in read_runs(pack_sha256=identity) if isinstance(row, dict)]
    except Exception:  # noqa: BLE001 — unreadable records leave the backtest unknown, never the review down
        return None, None, None, REASON_UNREADABLE
    known = run_id if any(_recomputes(row, run_id) for row in rows) else None
    try:
        stored = read_history(run_id)
    except Exception:  # noqa: BLE001 — as the Backtest lane reads a stored job that cannot be read
        return known, None, None, REASON_UNREADABLE
    if stored is None:
        return known, None, None, REASON_NO_STORED_TRACE
    if not isinstance(stored, dict) or stored.get("verified") is not True:
        return known, None, None, REASON_UNVERIFIED
    digest = stored.get("receipt_canonical_sha256")
    for row in rows:
        run, receipt = row.get("run"), row.get("receipt")
        if not isinstance(run, dict) or not isinstance(receipt, dict):
            continue
        if run.get("run_id") != run_id or run.get("receipt_canonical_sha256") != digest:
            continue
        if receipt_canonical_sha256(receipt) != digest:
            continue
        summary = _summary(receipt, link.get("same_dataset") is True)
        if summary is not None:
            return run_id, digest, summary, None
    return run_id, None, None, REASON_UNREADABLE


def _arm(armed: kb_config.ArmedPack) -> tuple:
    return (armed.arm_id, armed.armed_at_ts, armed.pack_path, armed.pack_sha256, armed.starting_cash)


def _revision(armed: kb_config.ArmedPack) -> str | None:
    """The canonical digest of the armed pack file, as the comparison computes it; ``None`` if it changed or is unreadable."""
    try:
        raw = Path(armed.pack_path).read_bytes()
    except OSError:
        return None
    if hashlib.sha256(raw).hexdigest() != armed.pack_sha256:
        return None
    try:
        pack = json.loads(raw.decode("utf-8"))
        return receipt_pack_sha256(strip_editor(pack)) if isinstance(pack, dict) else None
    except (UnicodeDecodeError, ValueError, TypeError, RecursionError):
        return None


def _review_state(
    home: Path, venue: str, pair: str, read_runs: RunsReader | None, read_history: HistoryReader | None
) -> _Review:
    """What the comparison of the paper run on ``venue``/``pair`` shows now, bound to its arm and digests."""
    before = _paper_arm(home, venue, pair)
    try:
        body = project_replay_compare(home, venue=venue, pair=pair, read_runs=read_runs, read_history=read_history)
    except Exception as exc:  # noqa: BLE001 — the history stays shown; the failure's text can hold private paths
        logging.getLogger(__name__).warning("strategy review comparison failed: %s", type(exc).__name__)
        body = {"status": STATUS_UNAVAILABLE, "unavailable": COMPARISON_FAILED}
    if before is None or body is None:
        raise ReviewRefused(404, "no_paper_arm", "No paper run is armed on this market.")
    revision = _revision(before)
    after = _paper_arm(home, venue, pair)
    if after is None or _arm(after) != _arm(before):
        raise ReviewRefused(409, "review_changed", "The paper run changed while it was read. Read the review again.")
    if body["status"] != STATUS_COMPARED:
        return _Review(before, revision, body["status"], dict(body["unavailable"]), None)
    replay = body["replay"]
    if replay["pack_sha256"] != revision:
        raise ReviewRefused(409, "review_changed", "The pack file changed while it was read. Read the review again.")
    run_id, receipt, expected, reason = _expected(body["research_run"], revision, read_runs, read_history)
    evidence = {
        "venue": before.venue,
        "pair": before.pair,
        "pack_sha256": revision,
        "pack_file_sha256": before.pack_sha256,
        "arm_id": before.arm_id,
        "armed_at_ts": before.armed_at_ts,
        "data_manifest_sha256": replay["data_manifest_sha256"],
        "run_id": run_id,
        "receipt_sha256": receipt,
        "expected": expected,
        "expected_reason": reason,
        "observed": dict(body["counts"]),
        "window": dict(body["window"]),
    }
    return _Review(before, revision, STATUS_COMPARED, None, evidence)


def log_path(home: Path, venue: str, pair: str, pack_sha256: str) -> Path:
    """The log of one armed venue, pair and canonical pack digest."""
    return Path(home) / LOG_DIR / f"{venue}-{pair}-{pack_sha256}.jsonl"


def _problem(code: str, place: str, lines: int = 0) -> dict:
    """What is wrong with a log and how to start a new one.

    ``place`` is what to move, relative to the Krellbot home: the log, or its
    folder when that is not a plain folder. A full path is never given.
    """
    move = f"To start a new log, move {place} in your Krellbot home folder somewhere else."
    messages = {
        HISTORY_UNREADABLE: "The review log cannot be read, so it is not shown and no decision can be added. "
        f"{move} The moved copy keeps its decisions, but this review no longer shows them.",
        HISTORY_DAMAGED: f"{lines} line(s) of the review log cannot be read. Only the lines that check out are "
        f"shown, and no decision can be added. {move} The moved copy keeps every line, including the ones "
        "that cannot be read, but this review no longer shows them.",
        HISTORY_FULL: f"The review log is full, so no decision can be added. {move} "
        "The moved copy keeps its decisions, but this review no longer shows them.",
    }
    return {"code": "review_log_" + code, "message": messages[code], "path": place}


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


def _entry(line: bytes, identity: tuple[str, str, str]) -> dict | None:
    """One complete line read back, or ``None`` when it is not a decision this log can show."""
    try:
        entry = json.loads(line.decode("ascii"), object_pairs_hook=_unique, parse_constant=_no_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(entry, dict) or set(entry) != _ENTRY_KEYS:
        return None
    evidence = entry["evidence"]
    if not isinstance(evidence, dict) or set(evidence) != _EVIDENCE_KEYS:
        return None
    recorded = entry["recorded_ms"]
    run_id = evidence["run_id"]
    if (
        entry["version"] != ENTRY_VERSION
        or type(entry["version"]) is not int
        or type(recorded) is not int
        or not -_MS_MAX <= recorded <= _MS_MAX
        or entry["decision"] not in DECISIONS
        or not _stored_reason(entry["reason"])
        or not (run_id is None or (isinstance(run_id, str) and _SHA.fullmatch(run_id)))
        or (evidence["venue"], evidence["pair"], evidence["pack_sha256"]) != identity
    ):
        return None
    if entry["review_key"] != _key(evidence):
        return None
    return entry


def _parses(data: bytes) -> bool:
    """Whether ``data`` is a whole JSON document, whatever it holds. A line cut off while written never is."""
    try:
        json.loads(data)
    except RecursionError:
        return True  # Nested too deep to read to its end: no line Krellbot writes is, so it is never dropped.
    except ValueError:
        return False
    return True


def _status(complete: int, bad: int) -> str:
    if bad:
        return HISTORY_DAMAGED
    return HISTORY_FULL if complete + LINE_MAX_BYTES > LOG_MAX_BYTES else HISTORY_COMPLETE


def _read_log(home: Path, venue: str, pair: str, revision: str | None) -> _Log:
    """The decisions recorded on this revision, oldest first, and the state of its log."""
    if revision is None:
        problem = {
            "code": "review_revision_unknown",
            "message": "The armed pack file changed or cannot be read, so the decisions recorded on its revision "
            "cannot be found. They stay in the review log: put the pack file back as it was armed to see them again.",
            "path": None,
        }
        return _Log(None, None, b"", 0, None, HISTORY_UNAVAILABLE, problem)
    path = log_path(home, venue, pair, revision)
    file = f"{LOG_DIR}/{path.name}"
    for place, name, kind in ((path.parent, LOG_DIR, stat.S_ISDIR), (path, file, stat.S_ISREG)):
        try:
            info = os.lstat(place)
        except FileNotFoundError:
            return _Log(file, path, b"", 0, [], HISTORY_COMPLETE, None)
        except OSError:
            info = None
        # A link is never followed: not to read, and not to change another file's permissions.
        if info is None or not kind(info.st_mode):
            return _Log(file, path, b"", 0, None, HISTORY_UNREADABLE, _problem(HISTORY_UNREADABLE, name))
    data = _read_regular_file(path, LOG_MAX_BYTES)
    if data is None:
        return _Log(file, path, b"", 0, None, HISTORY_UNREADABLE, _problem(HISTORY_UNREADABLE, file))
    complete = data.rfind(b"\n") + 1
    entries = []
    bad = 0
    for line in data[:complete].split(b"\n")[:-1]:
        entry = _entry(line, (venue, pair, revision))
        if entry is None:
            bad += 1
        else:
            entries.append(entry)
    if complete < len(data):
        # A write cut off before its line break never parses: only that is dropped. A last line that
        # lost only its line break is shown, and one that parses but is not a decision is damage.
        tail = data[complete:]
        entry = _entry(tail, (venue, pair, revision))
        if entry is not None:
            entries.append(entry)
            complete = len(data)
        elif _parses(tail):
            bad += 1
            complete = len(data)
    status = _status(complete, bad)
    problem = None if status == HISTORY_COMPLETE else _problem(status, file, bad)
    return _Log(file, path, data, complete, entries, status, problem)


def _append(log: _Log, line: bytes) -> None:
    """Append ``line`` and fsync it, first dropping a cut-off last line that was never acknowledged.

    A last line shown without its line break is kept: ``line`` then starts with that line break.
    """
    path = log.path
    folder = path.parent
    folder.mkdir(mode=0o700, exist_ok=True)
    if not stat.S_ISDIR(os.lstat(folder).st_mode):
        raise ReviewRefused(409, "review_log_unreadable", _problem(HISTORY_UNREADABLE, LOG_DIR)["message"])
    if not _IS_WINDOWS:
        os.chmod(folder, 0o700)
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags, 0o600)
    except OSError:
        if path.is_symlink():
            raise ReviewRefused(
                409, "review_log_unreadable", _problem(HISTORY_UNREADABLE, log.file)["message"]
            ) from None
        raise
    try:
        if not _IS_WINDOWS:
            os.fchmod(fd, 0o600)
        if log.complete < len(log.data):
            os.ftruncate(fd, log.complete)
        if os.write(fd, line) != len(line):
            raise OSError("the review line was not written whole")
        os.fsync(fd)
    finally:
        os.close(fd)


def _answer(state: _Review, log: _Log) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": MODE,
        "basis": BASIS,
        "label": LABEL,
        "venue": state.armed.venue,
        "pair": state.armed.pair,
        "status": state.status,
        "unavailable": state.unavailable,
        "pack_sha256": state.revision,
        "evidence": state.evidence,
        "review_key": None if state.evidence is None else _key(state.evidence),
        "decisions": list(DECISIONS),
        "commands": dict(COMMANDS),
        "effect": EFFECT,
        "history": log.entries,
        "history_status": log.status,
        "history_problem": log.problem,
    }


def review(
    home: Path,
    venue: str,
    pair: str,
    *,
    read_runs: RunsReader | None = None,
    read_history: HistoryReader | None = None,
) -> dict:
    """The evidence now (``None`` when the comparison cannot run), its ``review_key``, and the history. Writes nothing."""
    home = Path(home)
    state = _review_state(home, venue, pair, read_runs, read_history)
    return _answer(state, _read_log(home, venue, pair, state.revision))


def _shown(character: str) -> bool:
    return character.isprintable() or character in _FORMAT_KEPT or unicodedata.category(character) == "Zs"


def _reason(value: object) -> str:
    reason = value.strip() if isinstance(value, str) else ""
    # A soft hyphen or a joiner alone shows nothing, so it is no reason.
    shows = any(not c.isspace() and c not in _FORMAT_KEPT for c in reason)
    if not shows or not 1 <= len(reason) <= REASON_MAX or not all(_shown(c) for c in reason):
        raise ReviewRefused(
            400,
            "invalid_review_reason",
            "Give a reason of 1 to 600 characters on one line. Line breaks, tabs, control characters, "
            "direction marks and other hidden formatting characters are not accepted.",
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

    Recording needs evidence: when the comparison cannot run, the decision is
    refused with its reason. ``appended`` is false when the last decision
    already is this one, on this evidence, with this reason, also once the
    log is full, so a retry after an interrupted answer reads as recorded.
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
        state = _review_state(home, venue, pair, read_runs, read_history)
        if state.evidence is None:
            raise ReviewRefused(409, state.unavailable["code"], state.unavailable["message"])
        if _key(state.evidence) != review_key:
            raise ReviewRefused(
                409,
                "review_changed",
                "What the comparison shows changed since the review was read. Read it again before deciding.",
            )
        log = _read_log(home, venue, pair, state.revision)
        last = log.entries[-1] if log.entries else None
        appended = last is None or (last["review_key"], last["decision"], last["reason"]) != (
            review_key,
            decision,
            reason,
        )
        # Every line of a full log read back, so its last decision is the last one recorded. In a damaged
        # log, a line after the last one that reads back may be a later decision.
        if log.problem is not None and (appended or log.status != HISTORY_FULL):
            raise ReviewRefused(409, log.problem["code"], log.problem["message"])
        if appended:
            now = _now_ms()
            if type(now) is not int or not -_MS_MAX <= now <= _MS_MAX:
                raise ReviewRefused(
                    409,
                    "review_clock_invalid",
                    "The computer's clock is outside the dates a decision can record. Set the clock, then try again.",
                )
            entry = {
                "version": ENTRY_VERSION,
                "recorded_ms": now,
                "decision": decision,
                "reason": reason,
                "review_key": review_key,
                "evidence": state.evidence,
            }
            line = _canonical(entry) + b"\n"
            kept = log.data[: log.complete]
            if kept and not kept.endswith(b"\n"):
                line = b"\n" + line
            if log.complete + len(line) > LOG_MAX_BYTES:
                raise ReviewRefused(409, "review_log_full", _problem(HISTORY_FULL, log.file)["message"])
            _append(log, line)
            log.entries.append(entry)
            log.complete += len(line)
            log.status = _status(log.complete, 0)
            log.problem = None if log.status == HISTORY_COMPLETE else _problem(log.status, log.file)
    return {**_answer(state, log), "appended": appended}
