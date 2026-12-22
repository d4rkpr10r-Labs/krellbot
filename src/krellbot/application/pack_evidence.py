"""Evidence records v1 and v2 for a pack, bound to the pack bytes on this machine (M29.11).

A pack's evidence record says what Krellbot knows about one pack's bytes and
where each part comes from. It is derived read-only from what is already
stored; building it writes nothing:

  * ``historical``: the research runs whose stored receipt names the receipt
    identity of the installed pack bytes (``pack_sha256``, the input the
    M29.1 run record hashes). Each run carries its run id, its coverage
    manifest (M29.2), its simulated receipt metrics and risk metrics (M29.3)
    and the fees and slippage it assumed. Those metrics are out-of-sample
    only for a confirmation run (M29.6) whose reveal is in the strategy's
    holdout lock file and whose scored bars all lie inside the locked
    holdout, shown with which reveal it was and how many the holdout has
    had; every other run is in-sample. A succeeded run under the same pack
    id that names other bytes is refused and listed as refused, never shown
    as a result, and so is a confirmation run that cannot be shown to have
    scored only the holdout. Every recorded run of the pack id, failed and
    cancelled ones and research.batch members (M29.5) included, counts as a
    trial; a batch member is checked exactly as a single job's run is, and a
    refused member is listed as refused with its code.
  * ``forward_paper``: paper fills joined to the pack only through its paper
    journal ticks' ``entry_coid`` (a buy) and ``stop_fill_ids`` (a sell)
    (the KQ-01 / KQ-08 attribution), never through a fill event's own
    ``pack`` field, which is empty. V1 reports counts. V2 adds the independent ownership ledger,
    including recorded signal exits, and related research links.
    With no join the summary reads ``unavailable``.
  * ``live``: always empty here; while the release is paper only there is
    nothing to record, and live state is never read.

Kinds never merge: ``combine`` summarises one kind's results and refuses a
mix, and ``bind`` refuses a record whose ``pack_sha256`` does not name the
local bytes, that files a result under another kind, or that no longer
matches its own ``evidence_sha256``. A pack whose bytes are not installed (a
catalogue pack: Install writes only a ``.download_pending.json`` marker)
reads ``not verifiable: pack bytes not installed``.

The pack bytes are the file the Packs row reads: the first ``<id>.json`` in
``packs``, ``packs/community``, ``packs/catalog`` (``packs.classify``, Update
and Deploy resolve it the same way), and its own ``id`` must be that id.
When that file names another id, or another installed file names the same
id with other bytes, the record reads not verifiable with a plain reason
and binds nothing.

Historical numbers are simulated backtest figures and paper numbers are
simulated fills, never market performance. Out-of-sample metrics read
``unavailable`` until a recorded confirmation run of these bytes has scored
a locked holdout.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from krellbot import release_policy
from krellbot.api.jobs import canonical_receipt_bytes, receipt_canonical_sha256
from krellbot.application import pack_library
from krellbot.application import packs as app_packs
from krellbot.application import paper as paper_app
from krellbot.application.research import FEE_MODEL
from krellbot.backtest.receipt import pack_sha256 as receipt_pack_sha256
from krellbot.research.holdout_locks import HoldoutLock, HoldoutLocksUnreadable, holdout_locks_for_strategy
from krellbot.strategy_ir.v1 import strip_editor

EVIDENCE_SCHEMA_VERSION = "1"

KIND_HISTORICAL = "historical"
KIND_FORWARD_PAPER = "forward_paper"
KIND_LIVE = "live"
EVIDENCE_KINDS: tuple[str, ...] = (KIND_HISTORICAL, KIND_FORWARD_PAPER, KIND_LIVE)

VERIFICATION_BOUND = "bound"
VERIFICATION_NOT_INSTALLED = "not verifiable: pack bytes not installed"
VERIFICATION_NAME_MISMATCH = "not verifiable: the installed pack file's id does not match its file name"
VERIFICATION_ID_AMBIGUOUS = "not verifiable: another installed pack file names this pack id with other bytes"
VERIFICATION_NAME_CASE = "not verifiable: another installed pack file's name differs from this one only by letter case"
PUBLISHED_EVIDENCE_NOT_CHECKED = "published, not checked"
UNAVAILABLE = "unavailable"
AVAILABLE = "available"
SAMPLE_IN = "in_sample"
SAMPLE_OUT = "out_of_sample"

CODE_PACK_SHA256_MISMATCH = "pack_sha256_mismatch"
CODE_KINDS_MIXED = "kinds_mixed"
CODE_UNKNOWN_KIND = "unknown_kind"
CODE_RUN_UNVERIFIED = "run_unverified"
CODE_EVIDENCE_DIGEST_MISMATCH = "evidence_digest_mismatch"
CODE_HOLDOUT_REVEAL_UNRECORDED = "holdout_reveal_unrecorded"
CODE_HOLDOUT_REVEAL_NOT_IN_LOCK = "holdout_reveal_not_in_lock"
CODE_HOLDOUT_LOCKS_UNREADABLE = "holdout_locks_unreadable"
CODE_CONFIRMATION_WINDOW_BEYOND_HOLDOUT = "confirmation_window_beyond_holdout"

# Fixed refusal messages, chosen by code: never a digest, path or payload.
REFUSAL_MESSAGES: dict[str, str] = {
    CODE_PACK_SHA256_MISMATCH: "This evidence names other pack bytes than the pack on this machine.",
    CODE_KINDS_MIXED: "Historical, forward-paper and live results are never merged.",
    CODE_UNKNOWN_KIND: "An evidence kind is historical, forward_paper or live.",
    CODE_RUN_UNVERIFIED: "This run's record does not name its stored receipt.",
    CODE_EVIDENCE_DIGEST_MISMATCH: "This evidence no longer matches its own digest.",
    CODE_HOLDOUT_REVEAL_UNRECORDED: "This confirmation run's reveal of the locked holdout is not on record.",
    CODE_HOLDOUT_REVEAL_NOT_IN_LOCK: "This confirmation run's reveal is not in the holdout lock file.",
    CODE_HOLDOUT_LOCKS_UNREADABLE: "The holdout lock file cannot be read, so this confirmation run cannot be checked.",
    CODE_CONFIRMATION_WINDOW_BEYOND_HOLDOUT: (
        "This confirmation run scored bars outside the locked holdout, "
        "so its metrics are neither in-sample nor out-of-sample."
    ),
}

CODE_INVALID_PACK_ID = "invalid_pack_id"
INVALID_PACK_ID_MESSAGE = "A pack id is letters, digits, dots, dashes and underscores."
CODE_PACK_NOT_FOUND = "pack_not_found"
PACK_NOT_FOUND_MESSAGE = "pack not found"

HISTORICAL_LABEL = "Simulated backtests of these pack bytes. Not market performance."
FORWARD_PAPER_LABEL = "Simulated paper fills on this machine. Not live trading and not market performance."
OUT_OF_SAMPLE_REASON = (
    "No recorded confirmation run of these pack bytes has scored a locked holdout, "
    "so there are no out-of-sample metrics."
)
FORWARD_PAPER_BINDING_NOTE = (
    "Paper journal ticks name the pack id, not the pack bytes, "
    "so these paper results are not checked against pack_sha256."
)
NO_PAPER_RUN_REASON = "No paper run of this pack is in the journal."
NO_PAPER_JOIN_REASON = "No paper fill joins this pack's journal ticks."
LIVE_PAPER_ONLY_REASON = "This release trades paper only, so there are no live results."
LIVE_NOT_RECORDED_REASON = "Live results are not recorded in evidence record v1."

METHODOLOGY: dict[str, str] = {
    KIND_HISTORICAL: (
        "Each run replays these pack bytes over a recorded dataset window with the fees and slippage it names. "
        "A run counts only when its stored receipt names these bytes. Its metrics are simulated. They are "
        "out-of-sample only for a confirmation run whose reveal is in the holdout lock file and whose scored "
        "bars all lie inside the locked holdout. Such a run shows which reveal of that holdout it was and how "
        "many reveals the holdout has had, by any pack bytes. A confirmation run that scored bars outside the "
        "holdout is refused, never filed in-sample; every other run is in-sample. The trial count holds the "
        "research jobs and research batch members stored on this machine; backtests run through the agent "
        "tools are not stored, so they are not counted."
    ),
    KIND_FORWARD_PAPER: (
        "Paper fills join this pack only through its paper journal ticks: a buy under an entry_coid "
        "and a sell under a stop_fill_id, never a fill's own pack field. joined_fill_count counts only "
        "those entry and stop fills; signal-exit sells carry no journaled id and are not counted. "
        "Paper fills are simulated."
    ),
    KIND_LIVE: "Live results stay apart from historical and paper results. This record holds none.",
}

KNOWN_FAILURE_MODES: tuple[str, ...] = (
    "Simulated fills assume each bar's prices could be traded. Real fills can be worse.",
    "Missing bars shrink what a run scores. Check each run's coverage.",
    "A result on one market and window may not hold on another.",
    "The more variants tried on the same data, the more likely the best result is luck. See the trial count.",
    "Paper fills use the paper venue's fees and slippage, not a live order book.",
)

VALIDATION_NO_RESULTS = "No research run of these pack bytes is recorded, so nothing is validated."
VALIDATION_IN_SAMPLE_ONLY = (
    "Simulated in-sample backtests only. No recorded confirmation run of these pack bytes has scored a locked holdout."
)
VALIDATION_OUT_OF_SAMPLE = (
    "Simulated backtests, including a recorded confirmation run that scored only a locked holdout. "
    "Every reveal of a holdout, by any pack bytes, is counted: the more often it has been revealed, "
    "the less out-of-sample it is."
)

# A single path segment: the library's pack id shape (``pack_library._SAFE_PACK_ID``).
_PACK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")
_WINDOW_KEYS: tuple[str, ...] = ("from_ms", "to_ms", "holdout_from_ms", "holdout_to_ms")


class EvidenceRefused(ValueError):
    """Evidence the engine will not bind or merge; ``code`` names why."""

    def __init__(self, code: str) -> None:
        self.code = code
        self.message = REFUSAL_MESSAGES[code]
        super().__init__(self.message)


def safe_pack_id(pack_id: object) -> str | None:
    """``pack_id`` as one safe path segment, or ``None`` for anything else."""

    if type(pack_id) is not str:
        return None
    # CodeQL-recognized sanitizer: basename strips directory components.
    name = os.path.basename(pack_id)
    if name != pack_id or _PACK_ID.fullmatch(name) is None:
        return None
    return name


def local_pack_sha256(pack: dict) -> str:
    """The receipt identity of a pack: canonical JSON of the editor-stripped pack."""

    return receipt_pack_sha256(strip_editor(pack))


def evidence_sha256(record: dict) -> str:
    """Hex sha256 of a record's canonical JSON, without its own ``evidence_sha256``."""

    body = {key: value for key, value in record.items() if key != "evidence_sha256"}
    return hashlib.sha256(canonical_receipt_bytes(body)).hexdigest()


