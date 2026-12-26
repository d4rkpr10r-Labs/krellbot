"""Bounded research jobs and the SSE event buffer.

This module owns the queue, cancellation, and event buffer that the
v1 API exposes at:

  * ``POST /api/v1/research/jobs``
  * ``GET  /api/v1/jobs/{id}``
  * ``POST /api/v1/jobs/{id}/cancel``
  * ``GET  /api/v1/jobs/{id}/fills``
  * ``GET  /api/v1/jobs/{id}/costs`` (side-car, see ``costs_for``)
  * ``GET  /api/v1/jobs/{id}/run`` (run record, see ``run_for``)
  * ``GET  /api/v1/jobs/{id}/analytics`` (side-car, see ``analytics_for``)
  * ``GET  /api/v1/jobs/{id}/equity`` (per-bar marks side-car, see ``equity_for``)
  * ``GET  /api/v1/jobs/{id}/coverage`` (coverage manifest, see ``coverage_for``)
  * ``GET  /api/v1/jobs/{id}/batch`` (a research.batch's members, see ``batch_for``)
  * ``GET  /api/v1/jobs/{id}/sweep`` (a research.sweep's trials, see ``sweep_for``)
  * ``GET  /api/v1/jobs/{id}/walk-forward`` (a research.walk_forward's folds, see ``walk_forward_for``)
  * ``GET  /api/v1/jobs/{id}/portfolio`` (a research.portfolio's shared-capital result, see ``portfolio_for``)
  * ``GET  /api/v1/jobs/{id}/label`` (development or confirmation, see ``label_for``)
  * ``GET  /api/v1/events``

Jobs expose bounded execution and typed observable status.
Job and Event dataclasses are versioned and stable. Cancel is cooperative:
the default runner checks the job's cancel flag between phases and reports
the job's ``progress`` (see ``JobControl``). The buffer is bounded
because events are a notification channel, not the ledger — authoritative
state lives on disk and a client that misses a window may receive a
``resync_required`` marker and re-query the snapshot endpoints.
"""

from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import itertools
import json
import math
import os
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field, replace
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fastapi.responses import JSONResponse

from krellbot.api import fold_progress, trial_workers
from krellbot.application import bayesian_sweep, timed_equity
from krellbot.application.research_batch import (
    BATCH_PROGRESS_UNIT,
    CODE_MEMBER_CANCELLED,
    CODE_MEMBER_FAILED,
    MEMBER_OK,
    MEMBER_REFUSED,
    MemberOutcome,
    batch_members,
    batch_request_refusal,
    new_batch_document,
    run_batch,
)
from krellbot.application.research_portfolio import (
    CODE_PORTFOLIO_NOT_SAVED,
    CODE_PORTFOLIO_TIME_LIMIT,
    POOL_PROFILE,
    PORTFOLIO_PROGRESS_UNIT,
    STATUS_CANCELLED,
    STATUS_NOT_RUN,
    STATUS_REFUSED,
    STATUS_SCORED,
    PortfolioRequestRefused,
    bound_pools,
    finished_document,
    new_portfolio_document,
    pool_requests,
    pool_study_inputs,
    pool_study_order,
    portfolio_request_refusal,
    prepare_pools,
    prepare_portfolio,
    prepared_document,
    route_document,
    run_id_inputs,
    run_message,
    run_prepared,
    scored_document,
    scored_ledgers,
    time_limit_message,
)
from krellbot.application.research_resampling import completed_inputs, study_binding
from krellbot.application.research_sweep import (
    CODE_BEST_TRIAL_SCORED_HOLDOUT,
    CODE_DATASET_CHANGED,
    CODE_NO_BEST_TRIAL,
    CODE_SWEEP_NOT_SAVED,
    CODE_SWEEP_TIME_LIMIT,
    CODE_TRIAL_CANCELLED,
    CODE_TRIAL_FAILED,
    HOLDOUT_NO_LOCK,
    HOLDOUT_NOT_SCORED,
    HOLDOUT_REFUSED,
    HOLDOUT_SCORED,
    LEDGER_FILENAME,
    RESULTS_FILENAME,
    SWEEP_PROGRESS_UNIT,
    SWEEP_WALL_TIME_LIMIT_S,
    SWEEP_WALL_TIME_LIMIT_WORDS,
    TRIAL_CANCELLED,
    TRIAL_FAILED,
    TRIAL_SUCCEEDED,
    SweepRun,
    SweepTrial,
    TrialOutcome,
    best_scored_holdout_message,
    holdout_entry,
    new_ledger_document,
    new_results_document,
    no_lock_message,
    not_scored_message,
    plan_trials,
    run_records,
    run_sweep,
    select,
    sweep_message,
    sweep_request_refusal,
    sweep_size_refusal,
    sweep_view,
    trial_scored_holdout_message,
    unknown_scored_bars_message,
)
from krellbot.application.research_walk_forward import (
    CODE_HOLDOUT_LOCKED_MID_RUN,
    CODE_WALK_FORWARD_DATASET_CHANGED,
    CODE_WALK_FORWARD_NOT_SAVED,
    CODE_WALK_FORWARD_TIME_LIMIT,
    EXPANDED_PROFILE,
    GUARD_TRIAL_MESSAGE,
    OUT_OF_SAMPLE_NOT_SCORED,
    OUT_OF_SAMPLE_REFUSED,
    WALK_FORWARD_FILENAME,
    WALK_FORWARD_PACK_INVALID_MESSAGE,
    WALK_FORWARD_PACK_UNREADABLE_MESSAGE,
    WALK_FORWARD_PROGRESS_UNIT,
    FoldPlan,
    aggregate,
    bar_stamps,
    fold_gap,
    fold_plan_refusal,
    fold_trials,
    holdout_guard,
    holdout_guard_message,
    new_walk_forward_document,
    out_of_sample_entry,
    out_of_sample_from,
    out_of_sample_run_id,
    plan_folds,
    plan_overlap,
    plan_overlap_refusal,
    record_fold_not_run,
    walk_forward_message,
    walk_forward_request_refusal,
    walk_forward_run_records,
    walk_forward_size_refusal,
    walk_forward_view,
)
from krellbot.domain.spot_fill_models import declaration as fill_model
from krellbot.paths import atomic_write
from krellbot.research.holdout import HoldoutOverlap, assert_disjoint
from krellbot.research.holdout_locks import (
    CODE_HOLDOUT_LOCK_CHANGED,
    CODE_HOLDOUT_LOCK_NOT_SAVED,
    CODE_HOLDOUT_NOT_LOCKED,
    REVEALED_BY_WORKSTATION,
    HoldoutCheck,
    HoldoutLockRefusal,
    holdout_store_lock,
    read_holdout_locks,
    record_holdout_lock,
    record_holdout_reveal,
    refusal_message,
)
from krellbot.research.run_label import batch_member_labels, run_label
from krellbot.research.window_pins import (
    CODE_WINDOW_CHANGED,
    CODE_WINDOW_PINS_UNREADABLE,
    STORE_NAME,
    WindowPin,
    WindowPinChanged,
    WindowPinsUnreadable,
    check_window_pin,
    is_valid_pin_id,
    record_window_pin,
)

SCHEMA_VERSION = "1"

DATASET_CATALOG_FILENAME = "datasets.json"

JOB_KIND_RESEARCH_BACKTEST = "research.backtest"
JOB_KIND_RESEARCH_BATCH = "research.batch"
JOB_KIND_RESEARCH_SWEEP = "research.sweep"
JOB_KIND_RESEARCH_WALK_FORWARD = "research.walk_forward"
# Several saved revisions against one shared Decimal ledger (``application/research_portfolio``).
JOB_KIND_RESEARCH_PORTFOLIO = "research.portfolio"
# Declared, but it has no handler yet, so a submission of it is refused.
JOB_KIND_EXPORT_REPRODUCIBILITY = "export.reproducibility"
# The kinds the default runner has a handler for; the API refuses any other
# kind before a job exists (``unsupported_kind``).
SUPPORTED_JOB_KINDS = frozenset(
    {
        JOB_KIND_RESEARCH_BACKTEST,
        JOB_KIND_RESEARCH_BATCH,
        JOB_KIND_RESEARCH_SWEEP,
        JOB_KIND_RESEARCH_WALK_FORWARD,
        JOB_KIND_RESEARCH_PORTFOLIO,
    }
)
# Kinds that store no single ``{legacy_receipt, trace}`` result: their runs
# are in their own side-car (a batch file, a sweep's or a walk-forward's
# ledger, a portfolio's shared-capital result).
MULTI_RUN_JOB_KINDS = frozenset(
    {JOB_KIND_RESEARCH_BATCH, JOB_KIND_RESEARCH_SWEEP, JOB_KIND_RESEARCH_WALK_FORWARD, JOB_KIND_RESEARCH_PORTFOLIO}
)

# --- M31.7: data jobs ---------------------------------------------------------
# Fetch public candle history (``application/history_fetch``), submitted at
# ``POST /api/v1/data/jobs``; never at the research route, whose kinds stay
# ``SUPPORTED_JOB_KINDS``. A data job is no research run: it stores no
# ``{legacy_receipt, trace}`` result and no run record. Its ``result_ref`` is
# the ``dataset_id`` it named in ``datasets.json``.
JOB_KIND_DATA_FETCH_HISTORY = "data.fetch_history"
DATA_JOB_KINDS = frozenset({JOB_KIND_DATA_FETCH_HISTORY})
DATA_UNSUPPORTED_KIND_MESSAGE = "Krellbot cannot run data jobs of this kind. Submit data.fetch_history."
JOB_ERROR_DATASET_UNAVAILABLE = "dataset_unavailable"
DATASET_UNAVAILABLE_MESSAGE = "This job has no stored dataset."
# A fetch counts its steps: fetch, store, name in datasets.json.
HISTORY_PROGRESS_UNIT = "step"
# Kinds whose success stores no single result.
_NO_SINGLE_RESULT_KINDS = MULTI_RUN_JOB_KINDS | DATA_JOB_KINDS

JOB_STATE_QUEUED = "queued"
JOB_STATE_RUNNING = "running"
JOB_STATE_CANCELLING = "cancelling"
JOB_STATE_CANCELLED = "cancelled"
JOB_STATE_SUCCEEDED = "succeeded"
JOB_STATE_FAILED = "failed"
JOB_STATE_INTERRUPTED = "interrupted"

JOB_STATES_TERMINAL = frozenset({JOB_STATE_SUCCEEDED, JOB_STATE_FAILED, JOB_STATE_CANCELLED, JOB_STATE_INTERRUPTED})
JOB_STATES_CANCEL = frozenset({JOB_STATE_RUNNING, JOB_STATE_CANCELLING})

JOB_ERROR_QUEUE_FULL = "queue_full"
JOB_ERROR_JOB_FAILED = "job_failed"
JOB_ERROR_MISSING_RESULT_REF = "missing_result_ref"
JOB_ERROR_NOT_FOUND = "not_found"
JOB_ERROR_RESULT_UNAVAILABLE = "result_unavailable"
JOB_ERROR_FILLS_UNAVAILABLE = "fills_unavailable"
JOB_ERROR_COSTS_UNAVAILABLE = "costs_unavailable"
JOB_ERROR_RUN_UNAVAILABLE = "run_unavailable"
JOB_ERROR_ANALYTICS_UNAVAILABLE = "analytics_unavailable"
JOB_ERROR_EQUITY_UNAVAILABLE = "equity_unavailable"
JOB_ERROR_EQUITY_UNREADABLE = "equity_unreadable"
JOB_ERROR_COVERAGE_UNAVAILABLE = "coverage_unavailable"
JOB_ERROR_UNSUPPORTED_KIND = "unsupported_kind"
JOB_ERROR_NOT_A_BATCH = "not_a_batch"
JOB_ERROR_BATCH_UNAVAILABLE = "batch_unavailable"
JOB_ERROR_BATCH_NOT_SAVED = "batch_not_saved"
JOB_ERROR_LABEL_UNAVAILABLE = "label_unavailable"
JOB_ERROR_NOT_A_SWEEP = "not_a_sweep"
JOB_ERROR_SWEEP_UNAVAILABLE = "sweep_unavailable"
JOB_ERROR_NOT_A_WALK_FORWARD = "not_a_walk_forward"
JOB_ERROR_WALK_FORWARD_UNAVAILABLE = "walk_forward_unavailable"
JOB_ERROR_NOT_A_PORTFOLIO = "not_a_portfolio"
JOB_ERROR_PORTFOLIO_UNAVAILABLE = "portfolio_unavailable"
LABEL_UNAVAILABLE_MESSAGE = "This job has no run record to label yet."
UNSUPPORTED_KIND_MESSAGE = (
    "Krellbot cannot run jobs of this kind. Submit research.backtest, research.batch, research.sweep, "
    "research.walk_forward or research.portfolio."
)
NOT_A_BATCH_MESSAGE = "This job is not a batch."
NOT_A_SWEEP_MESSAGE = "This job is not a sweep."
SWEEP_UNAVAILABLE_MESSAGE = "This sweep has no recorded trials."
NOT_A_WALK_FORWARD_MESSAGE = "This job is not a walk-forward."
WALK_FORWARD_UNAVAILABLE_MESSAGE = "This walk-forward has no recorded folds."
NOT_A_PORTFOLIO_MESSAGE = "This job is not a portfolio."
PORTFOLIO_UNAVAILABLE_MESSAGE = "This portfolio has no record."
SWEEP_PACK_UNREADABLE_MESSAGE = (
    "The strategy's pack could not be read as a JSON object, so the sweep cannot be sized. "
    "Check the pack path or open the saved revision again."
)
BATCH_UNAVAILABLE_MESSAGE = "This batch has no recorded members."
EQUITY_UNAVAILABLE_MESSAGE = "This run has no recorded per-bar equity."
EQUITY_UNREADABLE_MESSAGE = "This run's per-bar equity cannot be read or does not match this run."
BATCH_NOT_SAVED_MESSAGE = "Krellbot could not save this batch's members, so the batch did not finish."

# A pinned run whose window could not be written to the pin file keeps its
# result; its run record says so in these words.
WINDOW_PIN_NOT_SAVED_NOTE = (
    f"Krellbot could not save this window's pin to {STORE_NAME}, so the window is not pinned. "
    "The result stands. Run it again with the same pin id to pin the window."
)

# Research side-cars live outside ``research-jobs/``: ``_restore_jobs``
# parses every ``*.json`` file there as a job record.
FILLS_DIRNAME = "research-fills"
COSTS_DIRNAME = "research-costs"
ANALYTICS_DIRNAME = "research-analytics"
# A research.batch job's members (``application/research_batch``).
BATCHES_DIRNAME = "research-batches"
# A research.sweep job's trial ledger and results, one folder per job
# (``application/research_sweep``).
SWEEPS_DIRNAME = "research-sweeps"
# A research.portfolio job's declared order, run id and shared-capital result
# (``application/research_portfolio``), one file per job.
PORTFOLIOS_DIRNAME = "research-portfolios"
# Job ids are ``secrets.token_urlsafe`` text; a side-car path is only ever
# built from such an id, so a restored record cannot point outside its dir.
_SIDE_CAR_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")

CODE_INVALID_DATASET = "invalid_dataset"
CODE_NO_DATASET_AND_NO_FETCH = "no_dataset_and_no_fetch"
CODE_INVALID_STARTING_CASH = "invalid_starting_cash"

# The clock a research.sweep measures its wall-time limit
# (``research_sweep.SWEEP_WALL_TIME_LIMIT_S``) on; read at each check.
_sweep_clock = time.monotonic

# Default capacity per workstation. An explicit local setting can add workers.
MAX_RUNNING_JOBS = 1
MAX_QUEUED_JOBS = 4

# Bounded event buffer; per the contract, "events are not the ledger".
EVENT_BUFFER_LIMIT = 256

EVENT_KIND_JOB_CHANGED = "job.changed"
EVENT_KIND_RESYNC_REQUIRED = "resync_required"

# A research.backtest job counts its progress in phases: the research
# service's ``RUN_PHASES``, then storing the result, which only the worker
# does. Multi-run kinds count their members, trials or folds instead.
BACKTEST_PROGRESS_UNIT = "phase"
# Why a default run stopped early; the job then reads ``cancelled``.
CANCELLED_BEFORE_DONE_MESSAGE = "cancelled before the run finished"


@dataclass
class JobV1:
    """Versioned snapshot of a single job's state."""

    schema_version: str = SCHEMA_VERSION
    id: str = ""
    kind: str = JOB_KIND_RESEARCH_BACKTEST
    state: str = JOB_STATE_QUEUED
    created_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    # ``{"done", "total", "unit"}`` once the job's own runner reports it
    # (see ``JobControl``); ``None`` for a runner that reports nothing.
    progress: dict | None = None
    result_ref: str | None = None
    error: dict | None = None
    correlation_id: str = ""

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "id": self.id,
            "kind": self.kind,
            "state": self.state,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "progress": self.progress,
            "result_ref": self.result_ref,
            "error": self.error,
            "correlation_id": self.correlation_id,
        }


@dataclass
class EventV1:
    """Versioned event emitted by the manager."""

    schema_version: str = SCHEMA_VERSION
    seq: int = 0
    event_id: str = ""
    kind: str = ""
    occurred_at: str = ""
    subject_id: str = ""
    payload: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "seq": self.seq,
            "event_id": self.event_id,
            "kind": self.kind,
            "occurred_at": self.occurred_at,
            "subject_id": self.subject_id,
            "payload": dict(self.payload),
        }


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _new_job_id() -> str:
    return secrets.token_urlsafe(12)


def _extract_result(outcome: dict) -> dict:
    """Build the stored result object from a successful runner outcome.

    Returns a dict with ``legacy_receipt`` and ``trace`` keys. The bytes
    are kept exactly as the runner returned them — no key injection, no
    zero-substitution for missing fee / equity / drawdown values. The
    contract is that the receipt is byte-identical to the runner's view.
    """

    receipt = outcome.get("legacy_receipt")
    trace = outcome.get("trace")
    out: dict = {}
    if isinstance(receipt, dict):
        out["legacy_receipt"] = receipt
    if isinstance(trace, list):
        out["trace"] = trace
    return out


def canonical_receipt_bytes(receipt: dict) -> bytes:
    """Return the canonical UTF-8 bytes of a ``legacy_receipt`` dict.

    The runner's result path uses this function to compute the
    ``receipt_canonical_sha256`` digest that ships with the stored result.
    The contract is that the bytes are byte-identical to
    ``json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode("utf-8")``.
    Missing keys stay absent; the runner never adds ``equity`` or
    ``fill_price`` here.
    """

    return json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode("utf-8")


def receipt_canonical_sha256(receipt: dict) -> str:
    """Return the ``receipt_canonical_sha256`` digest of a ``legacy_receipt`` dict.

    Hex sha256 of ``canonical_receipt_bytes(receipt)``: the digest a research
    job stores beside its result and an in-process agent backtest returns.
    """

    return hashlib.sha256(canonical_receipt_bytes(receipt)).hexdigest()


# ---------------------------------------------------------------------------
# Run identity
# ---------------------------------------------------------------------------

RUN_RECORD_SCHEMA_VERSION = "1"

# The 13 inputs a run id hashes.
RUN_ID_INPUT_KEYS: tuple[str, ...] = (
    "pack_sha256",
    "data_manifest_sha256",
    "engine_version",
    "fee_bps",
    "slippage_bps",
    "slippage_mult",
    "from_ms",
    "to_ms",
    "holdout_from_ms",
    "holdout_to_ms",
    "venue",
    "pair",
    "tf",
)
_RUN_ID_TEXT_KEYS = frozenset({"pack_sha256", "data_manifest_sha256", "engine_version", "venue", "pair", "tf"})
_RUN_ID_INT_KEYS = frozenset({"fee_bps", "slippage_bps"})
# A window bound the request did not send is null, and still a known input.
_RUN_ID_WINDOW_KEYS = frozenset({"from_ms", "to_ms", "holdout_from_ms", "holdout_to_ms"})
# The run inputs the receipt itself states (the window bounds are not among them).
_RECEIPT_RUN_INPUT_KEYS: tuple[str, ...] = (
    "pack_sha256",
    "data_manifest_sha256",
    "engine_version",
    "fee_bps",
    "slippage_bps",
    "slippage_mult",
    "venue",
    "pair",
    "tf",
)


def _run_input_value(key: str, value: Any) -> Any:
    """Return ``value`` as the run id serializes it; raise on a wrong type."""

    if key in _RUN_ID_TEXT_KEYS:
        if not isinstance(value, str) or not value:
            raise TypeError(f"{key} must be a non-empty string")
        return value
    if key in _RUN_ID_INT_KEYS:
        if type(value) is not int:
            raise TypeError(f"{key} must be an int")
        return value
    if key in _RUN_ID_WINDOW_KEYS:
        if value is not None and type(value) is not int:
            raise TypeError(f"{key} must be an int or None")
        return value
    if key == "slippage_mult":
        if type(value) not in (int, float):
            raise TypeError("slippage_mult must be a number")
        mult = float(value)
        if not math.isfinite(mult):
            raise ValueError("slippage_mult must be finite")
        # The receipt keeps the multiplier as a float, so 1 and 1.0 name one run.
        return mult
    raise KeyError(key)


def compute_run_id(
    *,
    pack_sha256: str,
    data_manifest_sha256: str,
    engine_version: str,
    fee_bps: int,
    slippage_bps: int,
    slippage_mult: float,
    from_ms: int | None,
    to_ms: int | None,
    holdout_from_ms: int | None,
    holdout_to_ms: int | None,
    venue: str,
    pair: str,
    tf: str,
) -> str:
    """Return a research run's id: hex sha256 over its 13 canonical inputs.

    The inputs are serialized with ``canonical_receipt_bytes``, so identical
    inputs give the identical id in any process and any input change gives
    a new one. Every input must be resolved: only the four window bounds
    may be ``None``, meaning the request did not send that bound. A wrong
    type raises instead of being coerced.

    How the job layer fills a run record (``build_run_record``):

      * ``pack_sha256`` is the receipt identity,
        ``backtest.receipt.pack_sha256(strip_editor(pack))``, and
        ``data_manifest_sha256`` is the sha256 of the dataset CSV bytes.
        The default runner resolves both itself before the run, so a failed
        run still records them and counts toward "variants tried".
      * ``run_id`` is null unless all 13 inputs are known. A window bound
        the request did not send stays null and counts as known.
      * A job cancelled mid-run keeps the inputs it resolved; its
        ``receipt_canonical_sha256`` is null because no result is stored.
    """

    values = {
        "pack_sha256": pack_sha256,
        "data_manifest_sha256": data_manifest_sha256,
        "engine_version": engine_version,
        "fee_bps": fee_bps,
        "slippage_bps": slippage_bps,
        "slippage_mult": slippage_mult,
        "from_ms": from_ms,
        "to_ms": to_ms,
        "holdout_from_ms": holdout_from_ms,
        "holdout_to_ms": holdout_to_ms,
        "venue": venue,
        "pair": pair,
        "tf": tf,
    }
    canonical = {key: _run_input_value(key, values[key]) for key in RUN_ID_INPUT_KEYS}
    return hashlib.sha256(canonical_receipt_bytes(canonical)).hexdigest()


def compute_portfolio_run_id(inputs: dict) -> str:
    """Return a research.portfolio's run id: hex sha256 over its canonical inputs.

    ``inputs`` is ``research_portfolio.run_id_inputs``: the packs in declared
    order (each pack's receipt identity, the sha256 of the dataset bytes it
    read and its market), the starting capital as the exact decimal text the
    engine ran with, the fee, slippage and multiplier, the window and the
    engine version. Serialized with ``canonical_receipt_bytes``, as a single
    run's id is, so the same inputs name the same portfolio in any process,
    and another order or another capital names another one.
    """

    return hashlib.sha256(canonical_receipt_bytes(inputs)).hexdigest()