def _require_pack(claimed: object, local: str) -> None:
    if not isinstance(claimed, str) or claimed != local:
        raise EvidenceRefused(CODE_PACK_SHA256_MISMATCH)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _distinct(items: Iterable[dict]) -> list[dict]:
    """The distinct dicts of ``items``, in canonical-JSON order."""

    seen: dict[str, dict] = {}
    for item in items:
        seen.setdefault(json.dumps(item, sort_keys=True, separators=(",", ":")), item)
    return [seen[key] for key in sorted(seen)]


def _require_kind(kind: str, results: Sequence[object]) -> None:
    if kind not in EVIDENCE_KINDS:
        raise EvidenceRefused(CODE_UNKNOWN_KIND)
    for result in results:
        if not isinstance(result, dict) or result.get("kind") != kind:
            raise EvidenceRefused(CODE_KINDS_MIXED)


def combine(kind: str, results: Sequence[dict]) -> dict:
    """Summarise one kind's results; refuse an unknown kind or a mix of kinds.

    Nothing is averaged or added across runs' metrics: the summary lists run
    ids, markets and cost assumptions (historical) or adds up counts
    (forward paper).
    """

    _require_kind(kind, results)
    if kind == KIND_HISTORICAL:
        run_ids = sorted({result["run_id"] for result in results})
        return {
            "kind": kind,
            # Distinct runs: one run id can be listed twice, once in each sample.
            "run_count": len(run_ids),
            "run_ids": run_ids,
            "out_of_sample_run_ids": sorted(
                {result["run_id"] for result in results if result.get("sample") == SAMPLE_OUT}
            ),
            "markets": _distinct(result["market"] for result in results),
            "fee_and_slippage": _distinct(result["costs"] for result in results),
        }
    if kind == KIND_FORWARD_PAPER:
        out: dict[str, Any] = {"kind": kind, "run_count": len(results)}
        for key in ("tick_count", "joined_fill_count", "entry_fill_count", "stop_fill_count"):
            out[key] = sum(int(result[key]) for result in results)
        return out
    return {"kind": kind, "count": len(results)}


def bind(record: dict, *, local_pack_sha256: str) -> dict:
    """Return ``record`` when it is evidence for the pack bytes on this machine.

    Refuses (``EvidenceRefused``) a record whose ``pack_sha256``, or any
    historical run's, is not ``local_pack_sha256``; one that files a result
    under another kind or names an unknown kind; and one whose
    ``evidence_sha256`` no longer matches its content.
    """

    if not isinstance(record, dict):
        raise EvidenceRefused(CODE_PACK_SHA256_MISMATCH)
    _require_pack(record.get("pack_sha256"), local_pack_sha256)
    results = record.get("results")
    if not isinstance(results, dict) or any(key not in EVIDENCE_KINDS for key in results):
        raise EvidenceRefused(CODE_UNKNOWN_KIND)
    sections = {}
    for kind in EVIDENCE_KINDS:
        section = results.get(kind)
        if not isinstance(section, dict) or section.get("kind") != kind:
            raise EvidenceRefused(CODE_KINDS_MIXED)
        sections[kind] = section
    historical = sections[KIND_HISTORICAL].get("runs")
    summary = sections[KIND_FORWARD_PAPER].get("summary")
    paper = summary.get("runs") if isinstance(summary, dict) else []
    live = sections[KIND_LIVE].get("results")
    for kind, items in ((KIND_HISTORICAL, historical), (KIND_FORWARD_PAPER, paper), (KIND_LIVE, live)):
        if not isinstance(items, list):
            raise EvidenceRefused(CODE_KINDS_MIXED)
        _require_kind(kind, items)
    for run in historical:
        _require_pack(run.get("pack_sha256"), local_pack_sha256)
    if record.get("evidence_sha256") != evidence_sha256(record):
        raise EvidenceRefused(CODE_EVIDENCE_DIGEST_MISMATCH)
    return record


# ---- historical ------------------------------------------------------------


HoldoutLocks = dict[tuple[str, str, str], HoldoutLock]