def build_run_record(
    *,
    state: str,
    request: dict,
    identity: dict | None,
    receipt: dict | None,
    receipt_digest: str | None,
    window_pin: dict | None = None,
    holdout_reveal: dict | None = None,
) -> dict:
    """Build the terminal run record stored as ``run`` in the job file.

    ``identity`` holds what the runner resolved (only keys it resolved are
    present); ``receipt`` is the run's own receipt when it completed and
    overrides ``identity`` for the inputs it states. Fields the run never
    resolved are null, never guessed, and ``run_id`` is null unless every
    input is known (see ``compute_run_id``).

    The agent research tools (``krellbot.agent.tools_research``) build their
    in-process runs' records here too, so the same inputs name the same run
    whether a web job or an agent ran it.

    A confirmation run (``confirmation: true``) echoes it and carries
    ``holdout_reveal``: whether it was recorded as a reveal of the locked
    holdout, with that reveal's running count and time, and ``tf``, the
    timeframe of the lock it revealed (the pack's, whatever timeframe the
    run scored). Any other run's record keeps its shape.
    """

    known: dict[str, Any] = {}
    if isinstance(identity, dict):
        for key in RUN_ID_INPUT_KEYS:
            if key in identity:
                try:
                    known[key] = _run_input_value(key, identity[key])
                except (TypeError, ValueError):
                    continue
    if isinstance(receipt, dict):
        for key in _RECEIPT_RUN_INPUT_KEYS:
            if key not in receipt:
                continue
            try:
                known[key] = _run_input_value(key, receipt[key])
            except (TypeError, ValueError):
                known.pop(key, None)

    strategy_id = identity.get("strategy_id") if isinstance(identity, dict) else None
    if not isinstance(strategy_id, str) or not strategy_id:
        strategy_id = None
    elif isinstance(receipt, dict) and identity.get("pack_sha256") != known.get("pack_sha256"):
        # The run scored other pack bytes than the job layer read: not this id.
        strategy_id = None

    # The default runner prefers ``pack_path``; a revision is echoed only when it was the source.
    revision_id = request.get("revision_id")
    if not isinstance(revision_id, str) or not revision_id or request.get("pack_path"):
        revision_id = None

    echo: dict[str, Any] = {"revision_id": revision_id, "strategy_id": strategy_id}
    # A run that named a window pin echoes it; an unpinned run's echo is unchanged.
    pin_id = request.get("pin_id")
    pinned = is_valid_pin_id(pin_id)
    if pinned:
        echo["pin_id"] = pin_id
    confirmation = request.get("confirmation") is True
    if confirmation:
        echo["confirmation"] = True

    complete = len(known) == len(RUN_ID_INPUT_KEYS)
    record = {
        "schema_version": RUN_RECORD_SCHEMA_VERSION,
        "run_id": compute_run_id(**known) if complete else None,
        "inputs": {key: known.get(key) for key in RUN_ID_INPUT_KEYS},
        "receipt_canonical_sha256": receipt_digest,
        "request": echo,
        "state": state,
    }
    if pinned:
        # Whether this run's window is now the one pinned under ``pin_id``.
        # Only a run that succeeds records a pin; a failed or cancelled one
        # leaves the pin file as it was.
        record["window_pin"] = dict(window_pin) if isinstance(window_pin, dict) else {"recorded": False, "note": None}
    if confirmation:
        # Only a confirmation run that succeeds is recorded as a reveal.
        record["holdout_reveal"] = (
            dict(holdout_reveal)
            if isinstance(holdout_reveal, dict)
            else {"recorded": False, "count": None, "revealed_at": None, "tf": None}
        )
    return record


def _window_pin_refusal(exc: WindowPinChanged | WindowPinsUnreadable) -> dict:
    """The job refusal for a window pin the store refuses (M29.2's codes and words)."""

    if isinstance(exc, WindowPinChanged):
        return {"code": CODE_WINDOW_CHANGED, "message": str(exc)}
    return {"code": CODE_WINDOW_PINS_UNREADABLE, "message": str(exc)}


def _record_text(record: Any, section: str, key: str) -> str | None:
    """Read one non-empty string from a stored run record, or ``None``."""

    if not isinstance(record, dict):
        return None
    part = record.get(section)
    if not isinstance(part, dict):
        return None
    value = part.get(key)
    return value if isinstance(value, str) and value else None


def _pack_identity(path: Path, pack: dict | None = None) -> dict:
    """Resolve a pack file's receipt identity and strategy id, or nothing.

    ``pack_sha256`` is the receipt's identity: canonical JSON of the
    editor-stripped pack (``backtest.receipt.pack_sha256``), never the
    file's raw-byte hash. A file that is not a JSON object resolves nothing.
    A saved revision's ``pack``, already read and checked against its id
    (``_resolve_pack_path``), is used instead of reading ``path`` again.
    """

    from krellbot.backtest.receipt import pack_sha256
    from krellbot.strategy_ir.v1 import strip_editor

    if pack is None:
        try:
            pack = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    if not isinstance(pack, dict):
        return {}
    out: dict = {"pack_sha256": pack_sha256(strip_editor(pack))}
    strategy_id = pack.get("id")
    if isinstance(strategy_id, str) and strategy_id:
        out["strategy_id"] = strategy_id
    return out