def _bar_bounds(coverage: dict | None) -> tuple[int, int] | None:
    """The first and last bar a run scored, from its coverage manifest (M29.2)."""

    if not isinstance(coverage, dict):
        return None
    first, last = coverage.get("first_bar_ms"), coverage.get("last_bar_ms")
    if type(first) is not int or type(last) is not int:
        return None
    return first, last


def _holdout_reveal(
    run: dict, *, run_id: str, digest: str, coverage: dict | None, locks: HoldoutLocks | None
) -> dict | None:
    """A confirmation run's checked reveal; ``None`` for any other run.

    A confirmation run scored a locked holdout, so it is never in-sample. A
    run is one when its request echoes ``confirmation: true`` or its record
    shows a reveal recorded (``holdout_reveal.recorded`` is ``True``),
    whatever the echo says: a reveal is never hidden in-sample. One that
    echoes the request but shows no reveal recorded, with an integer count
    of at least 1, is refused ``holdout_reveal_unrecorded``. It is
    out-of-sample only when
    its run record shows the reveal recorded, the strategy's holdout lock
    file (M29.6) holds that reveal (same run id, receipt digest and count),
    and every bar it scored lies inside the lock's bounds: both the window
    the lock file recorded and the first and last bar of its coverage.
    Otherwise it raises ``EvidenceRefused``. ``locks`` is ``None`` when the
    lock file cannot be read. The reveal's wall-clock time stays out, so
    the record's digest depends on runs, not on when they ran (the lock
    route serves the times).
    """

    request = run.get("request") if isinstance(run.get("request"), dict) else {}
    recorded = run.get("holdout_reveal")
    claims_reveal = isinstance(recorded, dict) and recorded.get("recorded") is True
    if request.get("confirmation") is not True and not claims_reveal:
        return None
    count = recorded.get("count") if isinstance(recorded, dict) else None
    if not claims_reveal or type(count) is not int or count < 1:
        raise EvidenceRefused(CODE_HOLDOUT_REVEAL_UNRECORDED)
    if locks is None:
        raise EvidenceRefused(CODE_HOLDOUT_LOCKS_UNREADABLE)
    inputs = run.get("inputs") if isinstance(run.get("inputs"), dict) else {}
    tf = _text(recorded.get("tf")) or _text(inputs.get("tf"))
    lock = locks.get((_text(inputs.get("venue")) or "", _text(inputs.get("pair")) or "", tf or ""))
    reveal = None
    if lock is not None:
        reveal = next(
            (
                item
                for item in lock.reveals
                if item.count == count and item.run_id == run_id and item.receipt_canonical_sha256 == digest
            ),
            None,
        )
    if lock is None or reveal is None:
        raise EvidenceRefused(CODE_HOLDOUT_REVEAL_NOT_IN_LOCK)
    windows = [(reveal.scored_from_ms, reveal.scored_to_ms)]
    bars = _bar_bounds(coverage)
    if bars is not None:
        windows.append(bars)
    if any(first < lock.holdout_from_ms or last > lock.holdout_to_ms for first, last in windows):
        raise EvidenceRefused(CODE_CONFIRMATION_WINDOW_BEYOND_HOLDOUT)
    total = lock.reveal_count
    return {
        "tf": lock.key.tf,
        "holdout_from_ms": lock.holdout_from_ms,
        "holdout_to_ms": lock.holdout_to_ms,
        "reveal_number": count,
        "holdout_reveals_total": total,
        "words": f"Reveal {count} of {total} of this locked holdout, counting reveals by any pack bytes.",
    }


def _historical_run(row: dict, *, local: str, locks: HoldoutLocks | None) -> dict:
    """One succeeded research run of the local bytes, or ``EvidenceRefused``."""

    run = row["run"]
    receipt = row["receipt"]
    inputs = run.get("inputs") if isinstance(run.get("inputs"), dict) else {}
    _require_pack(receipt.get("pack_sha256"), local)
    _require_pack(inputs.get("pack_sha256"), local)
    run_id = _text(run.get("run_id"))
    digest = _text(run.get("receipt_canonical_sha256"))
    try:
        actual = receipt_canonical_sha256(receipt)
    except (TypeError, ValueError):
        actual = None
    metrics = receipt.get("metrics")
    if run_id is None or digest is None or actual != digest or not isinstance(metrics, dict):
        raise EvidenceRefused(CODE_RUN_UNVERIFIED)

    coverage = row.get("coverage")
    if not isinstance(coverage, dict) or coverage.get("data_manifest_sha256") != inputs.get("data_manifest_sha256"):
        coverage = None
    reveal = _holdout_reveal(run, run_id=run_id, digest=digest, coverage=coverage, locks=locks)
    bars = _bar_bounds(coverage)
    analytics = row.get("analytics")
    risk = None
    if (
        isinstance(analytics, dict)
        and analytics.get("run_id") == run_id
        and analytics.get("receipt_canonical_sha256") == digest
        and isinstance(analytics.get("risk"), dict)
    ):
        risk = analytics["risk"]
    return {
        "kind": KIND_HISTORICAL,
        "basis": "simulated",
        "run_id": run_id,
        "pack_sha256": local,
        "receipt_canonical_sha256": digest,
        "engine_version": inputs.get("engine_version"),
        "data_manifest_sha256": inputs.get("data_manifest_sha256"),
        "market": {"venue": inputs.get("venue"), "pair": inputs.get("pair"), "tf": inputs.get("tf")},
        # The requested window (null when the request left it blank) and the bars it really scored.
        "window": {
            **{key: inputs.get(key) for key in _WINDOW_KEYS},
            "scored_from_ms": None if bars is None else bars[0],
            "scored_to_ms": None if bars is None else bars[1],
        },
        "costs": {
            "fee_model": FEE_MODEL,
            "fee_bps": inputs.get("fee_bps"),
            "slippage_bps": inputs.get("slippage_bps"),
            "slippage_mult": inputs.get("slippage_mult"),
        },
        "coverage": coverage,
        "sample": SAMPLE_IN if reveal is None else SAMPLE_OUT,
        "in_sample": {"metrics": metrics, "risk": risk} if reveal is None else None,
        "out_of_sample": None if reveal is None else {"metrics": metrics, "risk": risk, "holdout_reveal": reveal},
    }


def _reveal_number(entry: dict) -> int:
    out_of_sample = entry.get("out_of_sample")
    return out_of_sample["holdout_reveal"]["reveal_number"] if isinstance(out_of_sample, dict) else 0


def _historical(runs: Iterable[dict], *, local: str, strategy_id: str, locks: HoldoutLocks | None) -> dict:
    """The historical section: runs of these bytes, refusals and the trial count.

    ``runs`` are single jobs' runs and research.batch members (M29.5), each
    checked by ``_historical_run``. ``trials.runs_recorded`` counts every
    recorded run of this pack id, batch members included, and
    ``trials.distinct_pack_sha256`` the distinct pack bytes those runs name,
    across every dataset. A refused batch member is a trial, listed under
    ``refused`` with its own code, never a result. (M29.1's per-run ``variants_tried`` counts only
    within one ``data_manifest_sha256``; this is a different count, so it
    has a different name.)
    """

    entries: dict[tuple[str, str, str], dict] = {}
    refused: set[tuple[str, str]] = set()
    trials = 0
    distinct_packs: set[str] = set()
    for row in runs:
        run = row.get("run") if isinstance(row, dict) else None
        if not isinstance(run, dict):
            continue
        inputs = run.get("inputs") if isinstance(run.get("inputs"), dict) else {}
        request = run.get("request") if isinstance(run.get("request"), dict) else {}
        run_pack = _text(inputs.get("pack_sha256"))
        if _text(request.get("strategy_id")) != strategy_id and run_pack != local:
            continue
        # Every recorded run of this pack id is a trial, whatever bytes or state.
        trials += 1
        if run_pack is not None:
            distinct_packs.add(run_pack)
        refusal = _text(row.get("refusal"))
        if refusal is not None:
            # A refused or cancelled batch member: a trial, listed with its code, never a result.
            refused.add((_text(run.get("run_id")) or "", refusal))
            continue
        if not isinstance(row.get("receipt"), dict):
            continue  # not succeeded: a trial, never a result
        try:
            entry = _historical_run(row, local=local, locks=locks)
        except EvidenceRefused as exc:
            refused.add((_text(run.get("run_id")) or "", exc.code))
            continue
        # Identical inputs give one run id. The same inputs scored in-sample (before a
        # lock) and as a recorded confirmation are both shown; repeated confirmations
        # keep the highest reveal number, the holdout's latest.
        key = (entry["run_id"], entry["receipt_canonical_sha256"], entry["sample"])
        if key not in entries or _reveal_number(entry) > _reveal_number(entries[key]):
            entries[key] = entry
    ordered = [entries[key] for key in sorted(entries)]
    out_of_sample = any(entry["sample"] == SAMPLE_OUT for entry in ordered)
    return {
        "kind": KIND_HISTORICAL,
        "basis": "simulated",
        "label": HISTORICAL_LABEL,
        "runs": ordered,
        "combined": combine(KIND_HISTORICAL, ordered),
        "out_of_sample": AVAILABLE if out_of_sample else UNAVAILABLE,
        "out_of_sample_reason": None if out_of_sample else OUT_OF_SAMPLE_REASON,
        "refused": [{"run_id": run_id or None, "code": code} for run_id, code in sorted(refused)],
        "trials": {"runs_recorded": trials, "distinct_pack_sha256": len(distinct_packs)},
    }


# ---- forward paper ---------------------------------------------------------