def _pack_markets(pack_path: Any, pack: dict | None = None) -> list[tuple[str, str]]:
    """The ``(venue, pair)`` markets a pack file names, in order; none when it cannot say.

    A saved revision's checked ``pack`` is used instead of reading ``pack_path`` again.
    """

    if not pack_path:
        return []
    if pack is None:
        try:
            pack = json.loads(Path(str(pack_path)).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
    markets = pack.get("markets") if isinstance(pack, dict) else None
    if not isinstance(markets, list):
        return []
    return [
        (m["venue"], m["pair"])
        for m in markets
        if isinstance(m, dict)
        and isinstance(m.get("venue"), str)
        and m["venue"]
        and isinstance(m.get("pair"), str)
        and m["pair"]
    ]


def _market_words(markets: list[tuple[str, str]]) -> str:
    return ", ".join(f"{venue} {pair}" for venue, pair in markets)


def _resolve_market(pack_path: Any, venue: Any, pair: Any, pack: dict | None = None) -> tuple[str, Any, dict | None]:
    """The venue and pair a research request runs, or a plain-words refusal.

    A request that names a venue keeps it. One that names none runs the pack's
    only market; a pack with several markets needs one named (a ``pair`` that
    matches exactly one market names it). A venue the pack has no market for is
    refused with the pack's markets named. A pack that names no markets resolves
    nothing here: the research run refuses that pack in its own words. A saved
    revision's checked ``pack`` is read instead of ``pack_path``.
    """

    markets = _pack_markets(pack_path, pack)
    venue_text = venue if isinstance(venue, str) and venue else ""
    pair_text = pair if isinstance(pair, str) and pair else None
    if not markets:
        return venue_text, pair, None
    if venue_text:
        if not any(v == venue_text for v, _ in markets):
            return (
                venue_text,
                pair,
                {
                    "code": "pack_has_no_market",
                    "message": f"This strategy has no market on {venue_text}. Its markets: {_market_words(markets)}.",
                },
            )
        return venue_text, pair, None
    candidates = [m for m in markets if pair_text is None or m[1] == pair_text]
    if not candidates:
        return (
            "",
            pair,
            {
                "code": "pack_has_no_market",
                "message": f"This strategy has no market for {pair_text}. Its markets: {_market_words(markets)}.",
            },
        )
    if len(set(candidates)) > 1:
        return (
            "",
            pair,
            {
                "code": "pack_has_several_markets",
                "message": f"This strategy trades on several markets: {_market_words(markets)}. Pick one.",
            },
        )
    return candidates[0][0], candidates[0][1], None


def _dataset_identity(path: Path) -> dict:
    """Resolve a dataset CSV's manifest digest (sha256 of its bytes), or nothing."""

    from krellbot.data.cache import sha256_bytes

    try:
        body = path.read_bytes()
    except OSError:
        return {}
    return {"data_manifest_sha256": sha256_bytes(body)}


def _resolve_dataset_id(home: Path, dataset_id: Any, dataset_csv: Any) -> tuple[Any, dict | None]:
    """Resolve a ``dataset_id`` to its catalog fixture CSV path.

    Returns ``(resolved_csv, refusal)``. ``refusal`` is ``None`` on a
    successful resolution. A truthy non-string ``dataset_id`` is not
    coerced into a path: it returns ``invalid_dataset``.
    """

    if dataset_id is None or (isinstance(dataset_id, str) and not dataset_id):
        return dataset_csv, None
    if not isinstance(dataset_id, str):
        refusal = {"code": CODE_INVALID_DATASET, "message": "dataset_id must be a string"}
        return None, refusal

    catalog_path = home / DATASET_CATALOG_FILENAME
    if not catalog_path.exists():
        refusal = {"code": CODE_INVALID_DATASET, "message": "dataset catalog not found"}
        return None, refusal
    try:
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        refusal = {"code": CODE_INVALID_DATASET, "message": "dataset catalog unreadable"}
        return None, refusal
    if not isinstance(catalog, dict):
        refusal = {"code": CODE_INVALID_DATASET, "message": "dataset catalog malformed"}
        return None, refusal

    resolved = catalog.get(dataset_id)
    if not isinstance(resolved, str) or not resolved:
        refusal = {"code": CODE_INVALID_DATASET, "message": f"dataset_id {dataset_id!r} not in catalog"}
        return None, refusal

    if isinstance(dataset_csv, str) and dataset_csv and dataset_csv != resolved:
        refusal = {
            "code": CODE_INVALID_DATASET,
            "message": "dataset_csv does not match the catalog fixture",
        }
        return None, refusal

    return resolved, None


def _coerce_starting_cash(value: Any) -> tuple[Decimal, dict | None]:
    """Validate ``value`` at the job boundary and return a Decimal or refusal.

    A missing ``value`` defaults to ``Decimal(10000)``. Any other type —
    bool, list, dict, bytes, etc. — is rejected with ``invalid_starting_cash``.
    Strings must parse as a finite, positive Decimal: ``"abc"``, ``"NaN"``,
    ``"Infinity"``, ``"-5"``, ``"0"`` all refuse. ``True`` (bool) refuses
    because Python treats it as an int subclass but never as money.
    """
    from decimal import Decimal as _Decimal

    if value is None:
        return _Decimal(10000), None
    if type(value) is bool:
        return _Decimal(0), {
            "code": CODE_INVALID_STARTING_CASH,
            "message": "starting_cash must be a number or numeric string",
        }
    if isinstance(value, int):
        if value <= 0:
            return _Decimal(0), {
                "code": CODE_INVALID_STARTING_CASH,
                "message": "starting_cash must be greater than zero",
            }
        return _Decimal(value), None
    if isinstance(value, float):
        if value <= 0 or not math.isfinite(value):
            return _Decimal(0), {
                "code": CODE_INVALID_STARTING_CASH,
                "message": "starting_cash must be a finite number greater than zero",
            }
        return _Decimal(str(value)), None
    if isinstance(value, str):
        try:
            parsed = _Decimal(value)
        except (ArithmeticError, ValueError, TypeError):
            return _Decimal(0), {
                "code": CODE_INVALID_STARTING_CASH,
                "message": "starting_cash must be a numeric string",
            }
        if not parsed.is_finite() or parsed <= 0:
            return _Decimal(0), {
                "code": CODE_INVALID_STARTING_CASH,
                "message": "starting_cash must be a finite number greater than zero",
            }
        return parsed, None
    return _Decimal(0), {
        "code": CODE_INVALID_STARTING_CASH,
        "message": "starting_cash must be a number or numeric string",
    }


def _sweep_coverage(coverage: Any, sweep_digest: str) -> dict | None:
    """A trial's coverage when it read the sweep's own bytes; ``None`` for any other bytes."""

    if isinstance(coverage, dict) and coverage.get("data_manifest_sha256") == sweep_digest:
        return coverage
    return None


def _overlaps(window: Any, lock: Any) -> bool:
    """Whether a trial's scored ``(first_ms, last_ms)`` reaches ``lock``'s bounds (``research.holdout``)."""

    try:
        assert_disjoint(window[0], window[1], lock.holdout_from_ms, lock.holdout_to_ms)
    except HoldoutOverlap:
        return True
    return False


def _trace_window(detail: Any) -> tuple[int, int] | None:
    """The first and last bar a run's decision trace names; ``None`` when it names none."""

    trace = detail.get("trace") if isinstance(detail, dict) else None
    if not isinstance(trace, list) or not trace:
        return None
    first = trace[0].get("bar_ts") if isinstance(trace[0], dict) else None
    last = trace[-1].get("bar_ts") if isinstance(trace[-1], dict) else None
    if type(first) is not int or type(last) is not int:
        return None
    return first, last


@dataclass(frozen=True)
class _GridSetup:
    """What a research.sweep or a research.walk_forward resolves once, before its first trial.

    ``request`` is the shared ``ResearchRequest`` (strategy, dataset, market,
    window, holdout bounds, starting cash), ``identity`` the run inputs the
    job layer resolved for it, ``pack`` the pack linted in full, ``digest``
    the sha256 of the dataset bytes every trial must score, and ``payload``
    the strategy source each run record echoes (never a dataset path).
    """

    request: Any
    identity: dict
    pack: dict
    digest: str
    payload: dict


def _stopped_outcome(identity: dict, resolved: dict | None) -> dict:
    """The outcome of a default run a cancel stopped early.

    ``resolved`` is what the research run had resolved at the last phase
    boundary it reached (``None`` when it never started). Its run inputs go
    into ``identity``, so the run record names the run that stopped, and its
    coverage is kept as a failed run's would be. No receipt, result or
    window pin comes from a stopped run.
    """

    from krellbot.application.research import RESOLVED_RUN_INPUT_KEYS

    outcome: dict = {"ok": False, "code": JOB_STATE_CANCELLED, "message": CANCELLED_BEFORE_DONE_MESSAGE}
    if not isinstance(resolved, dict):
        return outcome
    run_inputs = resolved.get("run_inputs")
    if isinstance(run_inputs, dict):
        for key in RESOLVED_RUN_INPUT_KEYS:
            if run_inputs.get(key) is not None:
                identity[key] = run_inputs[key]
    coverage = resolved.get("coverage")
    if isinstance(coverage, dict):
        # As for a completed run: the record names the bytes the run read.
        identity["data_manifest_sha256"] = coverage["data_manifest_sha256"]
        outcome["coverage"] = coverage
    return outcome


# ---------------------------------------------------------------------------
# Event buffer
# ---------------------------------------------------------------------------


class EventBuffer:
    """Thread-safe bounded ring buffer of :class:`EventV1`.

    The buffer is the M1 source for SSE replay. It is not the ledger:
    authoritative state lives on disk, and a client that misses a window
    may receive a ``resync_required`` and a fresh snapshot query.

    A separate asyncio lock is used inside the buffer; callers that hold
    the :class:`JobManager` lock must not re-enter the buffer's lock from
    elsewhere in a way that would invert the order. The manager itself
    only acquires the buffer lock *while already holding* the manager
    lock, so no cycle is possible.
    """

    def __init__(self, limit: int = EVENT_BUFFER_LIMIT) -> None:
        self._limit = int(limit)
        self._events: list[EventV1] = []
        self._lock = threading.Lock()
        self._seq = 0

    def append(self, *, kind: str, subject_id: str, payload: dict) -> EventV1:
        with self._lock:
            self._seq += 1
            event = EventV1(
                schema_version=SCHEMA_VERSION,
                seq=self._seq,
                event_id=str(self._seq),
                kind=kind,
                occurred_at=_now_iso(),
                subject_id=subject_id,
                payload=dict(payload),
            )
            self._events.append(event)
            if len(self._events) > self._limit:
                self._events = self._events[-self._limit :]
            return event

    def replay(self, last_event_id: int | None) -> list[EventV1]:
        """Return the events to replay for ``last_event_id``.

        With ``last_event_id=None`` every retained event is returned. With
        an integer, only events with ``seq > last_event_id`` are returned.
        """

        with self._lock:
            events = list(self._events)
        if last_event_id is None:
            return events
        return [e for e in events if e.seq > int(last_event_id)]

    def oldest_seq(self) -> int | None:
        """Return the smallest seq still retained, or ``None`` if empty."""

        with self._lock:
            return self._events[0].seq if self._events else None

    def is_gap(self, last_event_id: int) -> bool:
        """Return True if ``last_event_id`` is older than the oldest retained event."""

        with self._lock:
            if not self._events:
                return False
            return int(last_event_id) < self._events[0].seq

    def is_empty(self) -> bool:
        with self._lock:
            return not self._events


# ---------------------------------------------------------------------------
# Job manager
# ---------------------------------------------------------------------------


RunnerFn = Callable[[dict], Any]


class QueueFull(Exception):
    """Raised when the manager cannot accept a new job."""

    def __init__(self, code: str = JOB_ERROR_QUEUE_FULL, message: str | None = None) -> None:
        self.code = code
        self.message = message or "queue is full"
        super().__init__(self.message)


class JobCancelled(Exception):
    """Raised by ``JobControl.stop_if_cancelled`` to stop a runner at a checkpoint."""


class _PortfolioTimeLimit(Exception):
    """A research.portfolio reached the wall-time limit before its backtest (``_run_portfolio``)."""


class JobControl:
    """A job's cancel flag and progress reporter, for the job's own runner.

    The manager hands one to the default runner; a ``runner(request)`` a
    caller injects is still called with the request alone. The runner checks
    ``cancel_requested`` (or calls ``stop_if_cancelled``) between phases, and
    a multi-run kind between its members, trials or folds; it never cuts a
    single ``Backtester.run()`` short. Stopping early is always safe: a
    cancelled job stores no result, whatever the runner returns.

    ``report(done, total, unit)`` sets the job's JobV1 ``progress`` to
    ``{"done", "total", "unit"}`` and says whether it did. It refuses (and
    changes nothing) when the job is not running or a cancel was requested,
    when ``done`` would not move forward, when ``total`` or ``unit`` differ
    from the first report, and when ``done`` would reach ``total``: only the
    worker finishes progress, in the same step that stores the result.
    """

    def __init__(self, manager: JobManager, job_id: str) -> None:
        self._manager = manager
        self._job_id = job_id

    @property
    def job_id(self) -> str:
        """The id of the job this control belongs to (the manager's own, never request text)."""

        return self._job_id

    def cancel_requested(self) -> bool:
        return self._manager._cancel_requested(self._job_id)

    def stop_if_cancelled(self) -> None:
        if self.cancel_requested():
            raise JobCancelled(self._job_id)

    def report(self, done: int, total: int, unit: str) -> bool:
        return self._manager._report_progress(self._job_id, done, total, unit)


@dataclass
class _InternalJob:
    """Mutable internal record for one in-flight or terminal job."""

    id: str
    kind: str
    correlation_id: str
    created_at: str
    request: dict = field(default_factory=dict)
    job: JobV1 = field(default_factory=lambda: JobV1(state=JOB_STATE_QUEUED))
    cancel_event: threading.Event = field(default_factory=threading.Event)
    # Stored only on success. ``None`` for queued, running, cancelling,
    # cancelled, and failed jobs. The result route reads this directly.
    result: dict | None = None
    # The run record, set once the job reaches a terminal state (any of
    # them). ``None`` before that, and for jobs stored before records were
    # kept. Evidence only: never read to queue or replay a job.
    run: dict | None = None
    # The coverage manifest of the window the run scored, set at the
    # terminal state when the runner resolved that window (refusals after
    # it included); ``None`` otherwise. Evidence only, like ``run``.
    coverage: dict | None = None
    # Whether a pinned run's window was recorded (see ``_record_window_pin``);
    # ``None`` until the worker tried, and for runs that named no pin.
    window_pin: dict | None = None
    # A confirmation run's recorded reveal (see ``_record_holdout``); ``None``
    # until one is recorded, and for every other run.
    holdout_reveal: dict | None = None
    # A research.batch job's member run records, as its batch file holds
    # them, or a research.sweep job's trial and holdout run records, as its
    # results.json holds them; read only to count variants tried and to
    # compare holdout reveals. Empty for every other job.
    member_runs: list = field(default_factory=list)

    def snapshot(self) -> JobV1:
        return copy.deepcopy(self.job)

    def is_cancel_requested(self) -> bool:
        return self.cancel_event.is_set()

    def result_snapshot(self) -> dict | None:
        """Return a deep copy of the stored result, or ``None``."""

        if self.result is None:
            return None
        return copy.deepcopy(self.result)


def _sweep_file_text(path: Path) -> str:
    """A sweep store file's text (a test may hold a read here)."""

    return path.read_text(encoding="utf-8")


class JobManager:
    """Owns the bounded queue and workers for one FastAPI app.

    The default runner delegates to ``ResearchService(home=home).run(request)``
    and gets the job's ``JobControl``; tests inject their own one-argument
    runner so queue, cancel, and concurrency proofs do not need a network or
    a real backtest.
    """

    def __init__(
        self,
        *,
        home: Path,
        runner: RunnerFn | None = None,
        events: EventBuffer | None = None,
    ) -> None:
        self._home = Path(home)
        self._events = events if events is not None else EventBuffer()
        self._runner = runner
        self._jobs: dict[str, _InternalJob] = {}
        self._queue_order: list[str] = []
        workers = os.environ.get("KRELLBOT_RESEARCH_WORKERS", "")
        self._limit = int(workers) if workers in {"1", "2", "3", "4"} else MAX_RUNNING_JOBS
        self._queue_limit = MAX_QUEUED_JOBS * self._limit
        self._running: dict[str, None] = {}
        self._ready: list[str] = []  # synchronously reserved, not yet acquired by a worker
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._workers: list[threading.Thread] = []
        self._restore_jobs()

    def _persist_job(self, internal: _InternalJob) -> None:
        """Persist observable evidence, never a request to replay on restart."""
        directory = self._home / "research-jobs"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        payload = {
            "job": internal.job.to_dict(),
            "result": internal.result,
            "run": internal.run,
            "coverage": internal.coverage,
        }
        atomic_write(directory / f"{internal.id}.json", json.dumps(payload).encode("utf-8"))

    def _record_run(self, internal: _InternalJob, *, outcome: Any = None, identity: dict | None = None) -> None:
        """Attach the run record for the terminal state ``internal`` has just reached.

        The receipt of a completed run (``outcome``) states most inputs; a
        job cancelled mid-run keeps them, but only a succeeded job, whose
        result is stored, names its ``receipt_canonical_sha256``.
        """

        if internal.kind in DATA_JOB_KINDS:
            # A data job is no research run: it has no run record to keep.
            internal.run = None
            return
        receipt: dict | None = None
        digest: str | None = None
        if isinstance(outcome, dict) and outcome.get("ok") is True and isinstance(outcome.get("legacy_receipt"), dict):
            receipt = outcome["legacy_receipt"]
            claimed = outcome.get("receipt_canonical_sha256")
            if internal.job.state == JOB_STATE_SUCCEEDED and internal.result is not None and isinstance(claimed, str):
                try:
                    actual = receipt_canonical_sha256(receipt)
                except (TypeError, ValueError):
                    actual = None
                # Only a digest that names the stored receipt is recorded.
                digest = claimed if claimed == actual else None
        internal.run = build_run_record(
            state=internal.job.state,
            request=internal.request,
            identity=identity,
            receipt=receipt,
            receipt_digest=digest,
            window_pin=internal.window_pin,
            holdout_reveal=internal.holdout_reveal,
        )

    def _model_rows(self, internal: _InternalJob) -> list[dict]:
        """Bind declarations to scored runs, in ledger order. Never label unscored rows."""
        if internal.kind == JOB_KIND_RESEARCH_PORTFOLIO:
            doc = self._read_portfolio(internal.id)
            if not doc or doc.get("status") != STATUS_SCORED:
                return []
            inputs = doc["run_inputs"]
            if compute_portfolio_run_id(inputs) != doc["run_id"]:
                return []
            # One row per ledger: a pooled study's pools, each at its own run id and interval.
            return [
                {
                    "run_id": ledger["run_id"],
                    "receipt_canonical_sha256": None,
                    "model": fill_model("next_open", ledger["run_inputs"]["packs"][0]["tf"]),
                }
                for ledger in scored_ledgers(doc)
            ]

        if internal.kind == JOB_KIND_RESEARCH_BATCH:
            batch = self._read_batch(internal.id) or {}
            for member in batch["members"]:
                if member["status"] == "ok" and (
                    receipt_canonical_sha256(member["receipt"]) != member["run"]["receipt_canonical_sha256"]
                ):
                    return []
            runs = self._member_runs(batch)
        elif internal.kind == JOB_KIND_RESEARCH_SWEEP:
            runs = self._sweep_runs(internal.id)
        elif internal.kind == JOB_KIND_RESEARCH_WALK_FORWARD:
            runs = self._walk_forward_runs(internal.id)
        else:
            runs = [internal.run]
        rows = []
        for run in runs:
            if not isinstance(run, dict) or run.get("state") != JOB_STATE_SUCCEEDED:
                continue
            inputs = run["inputs"]
            digest = run["receipt_canonical_sha256"]
            if compute_run_id(**inputs) != run["run_id"]:
                return []
            if internal.kind == JOB_KIND_RESEARCH_BACKTEST and (
                not internal.result or digest != receipt_canonical_sha256(internal.result["legacy_receipt"])
            ):
                return []
            rows.append(
                {
                    "run_id": run["run_id"],
                    "receipt_canonical_sha256": digest,
                    "model": fill_model("next_open", inputs["tf"]),
                }
            )
        return rows

    def _model_receipt(self, internal: _InternalJob, *, record: bool = False) -> list[dict] | None:
        """Keep legacy receipt bytes intact. Read only an exact match with the recorded assumptions."""
        if internal.kind not in SUPPORTED_JOB_KINDS or _SIDE_CAR_JOB_ID.fullmatch(internal.id) is None:
            return None
        path = self._home / "research-fill-models" / f"{internal.id}.json"
        try:
            rows = self._model_rows(internal)
            if not rows:
                return None
            encoded = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode("utf-8")
            if record:
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                atomic_write(path, encoded)
            else:
                with path.open("rb") as stream:
                    if stream.read(len(encoded) + 1) != encoded:
                        return None
            return rows
        except (OSError, TypeError, ValueError, IndexError, KeyError, OverflowError, RecursionError):
            return None

    def fill_models_for(self, job_id: str) -> list[dict] | None:
        """Terminal records are immutable. Verify outside the manager lock."""
        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None or internal.job.state not in JOB_STATES_TERMINAL:
                return None
        return self._model_receipt(internal)

    def _costs_path(self, job_id: str) -> Path | None:
        if _SIDE_CAR_JOB_ID.fullmatch(job_id) is None:
            return None
        return self._home / COSTS_DIRNAME / f"{job_id}.json"

    def _persist_costs(self, internal: _InternalJob, costs: dict) -> None:
        """Write the research costs side-car for a succeeded job.

        The side-car is evidence beside the stored result, not part of it:
        a failed write leaves the result untouched and the costs route
        reports the costs unavailable.
        """
        path = self._costs_path(internal.id)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            atomic_write(path, json.dumps(costs).encode("utf-8"))
        except (OSError, TypeError, ValueError):
            return

    def _analytics_path(self, job_id: str) -> Path | None:
        if _SIDE_CAR_JOB_ID.fullmatch(job_id) is None:
            return None
        return self._home / ANALYTICS_DIRNAME / f"{job_id}.json"

    def _study_path(self, job_id: str) -> Path | None:
        if not isinstance(job_id, str) or _SIDE_CAR_JOB_ID.fullmatch(job_id) is None:
            return None
        return self._home / "research-statistics" / f"{job_id}.sha256"

    def _persist_study_evidence(self, internal: _InternalJob, inputs: str) -> None:
        path = self._study_path(internal.id)
        run = internal.run
        if path is None or not run or not run.get("run_id") or not run.get("receipt_canonical_sha256"):
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            atomic_write(path, study_binding(internal.id, run["run_id"], run["receipt_canonical_sha256"], inputs))
        except OSError:
            # No commitment means no study. The receipt and analytics still stand.
            return

    def study_evidence_for(self, job_id: str) -> bytes | None:
        """Read only the independent commitment written when the job succeeded."""
        path = self._study_path(job_id)
        if path is None:
            return None
        try:
            with path.open("rb") as stream:
                value = stream.read(65)
            return value if len(value) == 64 else None
        except OSError:
            return None

    def _persist_analytics(self, internal: _InternalJob, analytics: dict) -> None:
        """Write the trade list and risk metrics side-car for a succeeded job.

        It names the job, its run id (the M29.1 run record, already attached)
        and the receipt it describes. Evidence beside the stored result, never
        part of it: a failed write leaves the result untouched and the route
        reports the analytics unavailable.
        """
        path = self._analytics_path(internal.id)
        if path is None:
            return
        run = internal.run if isinstance(internal.run, dict) else {}
        payload = {
            **analytics,
            "job_id": internal.id,
            "run_id": run.get("run_id"),
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            atomic_write(path, json.dumps(payload).encode("utf-8"))
        except (OSError, TypeError, ValueError):
            return

    def _batch_path(self, job_id: str) -> Path | None:
        if not isinstance(job_id, str) or _SIDE_CAR_JOB_ID.fullmatch(job_id) is None:
            return None
        return self._home / BATCHES_DIRNAME / f"{job_id}.json"

    def _persist_batch(self, job_id: str, document: dict) -> bool:
        """Write a research.batch job's batch file; whether it was written.

        The file lives outside ``research-jobs/`` and is rewritten whole, by
        an atomic write, each time a member is recorded.
        """
        path = self._batch_path(job_id)
        if path is None:
            return False
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            atomic_write(path, json.dumps(document).encode("utf-8"))
        except (OSError, TypeError, ValueError):
            return False
        return True

    def _read_batch(self, job_id: str) -> dict | None:
        """A research.batch job's batch file, when it is readable and names that job."""
        path = self._batch_path(job_id)
        if path is None:
            return None
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(document, dict) or document.get("job_id") != job_id:
            return None
        return document

    @staticmethod
    def _member_runs(document: dict | None) -> list:
        """The run records a batch file's members carry."""
        members = document.get("members") if isinstance(document, dict) else None
        if not isinstance(members, list):
            return []
        return [member["run"] for member in members if isinstance(member, dict) and isinstance(member.get("run"), dict)]

    def _sweep_dir(self, job_id: str) -> Path | None:
        """``<home>/research-sweeps/<job_id>/``, built only from a well-formed job id."""
        if not isinstance(job_id, str) or _SIDE_CAR_JOB_ID.fullmatch(job_id) is None:
            return None
        return self._home / SWEEPS_DIRNAME / job_id

    def _persist_sweep(self, job_id: str, ledger: dict, results: dict) -> bool:
        """Write a research.sweep job's ledger, then its results; whether both were written.

        Both live outside ``research-jobs/`` and are rewritten whole, each by
        an atomic write, as each trial is recorded. The ledger goes first, so
        it is never behind the results.
        """
        directory = self._sweep_dir(job_id)
        if directory is None:
            return False
        try:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            atomic_write(directory / LEDGER_FILENAME, json.dumps(ledger).encode("utf-8"))
            atomic_write(directory / RESULTS_FILENAME, json.dumps(results).encode("utf-8"))
        except (OSError, TypeError, ValueError):
            return False
        return True

    def _read_sweep(self, job_id: str) -> tuple[dict, dict] | None:
        """A research.sweep job's ``(ledger, results)``, when both are readable and name that job."""
        directory = self._sweep_dir(job_id)
        if directory is None:
            return None
        documents: list[dict] = []
        for name in (LEDGER_FILENAME, RESULTS_FILENAME):
            try:
                document = json.loads((directory / name).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            if not isinstance(document, dict) or document.get("job_id") != job_id:
                return None
            documents.append(document)
        return documents[0], documents[1]

    def _sweep_runs(self, job_id: str) -> list:
        """The run records a sweep's results hold, for variants tried; none when unreadable."""
        stored = self._read_sweep(job_id)
        return run_records(stored[1]) if stored is not None else []

    def _persist_walk_forward(self, job_id: str, ledger: dict, document: dict) -> bool:
        """Write a research.walk_forward job's ledger, then its folds; whether both were written.

        Both live in the sweep store (``<home>/research-sweeps/<job_id>/``),
        outside ``research-jobs/``, and are rewritten whole, each by an atomic
        write, as each trial and each out-of-sample run is recorded. The
        ledger goes first, so it is never behind the folds. An expanded fold
        writes them at its boundaries, and a progress file after each trial
        (``fold_progress``).
        """
        directory = self._sweep_dir(job_id)
        if directory is None:
            return False
        try:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            atomic_write(directory / LEDGER_FILENAME, json.dumps(ledger).encode("utf-8"))
            atomic_write(directory / WALK_FORWARD_FILENAME, json.dumps(document).encode("utf-8"))
        except (OSError, TypeError, ValueError):
            return False
        return True

    def _read_walk_forward(self, job_id: str) -> tuple[dict, dict] | None:
        """A research.walk_forward job's ``(ledger, folds document)``, when both are readable and name that job.

        An expanded walk-forward is read twice (``_read_expanded_again``).
        """
        directory = self._sweep_dir(job_id)
        if directory is None:
            return None
        texts: dict[str, str] = {}
        documents: list[dict] = []
        for name in (LEDGER_FILENAME, WALK_FORWARD_FILENAME):
            try:
                texts[name] = _sweep_file_text(directory / name)
                document = json.loads(texts[name])
            except (OSError, ValueError):
                return None
            if not isinstance(document, dict) or document.get("job_id") != job_id:
                return None
            documents.append(document)
        if documents[1].get("profile") != EXPANDED_PROFILE:
            return documents[0], documents[1]
        return self._read_expanded_again(directory, job_id, texts, documents[0], documents[1])

    def _read_expanded_again(
        self, directory: Path, job_id: str, texts: dict[str, str], ledger: dict, document: dict
    ) -> tuple[dict, dict] | None:
        """An expanded walk-forward's ``(ledger, folds document)``, its fold in flight extended by its progress files.

        A running job deletes progress files after each full save, and writes
        the ledger before the folds. So the progress files of the fold in
        flight are read after the first read (``fold_progress.read_blocks``),
        and then the folds and then the ledger are read again and used. A
        file missed because a full save deleted it was in that save, which
        the second read holds; the ledger read last is never behind the
        folds. So a read never shows fewer trials or records than one that
        ended before it began, with no clock, retry or lock. A bad progress
        file is ignored (``fold_progress``); only a full save this cannot
        read is refused, as above.
        """
        try:
            blocks = fold_progress.read_blocks(directory, document) if document.get("complete") is not True else None
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
            return None
        first = {LEDGER_FILENAME: ledger, WALK_FORWARD_FILENAME: document}
        again: dict[str, dict] = {}
        for name in (WALK_FORWARD_FILENAME, LEDGER_FILENAME):
            try:
                text = _sweep_file_text(directory / name)
                # Unchanged since the first read, which nothing has changed yet: used without parsing again.
                again[name] = first[name] if text == texts[name] else json.loads(text)
            except (OSError, ValueError):
                return None
            if not isinstance(again[name], dict) or again[name].get("job_id") != job_id:
                return None
        ledger, document = again[LEDGER_FILENAME], again[WALK_FORWARD_FILENAME]
        if document.get("complete") is not True:
            try:
                fold_progress.recover(ledger, document, blocks)
            except (ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
                return None
        return ledger, document

    def _walk_forward_runs(self, job_id: str) -> list:
        """The run records a walk-forward's folds hold, for variants tried; none when unreadable."""
        stored = self._read_walk_forward(job_id)
        return walk_forward_run_records(stored[1]) if stored is not None else []

    def _portfolio_path(self, job_id: str) -> Path | None:
        """``<home>/research-portfolios/<job_id>.json``, built only from a well-formed job id."""
        if not isinstance(job_id, str) or _SIDE_CAR_JOB_ID.fullmatch(job_id) is None:
            return None
        return self._home / PORTFOLIOS_DIRNAME / f"{job_id}.json"

    def _persist_portfolio(self, job_id: str, document: dict) -> bool:
        """Write a research.portfolio job's side-car, outside ``research-jobs/``; whether it was written."""
        path = self._portfolio_path(job_id)
        if path is None:
            return False
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            atomic_write(path, json.dumps(document).encode("utf-8"))
        except (OSError, TypeError, ValueError):
            return False
        return True

    def _read_portfolio(self, job_id: str) -> dict | None:
        """A research.portfolio job's side-car, when it is readable and names that job."""
        path = self._portfolio_path(job_id)
        if path is None:
            return None
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(document, dict) or document.get("job_id") != job_id:
            return None
        if not bound_pools(document, compute_portfolio_run_id):
            return None
        return document

    def _keep_portfolio(self, internal: _InternalJob, outcome: dict) -> dict | None:
        """Write a succeeding portfolio's scored side-car before the job reads succeeded; a refusal, or ``None``.

        Runs under the manager lock, after the cancel check, so a cancelled
        portfolio never stores its result. A side-car that cannot be written
        fails the job (``portfolio_not_saved``): its result would not be on record.
        """

        document = outcome.get("portfolio")
        if (
            not isinstance(document, dict)
            or document.get("job_id") != internal.id
            or document.get("status") != STATUS_SCORED
            # Never succeed with a result no reader could read back whole.
            or not bound_pools(document, compute_portfolio_run_id)
            or not self._persist_portfolio(internal.id, document)
        ):
            return {"code": CODE_PORTFOLIO_NOT_SAVED, "message": run_message(CODE_PORTFOLIO_NOT_SAVED)}
        return None

    def _end_portfolio(self, internal: _InternalJob, outcome: Any) -> None:
        """Record a portfolio that ended without scoring: no result, and the job's own code and words.

        Runs under the manager lock once the job's terminal state is set. The
        side-car keeps the declared order as far as the run resolved it (the
        request's, when it never started). A cancelled portfolio keeps no
        result, even one its runner had finished. Best effort: the job's
        state and error already say why.
        """

        if internal.kind != JOB_KIND_RESEARCH_PORTFOLIO or internal.job.state == JOB_STATE_SUCCEEDED:
            return
        document = outcome.get("portfolio") if isinstance(outcome, dict) else None
        if not isinstance(document, dict) or document.get("job_id") != internal.id:
            document = self._read_portfolio(internal.id) or new_portfolio_document(internal.id, internal.request)
        if internal.job.state == JOB_STATE_CANCELLED:
            status, code, message = STATUS_CANCELLED, None, None
        else:
            error = internal.job.error if isinstance(internal.job.error, dict) else {}
            status, code, message = STATUS_REFUSED, error.get("code"), error.get("message")
        self._persist_portfolio(internal.id, finished_document(document, status=status, code=code, message=message))

    def _start_portfolio(self, internal: _InternalJob) -> None:
        """List a new portfolio job's declared order in its side-car, as asked, before it runs."""
        if portfolio_request_refusal(internal.request) is None:
            self._persist_portfolio(internal.id, new_portfolio_document(internal.id, internal.request))

    def _start_batch(self, internal: _InternalJob) -> None:
        """List every member of a new batch job in its batch file, each ``not_run`` until it runs.

        A batch cancelled while queued keeps its members this way. A request
        the API would refuse writes nothing.
        """
        members = batch_members(internal.request)
        if members is not None:
            self._persist_batch(internal.id, new_batch_document(internal.id, members))

    def _restore_jobs(self) -> None:
        records = []
        for path in (self._home / "research-jobs").glob("*.json"):
            payload = json.loads(path.read_text(encoding="utf-8"))
            job = JobV1(**payload["job"])
            # Older files have no ``run`` or ``coverage``; both are evidence, never a replay request.
            run = payload.get("run")
            coverage = payload.get("coverage")
            internal = _InternalJob(
                id=job.id,
                kind=job.kind,
                correlation_id=job.correlation_id,
                created_at=job.created_at,
                job=job,
                result=payload["result"],
                run=run if isinstance(run, dict) else None,
                coverage=coverage if isinstance(coverage, dict) else None,
            )
            if internal.kind == JOB_KIND_RESEARCH_BATCH:
                # The members a batch recorded before it stopped, for variants tried.
                internal.member_runs = self._member_runs(self._read_batch(internal.id))
            elif internal.kind == JOB_KIND_RESEARCH_SWEEP:
                # The trials a sweep recorded before it stopped, for variants tried.
                internal.member_runs = self._sweep_runs(internal.id)
            elif internal.kind == JOB_KIND_RESEARCH_WALK_FORWARD:
                # Every fold's trials and out-of-sample runs it recorded, for variants tried.
                internal.member_runs = self._walk_forward_runs(internal.id)
            if job.state not in JOB_STATES_TERMINAL:
                job.state = JOB_STATE_INTERRUPTED
                job.finished_at = _now_iso()
                job.result_ref = None
                job.error = {
                    "code": "interrupted",
                    "message": "Workstation stopped before the job finished; submit a new run to retry.",
                }
                internal.result = None
                # The request is not persisted, so nothing the run resolved is known.
                self._record_run(internal)
                self._persist_job(internal)
            records.append(internal)
        for internal in sorted(records, key=lambda record: record.created_at):
            self._jobs[internal.id] = internal
        # No recovered job is queued or started; only a new explicit submission runs.

    def _fills_path(self, job_id: str) -> Path | None:
        if not isinstance(job_id, str) or _SIDE_CAR_JOB_ID.fullmatch(job_id) is None:
            return None
        return self._home / FILLS_DIRNAME / f"{job_id}.json"

    def _write_fills(self, job_id: str, fills: dict) -> None:
        """Persist a succeeded job's per-bar fills beside, never inside, its job record.

        A write failure leaves no side-car; the fills route then reports
        ``fills_unavailable`` instead of the job failing or fills being guessed.
        """
        path = self._fills_path(job_id)
        if path is None:
            return
        payload = {"schema_version": SCHEMA_VERSION, "job_id": job_id, "fills": fills}
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            atomic_write(path, json.dumps(payload).encode("utf-8"))
        except OSError:
            return

    # ---- public ----------------------------------------------------------

    @property
    def _running_id(self) -> str | None:
        """First reservation for callers observing whether the manager is idle."""
        return next(iter(self._running), None)

    @property
    def _worker(self) -> threading.Thread | None:
        return self._workers[0] if self._workers else None

    @staticmethod
    def _exclusive(internal: _InternalJob) -> bool:
        # Other kinds may declare/reveal a holdout, write data or mutate a
        # shared ledger. Treat new kinds as exclusive until audited.
        request = internal.request
        return (
            internal.kind != JOB_KIND_RESEARCH_BACKTEST
            or request.get("confirmation") is True
            or any(request.get(field) is not None for field in ("holdout_from_ms", "holdout_to_ms", "pin_id"))
        )

    def _can_run(self, internal: _InternalJob) -> bool:
        return not self._running or (
            len(self._running) < self._limit
            and not self._exclusive(internal)
            and not any(self._exclusive(self._jobs[j]) for j in self._running)
        )

    def capacity(self) -> dict:
        with self._lock:
            return {
                "schema_version": SCHEMA_VERSION,
                "workers": self._limit,
                "queue_limit": self._queue_limit,
                "running": len(self._running),
                "queued": len(self._queue_order),
                "exclusive": any(self._exclusive(self._jobs[j]) for j in self._running),
            }

    def event_buffer(self) -> EventBuffer:
        return self._events

    def submit(self, *, kind: str, correlation_id: str, request: dict | None = None) -> JobV1:
        """Create a new job, enqueue it, and return its JobV1.

        Raises :class:`QueueFull` when the waiting queue is full. The
        exception path creates no job and emits no event.

        When nothing waits and the job may start now (``_can_run``), the
        freshly submitted job is transitioned to ``running`` synchronously
        inside this call so the returned snapshot reflects the post-submit
        state immediately. A worker thread picks up the runner afterwards.
        """

        with self._lock:
            if len(self._queue_order) >= self._queue_limit:
                raise QueueFull()
            job_id = _new_job_id()
            created_at = _now_iso()
            internal = _InternalJob(
                id=job_id,
                kind=kind,
                correlation_id=correlation_id,
                created_at=created_at,
                request=dict(request or {}),
            )
            internal.job = JobV1(
                id=job_id,
                kind=kind,
                state=JOB_STATE_QUEUED,
                created_at=created_at,
                correlation_id=correlation_id,
            )
            self._jobs[job_id] = internal

            if not self._queue_order and self._can_run(internal):
                # Claim the running slot synchronously so the response
                # already reflects ``running`` instead of a transient
                # ``queued``. The worker thread will invoke the runner.
                self._running[job_id] = None
                self._ready.append(job_id)
                internal.job.state = JOB_STATE_RUNNING
                internal.job.started_at = _now_iso()
                self._events.append(
                    kind=EVENT_KIND_JOB_CHANGED,
                    subject_id=job_id,
                    payload={"state": JOB_STATE_QUEUED, "kind": kind},
                )
                self._events.append(
                    kind=EVENT_KIND_JOB_CHANGED,
                    subject_id=job_id,
                    payload={"state": JOB_STATE_RUNNING, "kind": kind},
                )
                if not self._workers:
                    for slot in range(self._limit):
                        worker = threading.Thread(target=self._worker_loop, name=f"krellbot-jobs-{slot}", daemon=True)
                        self._workers.append(worker)
                        worker.start()
            else:
                self._queue_order.append(job_id)
                self._events.append(
                    kind=EVENT_KIND_JOB_CHANGED,
                    subject_id=job_id,
                    payload={"state": JOB_STATE_QUEUED, "kind": kind},
                )

            self._persist_job(internal)
            if kind == JOB_KIND_RESEARCH_BATCH:
                self._start_batch(internal)
            elif kind == JOB_KIND_RESEARCH_PORTFOLIO:
                self._start_portfolio(internal)
            snapshot = internal.snapshot()

        self._wake.set()
        return snapshot

    def get(self, job_id: str) -> JobV1 | None:
        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None:
                return None
            return internal.snapshot()

    def list_jobs(self) -> list[JobV1]:
        """Return known jobs, newest first. Does not create a job."""

        with self._lock:
            jobs = [internal.snapshot() for internal in self._jobs.values()]
        jobs.reverse()
        return jobs

    def result_for(self, job_id: str) -> dict | None:
        """Return the stored result for ``job_id`` or ``None``.

        Returns ``None`` when the job is unknown, or when no result has
        been stored yet (queued, running, cancelling, cancelled, failed).
        The caller can distinguish those by combining this with
        :meth:`get`: a known job with ``state == "succeeded"`` and a
        ``None`` value indicates a missing receipt, which the contract
        treats as a 500-class internal failure, except for a research.batch
        job, which stores no single result: its members are its batch file
        (:meth:`batch_for`).
        """

        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None:
                return None
            return internal.result_snapshot()

    def result_renderer_for(self, job_id: str) -> Callable[[dict, dict[str, str]], JSONResponse] | None:
        """Return a renderer for the stored result, or ``None`` exactly when result_for() would.

        Completion publishes a new result object under the queue lock. It is never
        mutated in place. Keep a reference while rendering outside the lock.
        The renderer writes a new top-level object, the result's keys followed by
        ``extra``, directly into response bytes, without copying all trace
        dictionaries. It never hands out the reference, so the route can read
        what it negotiates after it knows a result exists, as it did before.
        Python consumers still use result_for() to get their own mutable copies.
        """
        from fastapi.responses import JSONResponse

        with self._lock:
            internal = self._jobs.get(job_id)
            result = internal.result if internal else None
        if result is None:
            return None

        def render(extra: dict, headers: dict[str, str]) -> JSONResponse:
            return JSONResponse({**result, **extra}, status_code=200, headers=headers)

        return render

    def stored_backtest(self, run_id: str) -> dict | None:
        """The stored research.backtest of ``run_id``, for a paged paper comparison; ``None`` when none is kept.

        The newest succeeded single job whose run record names ``run_id`` is
        read, by creation time (whole seconds) and then job id, so of two
        jobs created in one second the larger id is read, before and after a
        restart. A batch member keeps no trace, so a run only members hold
        has none. Its record must verify as ``_model_rows`` checks it (the run id
        recomputes from its inputs, and the stored receipt matches the
        record's digest), else ``{"verified": False}``. Otherwise: its
        record's ``inputs`` and receipt digest, its stored ``trace`` (a
        reference: a published result is never changed in place), a copy of
        its coverage record, its fills side-car when that names this job, and
        its costs side-car, each read
        once and bounded (``comparison_history.read_side_car``). No job id
        or path is handed out, and nothing is written.
        """
        from krellbot.application import comparison_history

        with self._lock:
            source = max(
                (
                    item
                    for item in self._jobs.values()
                    if item.kind == JOB_KIND_RESEARCH_BACKTEST
                    and item.job.state == JOB_STATE_SUCCEEDED
                    and isinstance(item.run, dict)
                    and item.run.get("run_id") == run_id
                ),
                key=lambda item: (item.created_at or "", item.id),
                default=None,
            )
            result = source.result if source is not None else None
            coverage = source.coverage if source is not None else None
        if source is None:
            return None
        if not isinstance(result, dict) or not self._model_rows(source):
            return {"verified": False}
        fills = comparison_history.read_side_car(self._fills_path(source.id), comparison_history.FILLS_MAX_BYTES)
        return {
            "verified": True,
            "inputs": dict(source.run["inputs"]),
            "receipt_canonical_sha256": source.run["receipt_canonical_sha256"],
            "trace": result.get("trace"),
            "coverage": dict(coverage) if isinstance(coverage, dict) else None,
            "fills": fills if isinstance(fills, dict) and fills.get("job_id") == source.id else None,
            "costs": comparison_history.read_side_car(self._costs_path(source.id), comparison_history.COSTS_MAX_BYTES),
        }

    def fills_for(self, job_id: str) -> dict | None:
        """Return a succeeded job's per-bar fills keyed by ``bar_ts``, or ``None``.

        ``None`` covers an unknown or unfinished job and a succeeded job
        whose runner recorded no fills (for example one stored before fills
        were kept). The stored ``{legacy_receipt, trace}`` result is never
        read or changed here.
        """

        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None or internal.job.state != JOB_STATE_SUCCEEDED:
                return None
        path = self._fills_path(job_id)
        if path is None:
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict) or payload.get("job_id") != job_id:
            return None
        fills = payload.get("fills")
        return fills if isinstance(fills, dict) else None

    def costs_for(self, job_id: str) -> dict | None:
        """Return the research costs side-car for ``job_id`` or ``None``.

        Only a known, succeeded job with a stored result has costs. The
        path is built from the known job's own id, never from the caller's
        text. Jobs that ran before costs were recorded, injected runners
        that return none, and unreadable side-cars all read as ``None``.
        """

        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None or internal.job.state != JOB_STATE_SUCCEEDED or internal.result is None:
                return None
            path = self._costs_path(internal.id)
        if path is None:
            return None
        try:
            costs = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return costs if isinstance(costs, dict) else None

    def equity_for(self, job_id: str) -> tuple[dict | None, str | None]:
        """A succeeded research.backtest's per-bar marks with drawdowns and UTC months (ADR 0814).

        ``(series, None)`` when its side-car is sealed and names this job, the
        run id and receipt digest of its run record, and its trace's bar times,
        and the record still names its own inputs and receipt.
        ``(None, JOB_ERROR_EQUITY_UNAVAILABLE)`` for any other job and when
        none was written (a run stored before marks were kept, or a write
        that failed). ``(None, JOB_ERROR_EQUITY_UNREADABLE)`` for a file that
        cannot be read or matches none of that. A terminal record never
        changes, so the file is read outside the manager lock.
        """

        with self._lock:
            internal = self._jobs.get(job_id)
            if (
                internal is None
                or internal.kind != JOB_KIND_RESEARCH_BACKTEST
                or internal.job.state != JOB_STATE_SUCCEEDED
                or not isinstance(internal.run, dict)
                or not isinstance(internal.result, dict)
            ):
                return None, JOB_ERROR_EQUITY_UNAVAILABLE
            run, result = internal.run, internal.result
        series, why = timed_equity.read(self._home, job_id, run, result.get("trace"))
        if series is None:
            recorded = why != timed_equity.NOT_RECORDED
            return None, JOB_ERROR_EQUITY_UNREADABLE if recorded else JOB_ERROR_EQUITY_UNAVAILABLE
        try:
            bound = (
                compute_run_id(**run["inputs"]) == run["run_id"]
                and receipt_canonical_sha256(result["legacy_receipt"]) == run["receipt_canonical_sha256"]
            )
        except (ValueError, KeyError, TypeError, RecursionError, ArithmeticError):
            bound = False
        return (series, None) if bound else (None, JOB_ERROR_EQUITY_UNREADABLE)

    def window_evidence(self, job_id: str) -> tuple[dict, dict | None, dict | None] | None:
        """A succeeded research.backtest's stored result, run record and coverage record (ADR 0718).

        ``None`` for any other job, and ``None`` for a record the job never
        kept. Nothing is copied: these records are replaced whole, never
        changed in place, and the caller only reads them.
        """

        with self._lock:
            internal = self._jobs.get(job_id)
            if (
                internal is None
                or internal.kind != JOB_KIND_RESEARCH_BACKTEST
                or internal.job.state != JOB_STATE_SUCCEEDED
                or not isinstance(internal.result, dict)
            ):
                return None
            return internal.result, internal.run, internal.coverage

    def revision_runs(self, job_id: str) -> tuple[dict | None, list[dict]]:
        """``job_id``'s run record and the research.backtest jobs that ran a saved revision of its strategy (V-09).

        The record is ``None`` for an unknown job or one with no run record,
        and nothing is listed when it names no strategy. One ``{"job_id",
        "state", "revision_id", "run", "receipt", "trace"}`` per listed job.
        An ended job is listed when its run record names that strategy and
        the saved revision it ran, a succeeded one with its stored receipt and
        decision trace. A job that has not ended is listed by the revision its
        request names, whatever its strategy, with none of them. A run of a
        pack file is not listed. Nothing is copied: an ended job's run record
        and result are replaced whole, never changed in place, and the caller
        only reads them. Newest first by the second each job was created;
        jobs created in the same second follow their job ids, which are
        random rather than the order they ran, so the order is the same after
        a restart.
        """

        listed: list[tuple[str, str, dict]] = []
        with self._lock:
            opened = self._jobs.get(job_id)
            record = opened.run if opened is not None and isinstance(opened.run, dict) else None
            strategy_id = _record_text(record, "request", "strategy_id")
            if strategy_id is None:
                return record, []
            for internal in self._jobs.values():
                if internal.kind != JOB_KIND_RESEARCH_BACKTEST:
                    continue
                state = internal.job.state
                if state not in JOB_STATES_TERMINAL:
                    revision = internal.request.get("revision_id")
                    if isinstance(revision, str) and revision and not internal.request.get("pack_path"):
                        row = {"revision_id": revision, "run": None, "receipt": None, "trace": None}
                        listed.append(
                            (internal.created_at, internal.id, {"job_id": internal.id, "state": state, **row})
                        )
                    continue
                revision = _record_text(internal.run, "request", "revision_id")
                if revision is None or _record_text(internal.run, "request", "strategy_id") != strategy_id:
                    continue
                result = internal.result if state == JOB_STATE_SUCCEEDED and isinstance(internal.result, dict) else {}
                row = {
                    "job_id": internal.id,
                    "state": state,
                    "revision_id": revision,
                    "run": internal.run,
                    "receipt": result.get("legacy_receipt"),
                    "trace": result.get("trace"),
                }
                listed.append((internal.created_at, internal.id, row))
        # By job id, then newest second first: the sort is stable, so a tie keeps the job ids' order.
        listed.sort(key=lambda entry: entry[1])
        listed.sort(key=lambda entry: entry[0], reverse=True)
        return record, [row for _created, _job_id, row in listed]

    def costs_side_car(self, job_id: str) -> object | None:
        """``job_id``'s costs side-car as stored, or ``None`` when it is missing, damaged or over its bound.

        Read once and bounded (``comparison_history.read_side_car``, at most
        ``COSTS_MAX_BYTES``), from the path the job id names; the caller
        checks it against the run. The read blocks on the disk, so an
        ``async`` caller runs it off its event loop.
        """

        from krellbot.application import comparison_history

        return comparison_history.read_side_car(self._costs_path(job_id), comparison_history.COSTS_MAX_BYTES)

    def depth_side_cars(self, job_id: str) -> tuple[object | None, object | None]:
        """``job_id``'s fills and costs side-cars as stored, for a recorded depth check (ADR 0715).

        Each is read once and bounded (``comparison_history.read_side_car``)
        from the path the job id names, and is ``None`` when it is missing,
        damaged, over its bound, not a regular file, or a link. The caller
        checks both against the run. The read blocks on the disk, so an
        ``async`` caller runs it off its event loop.
        """

        from krellbot.application import comparison_history

        def read(path: Path | None, max_bytes: int) -> object | None:
            # A link is never followed here, as a home backup never follows one.
            return None if path is None or os.path.islink(path) else comparison_history.read_side_car(path, max_bytes)

        return (
            read(self._fills_path(job_id), comparison_history.FILLS_MAX_BYTES),
            read(self._costs_path(job_id), comparison_history.COSTS_MAX_BYTES),
        )

    def analytics_for(self, job_id: str) -> dict | None:
        """Return the trade list and risk metrics side-car for ``job_id``, or ``None``.

        Only a known, succeeded job with a stored result has analytics, and
        the side-car must name that job. The path is built from the known
        job's own id. Jobs that ran before analytics were recorded, injected
        runners that return none, and unreadable side-cars all read as
        ``None``; nothing is recomputed here.
        """

        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None or internal.job.state != JOB_STATE_SUCCEEDED or internal.result is None:
                return None
            path = self._analytics_path(internal.id)
        if path is None:
            return None
        try:
            analytics = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(analytics, dict) or analytics.get("job_id") != job_id:
            return None
        return analytics

    def run_for(self, job_id: str) -> dict | None:
        """Return ``{"run", "variants_tried"}`` for ``job_id``, or ``None``.

        ``None`` covers an unknown job, a job that has not ended, and a job
        stored before run records were kept. ``variants_tried`` is read-only:
        the number of distinct ``pack_sha256`` across stored run records that
        share this record's ``strategy_id`` and ``data_manifest_sha256``,
        failed and cancelled runs included, research.batch members and
        research.sweep trials among them. It is ``None`` when this record
        names no strategy or no dataset, never a guessed zero.
        """

        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None or not isinstance(internal.run, dict):
                return None
            record = copy.deepcopy(internal.run)
            strategy_id = _record_text(record, "request", "strategy_id")
            manifest = _record_text(record, "inputs", "data_manifest_sha256")
            variants: int | None = None
            if strategy_id is not None and manifest is not None:
                stored = [run for other in self._jobs.values() for run in (other.run, *other.member_runs)]
                packs = {
                    _record_text(other, "inputs", "pack_sha256")
                    for other in stored
                    if _record_text(other, "request", "strategy_id") == strategy_id
                    and _record_text(other, "inputs", "data_manifest_sha256") == manifest
                }
                packs.discard(None)
                variants = len(packs)
        return {"run": record, "variants_tried": variants}

    def linked_research(self, *, strategy_id: str, pack_sha256: str) -> dict:
        """Link search and shared-capital jobs separately from individual receipts.

        A sweep can name different variants of the same strategy. A portfolio
        has a single joint result and must name the exact local pack in its
        hashed inputs. No outcome is credited to an individual pack. Count
        missing or inconsistent side-cars across the home because their pack
        membership cannot be determined reliably.
        """
        with self._lock:
            jobs = sorted(
                (item.id, item.kind, item.job.state)
                for item in self._jobs.values()
                if item.kind in MULTI_RUN_JOB_KINDS
                and item.kind != JOB_KIND_RESEARCH_BATCH
                and item.job.state in JOB_STATES_TERMINAL
            )
        links = []
        unknown = 0
        for job_id, kind, state in jobs:
            if not _SIDE_CAR_JOB_ID.fullmatch(job_id):
                unknown += 1
                continue
            if kind == JOB_KIND_RESEARCH_PORTFOLIO:
                doc = self._read_portfolio(job_id) or {}
                inputs = doc.get("run_inputs")
                packs = inputs.get("packs") if isinstance(inputs, dict) else None
                if (
                    not isinstance(packs, list)
                    or not packs
                    or not all(isinstance(p, dict) for p in packs)
                    or doc.get("run_id") != compute_portfolio_run_id(inputs)
                ):
                    unknown += 1
                    continue
                if not any(p.get("pack_sha256") == pack_sha256 for p in packs):
                    continue
                members = [{"run_id": doc["run_id"], "matches_pack": True, "state": state}]
            else:
                records = (
                    self._sweep_runs(job_id) if kind == JOB_KIND_RESEARCH_SWEEP else self._walk_forward_runs(job_id)
                )
                if not records:
                    unknown += 1
                    continue
                members = []
                incomplete = False
                for run in records:
                    try:
                        run_id = compute_run_id(**run["inputs"])
                    except (KeyError, TypeError, ValueError, OverflowError):
                        incomplete = True
                        continue
                    if (
                        run_id != run.get("run_id")
                        or not isinstance(run.get("state"), str)
                        or run["state"] not in JOB_STATES_TERMINAL
                    ):
                        incomplete = True
                        continue
                    same = run["inputs"]["pack_sha256"] == pack_sha256
                    if same or _record_text(run, "request", "strategy_id") == strategy_id:
                        members.append({"run_id": run_id, "matches_pack": same, "state": run["state"]})
                unknown += int(incomplete)
            if members:
                links.append({"kind": kind, "job_id": job_id, "state": state, "runs": members})
        return {"linked_jobs": links, "unverifiable_jobs": unknown}

    def run_evidence(self, *, strategy_id: str | None = None, pack_sha256: str | None = None) -> list[dict]:
        """Ended runs' stored evidence, as read-only copies, oldest job first.

        One ``{"state", "run", "coverage", "receipt", "analytics", "refusal"}``
        per run record: each single job's, and each research.batch member's
        from the batch's file (M29.5), in member order. A batch job's own
        record names no strategy or pack bytes, so it is never listed; its
        members are. ``receipt`` is the stored ``legacy_receipt`` of a
        succeeded job or the receipt of an ``ok`` member (``None``
        otherwise), ``analytics`` a single job's side-car (``analytics_for``;
        members have none), and ``refusal`` a refused member's code
        (``None`` otherwise). With ``strategy_id`` or ``pack_sha256`` given,
        only runs whose record names that ``request.strategy_id`` or that
        ``inputs.pack_sha256`` are copied, and only their side-cars are read;
        with neither, every run is. A batch file is found from the known
        job's stored id, never from a caller's text. The pack evidence
        record (``krellbot.application.pack_evidence``) reads these; nothing
        here is recomputed or written, and no job id or path is handed out.
        See linked_research for separate multi-run links.
        A research.sweep job is not listed: its own record names no strategy
        or pack bytes, and its trials are not listed here yet. Nor is a
        research.walk_forward job, for the same reasons: its fold runs are
        development runs, and none of them is ever out-of-sample evidence.
        Nor is a research.portfolio job: its packs share one ledger, so no
        pack's figures in it are that pack's own result, and it is a
        development run (M29.7), never evidence for a pack.
        """

        def wanted(record: dict) -> bool:
            if strategy_id is None and pack_sha256 is None:
                return True
            return (strategy_id is not None and _record_text(record, "request", "strategy_id") == strategy_id) or (
                pack_sha256 is not None and _record_text(record, "inputs", "pack_sha256") == pack_sha256
            )

        entries: list[tuple[str, str, dict | None]] = []
        with self._lock:
            for internal in self._jobs.values():
                if internal.kind == JOB_KIND_RESEARCH_BATCH:
                    if internal.job.state in JOB_STATES_TERMINAL:
                        entries.append(("batch", internal.id, None))
                    continue
                if internal.kind in (
                    JOB_KIND_RESEARCH_SWEEP,
                    JOB_KIND_RESEARCH_WALK_FORWARD,
                    JOB_KIND_RESEARCH_PORTFOLIO,
                ):
                    continue
                if not isinstance(internal.run, dict) or not wanted(internal.run):
                    continue
                stored = internal.result.get("legacy_receipt") if isinstance(internal.result, dict) else None
                succeeded = internal.job.state == JOB_STATE_SUCCEEDED and isinstance(stored, dict)
                row = {
                    "state": internal.job.state,
                    "run": copy.deepcopy(internal.run),
                    "coverage": copy.deepcopy(internal.coverage),
                    "receipt": copy.deepcopy(stored) if succeeded else None,
                    "refusal": None,
                }
                entries.append(("job", internal.id, row))
        rows: list[dict] = []
        # Side-cars and batch files are read outside the lock, as ``analytics_for`` takes it itself.
        for source, job_id, row in entries:
            if source == "job" and row is not None:
                row["analytics"] = self.analytics_for(job_id) if row["receipt"] is not None else None
                rows.append(row)
                continue
            document = self._read_batch(job_id)
            members = document.get("members") if isinstance(document, dict) else None
            for member in members if isinstance(members, list) else []:
                run = member.get("run") if isinstance(member, dict) else None
                if not isinstance(run, dict) or not wanted(run):
                    continue
                receipt = member.get("receipt")
                ok = member.get("status") == MEMBER_OK and isinstance(receipt, dict)
                code = member.get("code")
                refused = member.get("status") == MEMBER_REFUSED
                coverage = member.get("coverage")
                rows.append(
                    {
                        "state": run.get("state"),
                        "run": run,
                        "coverage": coverage if isinstance(coverage, dict) else None,
                        "receipt": receipt if ok else None,
                        "analytics": None,
                        "refusal": (code if isinstance(code, str) and code else CODE_MEMBER_FAILED)
                        if refused
                        else None,
                    }
                )
        return rows

    def recorded_holdout_reveals(self, strategy_id: str) -> dict[tuple[str, str, str], int]:
        """The highest reveal count ``strategy_id``'s confirmation jobs recorded, by venue, pair and timeframe.

        Read from the stored run records of succeeded confirmation runs: a
        second copy of the lock file's reveal counts, kept in each job's own
        file (a research.sweep's holdout run in its results file) and keyed
        by the lock each reveal was recorded on. A lock file that shows fewer
        reveals for a market than this, or no lock, has lost some.

        It only shows a loss, and refuses nothing. It keeps no copy of a
        lock that was never revealed, so removing one, or deleting the lock
        file of a strategy with no confirmation run, leaves no trace here;
        nor can it see the job records being edited too.
        """

        out: dict[tuple[str, str, str], int] = {}
        with self._lock:
            # A batch member never confirms (a batch refuses it); a sweep's holdout run does.
            records = [record for internal in self._jobs.values() for record in (internal.run, *internal.member_runs)]
            for record in records:
                if not isinstance(record, dict) or record.get("state") != JOB_STATE_SUCCEEDED:
                    continue
                if _record_text(record, "request", "strategy_id") != strategy_id:
                    continue
                reveal = record.get("holdout_reveal")
                count = reveal.get("count") if isinstance(reveal, dict) and reveal.get("recorded") is True else None
                venue = _record_text(record, "inputs", "venue")
                pair = _record_text(record, "inputs", "pair")
                # The lock's timeframe, which a run that named another
                # timeframe still revealed; the scored one only as a fallback.
                tf = _record_text(record, "holdout_reveal", "tf") or _record_text(record, "inputs", "tf")
                if type(count) is not int or venue is None or pair is None or tf is None:
                    continue
                market = (venue, pair, tf)
                out[market] = max(out.get(market, 0), count)
        return out

    def coverage_for(self, job_id: str) -> dict | None:
        """Return the coverage manifest of a finished job's scored window, or ``None``.

        ``None`` covers an unknown job, a job that has not ended, a run that
        never resolved its window (it refused before, or an injected runner
        reported none) and a job stored before coverage was kept. A failed
        or cancelled run that resolved its window keeps its coverage.
        """

        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None or internal.job.state not in JOB_STATES_TERMINAL:
                return None
            if not isinstance(internal.coverage, dict):
                return None
            return copy.deepcopy(internal.coverage)

    def batch_for(self, job_id: str) -> dict | None:
        """Return ``{"state", "batch"}`` for a known research.batch job, or ``None``.

        ``batch`` is the job's batch file as last written: every member, each
        ``ok``, ``refused`` or ``not_run``. ``state`` is the job's own state
        now, so a batch a restart interrupted reads ``interrupted`` with the
        members it recorded. The path is built from the known job's stored
        id, never from the caller's text. ``None`` covers an unknown job, a
        job of another kind and a batch file that cannot be read.
        """

        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None or internal.kind != JOB_KIND_RESEARCH_BATCH:
                return None
            stored_id = internal.id
            state = internal.job.state
        document = self._read_batch(stored_id)
        if document is None:
            return None
        return {"state": state, "batch": document}

    def sweep_for(self, job_id: str) -> dict | None:
        """Return ``{"state", "sweep"}`` for a known research.sweep job, or ``None``.

        ``sweep`` is the job's ledger and results as last written
        (``research_sweep.sweep_view``): every trial in run order with its
        label, the total trial count beside the best trial, the neighbour
        view, the best per cost scenario, the holdout and the ledger's
        records. ``state`` is the job's own state now. The folder is found
        from the known job's stored id, never from the caller's text.
        ``None`` covers an unknown job, a job of another kind, and a sweep
        whose files are missing or unreadable (one cancelled before it
        started has none).
        """

        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None or internal.kind != JOB_KIND_RESEARCH_SWEEP:
                return None
            stored_id = internal.id
            state = internal.job.state
        stored = self._read_sweep(stored_id)
        if stored is None:
            return None
        ledger, results = stored
        return {"state": state, "sweep": sweep_view(ledger, results, state=state)}

    def sweep_submit_refusal(self, request_payload: dict) -> dict | None:
        """Why a well-formed sweep request cannot be sized before a job exists, or ``None``.

        The API asks before a job exists. It reads the pack the runner would
        read (``_resolve_pack_path``, then ``ResearchService.load_pack``). A
        pack file that is missing, unreadable, not JSON, nested too deeply to
        parse or not an object is refused ``invalid_pack`` in fixed words:
        the sweep's size cannot be known from it. A grid times its cost
        scenarios over the cap is refused ``sweep_too_large``. A revision the
        draft store does not hold, or whose file changed since it was saved,
        is the runner's to refuse (``not_found``, ``revision_changed``), and
        the runner checks the size again before its first trial.
        """

        from krellbot.application.research import ResearchService

        pack_path, pack, refusal = self._resolve_pack_path(request_payload)
        if refusal is not None and refusal["code"] == "missing_pack":
            # A saved revision whose file cannot be read: unreadable, as above.
            return {"code": "invalid_pack", "message": SWEEP_PACK_UNREADABLE_MESSAGE}
        if refusal is not None or not pack_path:
            return None
        if pack is None:
            pack = ResearchService(home=self._home).load_pack(Path(str(pack_path)))
        if pack is None:
            return {"code": "invalid_pack", "message": SWEEP_PACK_UNREADABLE_MESSAGE}
        return sweep_size_refusal(pack, request_payload)

    def walk_forward_for(self, job_id: str) -> dict | None:
        """Return ``{"state", "walk_forward"}`` for a known research.walk_forward job, or ``None``.

        ``walk_forward`` is the job's ledger and folds as last written
        (``research_walk_forward.walk_forward_view``): every fold with its
        windows, its chosen variant, its in-sample and out-of-sample metrics
        and their gap, and its in-sample sweep; then the aggregate and the
        ledger. ``state`` is the job's own state now. The folder is found from
        the known job's stored id, never from the caller's text. ``None``
        covers an unknown job, a job of another kind, and a walk-forward whose
        files are missing, unreadable or not the shape it writes (one
        cancelled before it started has none).
        """

        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None or internal.kind != JOB_KIND_RESEARCH_WALK_FORWARD:
                return None
            stored_id = internal.id
            state = internal.job.state
        stored = self._read_walk_forward(stored_id)
        if stored is None:
            return None
        ledger, document = stored
        try:
            view = walk_forward_view(ledger, document, state=state)
        except (AttributeError, KeyError, TypeError, ValueError):
            # Not the shape the runner writes (a hand-edited file): unavailable, never a guess.
            return None
        return {"state": state, "walk_forward": view}

    def walk_forward_submit_refusal(self, request_payload: dict) -> dict | None:
        """Why a well-formed walk-forward cannot run, decided before a job exists, or ``None``.

        The API asks before a job exists. It reads what the runner would
        read: the pack (``_resolve_pack_path``, ``ResearchService.load_pack``;
        unreadable is ``invalid_pack`` in fixed words, as for a sweep), sizes
        one fold's grid (``walk_forward_too_large``, with the arithmetic,
        before lint so the cap is named as the sweep names it), lints the
        pack in full (``pack.lint.check``; a pack that fails, a malformed
        ``markets`` among them, or one nested too deep to lint, is
        ``invalid_pack`` in fixed words), then reads the dataset
        and lays out the folds over its bars (``plan_folds``): too few bars
        for one fold or more than the fold cap is refused with the arithmetic,
        and a fold window that overlaps the strategy's locked holdout, or the
        holdout bounds the request declares, is refused ``holdout_overlap``;
        declared bounds that differ from the lock are refused
        ``holdout_lock_changed``.
        What cannot be resolved here (a revision the draft store does not
        hold or whose file changed since it was saved, a market, a dataset
        that cannot be read, a window that is not whole numbers) is the
        runner's to refuse; it plans and checks the folds again before its
        first trial.
        """

        from krellbot.application.research import ResearchService
        from krellbot.pack import lint as pack_lint

        pack_path, pack, refusal = self._resolve_pack_path(request_payload)
        if refusal is not None and refusal["code"] == "missing_pack":
            # A saved revision whose file cannot be read: unreadable, as above.
            return {"code": "invalid_pack", "message": WALK_FORWARD_PACK_UNREADABLE_MESSAGE}
        if refusal is not None or not pack_path:
            return None
        if pack is None:
            pack = ResearchService(home=self._home).load_pack(Path(str(pack_path)))
        if pack is None:
            return {"code": "invalid_pack", "message": WALK_FORWARD_PACK_UNREADABLE_MESSAGE}
        # The grid's size first, as the sweep and the runner check it: a grid over the cap is named with its
        # arithmetic, never as a generic invalid pack (lint refuses an oversized declaration too).
        refusal = walk_forward_size_refusal(pack, request_payload)
        if refusal is not None:
            return refusal
        # The folds are keyed by the pack's market: only a pack that lints is read for one. A pack that
        # parses but nests too deep for lint's schema walk is refused in the same fixed words.
        try:
            lint_errors = pack_lint.check(pack)
        except RecursionError:
            lint_errors = ["nested too deep to lint"]
        if lint_errors:
            return {"code": "invalid_pack", "message": WALK_FORWARD_PACK_INVALID_MESSAGE}
        venue, pair, refusal = _resolve_market(
            pack_path, request_payload.get("venue"), request_payload.get("pair"), pack
        )
        if refusal is not None:
            return None
        dataset_csv, refusal = _resolve_dataset_id(
            self._home, request_payload.get("dataset_id"), request_payload.get("dataset_csv")
        )
        from_ms, to_ms = request_payload.get("from_ms"), request_payload.get("to_ms")
        if refusal is not None or not isinstance(dataset_csv, str) or not dataset_csv:
            return None
        if any(bound is not None and type(bound) is not int for bound in (from_ms, to_ms)):
            return None
        stamps, failed = self._walk_forward_stamps(Path(dataset_csv), from_ms=from_ms, to_ms=to_ms)
        if failed is not None:
            return None
        plan = plan_folds(
            stamps,
            in_sample_bars=request_payload["in_sample_bars"],
            out_of_sample_bars=request_payload["out_of_sample_bars"],
            expanded=request_payload.get("profile") == EXPANDED_PROFILE,
        )
        refusal = fold_plan_refusal(plan)
        if refusal is not None:
            return refusal
        timeframe = request_payload.get("timeframe")
        key = self._walk_forward_lock_key(
            pack, venue=venue, pair=pair if isinstance(pair, str) else None, timeframe=timeframe
        )
        declared = (request_payload.get("holdout_from_ms"), request_payload.get("holdout_to_ms"))
        return self._walk_forward_holdout_refusal(key, plan, declared)

    # ---- research.walk_forward helpers ------------------------------------

    @staticmethod
    def _walk_forward_stamps(
        dataset_csv: Path, *, from_ms: int | None, to_ms: int | None, digest: str | None = None
    ) -> tuple[list[int], dict | None]:
        """The window's bars (``research_walk_forward.bar_stamps``) from one read of the dataset bytes.

        With ``digest``, the bytes must be the ones it names (the bytes every
        trial scores), else ``dataset_changed``. A file that cannot be read
        or parsed is ``invalid_dataset``.
        """

        from krellbot.data.cache import parse_csv_with_counts, sha256_bytes

        try:
            body = dataset_csv.read_bytes()
        except (OSError, ValueError):
            return [], {"code": CODE_INVALID_DATASET}
        if digest is not None and sha256_bytes(body) != digest:
            return [], {"code": CODE_WALK_FORWARD_DATASET_CHANGED}
        try:
            candles = parse_csv_with_counts(body).candles
        except (UnicodeDecodeError, ValueError):
            return [], {"code": CODE_INVALID_DATASET}
        return bar_stamps(candles, from_ms=from_ms, to_ms=to_ms), None

    def _walk_forward_lock_key(self, pack: dict, *, venue: Any, pair: str | None, timeframe: Any) -> Any:
        """The holdout lock key every run of the walk-forward meets, as the research service keys it; or ``None``.

        A Bayesian search reads its lock by this key when it ends (``_search_holdout``).
        ``None`` too for a pack whose ``markets`` is not a list of objects: it
        names no market to lock (lint refuses such a pack before this).
        """

        from krellbot.application.research import ResearchService, holdout_lock_key

        if not isinstance(venue, str) or not venue:
            return None
        markets = pack.get("markets")
        if not isinstance(markets, list) or not all(isinstance(market, dict) for market in markets):
            return None
        resolved_pair = ResearchService(home=self._home)._resolve_pair(pack, venue, pair)
        tf = timeframe if isinstance(timeframe, str) and timeframe else pack.get("timeframe")
        if resolved_pair is None or not isinstance(tf, str) or not tf:
            return None
        return holdout_lock_key(pack, venue=venue, pair=resolved_pair, timeframe=tf)

    def _walk_forward_holdout_refusal(self, key: Any, plan: FoldPlan, declared: tuple[Any, Any]) -> dict | None:
        """Why the folds may not run against the holdout, or ``None``; read-only.

        ``holdout_lock_changed`` when the request declares other bounds than
        the strategy's lock (every run would refuse them), ``holdout_overlap``
        when a fold window overlaps the locked holdout or the declared bounds.
        A lock file that cannot be read refuses with M29.6's code and words,
        as every research run would.
        """

        first, last = declared
        declares = type(first) is int and type(last) is int
        if key is not None:
            try:
                lock = read_holdout_locks(self._home).get(key)
            except HoldoutLockRefusal as exc:
                return {"code": exc.code, "message": refusal_message(exc.code, key)}
            if lock is not None:
                # Other dates than the lock's: every run would refuse them (M29.6), so the job is refused now.
                if declares and (first, last) != (lock.holdout_from_ms, lock.holdout_to_ms):
                    return {
                        "code": CODE_HOLDOUT_LOCK_CHANGED,
                        "message": refusal_message(CODE_HOLDOUT_LOCK_CHANGED, key),
                    }
                overlap = plan_overlap(plan, lock.holdout_from_ms, lock.holdout_to_ms)
                if overlap is not None:
                    return plan_overlap_refusal(*overlap, market=key.words())
        if declares and first <= last:
            overlap = plan_overlap(plan, first, last)
            if overlap is not None:
                return plan_overlap_refusal(*overlap, market=None)
        return None

    def portfolio_for(self, job_id: str) -> dict | None:
        """Return ``{"state", "label", "portfolio"}`` for a known research.portfolio job, or ``None``.

        ``portfolio`` is the job's side-car as last written: the declared
        order (each pack's revision, what it resolved to and the bytes it
        read), the run id and its inputs, and the engine's result (every
        pack's attempts, fills and ``insufficient_cash`` refusals, and the
        return against total starting capital) once it scored, or the code
        and fixed words of why not. ``state`` is the job's own
        state now, and ``label`` its run label (``label_for``): a portfolio
        is a development run. A result is served only beside ``succeeded``:
        read between the worker's write and its state change, it is withheld.
        It is served as ``research_portfolio.route_document`` cuts it: the
        per-bar ``equity_curve`` stays in the side-car (the screen reads
        ``equity_summary``), and each pack's attempts, fills and refusals are
        cut to their first ``ROUTE_LIST_CAP``, with ``pack_counts`` and
        ``refusal_count`` counting them all.
        The path is built from the known job's stored id, never from the
        caller's text. ``None`` covers an unknown job, a job of another kind
        and a side-car that cannot be read.
        """

        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None or internal.kind != JOB_KIND_RESEARCH_PORTFOLIO:
                return None
            stored_id = internal.id
            state = internal.job.state
        document = self._read_portfolio(stored_id)
        if document is None:
            return None
        if state != JOB_STATE_SUCCEEDED and document.get("status") == STATUS_SCORED:
            document = finished_document(document, status=STATUS_NOT_RUN, code=None, message=None)
        document = route_document(document)
        label = self.label_for(stored_id)
        return {"state": state, "label": label["label"] if isinstance(label, dict) else None, "portfolio": document}

    def portfolio_submit_refusal(self, request_payload: dict) -> dict | None:
        """Why a well-formed portfolio request cannot run, decided before a job exists, or ``None``.

        The API asks before a job exists, off the event loop. It reads what
        the runner reads (``research_portfolio.prepare_portfolio``): every
        pack's saved revision, lint and market, then the venues, quote
        assets, markets and timeframes the packs share, then every dataset,
        its gaps and its window, the holdout locks, and last the bars every
        series carries inside the window. Any refusal is answered 400 with
        its code and fixed words; the runner reads and checks it all again.
        Anything else that goes wrong here is the runner's to fail closed.
        """

        try:
            prepare = prepare_pools if request_payload.get("profile") == POOL_PROFILE else prepare_portfolio
            prepare(self._home, request_payload, resolve_dataset=self._dataset_resolver())
        except PortfolioRequestRefused as exc:
            return exc.refusal()
        except Exception:  # noqa: BLE001 — never a 500 with a cause: the runner fails it closed (job_failed)
            return None
        return None

    def _dataset_resolver(self) -> Callable[[Any, Any], tuple[Any, dict | None]]:
        return lambda dataset_id, dataset_csv: _resolve_dataset_id(self._home, dataset_id, dataset_csv)

    def label_for(self, job_id: str) -> dict | None:
        """Return ``{"label", "members"}`` for a finished job's run record, or ``None``.

        ``label`` is ``research.run_label.run_label`` of the job's stored run
        record, with the job's stored error code (which tells a refused
        confirmation from a failed one): ``development``, or ``confirmation —
        holdout revealed N times`` for a run M29.6 recorded as a reveal. It
        is derived on every read and never written, so a record stored
        before labels existed reads its label the same way and no record's
        bytes or ``run_id`` change. ``members`` is each member's label for a
        research.batch job (``None`` for a member that never ran, and for an
        unreadable batch file), and ``None`` for every other kind. ``None``
        covers an unknown job, a job that has not ended and one stored
        before run records were kept.

        A research.sweep job's own record names no run, so its label is its
        holdout run's, derived the same way from the run record in its
        results file: ``confirmation — holdout revealed N times`` for a sweep
        that revealed the holdout, or the refused, failed or cancelled
        confirmation label. A sweep that made no holdout run scored only
        development trials and reads ``development``. A sweep whose files
        cannot be read cannot say which, so it has no label (``None``).
        """

        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None or not isinstance(internal.run, dict):
                return None
            error = internal.job.error
            label = run_label(internal.run, error_code=error.get("code") if isinstance(error, dict) else None)
            stored_id = internal.id
            is_batch = internal.kind == JOB_KIND_RESEARCH_BATCH
            is_sweep = internal.kind == JOB_KIND_RESEARCH_SWEEP
        if is_sweep:
            stored = self._read_sweep(stored_id)
            if stored is None:
                return None
            holdout = stored[1].get("holdout")
            run = holdout.get("run") if isinstance(holdout, dict) else None
            if isinstance(run, dict):
                label = run_label(run, error_code=holdout.get("code"))
        members = batch_member_labels(self._read_batch(stored_id)) if is_batch else None
        return {"label": label, "members": members}

    def cancel(self, job_id: str) -> JobV1 | None:
        """Cancel ``job_id`` if known and not already terminal. Idempotent.

        Cancelling a queued job removes it from the queue and finalizes
        the state as ``cancelled``. Cancelling a running job flips the
        state to ``cancelling`` and sets the cancel flag; the worker
        finalizes the state as ``cancelled`` when the runner returns (the
        default runner returns at its next checkpoint, see ``JobControl``).
        A cancel issued after the job has reached a terminal state is a
        no-op and returns the existing snapshot.
        """

        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None:
                return None
            if internal.job.state in JOB_STATES_TERMINAL:
                return internal.snapshot()

            internal.cancel_event.set()

            if internal.job.state == JOB_STATE_QUEUED:
                try:
                    self._queue_order.remove(internal.id)
                except ValueError:
                    pass
                internal.job.state = JOB_STATE_CANCELLED
                internal.job.finished_at = _now_iso()
                internal.job.result_ref = None
                # A queued job never ran: nothing is resolved.
                self._record_run(internal)
                self._persist_job(internal)
                self._events.append(
                    kind=EVENT_KIND_JOB_CHANGED,
                    subject_id=internal.id,
                    payload={"state": JOB_STATE_CANCELLED, "kind": internal.job.kind},
                )
                # A queue slot opened up; nudge the worker in case the
                # job was dequeued and about to be claimed.
                self._wake.set()
                return internal.snapshot()

            if internal.job.state == JOB_STATE_RUNNING:
                internal.job.state = JOB_STATE_CANCELLING
                self._persist_job(internal)
                self._events.append(
                    kind=EVENT_KIND_JOB_CHANGED,
                    subject_id=internal.id,
                    payload={"state": JOB_STATE_CANCELLING, "kind": internal.job.kind},
                )
                return internal.snapshot()

            # Already cancelling — idempotent, return the current snapshot.
            return internal.snapshot()

    # ---- job control (see ``JobControl``) --------------------------------

    def _cancel_requested(self, job_id: str) -> bool:
        with self._lock:
            internal = self._jobs.get(job_id)
            return internal is not None and internal.is_cancel_requested()

    def _report_progress(self, job_id: str, done: Any, total: Any, unit: Any) -> bool:
        """Move a running job's progress forward; ``False`` when refused (see ``JobControl``).

        Progress is written into the job file, so a restart shows how far an
        interrupted job got. It emits no event: ``job.changed`` announces
        state changes, and progress is read from the job snapshot.
        """

        if type(done) is not int or type(total) is not int or not isinstance(unit, str) or not unit:
            return False
        if not 0 <= done < total:
            return False
        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None or internal.job.state != JOB_STATE_RUNNING or internal.is_cancel_requested():
                return False
            current = internal.job.progress
            if isinstance(current, dict) and (
                current.get("unit") != unit or current.get("total") != total or done <= current.get("done", -1)
            ):
                return False
            internal.job.progress = {"done": done, "total": total, "unit": unit}
            try:
                self._persist_job(internal)
            except OSError:
                # The snapshot holds the progress; the job file catches up at the next write.
                pass
            return True

    @staticmethod
    def _complete_progress(internal: _InternalJob) -> None:
        """Finish a reported progress: called only where the result is stored."""

        progress = internal.job.progress
        if isinstance(progress, dict) and type(progress.get("total")) is int:
            internal.job.progress = {**progress, "done": progress["total"]}

    # ---- worker ----------------------------------------------------------

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                job_id = self._pick_or_claim()
            except Exception:  # noqa: BLE001 — a failed write while ending a cancelled waiting job
                job_id = None
            if job_id is None:
                self._wake.wait(timeout=0.1)
                self._wake.clear()
                continue
            try:
                self._run_job(job_id)
            except Exception:  # noqa: BLE001 — the job's own bookkeeping raised, not its runner
                self._end_crashed(job_id)

    def _end_crashed(self, job_id: str) -> None:
        """Free the slot of a job whose bookkeeping raised, so one job cannot stall the pool.

        The worker keeps serving. A job left unfinished reads ``failed``
        (``job_failed``) and keeps no result. A job that had already ended
        keeps its state: only its record may be missing from disk, and a
        restart then reads it as ``interrupted``.
        """

        with self._lock:
            self._running.pop(job_id, None)
            internal = self._jobs.get(job_id)
            if internal is not None and internal.job.state not in JOB_STATES_TERMINAL:
                internal.result = None
                internal.job.state = JOB_STATE_FAILED
                internal.job.finished_at = _now_iso()
                internal.job.result_ref = None
                internal.job.error = {"code": JOB_ERROR_JOB_FAILED, "message": "job failed"}
                self._events.append(
                    kind=EVENT_KIND_JOB_CHANGED,
                    subject_id=job_id,
                    payload={"state": JOB_STATE_FAILED, "kind": internal.job.kind},
                )
                # Best effort: the snapshot already reads failed, and a restart reads an unsaved job as interrupted.
                with suppress(Exception):
                    self._record_run(internal)
                    self._persist_job(internal)
        self._wake.set()

    def _pick_or_claim(self) -> str | None:
        """Return a job reserved at submit, or claim the next queued job.

        Only the head of the queue is ever claimed, and only when it may
        start (``_can_run``): no later job passes a head that waits for a
        free worker or for the pool to empty. Honors cancel-by-queue: a
        queued job whose cancel flag was set while it sat in the queue is
        finalized as ``cancelled`` and never runs.
        """

        with self._lock:
            if self._stop.is_set():
                return None
            if self._ready:
                return self._ready.pop(0)

            # Skip already-cancelled queued entries; finalize them and
            # return None so the loop waits for the next live job.
            while self._queue_order:
                next_id = self._queue_order[0]
                internal = self._jobs.get(next_id)
                if internal is None:
                    self._queue_order.pop(0)
                    continue
                if internal.is_cancel_requested() and internal.job.state == JOB_STATE_QUEUED:
                    self._queue_order.pop(0)
                    internal.job.state = JOB_STATE_CANCELLED
                    internal.job.finished_at = _now_iso()
                    self._record_run(internal)
                    self._persist_job(internal)
                    self._events.append(
                        kind=EVENT_KIND_JOB_CHANGED,
                        subject_id=internal.id,
                        payload={"state": JOB_STATE_CANCELLED, "kind": internal.job.kind},
                    )
                    continue
                # Never jump over an exclusive job, even with a free slot.
                if not self._can_run(internal):
                    return None
                break

            if not self._queue_order:
                return None

            next_id = self._queue_order.pop(0)
            internal = self._jobs.get(next_id)
            if internal is None:
                return None
            self._running[next_id] = None
            internal.job.state = JOB_STATE_RUNNING
            internal.job.started_at = _now_iso()
            try:
                self._persist_job(internal)
            except OSError:
                # The snapshot reads running; the job file catches up at its next write.
                pass
            self._events.append(
                kind=EVENT_KIND_JOB_CHANGED,
                subject_id=internal.id,
                payload={"state": JOB_STATE_RUNNING, "kind": internal.job.kind},
            )
            return next_id

    def _run_job(self, job_id: str) -> None:
        with self._lock:
            internal = self._jobs.get(job_id)
            if internal is None:
                self._running.pop(job_id, None)
                self._wake.set()
                return
            cancel_event = internal.cancel_event
            request_payload = dict(internal.request)
            request_payload["id"] = internal.id
            request_payload["kind"] = internal.job.kind
            request_payload["correlation_id"] = internal.job.correlation_id

        study_inputs = None
        encoded_marks = None
        outcome: Any = None
        runner_error: Exception | None = None
        # What the default runner resolved so far; kept even when it raises.
        resolved: dict = {}

        try:
            if self._runner is not None:
                # An injected runner keeps its one-argument call.
                outcome = self._runner(request_payload)
            else:
                outcome = self._default_runner(request_payload, resolved, control=JobControl(self, job_id))
            # Hash the original outcome outside the manager lock, before writing any sidecar.
            study_inputs = completed_inputs(outcome)
            # The per-bar marks too, which never fail the job: only their file is written under the lock (ADR 0814).
            encoded_marks = timed_equity.encode(outcome.get("timed_equity")) if isinstance(outcome, dict) else None
        except Exception:  # noqa: BLE001 — coerced to a closed JobV1 error code
            runner_error = RuntimeError("runner raised")
        finally:
            # A run that records a holdout waits for the store's writer lock
            # here, before the manager lock, so job reads never stall behind
            # another process on the same home. It lets the store go as soon
            # as its holdout is recorded (below), not after the side-cars.
            store = ExitStack()
            store_held = store.enter_context(self._holdout_store_held(outcome, runner_error, cancel_event))
            with store, self._lock:
                identity = resolved
                if isinstance(outcome, dict) and isinstance(outcome.get("run_identity"), dict):
                    identity = outcome["run_identity"]
                # Coverage describes the data the run scored, whatever state it ends in.
                if isinstance(outcome, dict) and isinstance(outcome.get("coverage"), dict):
                    internal.coverage = outcome["coverage"]
                cancel_requested = cancel_event.is_set()
                if cancel_requested and internal.job.state in JOB_STATES_CANCEL:
                    self._finalize_cancelled(internal, outcome=outcome, identity=identity)
                elif runner_error is not None:
                    self._finalize_failed(internal, code=JOB_ERROR_JOB_FAILED, message="job failed", identity=identity)
                elif isinstance(outcome, dict) and outcome.get("ok") is True:
                    ref = outcome.get("result_ref")
                    # The holdout lock or reveal, and the window pin, are
                    # recorded only here: after the cancel check, for a run
                    # whose result is about to be stored. The pin store is
                    # checked first and written last, so a job that fails
                    # on either store records neither pin nor holdout.
                    record_refusal = None
                    if isinstance(ref, str) and ref:
                        record_refusal = self._check_window_pin(internal, outcome)
                        if record_refusal is None:
                            record_refusal = self._record_holdout(internal, outcome, identity, store_held=store_held)
                            # Nothing else here writes the store: let another
                            # process have it now. Releasing it under the
                            # manager lock takes no lock, so the order holds.
                            store.close()
                        if record_refusal is None:
                            record_refusal = self._record_window_pin(internal, outcome)
                        if record_refusal is None and internal.kind == JOB_KIND_RESEARCH_PORTFOLIO:
                            # The shared-capital result is on record before the job reads succeeded.
                            record_refusal = self._keep_portfolio(internal, outcome)
                    if record_refusal is not None:
                        self._finalize_failed(
                            internal,
                            code=record_refusal["code"],
                            message=record_refusal["message"],
                            identity=identity,
                        )
                    elif isinstance(ref, str) and ref:
                        internal.job.result_ref = ref
                        # Store the receipt + trace exactly as the runner
                        # returned them. We deliberately do not add keys
                        # and do not coerce missing fields to ``0``. The
                        # contract keeps the receipt bytes identical to
                        # the runner's output. The result route reads
                        # this object verbatim. A batch or a sweep stores no
                        # single result: its runner already wrote its files.
                        internal.result = None if internal.kind in _NO_SINGLE_RESULT_KINDS else _extract_result(outcome)
                        # Per-bar fills and costs go to side-cars, written
                        # before the job reads as succeeded so their routes
                        # serve them as soon as the result route does.
                        fills = outcome.get("fills")
                        if isinstance(fills, dict):
                            self._write_fills(internal.id, fills)
                        costs = outcome.get("costs")
                        if isinstance(costs, dict):
                            self._persist_costs(internal, costs)
                        # Progress reads finished only in the write that stores the result.
                        self._complete_progress(internal)
                        self._finalize_state(internal, JOB_STATE_SUCCEEDED, outcome=outcome, identity=identity)
                        if study_inputs is not None:
                            self._persist_study_evidence(internal, study_inputs)
                        # The analytics side-car names the run id, which the
                        # run record only has once the job has finalized. The
                        # lock is still held, so no route reads the job as
                        # succeeded before the side-car exists.
                        analytics = outcome.get("analytics")
                        if isinstance(analytics, dict):
                            self._persist_analytics(internal, analytics)
                        # Per-bar marks go beside them on the same terms (ADR 0814).
                        if internal.kind == JOB_KIND_RESEARCH_BACKTEST:
                            timed_equity.write(self._home, internal.id, internal.run, encoded_marks)
                    else:
                        self._finalize_failed(
                            internal,
                            code=JOB_ERROR_MISSING_RESULT_REF,
                            message="runner returned no result_ref",
                            outcome=outcome,
                            identity=identity,
                        )
                else:
                    code = outcome.get("code") if isinstance(outcome, dict) else None
                    message = outcome.get("message") if isinstance(outcome, dict) else None
                    if isinstance(code, str) and code:
                        self._finalize_failed(
                            internal,
                            code=code,
                            message=str(message) if isinstance(message, str) else "job failed",
                            identity=identity,
                        )
                    else:
                        self._finalize_failed(
                            internal, code=JOB_ERROR_JOB_FAILED, message="job failed", identity=identity
                        )
                # A portfolio that did not score keeps no result, with its code and words.
                self._end_portfolio(internal, outcome)
                if self._runner is None:
                    self._model_receipt(internal, record=True)

                self._running.pop(internal.id, None)

        # Outside the lock: wake any waiters so the next queued job gets
        # its turn on the worker thread.
        self._wake.set()

    def _record_window_pin(self, internal: _InternalJob, outcome: dict) -> dict | None:
        """Record the window pin a succeeding run names; a refusal dict, or ``None``.

        Runs under the manager lock, once the job is known to succeed. A pin
        id already bound to another window (another process pinned it after
        this run's own check) or a pin file that has become unreadable
        refuses the job as the service would have. A pin file that cannot be
        written keeps the result and the coverage: the run record's
        ``window_pin`` says, in plain words, that the window is not pinned.
        """

        pin = outcome.get("window_pin")
        pin_id = internal.request.get("pin_id")
        if not isinstance(pin, WindowPin) or not is_valid_pin_id(pin_id):
            return None
        try:
            record_window_pin(self._home, pin_id, pin)
        except (WindowPinChanged, WindowPinsUnreadable) as exc:
            return _window_pin_refusal(exc)
        except OSError:
            internal.window_pin = {"recorded": False, "note": WINDOW_PIN_NOT_SAVED_NOTE}
            return None
        internal.window_pin = {"recorded": True, "note": None}
        return None

    @contextmanager
    def _holdout_store_held(
        self, outcome: Any, runner_error: Exception | None, cancel_event: threading.Event
    ) -> Iterator[bool]:
        """Hold the holdout store's writer lock for a run about to record a holdout; yield whether it is held.

        Taken before the manager lock, so waiting for another Krellbot on the
        same home (at most `holdout_locks.STORE_LOCK_TIMEOUT_S`) never stalls
        a job read. The writers `_record_holdout` calls then hold it again on
        this thread without waiting, and `_run_job` lets it go as soon as
        `_record_holdout` returns. Yields True when the run writes nothing
        to the store, and False when the lock was not acquired in time: the
        run is then refused ``holdout_lock_not_saved`` and nothing is written.
        """

        writes = (
            runner_error is None
            and not cancel_event.is_set()
            and isinstance(outcome, dict)
            and outcome.get("ok") is True
            and isinstance(outcome.get("holdout_check"), HoldoutCheck)
        )
        with ExitStack() as stack:
            held = True
            if writes:
                try:
                    stack.enter_context(holdout_store_lock(self._home))
                except OSError:
                    held = False
            yield held

    def _check_window_pin(self, internal: _InternalJob, outcome: dict) -> dict | None:
        """The refusal recording this run's window pin would meet, or ``None``; read-only.

        Runs before `_record_holdout`, so a pin the store would refuse fails
        the job before any holdout lock or reveal is written. Recording the
        pin itself comes last (`_record_window_pin`): a holdout that cannot
        be recorded fails the job, and then no pin is written either. Only
        another process pinning the same id between this check and that
        write can still fail the job after its holdout was recorded; a
        reveal then counts with no result kept, which errs on the safe side.
        """

        pin = outcome.get("window_pin")
        pin_id = internal.request.get("pin_id")
        if not isinstance(pin, WindowPin) or not is_valid_pin_id(pin_id):
            return None
        try:
            check_window_pin(self._home, pin_id, pin)
        except (WindowPinChanged, WindowPinsUnreadable) as exc:
            return _window_pin_refusal(exc)
        return None

    def _record_holdout(
        self, internal: _InternalJob, outcome: dict, identity: dict | None, *, store_held: bool = True
    ) -> dict | None:
        """Record the holdout lock or reveal a succeeding run names; a refusal dict, or ``None``.

        Runs under the manager lock, once the job is known to succeed and
        before its result is stored or its window pin recorded. Bounds the
        run declared lock its key; a confirmation run is appended to the
        lock's reveals with this job's clock, run id and receipt digest. A
        lock or reveal that cannot be recorded fails the job and stores no
        result and no pin, so a holdout is never scored without its reveal
        on record, nor left unlocked unseen. A refusal's message is fixed
        text for its code, naming the run's own key, never the exception.
        ``store_held`` is False when the store's writer lock was not acquired
        in time (`_holdout_store_held`): nothing is written then.
        """

        check = outcome.get("holdout_check")
        if not isinstance(check, HoldoutCheck):
            if internal.request.get("confirmation") is True:
                # The run never checked a lock: nothing it scored may be stored as a confirmation.
                return {"code": CODE_HOLDOUT_NOT_LOCKED, "message": refusal_message(CODE_HOLDOUT_NOT_LOCKED, None)}
            return None
        if not store_held:
            return {
                "code": CODE_HOLDOUT_LOCK_NOT_SAVED,
                "message": refusal_message(CODE_HOLDOUT_LOCK_NOT_SAVED, check.key),
            }
        receipt = outcome.get("legacy_receipt")
        receipt = receipt if isinstance(receipt, dict) else None
        run_id = build_run_record(
            state=JOB_STATE_SUCCEEDED,
            request=internal.request,
            identity=identity,
            receipt=receipt,
            receipt_digest=None,
        )["run_id"]
        now = _now_iso()
        try:
            if check.declared_from_ms is not None and check.declared_to_ms is not None:
                record_holdout_lock(
                    self._home,
                    check.key,
                    holdout_from_ms=check.declared_from_ms,
                    holdout_to_ms=check.declared_to_ms,
                    locked_at=now,
                    job_id=internal.id,
                    run_id=run_id,
                )
            if check.confirmation:
                reveal = record_holdout_reveal(
                    self._home,
                    check.key,
                    revealed_at=now,
                    revealed_by=REVEALED_BY_WORKSTATION,
                    job_id=internal.id,
                    run_id=run_id,
                    receipt_canonical_sha256=None if receipt is None else receipt_canonical_sha256(receipt),
                    scored_from_ms=check.scored_from_ms,
                    scored_to_ms=check.scored_to_ms,
                )
                internal.holdout_reveal = {
                    "recorded": True,
                    "count": reveal.count,
                    "revealed_at": reveal.revealed_at,
                    "tf": check.key.tf,
                }
        except HoldoutLockRefusal as exc:
            return {"code": exc.code, "message": refusal_message(exc.code, check.key)}
        except OSError:
            return {
                "code": CODE_HOLDOUT_LOCK_NOT_SAVED,
                "message": refusal_message(CODE_HOLDOUT_LOCK_NOT_SAVED, check.key),
            }
        return None

    # ---- finalize helpers ------------------------------------------------

    def _finalize_state(
        self, internal: _InternalJob, state: str, *, outcome: Any = None, identity: dict | None = None
    ) -> None:
        internal.job.state = state
        internal.job.finished_at = _now_iso()
        self._record_run(internal, outcome=outcome, identity=identity)
        self._persist_job(internal)
        self._events.append(
            kind=EVENT_KIND_JOB_CHANGED,
            subject_id=internal.id,
            payload={"state": state, "kind": internal.job.kind},
        )

    def _finalize_cancelled(self, internal: _InternalJob, *, outcome: Any = None, identity: dict | None = None) -> None:
        internal.job.state = JOB_STATE_CANCELLED
        internal.job.finished_at = _now_iso()
        internal.job.result_ref = None
        internal.job.error = None
        self._record_run(internal, outcome=outcome, identity=identity)
        self._persist_job(internal)
        self._events.append(
            kind=EVENT_KIND_JOB_CHANGED,
            subject_id=internal.id,
            payload={"state": JOB_STATE_CANCELLED, "kind": internal.job.kind},
        )

    def _finalize_failed(
        self,
        internal: _InternalJob,
        *,
        code: str,
        message: str,
        outcome: Any = None,
        identity: dict | None = None,
    ) -> None:
        internal.job.state = JOB_STATE_FAILED
        internal.job.finished_at = _now_iso()
        internal.job.result_ref = None
        internal.job.error = {"code": code, "message": message}
        self._record_run(internal, outcome=outcome, identity=identity)
        self._persist_job(internal)
        self._events.append(
            kind=EVENT_KIND_JOB_CHANGED,
            subject_id=internal.id,
            payload={"state": JOB_STATE_FAILED, "kind": internal.job.kind},
        )

    # ---- default runner --------------------------------------------------

    def _default_runner(
        self, request_payload: dict, resolved: dict | None = None, *, control: JobControl | None = None
    ) -> dict:
        """Default runner for the production path.

        Translates the API request dict into a :class:`ResearchRequest`
        and runs it through :class:`ResearchService`. Raises any
        exception the service raises; the worker captures it as a closed
        JobV1 error code.

        Run inputs are written to ``resolved`` as they are resolved, so a
        run that refuses or raises still leaves what it resolved for its
        run record; every returned outcome also carries a copy as
        ``run_identity``. A key is present only once resolved.

        With ``control`` (the worker passes the job's), the run checks the
        cancel flag before it starts, once its inputs are resolved, and at
        every research phase boundary (``RUN_PHASES``), and it reports one
        step of progress per phase. A run stopped by a cancel returns
        ``{"ok": False, "code": "cancelled"}`` with what it resolved; the
        worker stores no result for it. Without ``control`` the run is the
        same and never stops early.

        It dispatches on the request's ``kind``: a research.backtest (also a
        request that names no kind) runs as above, a research.batch runs its
        members (``_run_batch``), a research.sweep its trials
        (``_run_sweep``), a research.walk_forward its folds
        (``_run_walk_forward``), a research.portfolio its packs on one ledger
        (``_run_portfolio``), a data.fetch_history its public candle window
        (``_run_history_fetch``), and any other kind is refused with
        ``unsupported_kind``; the API refuses those before a job exists. A
        batch, a sweep, a walk-forward or a portfolio leaves ``resolved``
        empty: its runs have records of their own. A data job resolves no
        run inputs: it is no research run.
        """

        identity = resolved if resolved is not None else {}
        kind = request_payload.get("kind", JOB_KIND_RESEARCH_BACKTEST)
        if kind == JOB_KIND_RESEARCH_BATCH:
            outcome = self._run_batch(request_payload, control)
        elif kind == JOB_KIND_RESEARCH_SWEEP:
            outcome = self._run_sweep(request_payload, control)
        elif kind == JOB_KIND_RESEARCH_WALK_FORWARD:
            outcome = self._run_walk_forward(request_payload, control)
        elif kind == JOB_KIND_RESEARCH_PORTFOLIO:
            outcome = self._run_portfolio(request_payload, control)
        elif kind == JOB_KIND_RESEARCH_BACKTEST:
            outcome = self._run_default(request_payload, identity, control)
        elif kind == JOB_KIND_DATA_FETCH_HISTORY:
            outcome = self._run_history_fetch(request_payload, control)
        else:
            outcome = {"ok": False, "code": JOB_ERROR_UNSUPPORTED_KIND, "message": UNSUPPORTED_KIND_MESSAGE}
        outcome["run_identity"] = dict(identity)
        return outcome

    def _run_batch(self, request_payload: dict, control: JobControl | None) -> dict:
        """Run a research.batch job's members in order (``application/research_batch``).

        Each member runs through ``ResearchService`` as a research.backtest
        does (``_run_batch_member``). With ``control``, the cancel flag is
        checked before every member and progress counts the members done;
        the batch file is rewritten as each member is recorded, so a cancel
        or a restart keeps the members already done. A batch cut short by a
        cancel returns ``{"ok": False, "code": "cancelled"}``, and the worker
        stores no success for it. A batch whose file could not be written
        fails: its members would not be on record. A batch that recorded
        every member reads ``succeeded`` even when every member was refused:
        the job's state says the batch ran, its members say what scored.
        """

        refusal = batch_request_refusal(request_payload)
        if refusal is not None:
            return {"ok": False, **refusal}
        # The batch file is written only for the manager's own job.
        job_id = control.job_id if control is not None else ""
        saved = {"last": control is None}

        def report(done: int, total: int) -> None:
            if control is not None:
                control.report(done, total, BATCH_PROGRESS_UNIT)

        def on_member(document: dict, index: int) -> None:
            if control is None:
                return
            run = document["members"][index].get("run")
            if isinstance(run, dict):
                with self._lock:
                    internal = self._jobs.get(job_id)
                    if internal is not None:
                        internal.member_runs.append(copy.deepcopy(run))
            saved["last"] = self._persist_batch(job_id, document)

        batch = run_batch(
            request_payload,
            job_id=job_id,
            run_member=lambda member_payload: self._run_batch_member(member_payload, control),
            stop_requested=control.cancel_requested if control is not None else None,
            report=report,
            on_member=on_member,
        )
        if batch.stopped:
            return {"ok": False, "code": JOB_STATE_CANCELLED, "message": CANCELLED_BEFORE_DONE_MESSAGE}
        if not saved["last"]:
            return {"ok": False, "code": JOB_ERROR_BATCH_NOT_SAVED, "message": BATCH_NOT_SAVED_MESSAGE}
        correlation_id = str(request_payload.get("correlation_id") or "")
        return {"ok": True, "result_ref": f"batch:{correlation_id}:{job_id}"}

    def _run_batch_member(self, member_payload: dict, control: JobControl | None = None) -> MemberOutcome:
        """Run one batch member as a research.backtest and return its ``MemberOutcome``.

        A fresh identity per member, so its run record names its own inputs
        only. The run is the nominal one alone (``batch_member``), through
        ``ResearchService``, so it meets the holdout lock (M29.6) as a single
        run does, before its data checkpoint: a lock it breaks refuses it
        with the service's code. A scored member is then kept, or not, as
        the worker keeps a single job's result (``_keep_batch_member``). A
        run that raises is recorded with ``job_failed`` and what it had
        resolved.

        With ``control`` the member also checks the cancel flag at each of
        its own phase boundaries (M29.4's checkpoint, without its progress
        reports), so a cancel stops it there as it stops a single run.

        Like a single job, the record of a member refused after it scored
        names what it resolved and no receipt digest; a cancelled one keeps
        the inputs it resolved (its receipt's, when it scored).
        """

        identity: dict = {}
        try:
            # With ``control``, M29.4's checkpoint stops the member at its next
            # phase boundary once a cancel is requested (``cancelled``).
            outcome = self._run_default(member_payload, identity, control, batch_member=True)
        except Exception:  # noqa: BLE001 — recorded with a closed code, never its text
            outcome = {"ok": False, "code": CODE_MEMBER_FAILED}
        receipt = outcome.get("legacy_receipt") if outcome.get("ok") is True else None
        scored = isinstance(receipt, dict) and bool(receipt)
        code = outcome.get("code")
        coverage = outcome.get("coverage")
        if scored:
            state = JOB_STATE_SUCCEEDED
        elif code == CODE_MEMBER_CANCELLED:
            state = JOB_STATE_CANCELLED
        else:
            state = JOB_STATE_FAILED
        kept_receipt = receipt if scored else None
        if scored:
            code = self._keep_batch_member(member_payload, outcome, identity, control)
            if code == CODE_MEMBER_CANCELLED:
                scored, state = False, JOB_STATE_CANCELLED
            elif code is not None:
                scored, state, kept_receipt = False, JOB_STATE_FAILED, None
        return MemberOutcome(
            ok=scored,
            code=None if scored else (code if isinstance(code, str) and code else CODE_MEMBER_FAILED),
            receipt=receipt if scored else None,
            run=build_run_record(
                state=state,
                request=member_payload,
                identity=identity,
                receipt=kept_receipt,
                receipt_digest=receipt_canonical_sha256(receipt) if scored else None,
            ),
            coverage=coverage if isinstance(coverage, dict) else None,
        )

    def _keep_batch_member(
        self, member_payload: dict, outcome: dict, identity: dict, control: JobControl | None
    ) -> str | None:
        """Keep a scored member's result as the worker keeps a single job's; ``None``, or why not.

        The same steps as ``_run_job``, on the member: the holdout store's
        writer lock first (``_holdout_store_held``), then the manager lock,
        under which the cancel flag is read and the member's holdout lock is
        recorded (``_record_holdout``, with the batch job's id and the
        member's run id). A cancel requested by then keeps nothing and writes
        nothing to the store (``cancelled``); a lock the store refuses or
        cannot save refuses the member with that code. Without ``control``
        (a runner called outside the worker) nothing is recorded, as for a
        single run.
        """

        return self._keep_scored_run(member_payload, outcome, identity, control)[0]

    def _keep_scored_run(
        self, run_payload: dict, outcome: dict, identity: dict, control: JobControl | None
    ) -> tuple[str | None, dict | None]:
        """Keep one scored run of a multi-run job; ``(None or why not, the reveal it recorded)``.

        A batch member (``_keep_batch_member``), a sweep trial and a sweep's
        holdout run are each kept here, as the worker keeps a single job's
        result: the holdout store's writer lock first (``_holdout_store_held``,
        taken only for a run that records a holdout), then the manager lock,
        never the store under the manager lock. Under the manager lock the
        cancel flag is read, and the run's holdout lock or reveal is recorded
        (``_record_holdout``) with the job's id and the run's own request
        and run id. A cancel requested by then keeps nothing and writes
        nothing to the store (``cancelled``); a lock or reveal the store
        refuses or cannot save refuses the run with that code. The second
        item is the run's recorded reveal (``{"recorded", "count",
        "revealed_at", "tf"}``) for a confirmation run, else ``None``.
        Without ``control`` (a runner called outside the worker) nothing is
        recorded, as for a single run.
        """

        if control is None:
            return None, None
        with self._lock:
            owner = self._jobs.get(control.job_id)
            cancel_event = owner.cancel_event if owner is not None else threading.Event()
        # The run as a job of its own for the holdout writers: the job's id, the run's request.
        run_job = _InternalJob(
            id=control.job_id,
            kind=JOB_KIND_RESEARCH_BACKTEST,
            correlation_id="",
            created_at="",
            request=run_payload,
        )
        store = ExitStack()
        store_held = store.enter_context(self._holdout_store_held(outcome, None, cancel_event))
        with store, self._lock:
            if cancel_event.is_set():
                return CODE_MEMBER_CANCELLED, None
            refusal = self._record_holdout(run_job, outcome, identity, store_held=store_held)
        return (None if refusal is None else refusal["code"]), run_job.holdout_reveal

    def _resolve_pack_path(self, request_payload: dict) -> tuple[Any, dict | None, dict | None]:
        """The pack file a research request runs: its ``pack_path``, else its revision's file.

        Returns ``(pack_path, pack, refusal)``. A revision's ``pack`` comes
        from one read of its file checked against its id
        (``StrategyDraftService.checked_revision``), and is what the job
        identifies, places, sizes and scores: the file is not read again, so
        one replaced after this check never runs under the revision's id.
        ``pack`` is ``None`` for a ``pack_path``, which is read as before.
        ``refusal`` is the ``not_found`` outcome of a revision the draft store
        does not hold, ``revision_changed`` for one whose file no longer holds
        the bytes its id names, and ``missing_pack`` for one whose file cannot
        be read. The request's ``pack_path`` wins over its ``revision_id``, as
        the API's refusal of both together expects.
        """

        pack_path = request_payload.get("pack_path", "")
        revision_id = request_payload.get("revision_id")
        if not pack_path and isinstance(revision_id, str) and revision_id:
            from krellbot.application.strategy import (
                REVISION_CHANGED,
                RevisionChanged,
                RevisionNotFound,
                StrategyDraftService,
                revision_unreadable_message,
            )

            try:
                path, _raw, pack = StrategyDraftService(home=self._home).checked_revision(revision_id)
            except RevisionChanged as exc:
                return "", None, {"ok": False, "code": REVISION_CHANGED, "message": exc.message}
            except RevisionNotFound:
                return "", None, {"ok": False, "code": JOB_ERROR_NOT_FOUND, "message": "revision not found"}
            except OSError:
                message = revision_unreadable_message(revision_id)
                return "", None, {"ok": False, "code": "missing_pack", "message": message}
            return str(path), pack, None
        return pack_path, None, None

    def _research_request(self, request_payload: dict, identity: dict) -> tuple[Any, dict | None]:
        """The ``ResearchRequest`` a research request makes, and the run inputs the job layer resolves.

        Returns ``(request, None)``, or ``(None, outcome)`` with the refused
        outcome of a request that cannot run. Run inputs are written to
        ``identity`` as they are resolved, so a refusal still leaves what was
        resolved for the run record. A research.backtest, a batch member and
        a research.sweep (its shared inputs) all build their request here.
        """

        from krellbot import __version__ as engine_version
        from krellbot.application.research import ResearchRequest

        identity["engine_version"] = engine_version
        pack_path, pack, refused = self._resolve_pack_path(request_payload)
        if refused is not None:
            return None, refused
        if pack_path:
            identity.update(_pack_identity(Path(str(pack_path)), pack))
        venue, pair, refusal = _resolve_market(
            pack_path, request_payload.get("venue"), request_payload.get("pair"), pack
        )
        if refusal is not None:
            return None, {"ok": False, **refusal}
        if venue:
            identity["venue"] = venue
        timeframe = request_payload.get("timeframe")
        dataset_id = request_payload.get("dataset_id")
        dataset_csv, refusal = _resolve_dataset_id(self._home, dataset_id, request_payload.get("dataset_csv"))
        if refusal is not None:
            return None, {"ok": False, **refusal}
        if dataset_csv:
            identity.update(_dataset_identity(Path(str(dataset_csv))))
        starting_cash = request_payload.get("starting_cash")
        fee_bps = request_payload.get("fee_bps")
        slippage_bps = request_payload.get("slippage_bps")
        slippage_mult = request_payload.get("slippage_mult")
        from_ms = request_payload.get("from_ms")
        to_ms = request_payload.get("to_ms")
        # API contract: only the literal boolean ``True``
        # may enable the allow_gaps override. Omission, ``False``,
        # ``None``, strings (including "true"/"false"), numbers, arrays
        # and objects are treated as ``False`` at this conversion
        # boundary — never a new schema rejection.
        allow_gaps = request_payload.get("allow_gaps") is True
        holdout_from_ms_raw = request_payload.get("holdout_from_ms")
        holdout_to_ms_raw = request_payload.get("holdout_to_ms")

        starting_cash_decimal, cash_refusal = _coerce_starting_cash(starting_cash)
        if cash_refusal is not None:
            return None, {"ok": False, **cash_refusal}

        kwargs: dict = {
            "pack_path": Path(str(pack_path)) if pack_path else Path("."),
            # A saved revision runs the pack checked against its id, never its file read again.
            "pack": pack,
            "venue": str(venue),
            "pair": str(pair) if isinstance(pair, str) else None,
            "timeframe": str(timeframe) if isinstance(timeframe, str) else None,
            "dataset_csv": Path(str(dataset_csv)) if dataset_csv else None,
            "starting_cash": starting_cash_decimal,
            "fee_bps": int(fee_bps) if fee_bps is not None else None,
            "slippage_bps": int(slippage_bps) if slippage_bps is not None else None,
            "slippage_mult": float(slippage_mult) if slippage_mult is not None else None,
            "from_ms": int(from_ms) if from_ms is not None else None,
            "to_ms": int(to_ms) if to_ms is not None else None,
            "allow_gaps": allow_gaps,
        }
        # Costs the request sent are what the run uses; an unsent one is the
        # engine default, which only the run resolves (its receipt states it).
        for key in ("fee_bps", "slippage_bps", "slippage_mult"):
            if kwargs[key] is not None:
                identity[key] = kwargs[key]
        identity["from_ms"] = kwargs["from_ms"]
        identity["to_ms"] = kwargs["to_ms"]
        # A holdout bound that is not an int is refused by the run, so it stays unresolved.
        for key, raw in (("holdout_from_ms", holdout_from_ms_raw), ("holdout_to_ms", holdout_to_ms_raw)):
            if raw is None or type(raw) is int:
                identity[key] = raw
        if "holdout_from_ms" in request_payload:
            kwargs["holdout_from_ms"] = holdout_from_ms_raw
        if "holdout_to_ms" in request_payload:
            kwargs["holdout_to_ms"] = holdout_to_ms_raw
        if "nodes" in request_payload:
            kwargs["nodes"] = request_payload.get("nodes")
        # The service refuses a malformed pin id (``invalid_pin_id``) itself.
        kwargs["pin_id"] = request_payload.get("pin_id")
        # Only the literal ``True`` scores a locked holdout (the API refuses a non-boolean).
        kwargs["confirmation"] = request_payload.get("confirmation") is True
        return ResearchRequest(**kwargs), None

    # ---- research.sweep ----------------------------------------------------

    @staticmethod
    def _sweep_failed(code: Any) -> dict:
        """A sweep that cannot start its trials, with fixed words for its code (never the service's)."""
        code = code if isinstance(code, str) and code else JOB_ERROR_JOB_FAILED
        return {"ok": False, "code": code, "message": sweep_message(code)}

    def _grid_setup(
        self,
        request_payload: dict,
        size_refusal: Callable[[dict, dict], dict | None],
        failed: Callable[[Any], dict],
    ) -> tuple[_GridSetup | None, dict | None]:
        """Resolve what a sweep's or a walk-forward's trials share, once; ``(setup, None)`` or ``(None, outcome)``.

        The shared inputs (strategy, dataset, market, window, holdout bounds,
        starting cash) are resolved as a research.backtest resolves them
        (``_research_request``). The pack is read and linted once in full,
        its declared grid included, and its size checked again
        (``size_refusal``). Every trial then scores the dataset bytes read
        here. ``failed(code)`` words a refusal in the job's own fixed words.
        """

        from krellbot.application.research import ResearchService
        from krellbot.pack import lint as pack_lint

        base_identity: dict = {}
        base_request, refused = self._research_request(request_payload, base_identity)
        if refused is not None:
            return None, failed(refused.get("code"))
        pack = base_request.pack
        if pack is None:
            pack = ResearchService(home=self._home).load_pack(base_request.pack_path)
        if pack is None:
            return None, failed("missing_pack")
        if pack_lint.is_legacy(pack):
            return None, failed("legacy_pack_not_runnable")
        # The whole grid is linted here, once; each trial lints its own variant only.
        if pack_lint.check(pack):
            return None, failed("invalid_pack")
        refusal = size_refusal(pack, request_payload)
        if refusal is not None:
            return None, {"ok": False, **refusal}
        # Every trial scores the bytes read here, before the first trial.
        digest = base_identity.get("data_manifest_sha256")
        if not isinstance(digest, str):
            return None, failed(
                "invalid_dataset" if base_request.dataset_csv is not None else "no_dataset_and_no_fetch"
            )
        # The run records echo the strategy source only, never a dataset path.
        payload = {key: request_payload[key] for key in ("pack_path", "revision_id") if key in request_payload}
        return _GridSetup(request=base_request, identity=base_identity, pack=pack, digest=digest, payload=payload), None

    @staticmethod
    def _trial_identity(base: dict, trial: SweepTrial) -> dict:
        """A trial's run inputs: the sweep's shared ones, its variant's identity and its costs."""
        identity = dict(base)
        identity["pack_sha256"] = trial.pack_sha256
        strategy_id = trial.pack.get("id")
        if isinstance(strategy_id, str) and strategy_id:
            identity["strategy_id"] = strategy_id
        else:
            identity.pop("strategy_id", None)
        if trial.fee_bps is not None:
            identity["fee_bps"] = trial.fee_bps
        if trial.slippage_bps is not None:
            identity["slippage_bps"] = trial.slippage_bps
        return identity

    @staticmethod
    def _trial_request(base_request: Any, trial: SweepTrial) -> Any:
        """The research request a trial runs: its variant in memory, linted without its grid, at its costs."""
        request = replace(base_request, pack=trial.pack, expand_parameters=False, pin_id=None, confirmation=False)
        if trial.fee_bps is not None:
            request = replace(request, fee_bps=trial.fee_bps)
        if trial.slippage_bps is not None:
            request = replace(request, slippage_bps=trial.slippage_bps)
        return request

    def _run_sweep(self, request_payload: dict, control: JobControl | None) -> dict:
        """Run a research.sweep job's trials in order, then score its holdout once (``application/research_sweep``).

        The shared inputs (strategy, dataset, market, window, holdout bounds,
        starting cash) are resolved once, as a research.backtest resolves
        them (``_research_request``). The pack is linted once in full, its
        declared grid included, and the size checked again; each trial then
        runs one variant at one cost scenario (``_run_sweep_trial``). With
        ``control`` the cancel flag is checked before every trial (and at
        each phase of a variant's first trial), progress counts the trials
        done, and the ledger and results are rewritten as each trial is
        recorded, so a cancel or a restart keeps the trials already done.
        Every trial's run record joins the job's ``member_runs`` for
        variants tried.

        Once every trial has run, the best trial is chosen
        (``research_sweep.select``) and its locked holdout scored once
        (``_score_sweep_holdout``). A Bayesian search (``optimizer``) runs only
        the variants it proposes (``bayesian_sweep.search``) and never scores
        the holdout or records a reveal; its entry says whether a lock exists
        and covers bars it scored (``_search_holdout``). A sweep cut short by
        a cancel returns ``cancelled``; one that reached its wall-time limit fails with
        ``sweep_time_limit``; one whose files could not be written fails
        with ``sweep_not_saved``. A sweep that recorded every trial reads
        ``succeeded`` even when every trial was refused: its trials say what
        scored. Messages are fixed text chosen by code.

        With more than one research worker, a grid of more than one trial
        that is no search and declares no holdout bounds is scored in a few
        processes (``trial_workers``, ADR 1159), as an expanded walk-forward's
        in-sample trials are (ADR 0711). Each hands back its outcome and the
        bars it scored. This thread still records every trial in the planned
        order, and only once the processes have ended does it select and score
        the holdout. So a sweep that completes writes and answers the same as
        with one worker.
        """

        from krellbot.application.research import ResearchService, holdout_lock_key

        refusal = sweep_request_refusal(request_payload)
        if refusal is not None:
            return {"ok": False, **refusal}
        if control is not None and control.cancel_requested():
            return {"ok": False, "code": JOB_STATE_CANCELLED, "message": CANCELLED_BEFORE_DONE_MESSAGE}
        # The sweep's files are written only for the manager's own job.
        job_id = control.job_id if control is not None else ""

        setup, failed = self._grid_setup(request_payload, sweep_size_refusal, self._sweep_failed)
        if setup is None:
            return failed or self._sweep_failed(None)
        base_request, base_identity, pack = setup.request, setup.identity, setup.pack
        sweep_digest, base_payload = setup.digest, setup.payload

        trials = plan_trials(pack, request_payload)
        ledger = new_ledger_document(job_id)
        # Bayesian search lists only the variants it proposes, as it proposes them (``bayesian_sweep``).
        optimizer = request_payload.get("optimizer")
        results = new_results_document(job_id, pack, request_payload, trials if optimizer is None else [])
        execute = run_sweep
        search_key = None
        if optimizer is not None:
            execute = bayesian_sweep.search
            results["optimizer"] = bayesian_sweep.new_search_record(optimizer, trials)
            # The lock every trial's run meets, keyed as the research service keys it; read when the search ends.
            search_key = self._walk_forward_lock_key(
                pack, venue=base_request.venue, pair=base_request.pair, timeframe=base_request.timeframe
            )
            named = (base_request.venue, base_request.pair, pack.get("timeframe"))
            if search_key is None and all(isinstance(text, str) and text for text in named):
                # A pair the pack names no market for on this venue: every trial is refused before it meets a
                # lock, but a lock can outlast a market the strategy dropped, so the entry reads the one named.
                search_key = holdout_lock_key(
                    pack, venue=base_request.venue, pair=base_request.pair, timeframe=pack["timeframe"]
                )
        saved = {"last": self._persist_sweep(job_id, ledger, results) if control is not None else True}
        # What the run in flight had resolved at its last phase boundary.
        reached: dict = {}
        # The first and last bar each trial scored, ``None`` where unknown (``_run_sweep_trial``).
        scored: dict[str, tuple[int, int] | None] = {}

        def checkpoint(_phase: str, resolved: dict) -> None:
            reached["resolved"] = resolved
            if control is not None:
                control.stop_if_cancelled()

        service = ResearchService(home=self._home, checkpoint=checkpoint)

        def record(sweep: SweepRun) -> None:
            if control is None:
                return
            runs = run_records(sweep.results)
            with self._lock:
                internal = self._jobs.get(job_id)
                if internal is not None:
                    internal.member_runs = copy.deepcopy(runs)
            saved["last"] = self._persist_sweep(job_id, sweep.ledger, sweep.results)

        def not_reached(trial: SweepTrial) -> dict:
            # A trial the sweep never started keeps the inputs the sweep resolved for it.
            return build_run_record(
                state=JOB_STATE_CANCELLED,
                request=base_payload,
                identity=self._trial_identity(base_identity, trial),
                receipt=None,
                receipt_digest=None,
            )

        def report(done: int, total: int) -> None:
            if control is not None:
                control.report(done, total, SWEEP_PROGRESS_UNIT)

        def score_here(trial: SweepTrial) -> TrialOutcome:
            return self._run_sweep_trial(
                trial, base_request, base_identity, base_payload, sweep_digest, service, control, reached, scored
            )

        started = _sweep_clock()

        def deadline_passed() -> bool:
            return _sweep_clock() - started >= SWEEP_WALL_TIME_LIMIT_S

        run_trial: Callable[[SweepTrial], TrialOutcome] = score_here
        with ExitStack() as resources:
            # A grid's trials do not depend on each other, so with research workers a few processes score them
            # (``trial_workers``, ADR 1159). A search picks each variant from the scores so far, and declared holdout
            # bounds are locked by this thread alone, so those trials run here. So does a grid of one trial.
            workers = min(len(trials), trial_workers.width(self._limit))
            grid = optimizer is None and base_request.holdout_from_ms is None and base_request.holdout_to_ms is None
            pool = trial_workers.open_pool(resources, workers) if grid and workers > 1 else None
            if pool is not None:
                consume = trial_workers.ordered(
                    pool,
                    workers,
                    trials,
                    partial(
                        trial_workers.score_with_windows,
                        home=self._home,
                        request=base_request,
                        identity=base_identity,
                        payload=base_payload,
                        digest=sweep_digest,
                    ),
                    # This thread's own run notes its bars itself.
                    lambda trial: (score_here(trial), {}),
                    control.cancel_requested if control is not None else lambda: False,
                    deadline_passed,
                    lambda handed_back: (self._cancelled_once_scored(handed_back[0]), handed_back[1]),
                )

                def from_workers(trial: SweepTrial) -> TrialOutcome:
                    try:
                        outcome, windows = consume(trial)
                    except Exception:
                        # Bars this thread's own run noted stand, as with one worker. Otherwise which bars the trial
                        # scored cannot be known, so no holdout is scored after it.
                        scored.setdefault(trial.trial_id, None)
                        raise
                    # The bars it scored join the record with the trial, in the planned order.
                    scored.update(windows)
                    return outcome

                run_trial = from_workers
            sweep = execute(
                trials,
                ledger=ledger,
                results=results,
                run_trial=run_trial,
                not_reached=not_reached,
                stop_requested=control.cancel_requested if control is not None else None,
                deadline_passed=deadline_passed,
                report=report,
                on_trial=record,
            )
        # Every process has ended here: the selection and the holdout run are this thread's alone.
        coverage = results.get("coverage")
        stopped: dict = {} if not isinstance(coverage, dict) else {"coverage": coverage}
        if sweep.stopped is not None:
            results["holdout"] = (
                holdout_entry(HOLDOUT_NOT_SCORED, code=sweep.stopped, message=not_scored_message(sweep.stopped))
                if optimizer is None
                else self._search_holdout(search_key, results, scored)
            )
            record(sweep)
            if sweep.stopped == CODE_SWEEP_TIME_LIMIT:
                return {**self._sweep_failed(CODE_SWEEP_TIME_LIMIT), **stopped}
            return {"ok": False, "code": JOB_STATE_CANCELLED, "message": CANCELLED_BEFORE_DONE_MESSAGE, **stopped}

        best = select(results)
        if optimizer is not None:
            # The search steered itself by development results: its holdout is never scored or revealed.
            results["holdout"] = self._search_holdout(search_key, results, scored)
        elif best is None:
            results["holdout"] = holdout_entry(
                HOLDOUT_NOT_SCORED, code=CODE_NO_BEST_TRIAL, message=not_scored_message(CODE_NO_BEST_TRIAL)
            )
        else:
            trial = next(trial for trial in trials if trial.trial_id == best["trial_id"])
            # Every trial's scored bars, whatever bytes it read; unknown for one makes them all unknown.
            windows = None if any(window is None for window in scored.values()) else dict(scored)
            results["holdout"] = self._score_sweep_holdout(
                trial, best, base_request, base_identity, base_payload, sweep_digest, service, control, reached, windows
            )
        record(sweep)
        if results["holdout"]["code"] == CODE_TRIAL_CANCELLED:
            return {"ok": False, "code": JOB_STATE_CANCELLED, "message": CANCELLED_BEFORE_DONE_MESSAGE, **stopped}
        if not saved["last"]:
            return {**self._sweep_failed(CODE_SWEEP_NOT_SAVED), **stopped}
        correlation_id = str(request_payload.get("correlation_id") or "")
        return {"ok": True, "result_ref": f"sweep:{correlation_id}:{job_id}", **stopped}

    def _run_sweep_trial(
        self,
        trial: SweepTrial,
        base_request: Any,
        base_identity: dict,
        base_payload: dict,
        sweep_digest: str,
        service: Any,
        control: JobControl | None,
        reached: dict,
        scored: dict[str, tuple[int, int] | None],
    ) -> TrialOutcome:
        return self._score_trial(
            trial,
            base_request,
            base_identity,
            base_payload,
            sweep_digest,
            service,
            control,
            reached,
            scored,
            self._keep_scored_run,
        )

    @staticmethod
    def _score_trial(
        trial: SweepTrial,
        base_request: Any,
        base_identity: dict,
        base_payload: dict,
        sweep_digest: str,
        service: Any,
        control: JobControl | None,
        reached: dict,
        scored: dict[str, tuple[int, int] | None],
        keep: Callable | None,
    ) -> TrialOutcome:
        """Run one sweep trial through ``ResearchService`` and keep it, or not, as a batch member is kept.

        A variant's trial at the first cost scenario is an ordinary run of
        the variant (``ResearchService.run``, which meets the holdout lock
        and stops at a phase boundary on a cancel); its trials at the other
        scenarios are cost reruns of it (``ResearchService.cost_rerun``,
        M28.9). Either way the trial is tied to the bytes the sweep read: a
        trial that scored others keeps no result (``dataset_changed``). A
        scored trial is then kept through ``keep`` (``_keep_scored_run``): a
        cancel by then keeps nothing, and a holdout lock the request declared
        is recorded as a single run records it. Its run record names its own
        inputs; codes are fixed and no service or exception text is kept. A
        trial worker passes no ``keep`` (``trial_workers.score``): it holds
        no job and no holdout writer, and its parent checks the cancel flag
        (``_cancelled_once_scored``).

        ``scored`` gains the first and last bar this trial's backtest scored,
        whatever bytes it read and whatever state it ends in, or ``None``
        when they cannot be known: a run that raised, a cost rerun that read
        other bytes (its result is not kept) or that was refused (it builds
        no coverage). A trial refused before its window resolved scored no
        bar and adds nothing. Only a trial that read the sweep's own bytes
        hands back its coverage, so the sweep's coverage never describes
        bytes no trial was tied to.
        """

        identity = JobManager._trial_identity(base_identity, trial)
        request = JobManager._trial_request(base_request, trial)
        reached.clear()

        def record(state: str, receipt: dict | None = None, digest: str | None = None) -> dict:
            return build_run_record(
                state=state, request=base_payload, identity=identity, receipt=receipt, receipt_digest=digest
            )

        try:
            if trial.cost_scenario == 0:
                result = service.run(request)
            else:
                result = service.cost_rerun(
                    request,
                    fee_bps=trial.fee_bps,
                    slippage_bps=trial.slippage_bps,
                    data_manifest_sha256=sweep_digest,
                )
        except JobCancelled:
            stopped = _stopped_outcome(identity, reached.get("resolved"))
            stopped_coverage = stopped.get("coverage")
            if isinstance(stopped_coverage, dict):
                scored[trial.trial_id] = (stopped_coverage["first_bar_ms"], stopped_coverage["last_bar_ms"])
            return TrialOutcome(
                state=TRIAL_CANCELLED,
                code=CODE_TRIAL_CANCELLED,
                run=record(JOB_STATE_CANCELLED),
                coverage=_sweep_coverage(stopped_coverage, sweep_digest),
            )
        except Exception:  # noqa: BLE001 — recorded with a closed code, never its text
            scored[trial.trial_id] = None
            return TrialOutcome(state=TRIAL_FAILED, code=CODE_TRIAL_FAILED, run=record(JOB_STATE_FAILED))
        if result is None:
            # The cost rerun read other bytes than the sweep's; which bars it scored is not kept.
            scored[trial.trial_id] = None
            return TrialOutcome(state=TRIAL_FAILED, code=CODE_DATASET_CHANGED, run=record(JOB_STATE_FAILED))
        coverage = result.coverage if isinstance(result.coverage, dict) else None
        if coverage is not None:
            identity["data_manifest_sha256"] = coverage["data_manifest_sha256"]
            scored[trial.trial_id] = (coverage["first_bar_ms"], coverage["last_bar_ms"])
        elif result.ok:
            scored[trial.trial_id] = _trace_window(result.detail)
        elif trial.cost_scenario != 0:
            # A refused cost rerun builds no coverage: what it read is unknown.
            scored[trial.trial_id] = None
        kept_coverage = _sweep_coverage(coverage, sweep_digest)
        if not result.ok:
            refusal = result.refusal if isinstance(result.refusal, dict) else {}
            code = refusal.get("code") if isinstance(refusal.get("code"), str) else CODE_TRIAL_FAILED
            return TrialOutcome(state=TRIAL_FAILED, code=code, run=record(JOB_STATE_FAILED), coverage=kept_coverage)
        receipt = result.legacy_receipt if isinstance(result.legacy_receipt, dict) else {}
        if receipt.get("data_manifest_sha256") != sweep_digest:
            return TrialOutcome(
                state=TRIAL_FAILED, code=CODE_DATASET_CHANGED, run=record(JOB_STATE_FAILED), coverage=kept_coverage
            )
        outcome = {"ok": True, "legacy_receipt": receipt, "holdout_check": result.holdout_check}
        code, _reveal = keep(base_payload, outcome, identity, control) if keep else (None, None)
        if code == CODE_MEMBER_CANCELLED:
            # Like a cancelled job: the inputs its receipt states, no digest, no result.
            return TrialOutcome(
                state=TRIAL_CANCELLED,
                code=CODE_TRIAL_CANCELLED,
                run=record(JOB_STATE_CANCELLED, receipt),
                coverage=kept_coverage,
            )
        if code is not None:
            return TrialOutcome(state=TRIAL_FAILED, code=code, run=record(JOB_STATE_FAILED), coverage=kept_coverage)
        metrics = receipt.get("metrics")
        return TrialOutcome(
            state=TRIAL_SUCCEEDED,
            run=record(JOB_STATE_SUCCEEDED, receipt, receipt_canonical_sha256(receipt)),
            metrics=copy.deepcopy(metrics) if isinstance(metrics, dict) else None,
            coverage=kept_coverage,
        )

    @staticmethod
    def _cancelled_once_scored(outcome: TrialOutcome) -> TrialOutcome:
        """A trial worker's outcome that a cancel overtook, kept as ``_score_trial`` keeps one through ``keep``.

        A worker scores with no ``keep`` and no cancel flag, so its parent
        applies a cancel that came by the time the outcome is back. A trial
        that succeeded is then cancelled: it keeps the inputs its receipt
        states and its coverage, but no digest and no result, as one worker
        keeps a trial the cancel reaches once it has scored. Any other outcome
        stays as it is, as one worker records a trial that failed before it
        met the cancel.
        """

        if outcome.state != TRIAL_SUCCEEDED or not isinstance(outcome.run, dict):
            return outcome
        return TrialOutcome(
            state=TRIAL_CANCELLED,
            code=CODE_TRIAL_CANCELLED,
            run={**outcome.run, "state": JOB_STATE_CANCELLED, "receipt_canonical_sha256": None},
            coverage=outcome.coverage,
        )

    def _search_holdout(self, key: Any, results: dict, scored: dict[str, tuple[int, int] | None]) -> dict:
        """A Bayesian search's ``holdout`` entry, written when it ends however it ends; never a score or a reveal.

        The search never scores the holdout, and its entry says only what is
        true of the lock when it ends. The lock is read again here, read-only,
        for ``key``: the market every trial's run meets or, for a pair the
        pack names no market for, the one the request named (``None``: a
        pack with no ``id``, which lint refuses, or an empty pair). No lock is
        said plainly, with the full sweep's ``no_lock`` status and code
        (``bayesian_sweep.no_lock_holdout``), also when declared bounds were
        never locked because no trial succeeded. A lock store that cannot be
        read refuses the entry in the store's own words. Each trial met the
        lock in place when it ran, but a lock set on this home while the
        search ran can cover bars a trial already scored. So, once a trial
        has succeeded, the lock is checked as ``_score_sweep_holdout`` checks
        a full sweep's, with ``scored`` as the trials' scored bars (one
        unknown makes them all unknown): bars it covers, or bars that cannot
        be known while it exists, refuse the entry in the full sweep's words.
        Otherwise the entry says a lock exists and covered no bars a
        succeeded trial scored (``bayesian_sweep.development_holdout``), as it
        does when no trial succeeded: then no result came from a trial's
        scored bars.
        """

        if key is None:
            return bayesian_sweep.no_lock_holdout()
        try:
            lock = read_holdout_locks(self._home).get(key)
        except HoldoutLockRefusal as exc:
            return holdout_entry(HOLDOUT_REFUSED, code=exc.code, message=refusal_message(exc.code, key))
        if lock is None:
            return bayesian_sweep.no_lock_holdout()
        development = bayesian_sweep.development_holdout()
        if not any(entry.get("state") == TRIAL_SUCCEEDED for entry in results["trials"].values()):
            return development
        windows = list(scored.values())
        if any(window is None for window in windows):
            message = unknown_scored_bars_message(key.words())
        elif any(_overlaps(window, lock) for window in windows):
            message = trial_scored_holdout_message(key.words())
        else:
            return development
        return holdout_entry(HOLDOUT_REFUSED, code=CODE_BEST_TRIAL_SCORED_HOLDOUT, message=message)

    def _score_sweep_holdout(
        self,
        trial: SweepTrial,
        best: dict,
        base_request: Any,
        base_identity: dict,
        base_payload: dict,
        sweep_digest: str,
        service: Any,
        control: JobControl | None,
        reached: dict,
        scored_windows: dict[str, tuple[int, int]] | None,
    ) -> dict:
        """Score the strategy's locked holdout once, for the sweep's best trial; the ``holdout`` entry.

        The lock is read, read-only, for the market the best trial scored
        (`research.holdout_locks`, keyed as the research service keys it). No
        lock (or a pack with no id) means no holdout run and no reveal, said
        plainly (``no_lock``). Otherwise one confirmation run of the best
        trial's variant, at its costs, scores exactly the lock's bounds, and
        is kept through ``_keep_scored_run``: M29.6's store path records it
        as a reveal (store lock, then manager lock), so its run record reads
        as a confirmation (``research.run_label``). A refusal of the run or
        of its reveal keeps no score (``refused``, with the code); a cancel
        keeps none either (``not_scored``, ``cancelled``).

        ``scored_windows`` maps each trial that scored bars to its first and
        last bar, whatever bytes it read (``None`` when any trial's bars are
        unknown). A lock another Krellbot on this home set while the sweep
        ran can cover bars a trial already scored: the selection is not
        in-sample for that lock, and scoring the holdout would confirm
        nothing. Then, or when any trial's bars are unknown, the holdout is
        refused (``best_trial_scored_holdout``) with plain words saying
        which, before any run: no reveal is recorded and nothing is labelled
        a confirmation.
        """

        from krellbot.application.research import holdout_lock_key

        run = best.get("run") if isinstance(best.get("run"), dict) else {}
        inputs = run.get("inputs") if isinstance(run.get("inputs"), dict) else {}
        venue, pair, tf = inputs.get("venue"), inputs.get("pair"), inputs.get("tf")
        key = None
        if all(isinstance(value, str) and value for value in (venue, pair, tf)):
            key = holdout_lock_key(trial.pack, venue=venue, pair=pair, timeframe=tf)
        trial_id = trial.trial_id
        if key is None:
            return holdout_entry(
                HOLDOUT_NO_LOCK,
                code=CODE_HOLDOUT_NOT_LOCKED,
                message=no_lock_message("this strategy"),
                trial_id=trial_id,
            )
        try:
            lock = read_holdout_locks(self._home).get(key)
        except HoldoutLockRefusal as exc:
            return holdout_entry(HOLDOUT_REFUSED, code=exc.code, trial_id=trial_id)
        if lock is None:
            return holdout_entry(
                HOLDOUT_NO_LOCK, code=CODE_HOLDOUT_NOT_LOCKED, message=no_lock_message(key.words()), trial_id=trial_id
            )
        # Bars that cannot be known cannot be shown to miss the lock.
        overlapping: list[str] = []
        for scored_id, (first_ms, last_ms) in (scored_windows or {}).items():
            try:
                assert_disjoint(first_ms, last_ms, lock.holdout_from_ms, lock.holdout_to_ms)
            except HoldoutOverlap:
                overlapping.append(scored_id)
        if scored_windows is None or overlapping:
            if scored_windows is None:
                message = unknown_scored_bars_message(key.words())
            elif trial_id in overlapping:
                message = best_scored_holdout_message(key.words())
            else:
                message = trial_scored_holdout_message(key.words())
            return holdout_entry(
                HOLDOUT_REFUSED, code=CODE_BEST_TRIAL_SCORED_HOLDOUT, message=message, trial_id=trial_id
            )
        if control is not None and control.cancel_requested():
            return holdout_entry(
                HOLDOUT_NOT_SCORED,
                code=CODE_TRIAL_CANCELLED,
                message=not_scored_message(CODE_TRIAL_CANCELLED),
                trial_id=trial_id,
            )
        window = {"from_ms": lock.holdout_from_ms, "to_ms": lock.holdout_to_ms}
        request = replace(
            self._trial_request(base_request, trial),
            from_ms=lock.holdout_from_ms,
            to_ms=lock.holdout_to_ms,
            confirmation=True,
        )
        payload = {**base_payload, "confirmation": True}
        identity = self._trial_identity(base_identity, trial)
        identity["from_ms"], identity["to_ms"] = lock.holdout_from_ms, lock.holdout_to_ms
        reached.clear()

        def record(state: str, receipt: dict | None = None, digest: str | None = None, reveal: dict | None = None):
            return build_run_record(
                state=state,
                request=payload,
                identity=identity,
                receipt=receipt,
                receipt_digest=digest,
                holdout_reveal=reveal,
            )

        def refused(code: str, run_record: dict) -> dict:
            return holdout_entry(HOLDOUT_REFUSED, code=code, trial_id=trial_id, window=window, run=run_record)

        try:
            result = service.run(request)
        except JobCancelled:
            return holdout_entry(
                HOLDOUT_NOT_SCORED,
                code=CODE_TRIAL_CANCELLED,
                message=not_scored_message(CODE_TRIAL_CANCELLED),
                trial_id=trial_id,
                window=window,
                run=record(JOB_STATE_CANCELLED),
            )
        except Exception:  # noqa: BLE001 — recorded with a closed code, never its text
            return refused(CODE_TRIAL_FAILED, record(JOB_STATE_FAILED))
        if isinstance(result.coverage, dict):
            identity["data_manifest_sha256"] = result.coverage["data_manifest_sha256"]
        if not result.ok:
            refusal = result.refusal if isinstance(result.refusal, dict) else {}
            code = refusal.get("code") if isinstance(refusal.get("code"), str) else CODE_TRIAL_FAILED
            return refused(code, record(JOB_STATE_FAILED))
        receipt = result.legacy_receipt if isinstance(result.legacy_receipt, dict) else {}
        if receipt.get("data_manifest_sha256") != sweep_digest:
            return refused(CODE_DATASET_CHANGED, record(JOB_STATE_FAILED))
        outcome = {"ok": True, "legacy_receipt": receipt, "holdout_check": result.holdout_check}
        code, reveal = self._keep_scored_run(payload, outcome, identity, control)
        if code == CODE_MEMBER_CANCELLED:
            return holdout_entry(
                HOLDOUT_NOT_SCORED,
                code=CODE_TRIAL_CANCELLED,
                message=not_scored_message(CODE_TRIAL_CANCELLED),
                trial_id=trial_id,
                window=window,
                run=record(JOB_STATE_CANCELLED, receipt),
            )
        if code is not None:
            return refused(code, record(JOB_STATE_FAILED))
        metrics = receipt.get("metrics")
        return holdout_entry(
            HOLDOUT_SCORED,
            trial_id=trial_id,
            window=window,
            run=record(JOB_STATE_SUCCEEDED, receipt, receipt_canonical_sha256(receipt), reveal),
            metrics=copy.deepcopy(metrics) if isinstance(metrics, dict) else None,
            reveal=None if reveal is None else {"count": reveal.get("count"), "revealed_at": reveal.get("revealed_at")},
        )

    # ---- research.walk_forward ---------------------------------------------

    @staticmethod
    def _walk_forward_failed(code: Any) -> dict:
        """A walk-forward that cannot run a fold, with fixed words for its code (never the service's)."""
        code = code if isinstance(code, str) and code else JOB_ERROR_JOB_FAILED
        return {"ok": False, "code": code, "message": walk_forward_message(code)}

    def _run_walk_forward(self, request_payload: dict, control: JobControl | None) -> dict:
        with ExitStack() as resources:
            return self._evaluate_walk_forward(request_payload, control, resources)

    def _evaluate_walk_forward(self, request_payload: dict, control: JobControl | None, resources: ExitStack) -> dict:
        """Run a research.walk_forward job's folds in order (``application/research_walk_forward``).

        The shared inputs are resolved once, as for a sweep (``_grid_setup``),
        and the folds laid out over the bars of the very dataset bytes every
        run scores (``plan_folds``). The plan is refused again here when it is
        out of the caps, or when a fold window overlaps the locked holdout or
        the declared bounds, before anything runs.

        Each fold runs M29.9's grid on its in-sample window (``run_sweep``,
        each trial through ``_run_sweep_trial``), chooses a variant by M29.9's
        rule (``research_sweep.select``), and scores that variant on its
        out-of-sample window through ``_run_sweep_trial`` too: an ordinary
        run of the variant, never a confirmation, so no reveal is recorded.
        Before each out-of-sample run the lock is read again
        (``research_walk_forward.holdout_guard``): one that covers a bar of a
        window a run has started on, or a bar a remaining fold would score,
        stops the walk-forward there (``holdout_locked_mid_run``), in the
        guard's own words. A run that failed never stops it: its bars lie
        inside its window, which the guard reads.

        An expanded study with more than one research worker, and no holdout
        bounds, scores its in-sample trials in a few processes
        (``trial_workers``, ADR 0711). This thread still records them in the
        planned order, selects, runs every out-of-sample run and owns every
        lock and holdout step. So a study that completes writes and answers
        the same as with one worker, and a cancelled one keeps what one worker
        keeps when the cancel comes once the trial in flight has scored.

        With ``control`` the cancel flag is checked before every fold, every
        trial and every out-of-sample run, progress counts every fold's
        trials, and the files are rewritten as each run is recorded. A cut
        short walk-forward records every trial it did not reach as cancelled
        and every out-of-sample run it did not reach as not scored, and
        computes no aggregate. A walk-forward that ran every fold reads
        ``succeeded`` even when a fold scored nothing: its folds say what
        scored.
        """

        from krellbot.application.research import ResearchService

        refusal = walk_forward_request_refusal(request_payload)
        if refusal is not None:
            return {"ok": False, **refusal}
        if control is not None and control.cancel_requested():
            return {"ok": False, "code": JOB_STATE_CANCELLED, "message": CANCELLED_BEFORE_DONE_MESSAGE}
        # The walk-forward's files are written only for the manager's own job.
        job_id = control.job_id if control is not None else ""

        setup, failed = self._grid_setup(request_payload, walk_forward_size_refusal, self._walk_forward_failed)
        if setup is None:
            return failed or self._walk_forward_failed(None)
        dataset_csv = setup.request.dataset_csv
        stamps, failed = self._walk_forward_stamps(
            Path(str(dataset_csv)), from_ms=setup.request.from_ms, to_ms=setup.request.to_ms, digest=setup.digest
        )
        if failed is not None:
            return self._walk_forward_failed(failed["code"])
        plan = plan_folds(
            stamps,
            in_sample_bars=request_payload["in_sample_bars"],
            out_of_sample_bars=request_payload["out_of_sample_bars"],
            expanded=request_payload.get("profile") == EXPANDED_PROFILE,
        )
        refusal = fold_plan_refusal(plan)
        if refusal is not None:
            return {"ok": False, **refusal}
        key = self._walk_forward_lock_key(
            setup.pack, venue=setup.request.venue, pair=setup.request.pair, timeframe=setup.request.timeframe
        )
        refusal = self._walk_forward_holdout_refusal(
            key, plan, (setup.request.holdout_from_ms, setup.request.holdout_to_ms)
        )
        if refusal is not None:
            return {"ok": False, **refusal}

        # Only an expanded study may score its in-sample trials in processes, and never one that declares holdout
        # bounds: every lock and reveal is written by this thread alone (``trial_workers``).
        workers = trial_workers.width(self._limit)
        pool = None
        if (
            request_payload.get("profile") == EXPANDED_PROFILE
            and setup.request.holdout_from_ms is None
            and setup.request.holdout_to_ms is None
        ):
            pool = trial_workers.open_pool(resources, workers)
        trials_by_fold = [fold_trials(setup.pack, request_payload, fold) for fold in plan.folds]
        ledger = new_ledger_document(job_id)
        document = new_walk_forward_document(job_id, setup.pack, request_payload, plan, trials_by_fold)
        saved = {"last": self._persist_walk_forward(job_id, ledger, document) if control is not None else True}
        # What the run in flight had resolved at its last phase boundary.
        reached: dict = {}
        # ``_run_sweep_trial`` records each run's coverage window here; the guard does not read it.
        coverage_windows: dict[str, tuple[int, int] | None] = {}
        # Every window a run has started on, by run: the guard's record of what any run scored. A run scores
        # only bars inside its own request window, whatever bytes it read and however it ends.
        started_windows: dict[str, tuple[int, int]] = {}

        def checkpoint(_phase: str, resolved: dict) -> None:
            reached["resolved"] = resolved
            if control is not None:
                control.stop_if_cancelled()

        service = ResearchService(home=self._home, checkpoint=checkpoint)

        # The expanded profile's progress files written since the last full save (``fold_progress``).
        expanded = document.get("profile") == EXPANDED_PROFILE
        progress_files: set[Path] = set()

        def record() -> None:
            if control is None:
                return
            runs = walk_forward_run_records(document)
            with self._lock:
                internal = self._jobs.get(job_id)
                if internal is not None:
                    internal.member_runs = copy.deepcopy(runs)
            saved["last"] = self._persist_walk_forward(job_id, ledger, document)
            if saved["last"]:
                # The full save holds every trial those files did.
                fold_progress.discard(progress_files)
                progress_files.clear()

        def record_trial(sweep: SweepRun, number: int) -> None:
            """After each in-sample trial: a full save, or for the expanded profile one small progress file.

            The expanded profile also saves in full while the last full save failed.
            """

            if control is None:
                return
            if not expanded or sweep.stopped is not None:
                record()
                return
            directory = self._sweep_dir(job_id)
            try:
                if directory is None:
                    raise ValueError("no sweep store for this job")
                progress_files.add(fold_progress.checkpoint(directory, job_id, number, ledger, sweep.results))
            except (OSError, TypeError, ValueError, KeyError, IndexError):
                # A progress file that cannot be written whole falls back to a full save.
                record()
                return
            if not saved["last"]:
                # A read uses only the progress files of the fold the last good full save left in flight, and that
                # may be an earlier fold. So while full saves fail, each trial also tries one. One that works
                # deletes every progress file it now holds; while they fail, this trial's progress file stays.
                record()
                return
            entry = sweep.results["trials"][ledger["records"][-1]["trial_id"]]
            if isinstance(entry.get("run"), dict):
                # The trial counts toward variants tried at once, as a full save would count it.
                with self._lock:
                    internal = self._jobs.get(job_id)
                    if internal is not None:
                        internal.member_runs.append(copy.deepcopy(entry["run"]))

        total = document["trial_count"]
        done_before = {"trials": 0}

        def report(done: int, _fold_total: int) -> None:
            if control is not None:
                control.report(done_before["trials"] + done, total, WALK_FORWARD_PROGRESS_UNIT)

        started = _sweep_clock()

        def deadline_passed() -> bool:
            return _sweep_clock() - started >= SWEEP_WALL_TIME_LIMIT_S

        # Why no further fold runs: ``{"code", "message"}``, or ``None`` while it goes on.
        stopped: dict | None = None
        for fold, trials in zip(plan.folds, trials_by_fold, strict=True):
            entry = document["folds"][fold.fold - 1]
            results = entry["sweep"]
            fold_request = replace(setup.request, from_ms=fold.in_sample_from_ms, to_ms=fold.in_sample_to_ms)
            fold_identity = {**setup.identity, "from_ms": fold.in_sample_from_ms, "to_ms": fold.in_sample_to_ms}

            def not_reached(trial: SweepTrial, identity: dict = fold_identity) -> dict:
                # A trial never started keeps the inputs the walk-forward resolved for it.
                return build_run_record(
                    state=JOB_STATE_CANCELLED,
                    request=setup.payload,
                    identity=self._trial_identity(identity, trial),
                    receipt=None,
                    receipt_digest=None,
                )

            # Between folds: a cancel or the time limit stops the walk-forward here.
            if stopped is None and control is not None and control.cancel_requested():
                stopped = {"code": CODE_TRIAL_CANCELLED, "message": None}
            if stopped is None and deadline_passed():
                stopped = {"code": CODE_SWEEP_TIME_LIMIT, "message": None}
            if stopped is not None:
                record_fold_not_run(
                    trials,
                    ledger=ledger,
                    results=results,
                    not_reached=not_reached,
                    code=stopped["code"],
                    message=GUARD_TRIAL_MESSAGE if stopped["code"] == CODE_HOLDOUT_LOCKED_MID_RUN else None,
                )
                entry["out_of_sample_result"] = self._walk_forward_unscored(stopped)
                record()
                continue

            started_windows[f"f{fold.fold:02d}-in-sample"] = (fold.in_sample_from_ms, fold.in_sample_to_ms)

            def score_here(trial: SweepTrial, request=fold_request, identity=fold_identity) -> TrialOutcome:
                return self._run_sweep_trial(
                    trial, request, identity, setup.payload, setup.digest, service, control, reached, coverage_windows
                )

            run_trial: Callable[[SweepTrial], TrialOutcome] = score_here
            if pool is not None:
                run_trial = trial_workers.ordered(
                    pool,
                    workers,
                    trials,
                    partial(
                        trial_workers.score,
                        home=self._home,
                        request=fold_request,
                        identity=fold_identity,
                        payload=setup.payload,
                        digest=setup.digest,
                    ),
                    score_here,
                    control.cancel_requested if control is not None else lambda: False,
                    deadline_passed,
                    self._cancelled_once_scored,
                )
            sweep = run_sweep(
                trials,
                ledger=ledger,
                results=results,
                run_trial=run_trial,
                not_reached=not_reached,
                stop_requested=control.cancel_requested if control is not None else None,
                deadline_passed=deadline_passed,
                report=report,
                on_trial=lambda sweep, number=fold.fold: record_trial(sweep, number),
            )
            done_before["trials"] += len(trials)
            if sweep.stopped is not None:
                stopped = {"code": sweep.stopped, "message": None}
                entry["out_of_sample_result"] = self._walk_forward_unscored(stopped)
                record()
                continue
            best = select(results)
            if best is None:
                entry["out_of_sample_result"] = out_of_sample_entry(OUT_OF_SAMPLE_NOT_SCORED, code=CODE_NO_BEST_TRIAL)
                record()
                continue
            entry["chosen"] = results["best"]
            entry["in_sample_metrics"] = copy.deepcopy(best.get("metrics"))

            # Between the in-sample trials and the out-of-sample run.
            if control is not None and control.cancel_requested():
                stopped = {"code": CODE_TRIAL_CANCELLED, "message": None}
            elif deadline_passed():
                stopped = {"code": CODE_SWEEP_TIME_LIMIT, "message": None}
            else:
                stopped = self._walk_forward_guard(key, started_windows, plan, fold.fold)
            if stopped is not None:
                entry["out_of_sample_result"] = self._walk_forward_unscored(stopped)
                record()
                continue

            trial = next(trial for trial in trials if trial.trial_id == best["trial_id"])
            started_windows[out_of_sample_run_id(fold.fold)] = (fold.out_of_sample_from_ms, fold.out_of_sample_to_ms)
            outcome = self._run_sweep_trial(
                replace(trial, trial_id=out_of_sample_run_id(fold.fold)),
                replace(setup.request, from_ms=fold.out_of_sample_from_ms, to_ms=fold.out_of_sample_to_ms),
                {**setup.identity, "from_ms": fold.out_of_sample_from_ms, "to_ms": fold.out_of_sample_to_ms},
                setup.payload,
                setup.digest,
                service,
                control,
                reached,
                coverage_windows,
            )
            entry["out_of_sample_result"] = out_of_sample_from(outcome)
            if outcome.state == TRIAL_SUCCEEDED:
                entry["gap"] = fold_gap(entry["in_sample_metrics"], outcome.metrics)
            elif outcome.state == TRIAL_CANCELLED:
                stopped = {"code": CODE_TRIAL_CANCELLED, "message": None}
            record()

        if stopped is None:
            document["complete"] = True
            document["aggregate"] = aggregate(document["folds"])
            record()
            if not saved["last"]:
                return self._walk_forward_failed(CODE_WALK_FORWARD_NOT_SAVED)
            correlation_id = str(request_payload.get("correlation_id") or "")
            return {"ok": True, "result_ref": f"walk_forward:{correlation_id}:{job_id}"}
        outcome = self._walk_forward_stopped(stopped)
        document["stopped"] = {"code": outcome["code"], "message": outcome["message"]}
        record()
        return outcome

    def _walk_forward_stopped(self, stopped: dict) -> dict:
        """The job outcome of a walk-forward that stopped before every fold ran, in its own words.

        A cancel reads ``cancelled`` (the worker stores no success for it),
        the time limit fails ``walk_forward_time_limit``, a mid-run lock
        ``holdout_locked_mid_run`` in the guard's own words (which say what the
        lock covers), and a lock file that cannot be read with M29.6's code
        and words.
        """
        code = stopped["code"]
        if code == CODE_TRIAL_CANCELLED:
            return {
                "ok": False,
                "code": JOB_STATE_CANCELLED,
                "message": (
                    "The walk-forward was cancelled. The folds and trials it ran are on record; "
                    "no aggregate was computed."
                ),
            }
        if code == CODE_SWEEP_TIME_LIMIT:
            return self._walk_forward_failed(CODE_WALK_FORWARD_TIME_LIMIT)
        return {"ok": False, "code": code, "message": stopped["message"] or walk_forward_message(code)}

    @staticmethod
    def _walk_forward_unscored(stopped: dict) -> dict:
        """A fold's out-of-sample result when the walk-forward stopped before scoring it."""
        if stopped["code"] in (CODE_TRIAL_CANCELLED, CODE_SWEEP_TIME_LIMIT):
            return out_of_sample_entry(OUT_OF_SAMPLE_NOT_SCORED, code=stopped["code"])
        return out_of_sample_entry(OUT_OF_SAMPLE_REFUSED, code=stopped["code"], message=stopped["message"])

    def _walk_forward_guard(
        self, key: Any, started: dict[str, tuple[int, int]], plan: FoldPlan, fold: int
    ) -> dict | None:
        """Read the lock again before fold ``fold``'s out-of-sample run; why it stops the walk-forward, or ``None``.

        A lock another Krellbot on this home set while the walk-forward ran
        stops it when it covers a bar of a window a run has started on
        (``started``: every bar any run scored lies in one), or a bar this
        fold's out-of-sample window or a later fold would score.
        A lock file that cannot be read stops it with M29.6's code and words.
        Read-only; no lock means nothing to guard.
        """

        if key is None:
            return None
        try:
            lock = read_holdout_locks(self._home).get(key)
        except HoldoutLockRefusal as exc:
            return {"code": exc.code, "message": refusal_message(exc.code, key)}
        if lock is None:
            return None
        remaining = [
            (later.out_of_sample_from_ms, later.out_of_sample_to_ms) for later in plan.folds if later.fold == fold
        ] + [(first, last) for later in plan.folds if later.fold > fold for _part, first, last in later.parts()]
        reason = holdout_guard(started, remaining, lock.holdout_from_ms, lock.holdout_to_ms)
        if reason is None:
            return None
        return {"code": CODE_HOLDOUT_LOCKED_MID_RUN, "message": holdout_guard_message(reason, key.words())}

    # ---- research.portfolio ------------------------------------------------

    def _run_portfolio(self, request_payload: dict, control: JobControl | None) -> dict:
        """Run a research.portfolio job: its packs in declared order on one ledger (``application/research_portfolio``).

        The request is read and checked again here, on the bytes this run
        reads (``prepare_portfolio``), exactly as the API checked it before
        the job existed. With ``control``, the cancel flag is checked before
        anything is read, after each pack's dataset is read, and before and
        after the backtest; progress counts those steps (``step``): one per
        pack, then the backtest, then storing the result, which only the
        worker does. A single engine run is never cut short. The wall-time
        limit of a sweep (``SWEEP_WALL_TIME_LIMIT_S``) is checked at the same
        points before the backtest: a portfolio that has not reached its
        backtest by then fails ``portfolio_time_limit``. The limit never
        bounds the backtest itself: once the engine starts it runs to its
        end, however long that takes, and a cancel requested meanwhile is
        seen only when it returns (the job reads ``cancelling`` until then).
        In practice the limit bounds reading the revisions and datasets.

        Every outcome carries the side-car document as far as the run got
        (``portfolio``): the worker writes it, scored only for a job that
        succeeds (``_keep_portfolio``), and without a result for any other
        (``_end_portfolio``). A refusal's message is fixed text chosen by its
        code, never an exception's.

        A ``pools_v1`` study (ADR 0713) prepares every pool before it scores
        any (``prepare_pools``), then runs one engine per pool in order, with
        the cancel and wall-time checks before each. Any pool that refuses,
        and any cancel or time limit before the last pool's backtest, ends
        the study with no pool's result kept; its words name the pool.
        """

        from krellbot import __version__ as engine_version

        # The worker adds the job id; the request itself never names one.
        payload = {key: value for key, value in request_payload.items() if key != "id"}
        refusal = portfolio_request_refusal(payload)
        if refusal is not None:
            return {"ok": False, **refusal}
        stopped = {"ok": False, "code": JOB_STATE_CANCELLED, "message": CANCELLED_BEFORE_DONE_MESSAGE}
        if control is not None and control.cancel_requested():
            return stopped
        # The side-car is written only for the manager's own job.
        job_id = control.job_id if control is not None else ""
        pooled = payload.get("profile") == POOL_PROFILE
        sizes = [len(request["packs"]) for request in pool_requests(payload)]
        total = sum(sizes) + 2
        if control is not None:
            control.report(0, total, PORTFOLIO_PROGRESS_UNIT)
        started = _sweep_clock()
        order: list[dict] = []

        def so_far() -> dict:
            document = new_portfolio_document(job_id, payload)
            if order:
                document["declared_order"] = copy.deepcopy(order)
            return document

        def over_time() -> bool:
            return _sweep_clock() - started >= SWEEP_WALL_TIME_LIMIT_S

        def timed_out(document: dict) -> dict:
            return {
                "ok": False,
                "code": CODE_PORTFOLIO_TIME_LIMIT,
                "message": time_limit_message(SWEEP_WALL_TIME_LIMIT_WORDS),
                "portfolio": document,
            }

        def named(index: int, words: str) -> str:
            # A pool's words name it; a single ledger's stay as they were.
            return f"Pool {index + 1}. {words}" if pooled else words

        # How many packs' datasets were read, to name the pool the time limit reached.
        read = [0]

        def pack_done(done: int) -> None:
            read[0] = done
            if control is not None:
                control.stop_if_cancelled()
                control.report(done, total, PORTFOLIO_PROGRESS_UNIT)
            if over_time():
                raise _PortfolioTimeLimit()

        try:
            prepare = prepare_pools if pooled else prepare_portfolio
            resolved = prepare(
                self._home, payload, resolve_dataset=self._dataset_resolver(), pack_done=pack_done, order=order
            )
        except JobCancelled:
            return {**stopped, "portfolio": so_far()}
        except _PortfolioTimeLimit:
            ended = timed_out(so_far())
            # The pool whose dataset was read last: pack ``read[0]`` counts from 1 across pools.
            reached = next(index for index, end in enumerate(itertools.accumulate(sizes)) if read[0] <= end)
            return {**ended, "message": named(reached, ended["message"])}
        except PortfolioRequestRefused as exc:
            refused_document = so_far()
            # A misaligned window keeps the bars that differ, for the screen to show in local time.
            refused_document["series"] = exc.series
            return {"ok": False, "code": exc.code, "message": exc.message, "portfolio": refused_document}
        ledgers = resolved if pooled else [(payload, resolved)]
        documents = []
        for request, prepared in ledgers:
            inputs = run_id_inputs(prepared, engine_version=engine_version)
            documents.append(
                prepared_document(job_id, request, prepared, run_id=compute_portfolio_run_id(inputs), inputs=inputs)
            )
        document = documents[0]
        if pooled:
            # The study binds every pool's inputs in order; it has no figures of its own.
            inputs = pool_study_inputs([doc["run_inputs"] for doc in documents])
            document = {
                **so_far(),
                "declared_order": pool_study_order(documents),
                "run_inputs": inputs,
                "run_id": compute_portfolio_run_id(inputs),
            }

        scored = []
        for index, (_, prepared) in enumerate(ledgers):
            if control is not None and control.cancel_requested():
                return {**stopped, "portfolio": document}
            if over_time():
                ended = timed_out(document)
                return {**ended, "message": named(index, ended["message"])}
            result, refused = run_prepared(prepared)
            if refused is not None:
                return {"ok": False, **refused, "message": named(index, refused["message"]), "portfolio": document}
            scored.append(scored_document(documents[index], result))
        if control is not None:
            if control.cancel_requested():
                return {**stopped, "portfolio": document}
            control.report(total - 1, total, PORTFOLIO_PROGRESS_UNIT)
        correlation_id = str(request_payload.get("correlation_id") or "")
        return {
            "ok": True,
            "result_ref": f"portfolio:{correlation_id}:{job_id}",
            "portfolio": {**document, "status": STATUS_SCORED, "result": {"pools": scored}} if pooled else scored[0],
        }

    def _run_default(
        self, request_payload: dict, identity: dict, control: JobControl | None = None, *, batch_member: bool = False
    ) -> dict:
        from krellbot.application.research import (
            RUN_PHASES,
            ResearchService,
            fills_to_json,
            window_pin_for,
        )

        # Every research phase, then storing the result (the worker's). A
        # batch member checks the cancel flag at the same points but reports
        # no progress of its own: the batch counts members.
        progress_total = len(RUN_PHASES) + 1
        if control is not None:
            if control.cancel_requested():
                return _stopped_outcome(identity, None)
            if not batch_member:
                control.report(0, progress_total, BACKTEST_PROGRESS_UNIT)
        request, refused = self._research_request(request_payload, identity)
        if refused is not None:
            return refused
        pin_id = request_payload.get("pin_id")
        checkpoint = None
        # What the research run had resolved when it last reached a phase boundary.
        reached: dict = {}
        if control is not None:
            # The job's own inputs are resolved; the research run has not started.
            if control.cancel_requested():
                return _stopped_outcome(identity, None)

            def checkpoint(phase: str, resolved: dict) -> None:
                reached["resolved"] = resolved
                control.stop_if_cancelled()
                if phase in RUN_PHASES and not batch_member:
                    control.report(RUN_PHASES.index(phase) + 1, progress_total, BACKTEST_PROGRESS_UNIT)

        # The job stores the trade list and risk metrics, so only this
        # service builds them (for the nominal run, not the cost reruns).
        # A batch member is scored once: its row reads only its receipt.
        service = ResearchService(home=self._home, analytics=not batch_member, checkpoint=checkpoint)
        # The nominal run is the stored result; the zero-cost and stressed
        # reruns only complete the costs side-car.
        try:
            result = service.run(request) if batch_member else service.run_with_cost_reruns(request)
        except JobCancelled:
            return _stopped_outcome(identity, reached.get("resolved"))
        # The coverage of the scored window, when the run resolved it; kept
        # beside the run record whatever state the job ends in.
        coverage = getattr(result, "coverage", None)
        if not isinstance(coverage, dict):
            coverage = None
        else:
            # The record names the bytes the run scored: the job layer read
            # the file before the run did, and it may have changed since.
            identity["data_manifest_sha256"] = coverage["data_manifest_sha256"]
        if not result.ok:
            refusal = result.refusal if isinstance(result.refusal, dict) else {}
            code = refusal.get("code") if isinstance(refusal.get("code"), str) else None
            message = refusal.get("message") if isinstance(refusal.get("message"), str) else "job failed"
            payload: dict = {"ok": False}
            if code is not None:
                payload["code"] = code
            payload["message"] = message
            if coverage is not None:
                payload["coverage"] = coverage
            return payload
        correlation_id = str(request_payload.get("correlation_id") or "")
        job_id = str(request_payload.get("id") or "unknown")
        # Pass the receipt + trace back to the worker verbatim. The worker
        # stores them under ``_InternalJob.result`` and the result route
        # reads them back. We do not add keys and do not coerce missing
        # fields to ``0``; the contract keeps the receipt bytes
        # byte-identical to the runner's view.
        detail = result.detail if isinstance(result.detail, dict) else {}
        trace = detail.get("trace")
        legacy_receipt = result.legacy_receipt if isinstance(result.legacy_receipt, dict) else {}
        receipt_digest = receipt_canonical_sha256(legacy_receipt)
        outcome = {
            "ok": True,
            "result_ref": f"backtest:{correlation_id}:{job_id}",
            "legacy_receipt": legacy_receipt,
            "trace": trace,
            "receipt_canonical_sha256": receipt_digest,
            # Side-car only: ``_extract_result`` never stores this key.
            "fills": fills_to_json(result.fills) if result.fills is not None else None,
        }
        if coverage is not None:
            # Kept beside the run record, never inside the stored result.
            outcome["coverage"] = coverage
            if pin_id is not None:
                # Recorded by the worker only once the job is known to succeed.
                outcome["window_pin"] = window_pin_for(coverage)
        costs = getattr(result, "costs", None)
        if isinstance(costs, dict):
            # The side-car names the receipt it describes.
            outcome["costs"] = {**costs, "receipt_canonical_sha256": receipt_digest}
        holdout_check = getattr(result, "holdout_check", None)
        if isinstance(holdout_check, HoldoutCheck):
            # Recorded by the worker only once the job is known to succeed.
            outcome["holdout_check"] = holdout_check
        analytics = getattr(result, "analytics", None)
        if isinstance(analytics, dict):
            # Side-car only, like costs: ``_extract_result`` never stores it.
            outcome["analytics"] = {**analytics, "receipt_canonical_sha256": receipt_digest}
        series = getattr(result, "timed_equity", None)
        if isinstance(series, list):
            # Side-car only, like analytics: ``_extract_result`` never stores it.
            outcome["timed_equity"] = series
        return outcome

    # ---- M31.7: fetch public candle history (a data job) -------------------

    def _run_history_fetch(self, request_payload: dict, control: JobControl | None) -> dict:
        """Run a data.fetch_history job (``application/history_fetch``).

        The request is validated again, without the clock (the API checked
        the window against it at submit), and only its own fields are read.
        With ``control``, the fetch checks the cancel flag before every
        request and before each write, and reports its steps.
        """

        from krellbot.application import history_fetch

        fields = {key: request_payload[key] for key in history_fetch.REQUEST_FIELDS if key in request_payload}
        request, refusal = history_fetch.parse_history_request(fields, now=None)
        if refusal is not None or request is None:
            return {"ok": False, **(refusal or {"code": JOB_ERROR_JOB_FAILED, "message": "job failed"})}

        def cancelled() -> bool:
            return control is not None and control.cancel_requested()

        def report(done: int) -> None:
            if control is not None:
                control.report(done, history_fetch.FETCH_STEPS, HISTORY_PROGRESS_UNIT)

        return history_fetch.run_history_fetch(
            self._home,
            request,
            catalog_path=self._home / DATASET_CATALOG_FILENAME,
            cancelled=cancelled,
            report=report,
        )

    def dataset_for(self, job_id: str) -> dict | None:
        """The dataset a succeeded data.fetch_history job stored, or ``None``.

        Read back from the content-addressed store and ``datasets.json`` by
        the job's own ``result_ref``, never by the caller's text. ``None``
        covers an unknown job, a job of another kind, one that has not
        succeeded, and a dataset ``datasets.json`` no longer names.
        """

        from krellbot.application.history_fetch import describe_dataset

        with self._lock:
            internal = self._jobs.get(job_id)
            if (
                internal is None
                or internal.kind not in DATA_JOB_KINDS
                or internal.job.state != JOB_STATE_SUCCEEDED
                or not isinstance(internal.job.result_ref, str)
            ):
                return None
            dataset_id = internal.job.result_ref
        return describe_dataset(self._home, self._home / DATASET_CATALOG_FILENAME, dataset_id)