def _forward_paper(home: Path, strategy_id: str) -> dict:
    """The forward-paper section: fills joined through this pack's paper ticks.

    Reads the whole ledger (``max_events=None``): the wire cap drops the
    newest events of every pack, so a busy pack would otherwise freeze this
    pack's counts. Only counts leave this function.
    """

    ledger = paper_app.project_forward_paper_ledger(home, max_events=None)
    events = ledger.get("events") if isinstance(ledger, dict) else None
    events = [event for event in events if isinstance(event, dict)] if isinstance(events, list) else []

    runs: dict[tuple[str, str], dict] = {}
    entry_coids: set[tuple[str, str, str]] = set()
    stop_fill_ids: set[tuple[str, str, str]] = set()
    for event in events:
        if event.get("kind") != "tick" or event.get("pack") != strategy_id:
            continue
        detail = event.get("detail") if isinstance(event.get("detail"), dict) else {}
        # A live tick is never paper evidence; nothing else of it is read.
        if paper_app._tick_mode(detail) != "paper":
            continue
        venue, pair, ts = _text(event.get("venue")), _text(event.get("pair")), event.get("ts")
        if venue is None or pair is None or isinstance(ts, bool) or not isinstance(ts, int):
            continue
        run = runs.setdefault((venue, pair), {"tick_count": 0, "first": ts, "last": ts, "entry": 0, "stop": 0})
        run["tick_count"] += 1
        run["first"] = min(run["first"], ts)
        run["last"] = max(run["last"], ts)
        coid = _text(detail.get("entry_coid"))
        if coid is not None:
            entry_coids.add((venue, pair, coid))
        ids = detail.get("stop_fill_ids")
        for fill_id in ids if isinstance(ids, list) else []:
            if _text(fill_id) is not None:
                stop_fill_ids.add((venue, pair, fill_id))

    for event in events:
        if event.get("kind") != "fill":
            continue
        # The fill's own ``pack`` field is never read: only the ticks attribute it.
        detail = event.get("detail") if isinstance(event.get("detail"), dict) else {}
        key = (_text(event.get("venue")), _text(event.get("pair")), _text(detail.get("coid")))
        side = detail.get("side")
        # An entry is a buy and a protective stop a sell; any other side under those ids joins nothing.
        if key in stop_fill_ids and side == "sell":
            runs[key[:2]]["stop"] += 1
        elif key in entry_coids and side == "buy":
            runs[key[:2]]["entry"] += 1

    rows = []
    for venue, pair in sorted(runs):
        run = runs[(venue, pair)]
        assumptions = paper_app.project_paper_assumptions(home, venue=venue)
        rows.append(
            {
                "kind": KIND_FORWARD_PAPER,
                "venue": venue,
                "pair": pair,
                "tick_count": run["tick_count"],
                "first_tick_ts": run["first"],
                "last_tick_ts": run["last"],
                "joined_fill_count": run["entry"] + run["stop"],
                "entry_fill_count": run["entry"],
                "stop_fill_count": run["stop"],
                "costs": {key: assumptions.get(key) for key in ("fee_model", "fee_bps", "slippage_bps")},
            }
        )
    if not rows:
        summary: Any = UNAVAILABLE
        reason: str | None = NO_PAPER_RUN_REASON
    elif not any(row["joined_fill_count"] for row in rows):
        summary, reason = UNAVAILABLE, NO_PAPER_JOIN_REASON
    else:
        summary, reason = {"runs": rows, "combined": combine(KIND_FORWARD_PAPER, rows)}, None
    return {
        "kind": KIND_FORWARD_PAPER,
        "basis": "paper",
        "label": FORWARD_PAPER_LABEL,
        "binding": {"by": "pack_id", "pack_bytes_verified": False, "note": FORWARD_PAPER_BINDING_NOTE},
        "summary": summary,
        "reason": reason,
    }


def _live() -> dict:
    """The live section: always empty; live state is never read."""

    reason = LIVE_PAPER_ONLY_REASON if release_policy.PAPER_ONLY_RELEASE else LIVE_NOT_RECORDED_REASON
    return {"kind": KIND_LIVE, "results": [], "reason": reason}


# ---- the record ------------------------------------------------------------


def _published(entry: dict | None, local: str | None, unbound_reason: str) -> dict | None:
    """The verified catalogue's claim about this pack's bytes, checked when they are bound.

    Only ``pack_sha256`` is checked: ``matches`` or ``refused`` against the
    bound local identity, else the record's own not-verifiable reason. The
    catalogue's ``evidence_sha256`` is echoed as published and never
    checked: this record hashes this machine's runs, paper fills and this
    very block, so a publisher's digest cannot be recomputed here.
    """

    claimed = _text(entry.get("pack_sha256")) if isinstance(entry, dict) else None
    if claimed is None:
        return None
    status, code = unbound_reason, None
    if local is not None:
        try:
            _require_pack(claimed, local)
        except EvidenceRefused as exc:
            status, code = "refused", exc.code
        else:
            status = "matches"
    published_evidence = _text(entry.get("evidence_sha256"))
    return {
        "pack_sha256": claimed,
        "pack_sha256_status": status,
        "code": code,
        "evidence_sha256": published_evidence,
        "evidence_sha256_status": PUBLISHED_EVIDENCE_NOT_CHECKED if published_evidence is not None else None,
    }


def _identity_or_none(pack: dict) -> str | None:
    """``local_pack_sha256(pack)``, or ``None`` when it cannot be computed."""

    try:
        return local_pack_sha256(pack)
    except (TypeError, ValueError):
        return None


def _listed_pack(home: Path, pack_id: str) -> tuple[str | None, str | None, str | None, dict | None]:
    """``(id, local pack_sha256, not-verifiable reason, catalogue entry)`` for ``pack_id``.

    ``pack_id`` is only ever compared, by string equality, with ids and
    file names Krellbot lists itself: the Packs list
    (``packs.collect_pack_ids``), the installed pack files
    (``packs.installed_pack_files``, which opens only the files its
    directory listing finds) and the verified catalogue cache. It never
    becomes part of a path. The id returned is the listed one; ``None``
    when no list names ``pack_id``.

    The pack bytes are the file the Packs row reads (``classify``): the
    first listed ``<id>.json`` in root order. Their receipt identity is
    returned only when that file's own ``id`` is the id and no other
    installed file names the id with other bytes or has a name that differs
    from ``<id>.json`` only by letter case; otherwise the identity is
    ``None`` and the reason says why nothing binds.
    """

    catalogue_entry = pack_library._catalogue_entry(home, pack_id)
    listed = next((known for known in app_packs.collect_pack_ids(home) if known == pack_id), None)
    if listed is None and catalogue_entry is not None:
        listed = _text(catalogue_entry.get("id"))
    if listed is None:
        return None, None, None, None
    files = app_packs.installed_pack_files(home)
    own_name = f"{listed}.json"  # compared with listed names only; never opened
    # On a case-insensitive file system the Packs row may open a name that differs only by case.
    folded = own_name.casefold()
    if any(name != own_name and name.casefold() == folded for name, _data in files):
        return listed, None, VERIFICATION_NAME_CASE, catalogue_entry
    pack = next((data for name, data in files if name == own_name), None)
    naming = [data for _name, data in files if data.get("id") == listed]
    if pack is None:
        reason = VERIFICATION_NAME_MISMATCH if naming else VERIFICATION_NOT_INSTALLED
        return listed, None, reason, catalogue_entry
    if pack.get("id") != listed:
        return listed, None, VERIFICATION_NAME_MISMATCH, catalogue_entry
    local = local_pack_sha256(pack)
    if any(_identity_or_none(other) != local for other in naming):
        return listed, None, VERIFICATION_ID_AMBIGUOUS, catalogue_entry
    return listed, local, None, catalogue_entry


def _holdout_locks(home: Path, strategy_id: str) -> HoldoutLocks | None:
    """The strategy's holdout locks by ``(venue, pair, tf)``, read-only; ``None`` when unreadable."""

    try:
        locks = holdout_locks_for_strategy(home, strategy_id)
    except HoldoutLocksUnreadable:
        return None
    return {(lock.key.venue, lock.key.pair, lock.key.tf): lock for lock in locks}


RunReader = Callable[..., Iterable[dict]]


def _attach_paper_figures(home: Path, strategy_id: str, forward: dict) -> None:
    """Enrich the compact tick summary using the ownership ledger for each venue."""
    if not isinstance(forward["summary"], dict):
        return
    ledgers = {}
    for row in forward["summary"]["runs"]:
        row["ledger"] = None
        venue = row["venue"]
        if not paper_app._names_a_market(venue):
            continue
        if venue not in ledgers:
            ledgers[venue] = paper_app.project_paper_pnl_ledger(home, venue=venue, include_fill_prices=True)
        ledger = ledgers[venue]
        if not ledger or ledger["skipped_fills"] or "fill_linked_to_two_runs" in ledger["notes"]:
            continue
        run = next((r for r in ledger["runs"] if r["pack_id"] == strategy_id and r["pair"] == row["pair"]), None)
        if not run or not run["fills"] or run["quantity_check"]["status"] == "ambiguous":
            continue
        # A computable net is not proof that the venue still holds the quantity.
        coin = next(
            (item for item in ledger["wallet"]["rows"] if item["kind"] == "coin" and item["asset"] == run["base"]), None
        )
        checks = [
            run["quantity_check"]["status"],
            run["wallet_check"]["status"],
            coin["status"] if coin else "unchecked",
        ]
        reconciliation = (
            "mismatch"
            if "mismatch" in checks
            else ("matches" if all(check == "matches" for check in checks) else "unchecked")
        )
        status = run["figures"]["status"] if reconciliation == "matches" else "partial"
        figures = {
            key: run[key]
            for key in (
                "base",
                "quote",
                "fills",
                "bought_qty",
                "sold_qty",
                "owned_qty",
                "average_buy",
                "average_sell",
                "realized_pnl",
                "unrealized_pnl",
                "fees",
                "fee_source",
            )
        }
        row["ledger"] = {
            **figures,
            "status": status,
            "checks": reconciliation,
            "mark_price": run["mark"]["price"] if run["mark"] else None,
            "mark_source": ledger["mark_source"],
            "net_pnl": run["net_pnl"] if status == "complete" else None,
        }


def build_pack_evidence(
    home: Path, pack_id: str, *, read_runs: RunReader, read_links: Callable[..., dict] | None = None
) -> dict | None:
    """Evidence record (v2 if read_links is supplied) for ``pack_id``, or ``None`` when no such pack is known here.

    ``pack_id`` must already be ``safe_pack_id``; it is matched against the
    ids Krellbot lists (``_listed_pack``) and never used to build a path.
    ``read_runs(strategy_id=..., pack_sha256=...)`` returns the stored
    research runs that name the pack id or its bytes
    (``JobManager.run_evidence``); it is called only once the pack's bytes
    are bound, so an unknown or unbound pack reads no job. The strategy's
    holdout lock file (M29.6) is read, read-only, to check its confirmation
    runs. The local bytes are the installed pack file the Packs row reads
    (``<id>.json`` in ``<home>/packs``, ``community`` or ``catalog``). A
    pack known only from its download marker or the cached catalogue has
    no bytes to bind and reads ``VERIFICATION_NOT_INSTALLED``; an installed
    file under another name, two files naming the id with different bytes,
    or file names that differ only by letter case read their own
    not-verifiable reason. Read-only.
    """

    home = Path(home)
    listed_id, local, unbound_reason, catalogue_entry = _listed_pack(home, pack_id)
    if listed_id is None:
        return None

    if local is None:
        verification = unbound_reason or VERIFICATION_NOT_INSTALLED
        results = None
        fee_and_slippage: dict[str, list] = {KIND_HISTORICAL: [], KIND_FORWARD_PAPER: []}
        validation = {"status": "not_verifiable", "message": verification}
    else:
        # The installed file is ``<id>.json``, names this id, and no other file names it with other bytes.
        strategy_id = listed_id
        verification = VERIFICATION_BOUND
        runs = read_runs(strategy_id=strategy_id, pack_sha256=local)
        historical = _historical(runs, local=local, strategy_id=strategy_id, locks=_holdout_locks(home, strategy_id))
        forward = _forward_paper(home, strategy_id)
        results = {KIND_HISTORICAL: historical, KIND_FORWARD_PAPER: forward, KIND_LIVE: _live()}
        paper_runs = forward["summary"]["runs"] if isinstance(forward["summary"], dict) else []
        fee_and_slippage = {
            KIND_HISTORICAL: historical["combined"]["fee_and_slippage"],
            KIND_FORWARD_PAPER: _distinct(row["costs"] for row in paper_runs),
        }
        if historical["out_of_sample"] == AVAILABLE:
            validation = {"status": "out_of_sample_recorded", "message": VALIDATION_OUT_OF_SAMPLE}
        elif historical["runs"]:
            validation = {"status": "in_sample_only", "message": VALIDATION_IN_SAMPLE_ONLY}
        else:
            validation = {"status": "no_results", "message": VALIDATION_NO_RESULTS}

    record: dict[str, Any] = {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "pack_id": listed_id,
        "pack_sha256": local,
        "verification": verification,
        "published": _published(catalogue_entry, local, verification),
        "results": results,
        "methodology": dict(METHODOLOGY),
        "known_failure_modes": list(KNOWN_FAILURE_MODES),
        "fee_and_slippage": fee_and_slippage,
        "validation": validation,
    }
    if read_links is not None:
        record["schema_version"] = "2"
        if local is not None:
            historical.update(read_links(strategy_id=listed_id, pack_sha256=local))
            _attach_paper_figures(home, listed_id, forward)
            record["methodology"][KIND_FORWARD_PAPER] += (
                " The ownership ledger separately includes uniquely attributed exits. Prices are quantity-weighted. "
                "Net paper P&L includes fees and uses the newest paper fill on the pair as its mark."
            )
    record["evidence_sha256"] = evidence_sha256(record)
    if local is not None:
        # The engine checks its own record the way it checks anyone's.
        bind(record, local_pack_sha256=local)
    return record


__all__ = [
    "CODE_CONFIRMATION_WINDOW_BEYOND_HOLDOUT",
    "CODE_EVIDENCE_DIGEST_MISMATCH",
    "CODE_HOLDOUT_LOCKS_UNREADABLE",
    "CODE_HOLDOUT_REVEAL_NOT_IN_LOCK",
    "CODE_HOLDOUT_REVEAL_UNRECORDED",
    "CODE_INVALID_PACK_ID",
    "CODE_KINDS_MIXED",
    "CODE_PACK_NOT_FOUND",
    "CODE_PACK_SHA256_MISMATCH",
    "CODE_RUN_UNVERIFIED",
    "CODE_UNKNOWN_KIND",
    "EVIDENCE_KINDS",
    "EVIDENCE_SCHEMA_VERSION",
    "INVALID_PACK_ID_MESSAGE",
    "KIND_FORWARD_PAPER",
    "KIND_HISTORICAL",
    "KIND_LIVE",
    "PACK_NOT_FOUND_MESSAGE",
    "PUBLISHED_EVIDENCE_NOT_CHECKED",
    "VERIFICATION_BOUND",
    "VERIFICATION_ID_AMBIGUOUS",
    "VERIFICATION_NAME_CASE",
    "VERIFICATION_NAME_MISMATCH",
    "VERIFICATION_NOT_INSTALLED",
    "EvidenceRefused",
    "bind",
    "build_pack_evidence",
    "combine",
    "evidence_sha256",
    "local_pack_sha256",
    "safe_pack_id",
]
