"""A locked holdout is scored only by a recorded confirmation run (F23).

``research/holdout_locks.py`` keeps ``<home>/research/holdout-locks.json``,
keyed by ``(strategy_id, venue, pair, tf)``. A research job that succeeds
with holdout bounds locks them. A later job for that key that declares other
bounds refuses with ``holdout_lock_changed``. A later job whose scored window
overlaps the lock refuses with ``holdout_overlap``, whether or not it sends
holdout bounds, unless it is an explicit confirmation run
(``confirmation: true``). Each confirmation run is recorded as a reveal: who,
when, which job and run, and a running count. ``ResearchService`` only reads
the store; the job layer records locks and reveals with its own clock.

Every candle below is synthetic local data, never market data, and every
number is a backtest fixture, never market performance.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
import sys
import textwrap
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

import krellbot.api.app as app_module
import krellbot.application.research as research_module
import krellbot.backtest.receipt as receipt_module
import krellbot.research.holdout_locks as holdout_locks_module
from krellbot import cli
from krellbot.agent.arm_registry import registry_lock
from krellbot.api.jobs import JobManager, receipt_canonical_sha256
from krellbot.application.research import ResearchRequest, ResearchService
from krellbot.mcp import McpTools
from krellbot.research.holdout_locks import (
    HOLDOUT_LOCK_NOT_SAVED_MESSAGE,
    HOLDOUT_LOCKS_UNREADABLE_MESSAGE,
    HoldoutLockChanged,
    HoldoutLockKey,
    HoldoutLocksUnreadable,
    InvertedHoldout,
    holdout_locks_for_strategy,
    holdout_locks_path,
    record_holdout_lock,
)
from krellbot.research.window_pins import WindowPin, record_window_pin, window_pins_path
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _cancel_job, _get_job, _submit_job
from tests.test_research_coverage_manifest import (
    HOUR_MS,
    PINNED_ENGINE_VERSION,
    PINNED_RECEIPT_DIGESTS,
    T0,
    _csv,
    _determinism_cases,
    _get,
    _job_file,
    _pack,
    _read_headers,
    _row,
    _run,
    _wait_terminal,
    _write,
)
from tests.test_research_run_identity import _block_runs_for

STRATEGY = "synthetic-coverage"
KEY = HoldoutLockKey(strategy_id=STRATEGY, venue="kraken", pair="SUIUSD", tf="1h")
CLOSES = ("100", "101", "102", "103", "99", "98", "104", "105", "106", "104", "103", "107")
ROWS = [_row(T0 + index * HOUR_MS, close) for index, close in enumerate(CLOSES)]
LAST_BAR_MS = T0 + (len(CLOSES) - 1) * HOUR_MS
# The development window and the holdout after it share no bar.
DEV_FROM_MS = T0
DEV_TO_MS = T0 + 5 * HOUR_MS
HOLDOUT_FROM_MS = T0 + 8 * HOUR_MS
HOLDOUT_TO_MS = LAST_BAR_MS
SHA256_HEX = re.compile(r"[0-9a-f]{64}")
ISO_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
SWAPPED = {"holdout_from_ms": HOLDOUT_TO_MS, "holdout_to_ms": HOLDOUT_FROM_MS}
ORDER_MESSAGE = "holdout_from_ms must be on or before holdout_to_ms"
# A reveal or a lock never carries a score: the score lives only in the
# confirmation run's own stored backtest result.
SCORE_WORDS = ("equity", "return", "pnl", "metrics", "drawdown", "profit", "trade_count", "fill_price")


def _payload(pack_path: Path, csv_path: Path, **overrides) -> dict:
    payload = {
        "kind": "research.backtest",
        "correlation_id": "holdout-lock",
        "pack_path": str(pack_path),
        "dataset_csv": str(csv_path),
        "venue": "kraken",
        "fee_bps": 10,
        "slippage_bps": 20,
        "from_ms": DEV_FROM_MS,
        "to_ms": DEV_TO_MS,
    }
    payload.update(overrides)
    return {key: value for key, value in payload.items() if value is not None}


def _bounds() -> dict:
    return {"holdout_from_ms": HOLDOUT_FROM_MS, "holdout_to_ms": HOLDOUT_TO_MS}


def _over_holdout() -> dict:
    return {"from_ms": HOLDOUT_FROM_MS, "to_ms": HOLDOUT_TO_MS}


def _setup(home: Path, *, strategy_id: str = STRATEGY):
    pack_path = _write(home / "inputs" / f"{strategy_id}.json", json.dumps(_pack(strategy_id=strategy_id), indent=2))
    csv_path = _write(home / "inputs" / "candles.csv", _csv(ROWS))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    return pack_path, csv_path, app, csrf, session


def _store(home: Path) -> dict:
    return json.loads(holdout_locks_path(home).read_text(encoding="utf-8"))


def _failed(app, csrf: str, session: str, payload: dict) -> dict:
    job_id = _run(app, csrf, session, payload, expect="failed")
    _s, snap = _get_job(app, csrf, session, job_id)
    return {"id": job_id, **snap["error"]}


def _run_record(app, csrf: str, session: str, job_id: str) -> dict:
    status, body = _get(app, f"/api/v1/jobs/{job_id}/run", _read_headers(csrf, session))
    assert status == 200, body
    return body["run"]


def _locks_route(app, csrf: str, session: str, strategy_id: str = STRATEGY) -> tuple[int, dict]:
    return _get(app, f"/api/v1/research/holdout-locks/{strategy_id}", _read_headers(csrf, session))


def _assert_no_score(value: object) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            assert not any(word in key for word in SCORE_WORDS), key
            _assert_no_score(item)
    elif isinstance(value, list):
        for item in value:
            _assert_no_score(item)


def _lock_then_reveal(home: Path):
    pack_path, csv_path, app, csrf, session = _setup(home)
    locking = _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    confirming = _run(app, csrf, session, _payload(pack_path, csv_path, confirmation=True, **_over_holdout()))
    return pack_path, csv_path, app, csrf, session, locking, confirming


def _agent_backtest(home: Path, pack_path: Path, csv_path: Path, **params) -> dict:
    """The agent ``backtest`` tool, which reads packs and data from the home's own folders."""

    agent_pack = _write(home / "packs" / "locked.json", pack_path.read_bytes())
    agent_csv = _write(home / "cache" / "kraken__SUIUSD__1h.csv", csv_path.read_bytes())
    return McpTools(home).call(
        "backtest", pack_path=str(agent_pack), dataset_csv=str(agent_csv), venue="kraken", **params
    )


def _reveal_digest(reveal: dict) -> str:
    """A reveal's ``entry_sha256``, recomputed as an editor who knows the scheme would."""

    fields = {key: value for key, value in reveal.items() if key != "entry_sha256"}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _another_locks_after_the_run(monkeypatch, home: Path, **bounds) -> None:
    """Lock ``KEY`` to ``bounds`` once each run has passed its own check: another process, mid-run."""

    original = ResearchService.run_with_cost_reruns

    def run_then_another_locks(self, request):
        result = original(self, request)
        record_holdout_lock(
            home, KEY, locked_at="2026-11-30T00:00:00Z", job_id="another-process", run_id=None, **bounds
        )
        return result

    monkeypatch.setattr(ResearchService, "run_with_cost_reruns", run_then_another_locks)


# ---------------------------------------------------------------------------
# 1. A job that succeeds with holdout bounds locks them
# ---------------------------------------------------------------------------


def test_a_job_that_succeeds_with_holdout_bounds_locks_them(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    assert holdout_locks_path(home) == home / "research" / "holdout-locks.json"
    assert not holdout_locks_path(home).exists()

    job_id = _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))

    store = _store(home)
    assert store["schema_version"] == "1"
    [lock] = store["locks"]
    run = _run_record(app, csrf, session, job_id)
    assert lock["strategy_id"] == STRATEGY
    assert (lock["venue"], lock["pair"], lock["tf"]) == ("kraken", "SUIUSD", "1h")
    assert (lock["holdout_from_ms"], lock["holdout_to_ms"]) == (HOLDOUT_FROM_MS, HOLDOUT_TO_MS)
    assert ISO_UTC.fullmatch(lock["locked_at"]), lock
    assert lock["locked_by_job_id"] == job_id
    assert lock["locked_by_run_id"] == run["run_id"] and SHA256_HEX.fullmatch(run["run_id"])
    assert lock["reveals"] == []
    _assert_no_score(store)
    # The run record of a development run keeps its M29.1 shape.
    assert set(run) == {"schema_version", "run_id", "inputs", "receipt_canonical_sha256", "request", "state"}
    assert run["request"] == {"revision_id": None, "strategy_id": STRATEGY}

    # The same bounds again change nothing, after a restart too.
    before = holdout_locks_path(home).read_bytes()
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    restarted = _build_app(home)
    csrf2, session2 = _bootstrap_session(restarted)
    _run(restarted, csrf2, session2, _payload(pack_path, csv_path, **_bounds()))
    assert holdout_locks_path(home).read_bytes() == before


def test_a_job_that_fails_or_sends_no_bounds_locks_nothing(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    overlapping = {"holdout_from_ms": DEV_TO_MS, "holdout_to_ms": HOLDOUT_TO_MS}
    assert _failed(app, csrf, session, _payload(pack_path, csv_path, **overlapping))["code"] == "holdout_overlap"
    _run(app, csrf, session, _payload(pack_path, csv_path))
    assert not holdout_locks_path(home).exists()


# ---------------------------------------------------------------------------
# 2. Later jobs for the key: changed bounds and overlapping windows refuse
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bounds",
    [
        {"holdout_from_ms": HOLDOUT_FROM_MS + HOUR_MS, "holdout_to_ms": HOLDOUT_TO_MS},
        {"holdout_from_ms": HOLDOUT_FROM_MS, "holdout_to_ms": HOLDOUT_TO_MS + HOUR_MS},
    ],
    ids=["from", "to"],
)
def test_a_later_job_that_declares_other_bounds_refuses_with_holdout_lock_changed(home: Path, bounds: dict) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    before = holdout_locks_path(home).read_bytes()

    error = _failed(app, csrf, session, _payload(pack_path, csv_path, **bounds))
    assert error["code"] == "holdout_lock_changed"
    assert "locked" in error["message"] and "holdout_from_ms" not in error["message"]
    # A confirmation run cannot move the lock either.
    moved = _payload(pack_path, csv_path, confirmation=True, **_over_holdout(), **bounds)
    assert _failed(app, csrf, session, moved)["code"] == "holdout_lock_changed"
    assert holdout_locks_path(home).read_bytes() == before


@pytest.mark.parametrize(
    "request_overrides",
    [
        _over_holdout(),
        {**_over_holdout(), **_bounds()},
        # One shared bar is overlap, as ``assert_disjoint`` defines it.
        {"from_ms": DEV_FROM_MS, "to_ms": HOLDOUT_FROM_MS},
    ],
    ids=["without-bounds", "with-the-locked-bounds", "shared-endpoint"],
)
def test_a_later_job_whose_window_overlaps_the_lock_refuses_with_holdout_overlap(
    home: Path, request_overrides: dict
) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    before = holdout_locks_path(home).read_bytes()

    error = _failed(app, csrf, session, _payload(pack_path, csv_path, **request_overrides))
    assert error["code"] == "holdout_overlap"
    assert "confirmation run" in error["message"]
    assert set(_job_file(home, error["id"])) == {"job", "result", "run", "coverage"}
    assert _job_file(home, error["id"])["result"] is None
    assert holdout_locks_path(home).read_bytes() == before


def test_a_window_off_the_lock_runs_and_the_lock_is_kept_per_strategy_market_and_timeframe(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    before = holdout_locks_path(home).read_bytes()
    # No bounds, a window that misses the lock: an ordinary development run.
    _run(app, csrf, session, _payload(pack_path, csv_path))
    # Another strategy scoring the same bars is not held by this lock.
    other_pack = _write(home / "inputs" / "other.json", json.dumps(_pack(strategy_id="another-strategy")))
    _run(app, csrf, session, _payload(other_pack, csv_path, **_over_holdout()))
    assert holdout_locks_path(home).read_bytes() == before

    # Another venue, pair or timeframe of the same strategy is another key.
    service = ResearchService(home)
    request = ResearchRequest(pack_path=pack_path, venue="kraken", dataset_csv=csv_path, **_over_holdout())
    assert service.run(request).refusal["code"] == "holdout_overlap"
    for venue, pair, tf in (("coinbase", "SUIUSD", "1h"), ("kraken", "BTCUSD", "1h"), ("kraken", "SUIUSD", "4h")):
        record_holdout_lock(
            home,
            HoldoutLockKey(STRATEGY, venue, pair, tf),
            holdout_from_ms=T0,
            holdout_to_ms=LAST_BAR_MS,
            locked_at="2026-11-30T00:00:00Z",
            job_id="synthetic-job",
            run_id=None,
        )
    assert service.run(replace(request, from_ms=DEV_FROM_MS, to_ms=DEV_TO_MS)).ok


@pytest.mark.parametrize("timeframe", ["4h", "1d"])
def test_naming_another_timeframe_still_meets_the_strategys_lock(home: Path, timeframe: str, capsys) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    before = holdout_locks_path(home).read_bytes()
    over = {"timeframe": timeframe, **_over_holdout()}

    # The lock is keyed by the timeframe the pack declares (1h), whatever the
    # request names: the service, a web job and the agent tool all refuse.
    service = ResearchService(home)
    request = ResearchRequest(pack_path=pack_path, venue="kraken", dataset_csv=csv_path, **over)
    assert service.run(request).refusal["code"] == "holdout_overlap"
    assert _failed(app, csrf, session, _payload(pack_path, csv_path, **over))["code"] == "holdout_overlap"
    agent = _agent_backtest(home, pack_path, csv_path, **over)
    assert agent["ok"] is False and agent["code"] == "holdout_overlap"
    # The CLI backtest names no timeframe: it scores the pack's own, and refuses too.
    assert cli.cmd_backtest([str(pack_path), "--venue", "kraken", "--data", str(csv_path)]) == 1
    err = capsys.readouterr().err
    assert "overlaps the holdout locked for synthetic-coverage on kraken SUIUSD 1h" in err
    assert "a confirmation run from Research" in err and str(home) not in err

    # The lock still records the truth: the pack's timeframe, its bounds, no reveal.
    assert holdout_locks_path(home).read_bytes() == before
    [lock] = holdout_locks_for_strategy(home, STRATEGY)
    assert (lock.key, lock.holdout_from_ms, lock.holdout_to_ms, lock.reveal_count) == (
        KEY,
        HOLDOUT_FROM_MS,
        HOLDOUT_TO_MS,
        0,
    )
    # Bounds sent with another timeframe lock the pack's own timeframe too.
    other_pack = _write(home / "inputs" / "other.json", json.dumps(_pack(strategy_id="another-strategy")))
    _run(app, csrf, session, _payload(other_pack, csv_path, timeframe=timeframe, **_bounds()))
    [other] = holdout_locks_for_strategy(home, "another-strategy")
    assert other.key == HoldoutLockKey("another-strategy", "kraken", "SUIUSD", "1h")


def test_swapped_holdout_bounds_refuse_and_lock_nothing(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)

    # A web job with swapped bounds is refused in the house shape before it exists.
    status, body = _submit_job(app, csrf, session, _payload(pack_path, csv_path, **SWAPPED))
    assert status == 400
    assert body == {"schema_version": "1", "code": "invalid_holdout", "message": ORDER_MESSAGE}
    status, listing = _get(app, "/api/v1/jobs", _read_headers(csrf, session))
    assert status == 200 and listing["jobs"] == []
    # The service refuses them itself, for the CLI and the agent tools.
    request = ResearchRequest(pack_path=pack_path, venue="kraken", dataset_csv=csv_path, **SWAPPED)
    refused = ResearchService(home).run(request)
    assert refused.ok is False and refused.refusal == {"code": "invalid_holdout", "message": ORDER_MESSAGE}
    agent = _agent_backtest(home, pack_path, csv_path, **SWAPPED)
    assert agent["ok"] is False and agent["code"] == "invalid_holdout"
    assert "on or before" in agent["message"]
    # The store refuses them as well, and writes nothing.
    with pytest.raises(InvertedHoldout):
        record_holdout_lock(home, KEY, locked_at="2026-11-30T00:00:00Z", job_id="j", run_id=None, **SWAPPED)
    assert not holdout_locks_path(home).exists()

    # One bar is a holdout: equal bounds run and lock.
    one_bar = {"holdout_from_ms": LAST_BAR_MS, "holdout_to_ms": LAST_BAR_MS}
    _run(app, csrf, session, _payload(pack_path, csv_path, **one_bar))
    assert [(lock.holdout_from_ms, lock.holdout_to_ms) for lock in holdout_locks_for_strategy(home, STRATEGY)] == [
        (LAST_BAR_MS, LAST_BAR_MS)
    ]


def test_the_service_itself_refuses_other_bounds_and_the_agent_tool_says_so(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    before = holdout_locks_path(home).read_bytes()
    # Other bounds, and a window that misses both them and the lock.
    moved = {"holdout_from_ms": HOLDOUT_FROM_MS + HOUR_MS, "holdout_to_ms": HOLDOUT_TO_MS}

    request = ResearchRequest(pack_path=pack_path, venue="kraken", dataset_csv=csv_path, **moved)
    refused = ResearchService(home).run(replace(request, from_ms=DEV_FROM_MS, to_ms=DEV_TO_MS))
    assert refused.ok is False and refused.legacy_receipt is None
    assert refused.refusal["code"] == "holdout_lock_changed"
    assert refused.refusal["message"] == (
        "The holdout for synthetic-coverage on kraken SUIUSD 1h is locked to other dates. "
        "Leave the holdout blank or send the locked one."
    )
    agent = _agent_backtest(home, pack_path, csv_path, from_ms=DEV_FROM_MS, to_ms=DEV_TO_MS, **moved)
    assert agent["ok"] is False and agent["code"] == "holdout_lock_changed"
    assert agent["message"] == "this strategy's holdout is locked to other dates; send none or the locked ones"
    assert holdout_locks_path(home).read_bytes() == before


def test_a_lock_another_process_wrote_during_the_run_fails_the_job_at_record_time(home: Path, monkeypatch) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    other = {"holdout_from_ms": HOLDOUT_FROM_MS + HOUR_MS, "holdout_to_ms": HOLDOUT_TO_MS}
    _another_locks_after_the_run(monkeypatch, home, **other)

    error = _failed(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    assert error["code"] == "holdout_lock_changed"
    assert _job_file(home, error["id"])["result"] is None
    [lock] = holdout_locks_for_strategy(home, STRATEGY)
    assert (lock.holdout_from_ms, lock.locked_by_job_id) == (other["holdout_from_ms"], "another-process")
    # The store refuses other bounds for a locked key itself, and writes nothing.
    stored = holdout_locks_path(home).read_bytes()
    with pytest.raises(HoldoutLockChanged):
        record_holdout_lock(home, KEY, locked_at="2026-11-30T00:00:00Z", job_id="j", run_id=None, **_bounds())
    assert holdout_locks_path(home).read_bytes() == stored


# ---------------------------------------------------------------------------
# 3. Confirmation runs: the only way to score a locked holdout
# ---------------------------------------------------------------------------


def test_a_confirmation_run_scores_the_locked_holdout_and_records_a_reveal(home: Path) -> None:
    pack_path, csv_path, app, csrf, session, locking, confirming = _lock_then_reveal(home)

    status, result = _get(app, f"/api/v1/jobs/{confirming}/result", _read_headers(csrf, session))
    assert status == 200 and result["legacy_receipt"]["pair"] == "SUIUSD"
    run = _run_record(app, csrf, session, confirming)
    [lock] = _store(home)["locks"]
    [reveal] = lock["reveals"]
    assert reveal["count"] == 1
    assert ISO_UTC.fullmatch(reveal["revealed_at"]), reveal
    assert reveal["revealed_by"] == "workstation"
    assert reveal["job_id"] == confirming
    assert reveal["run_id"] == run["run_id"] and SHA256_HEX.fullmatch(run["run_id"])
    assert reveal["receipt_canonical_sha256"] == run["receipt_canonical_sha256"]
    assert reveal["receipt_canonical_sha256"] == receipt_canonical_sha256(result["legacy_receipt"])
    assert (reveal["scored_from_ms"], reveal["scored_to_ms"]) == (HOLDOUT_FROM_MS, HOLDOUT_TO_MS)
    assert reveal["prev_sha256"] == lock["lock_sha256"] and SHA256_HEX.fullmatch(reveal["entry_sha256"])
    _assert_no_score(lock)

    # The confirmation run's own record says it revealed the holdout, and when.
    assert run["request"] == {"revision_id": None, "strategy_id": STRATEGY, "confirmation": True}
    assert run["holdout_reveal"] == {"recorded": True, "count": 1, "revealed_at": reveal["revealed_at"], "tf": "1h"}

    # Every later confirmation run is another reveal, with a running count.
    second = _run(app, csrf, session, _payload(pack_path, csv_path, confirmation=True, **_over_holdout(), **_bounds()))
    [lock] = _store(home)["locks"]
    assert [entry["count"] for entry in lock["reveals"]] == [1, 2]
    assert lock["reveals"][1]["job_id"] == second
    assert lock["reveals"][1]["prev_sha256"] == lock["reveals"][0]["entry_sha256"]
    assert _run_record(app, csrf, session, second)["holdout_reveal"]["count"] == 2
    # The lock itself never moves.
    assert (lock["holdout_from_ms"], lock["holdout_to_ms"], lock["locked_by_job_id"]) == (
        HOLDOUT_FROM_MS,
        HOLDOUT_TO_MS,
        locking,
    )


def test_a_confirmation_run_without_a_lock_or_off_the_lock_refuses_and_reveals_nothing(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    unlocked = _failed(app, csrf, session, _payload(pack_path, csv_path, confirmation=True, **_over_holdout()))
    assert unlocked["code"] == "holdout_not_locked"
    # A confirmation run cannot lock and reveal at once.
    both = _payload(pack_path, csv_path, confirmation=True, **_over_holdout(), **_bounds())
    assert _failed(app, csrf, session, both)["code"] == "holdout_not_locked"
    assert not holdout_locks_path(home).exists()

    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    before = holdout_locks_path(home).read_bytes()
    missed = _failed(app, csrf, session, _payload(pack_path, csv_path, confirmation=True))
    assert missed["code"] == "confirmation_outside_holdout"
    record = _run_record(app, csrf, session, missed["id"])
    assert record["request"]["confirmation"] is True
    assert record["holdout_reveal"] == {"recorded": False, "count": None, "revealed_at": None, "tf": None}
    assert holdout_locks_path(home).read_bytes() == before


def test_a_cancelled_confirmation_run_records_no_reveal(home: Path, monkeypatch) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    before = holdout_locks_path(home).read_bytes()
    entered, release = _block_runs_for(monkeypatch, pack_path)

    status, held = _submit_job(app, csrf, session, _payload(pack_path, csv_path, confirmation=True, **_over_holdout()))
    assert status == 200 and entered.wait(5)
    _cancel_job(app, csrf, session, held["id"])
    release.set()
    assert _wait_terminal(app, csrf, session, held["id"])["state"] == "cancelled"

    assert holdout_locks_path(home).read_bytes() == before
    assert _job_file(home, held["id"])["result"] is None
    assert _run_record(app, csrf, session, held["id"])["holdout_reveal"]["recorded"] is False


def test_a_reveal_that_cannot_be_saved_fails_the_job_and_stores_no_score(home: Path, monkeypatch) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    before = holdout_locks_path(home).read_bytes()

    def refuse_write(path, data, mode=0o600):
        raise OSError("disk full")

    monkeypatch.setattr(holdout_locks_module, "atomic_write", refuse_write)
    error = _failed(app, csrf, session, _payload(pack_path, csv_path, confirmation=True, **_over_holdout()))
    assert error["code"] == "holdout_lock_not_saved"
    # Plain words for both causes: another Krellbot on this home, or a folder that can't be written.
    assert (
        error["message"]
        == HOLDOUT_LOCK_NOT_SAVED_MESSAGE
        == (
            "Krellbot could not save the holdout lock to research/holdout-locks.json in the Krellbot home, "
            "so it kept no result for this run. Another Krellbot may be using this home folder, or the folder "
            "can't be written. Close the other Krellbot or fix the folder, then run it again."
        )
    )
    assert _job_file(home, error["id"])["result"] is None
    assert not (home / "research-fills" / f"{error['id']}.json").exists()
    assert not (home / "research-costs" / f"{error['id']}.json").exists()
    status, _body = _get(app, f"/api/v1/jobs/{error['id']}/result", _read_headers(csrf, session))
    assert status == 404
    assert holdout_locks_path(home).read_bytes() == before

    # A lock that cannot be saved fails its job too: no holdout is left unlocked unseen.
    other_pack = _write(home / "inputs" / "other.json", json.dumps(_pack(strategy_id="another-strategy")))
    unsaved = _failed(app, csrf, session, _payload(other_pack, csv_path, **_bounds()))
    assert unsaved["code"] == "holdout_lock_not_saved"
    assert holdout_locks_path(home).read_bytes() == before


def test_confirmation_must_be_a_boolean_and_only_true_confirms(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    for bad in ("true", 1, [], {}):
        status, body = _submit_job(app, csrf, session, _payload(pack_path, csv_path, confirmation=bad))
        assert status == 400, body
        assert body == {
            "schema_version": "1",
            "code": "invalid_confirmation",
            "message": "confirmation must be true or false",
        }
    status, listing = _get(app, "/api/v1/jobs", _read_headers(csrf, session))
    assert status == 200 and listing["jobs"] == []
    # ``false`` is an ordinary development run, with its M29.1 record unchanged.
    job_id = _run(app, csrf, session, _payload(pack_path, csv_path, confirmation=False))
    assert _run_record(app, csrf, session, job_id)["request"] == {"revision_id": None, "strategy_id": STRATEGY}


def test_a_runner_that_scores_a_confirmation_run_without_a_lock_check_stores_nothing(home: Path) -> None:
    def unchecked_runner(request: dict) -> dict:
        # Scores whatever it is sent, and names no holdout check.
        return {
            "ok": True,
            "result_ref": f"backtest:{request['correlation_id']}:{request['id']}",
            "legacy_receipt": {"pair": "SUIUSD"},
            "trace": [],
        }

    app = _build_app(home, runner=unchecked_runner)
    csrf, session = _bootstrap_session(app)
    payload = {"kind": "research.backtest", "correlation_id": "unchecked", "venue": "kraken"}

    error = _failed(app, csrf, session, {**payload, "confirmation": True})
    assert error["code"] == "holdout_not_locked"
    assert error["message"] == (
        "A confirmation run scores a locked holdout, and this strategy has none. "
        "Run it once with holdout dates to lock them."
    )
    assert _job_file(home, error["id"])["result"] is None
    assert not holdout_locks_path(home).exists()
    # The same runner's development run is stored as before.
    _run(app, csrf, session, payload)


def test_a_lock_that_cannot_be_saved_leaves_no_window_pin(home: Path, monkeypatch) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    real_write = holdout_locks_module.atomic_write

    def refuse_write(path, data, mode=0o600):
        raise OSError("disk full")

    monkeypatch.setattr(holdout_locks_module, "atomic_write", refuse_write)
    pinned = _payload(pack_path, csv_path, pin_id="p-dev", **_bounds())
    error = _failed(app, csrf, session, pinned)
    assert error["code"] == "holdout_lock_not_saved"
    # Only a job that succeeds records a pin (M29.2): this one recorded none.
    assert not window_pins_path(home).exists()
    assert _run_record(app, csrf, session, error["id"])["window_pin"] == {"recorded": False, "note": None}

    # Once the lock can be written, the same run records both.
    monkeypatch.setattr(holdout_locks_module, "atomic_write", real_write)
    job_id = _run(app, csrf, session, pinned)
    assert _run_record(app, csrf, session, job_id)["window_pin"] == {"recorded": True, "note": None}
    assert "p-dev" in json.loads(window_pins_path(home).read_text(encoding="utf-8"))["pins"]
    assert [lock.locked_by_job_id for lock in holdout_locks_for_strategy(home, STRATEGY)] == [job_id]


def test_a_pin_the_store_refuses_at_record_time_leaves_no_lock(home: Path, monkeypatch) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    original = ResearchService.run_with_cost_reruns

    def run_then_another_pins(self, request):
        result = original(self, request)
        # Another process pins the same id to another window, mid-run.
        record_window_pin(home, "p-dev", WindowPin("kraken", "SUIUSD", "1h", T0, LAST_BAR_MS, "0" * 64))
        return result

    monkeypatch.setattr(ResearchService, "run_with_cost_reruns", run_then_another_pins)
    error = _failed(app, csrf, session, _payload(pack_path, csv_path, pin_id="p-dev", **_bounds()))
    assert error["code"] == "window_changed"
    # The pin store is checked before the holdout is written: no lock either.
    assert not holdout_locks_path(home).exists()


# ---------------------------------------------------------------------------
# 4. Every research path checks the lock; the service only reads it
# ---------------------------------------------------------------------------


def test_the_service_and_the_agent_tools_refuse_a_locked_holdout(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    before = holdout_locks_path(home).read_bytes()

    service = ResearchService(home)
    over = ResearchRequest(pack_path=pack_path, venue="kraken", dataset_csv=csv_path, **_over_holdout())
    refused = service.run(over)
    assert refused.ok is False and refused.legacy_receipt is None
    assert refused.refusal["code"] == "holdout_overlap"
    _assert_no_score(refused.refusal)
    # A cost rerun is a research path too: it reports no return over the holdout.
    assert service.cost_rerun_return_pct(over, fee_bps=0, slippage_bps=0) is None
    # The service confirms only when asked, and never writes the store.
    confirmed = service.run_with_cost_reruns(replace(over, confirmation=True))
    assert confirmed.ok and confirmed.costs["stressed"]["return_pct"] is not None
    assert confirmed.holdout_check is not None and confirmed.holdout_check.confirmation is True
    assert holdout_locks_path(home).read_bytes() == before

    # The agent tools (Krell and MCP clients) read packs and data from the
    # home's own folders, and cannot send ``confirmation``.
    agent_pack = _write(home / "packs" / "locked.json", pack_path.read_bytes())
    agent_csv = _write(home / "cache" / "kraken__SUIUSD__1h.csv", csv_path.read_bytes())
    result = McpTools(home).call(
        "backtest",
        pack_path=str(agent_pack),
        dataset_csv=str(agent_csv),
        venue="kraken",
        **_over_holdout(),
    )
    assert result["ok"] is False
    assert result["code"] == "holdout_overlap"
    assert holdout_locks_path(home).read_bytes() == before


def test_the_service_and_the_store_read_no_clock() -> None:
    for module in (research_module, holdout_locks_module):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
        assert not imported & {"time", "datetime"}, (module.__name__, imported)


# ---------------------------------------------------------------------------
# 5. The lock route, read-only
# ---------------------------------------------------------------------------


def test_the_lock_route_serves_the_lock_and_its_reveals_read_only(home: Path) -> None:
    _pack_path, _csv_path, app, csrf, session, locking, confirming = _lock_then_reveal(home)

    status, body = _locks_route(app, csrf, session)
    assert status == 200, body
    assert set(body) == {"schema_version", "strategy_id", "locks", "missing_locks", "reveals_missing"}
    assert body["schema_version"] == "1" and body["strategy_id"] == STRATEGY
    assert body["missing_locks"] == [] and body["reveals_missing"] is False
    [lock] = body["locks"]
    assert lock["reveal_count"] == 1
    # The confirmation job's own record is the second copy of the count.
    assert lock["job_record_reveal_count"] == 1
    assert (lock["venue"], lock["pair"], lock["tf"]) == ("kraken", "SUIUSD", "1h")
    assert (lock["holdout_from_ms"], lock["holdout_to_ms"]) == (HOLDOUT_FROM_MS, HOLDOUT_TO_MS)
    assert lock["locked_by_job_id"] == locking
    assert lock["reveals"][0]["job_id"] == confirming
    stored = {key: value for key, value in lock.items() if key not in {"reveal_count", "job_record_reveal_count"}}
    assert stored == _store(home)["locks"][0]
    _assert_no_score(body)

    # A strategy with no lock is an empty list, never a guess.
    status, empty = _locks_route(app, csrf, session, "another-strategy")
    assert status == 200 and empty == {
        "schema_version": "1",
        "strategy_id": "another-strategy",
        "locks": [],
        "missing_locks": [],
        "reveals_missing": False,
    }
    # A strategy id a pack could not have is refused in the house shape.
    status, bad = _locks_route(app, csrf, session, "Not_A_Pack_Id")
    assert status == 400 and bad["code"] == "invalid_strategy_id" and bad["schema_version"] == "1"
    # The route is read-only and behind the session gate.
    status, _hdrs, _body, _cookies = asgi_call(
        app,
        method="POST",
        path=f"/api/v1/research/holdout-locks/{STRATEGY}",
        headers=_read_headers(csrf, session),
    )
    assert status == 405
    no_session = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Origin", f"http://127.0.0.1:{TEST_PORT}")]
    status, denied = _get(app, f"/api/v1/research/holdout-locks/{STRATEGY}", no_session)
    assert status == 403 and denied == {"detail": "session required"}, denied


# ---------------------------------------------------------------------------
# 6. Tamper evidence: an edited store refuses runs and is never overwritten
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "edit",
    [
        "count",
        "drop-first-reveal",
        "move-lock",
        "not-json",
        # Edits only a reveal's own ``entry_sha256`` catches.
        "revealed-at",
        "job-id",
        "scored-window",
        "receipt",
        # A reveal edited and rehashed: only the next reveal's ``prev_sha256`` catches it.
        "rehashed-first-reveal",
        # A lock with no reveals, moved: only its ``lock_sha256`` catches it.
        "move-unrevealed-lock",
        "duplicate-lock",
    ],
)
def test_an_edited_lock_file_refuses_runs_and_is_left_as_it_is(home: Path, edit: str) -> None:
    pack_path, csv_path, app, csrf, session, _locking, _confirming = _lock_then_reveal(home)
    _run(app, csrf, session, _payload(pack_path, csv_path, confirmation=True, **_over_holdout()))
    if edit == "move-unrevealed-lock":
        record_holdout_lock(
            home, replace(KEY, tf="4h"), locked_at="2026-11-30T00:00:00Z", job_id="j", run_id=None, **_bounds()
        )
    store = _store(home)
    lock = store["locks"][0]
    first, last = lock["reveals"]
    if edit == "count":
        last["count"] = 1
    elif edit == "drop-first-reveal":
        lock["reveals"] = [last]
    elif edit == "move-lock":
        lock["holdout_from_ms"] = HOLDOUT_FROM_MS + HOUR_MS
    elif edit == "revealed-at":
        first["revealed_at"] = "2026-01-01T00:00:00Z"
    elif edit == "job-id":
        last["job_id"] = "another-job"
    elif edit == "scored-window":
        first["scored_from_ms"] = HOLDOUT_FROM_MS + HOUR_MS
    elif edit == "receipt":
        last["receipt_canonical_sha256"] = "0" * 64
    elif edit == "rehashed-first-reveal":
        first["revealed_at"] = "2026-01-01T00:00:00Z"
        first["entry_sha256"] = _reveal_digest(first)
    elif edit == "move-unrevealed-lock":
        [unrevealed] = [entry for entry in store["locks"] if entry["tf"] == "4h"]
        assert unrevealed["reveals"] == []
        unrevealed["holdout_from_ms"] = HOLDOUT_FROM_MS + HOUR_MS
    elif edit == "duplicate-lock":
        store["locks"].append(json.loads(json.dumps(lock)))
    body = b"{not json" if edit == "not-json" else json.dumps(store).encode("utf-8")
    holdout_locks_path(home).write_bytes(body)

    with pytest.raises(HoldoutLocksUnreadable):
        holdout_locks_for_strategy(home, STRATEGY)
    error = _failed(app, csrf, session, _payload(pack_path, csv_path))
    assert error["code"] == "holdout_locks_unreadable"
    assert error["message"] == HOLDOUT_LOCKS_UNREADABLE_MESSAGE
    assert "research/holdout-locks.json" in error["message"]
    status, body_read = _locks_route(app, csrf, session)
    assert status == 409
    # Fixed text only: no path of this home, no cause.
    assert body_read == {
        "schema_version": "1",
        "code": "holdout_locks_unreadable",
        "message": HOLDOUT_LOCKS_UNREADABLE_MESSAGE,
    }
    assert str(home) not in json.dumps(body_read) and str(home) not in error["message"]
    assert holdout_locks_path(home).read_bytes() == body


@pytest.mark.parametrize("damage", ["bad-utf8", "directory"])
def test_the_unreadable_answer_names_no_path_whatever_the_cause(home: Path, damage: str) -> None:
    _pack_path, _csv_path, app, csrf, session = _setup(home)
    path = holdout_locks_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    if damage == "bad-utf8":
        path.write_bytes(b"\xff\xfe not text")
    else:
        path.mkdir()

    status, body = _locks_route(app, csrf, session)
    assert status == 409
    assert body["code"] == "holdout_locks_unreadable" and body["message"] == HOLDOUT_LOCKS_UNREADABLE_MESSAGE
    assert str(home) not in json.dumps(body)
    for cause in ("UnicodeDecodeError", "IsADirectoryError", "Errno", "codec"):
        assert cause not in body["message"]


def test_no_refusal_carries_the_exceptions_own_text(home: Path, monkeypatch) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    # Whatever a lock exception says, a reader sees only the fixed text for its code.
    leak = f"leaked {home}"
    monkeypatch.setattr(holdout_locks_module.HoldoutLockRefusal, "__str__", lambda self: leak)
    assert str(HoldoutLocksUnreadable(holdout_locks_path(home))) == leak
    refusals: list[tuple[str, str]] = []

    # A refusal the job layer meets at record time: another process locked the key mid-run.
    original = ResearchService.run_with_cost_reruns
    _another_locks_after_the_run(
        monkeypatch, home, holdout_from_ms=HOLDOUT_FROM_MS + HOUR_MS, holdout_to_ms=LAST_BAR_MS
    )
    error = _failed(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    refusals.append((error["code"], error["message"]))
    monkeypatch.setattr(ResearchService, "run_with_cost_reruns", original)
    # The service (the CLI and the agent tools reach it directly) and a web job.
    request = ResearchRequest(pack_path=pack_path, venue="kraken", dataset_csv=csv_path, **_over_holdout())
    refused = ResearchService(home).run(request).refusal
    refusals.append((refused["code"], refused["message"]))
    error = _failed(app, csrf, session, _payload(pack_path, csv_path, **_over_holdout()))
    refusals.append((error["code"], error["message"]))
    # The route and a web job, for a lock file that does not check out.
    holdout_locks_path(home).write_bytes(b"{not json")
    status, body = _locks_route(app, csrf, session)
    assert status == 409
    refusals.append((body["code"], body["message"]))
    error = _failed(app, csrf, session, _payload(pack_path, csv_path))
    refusals.append((error["code"], error["message"]))

    assert [code for code, _message in refusals] == [
        "holdout_lock_changed",
        "holdout_overlap",
        "holdout_overlap",
        "holdout_locks_unreadable",
        "holdout_locks_unreadable",
    ]
    for _code, message in refusals:
        assert "leaked" not in message and str(home) not in message, message


def test_a_cut_last_reveal_or_a_deleted_lock_file_shows_against_the_job_records(home: Path) -> None:
    pack_path, csv_path, app, csrf, session, _locking, _confirming = _lock_then_reveal(home)
    _run(app, csrf, session, _payload(pack_path, csv_path, confirmation=True, **_over_holdout()))
    store = _store(home)
    # Cutting the newest reveal keeps every digest valid...
    store["locks"][0]["reveals"] = store["locks"][0]["reveals"][:1]
    holdout_locks_path(home).write_text(json.dumps(store), encoding="utf-8")
    [lock] = holdout_locks_for_strategy(home, STRATEGY)
    assert lock.reveal_count == 1
    # ...but the confirmation jobs' own records still count two, after a restart too.
    restarted = _build_app(home)
    csrf2, session2 = _bootstrap_session(restarted)
    status, body = _locks_route(restarted, csrf2, session2)
    assert status == 200
    assert (body["locks"][0]["reveal_count"], body["locks"][0]["job_record_reveal_count"]) == (1, 2)
    assert body["reveals_missing"] is True

    # A deleted lock file leaves the markets its jobs revealed on record.
    holdout_locks_path(home).unlink()
    status, body = _locks_route(restarted, csrf2, session2)
    assert status == 200 and body["locks"] == []
    assert body["missing_locks"] == [{"venue": "kraken", "pair": "SUIUSD", "tf": "1h", "job_record_reveal_count": 2}]
    assert body["reveals_missing"] is True


def test_a_confirmation_run_that_names_another_timeframe_cross_checks_against_the_lock_it_revealed(
    home: Path,
) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    confirming = _payload(pack_path, csv_path, confirmation=True, timeframe="4h", **_over_holdout())
    job_id = _run(app, csrf, session, confirming)

    # The run scored 4h, and revealed the strategy's 1h lock: its record says which.
    run = _run_record(app, csrf, session, job_id)
    assert run["inputs"]["tf"] == "4h"
    assert (run["holdout_reveal"]["recorded"], run["holdout_reveal"]["count"], run["holdout_reveal"]["tf"]) == (
        True,
        1,
        "1h",
    )
    [lock] = holdout_locks_for_strategy(home, STRATEGY)
    assert (lock.key.tf, lock.reveal_count) == ("1h", 1)

    # The cross-check finds the reveal on that lock: no caution, no missing lock, after a restart too.
    restarted = _build_app(home)
    csrf2, session2 = _bootstrap_session(restarted)
    for reader, reader_csrf, reader_session in ((app, csrf, session), (restarted, csrf2, session2)):
        status, body = _locks_route(reader, reader_csrf, reader_session)
        assert status == 200
        assert body["missing_locks"] == [] and body["reveals_missing"] is False
        assert [(row["tf"], row["reveal_count"], row["job_record_reveal_count"]) for row in body["locks"]] == [
            ("1h", 1, 1)
        ]


# The other process: holds the store's writer lock until it reads a line.
_HOLDER = textwrap.dedent(
    """
    import sys
    from pathlib import Path

    from krellbot.agent.arm_registry import registry_lock

    with registry_lock(Path(sys.argv[1]), lock_name=".holdout-locks.lock") as held:
        print("held" if held else "busy", flush=True)
        sys.stdin.readline()
    """
)


def _let_go(holder: subprocess.Popen) -> None:
    if holder.returncode is None:
        if holder.poll() is None:
            holder.stdin.write("\n")
            holder.stdin.flush()
        holder.communicate(timeout=30)


@contextmanager
def _store_held_elsewhere(home: Path) -> Iterator[subprocess.Popen]:
    """Another process holds the store's writer lock until the block ends, or `_let_go`."""

    (home / "research").mkdir(mode=0o700, exist_ok=True)
    holder = subprocess.Popen(
        [sys.executable, "-c", _HOLDER, str(home / "research")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "held", holder.stderr.read()
        yield holder
    finally:
        _let_go(holder)


def test_a_writer_lock_held_by_another_process_stalls_no_job_read_and_says_why(home: Path, monkeypatch) -> None:
    # Another Krellbot on this home is waited for two seconds, no longer.
    assert holdout_locks_module.STORE_LOCK_TIMEOUT_S == 2.0
    pack_path, csv_path, app, csrf, session = _setup(home)
    # The job worker has held the store once already, and must have let it go.
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    waiting = threading.Event()
    waits: list[float] = []
    real_registry_lock = holdout_locks_module.registry_lock

    def noting_registry_lock(*args, **kwargs):
        waits.append(kwargs["timeout"])
        waiting.set()
        return real_registry_lock(*args, **kwargs)

    monkeypatch.setattr(holdout_locks_module, "registry_lock", noting_registry_lock)
    confirming = _payload(pack_path, csv_path, confirmation=True, **_over_holdout())

    # A wait no read can outrun: the worker waits outside the job manager's
    # lock, so job reads answer while it waits, and the job reads as running.
    monkeypatch.setattr(holdout_locks_module, "STORE_LOCK_TIMEOUT_S", 30.0)
    with _store_held_elsewhere(home) as holder:
        status, job = _submit_job(app, csrf, session, confirming)
        assert status == 200, job
        assert waiting.wait(10)
        status, snap = _get_job(app, csrf, session, job["id"])
        listed, listing = _get(app, "/api/v1/jobs", _read_headers(csrf, session))
        assert status == 200 and snap["state"] == "running"
        assert listed == 200 and job["id"] in [row["id"] for row in listing["jobs"]]
        # Once the other process lets go, the job records its reveal.
        _let_go(holder)
        assert _wait_terminal(app, csrf, session, job["id"])["state"] == "succeeded"
    [lock] = holdout_locks_for_strategy(home, STRATEGY)
    assert [reveal.job_id for reveal in lock.reveals] == [job["id"]]
    before = holdout_locks_path(home).read_bytes()

    # A wait that runs out fails the job in plain words, and writes nothing.
    monkeypatch.setattr(holdout_locks_module, "STORE_LOCK_TIMEOUT_S", 0.2)
    with _store_held_elsewhere(home):
        error = _failed(app, csrf, session, confirming)
    assert (error["code"], error["message"]) == ("holdout_lock_not_saved", HOLDOUT_LOCK_NOT_SAVED_MESSAGE)
    assert "Another Krellbot may be using this home folder" in error["message"]
    assert _job_file(home, error["id"])["result"] is None
    assert holdout_locks_path(home).read_bytes() == before
    # Each job waited with the store's own limit, read when it waited.
    assert waits == [30.0, 0.2]


def test_the_worker_lets_the_store_go_once_its_holdout_is_recorded(home: Path, monkeypatch) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    free_when_costs_saved: list[bool] = []
    real_persist_costs = JobManager._persist_costs

    def probing_persist_costs(self, internal, costs):
        # Later in the same finalize, after the holdout write: another writer may take the store now.
        with registry_lock(holdout_locks_path(home).parent, timeout=0, lock_name=".holdout-locks.lock") as free:
            free_when_costs_saved.append(free)
        return real_persist_costs(self, internal, costs)

    monkeypatch.setattr(JobManager, "_persist_costs", probing_persist_costs)
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    assert free_when_costs_saved == [True]
    assert len(holdout_locks_for_strategy(home, STRATEGY)) == 1


def test_the_lock_route_reads_the_job_records_before_the_lock_file(home: Path, monkeypatch) -> None:
    pack_path, csv_path, app, csrf, session, _locking, _confirming = _lock_then_reveal(home)
    jobs = app.state.krellbot.jobs
    finalized = threading.Event()
    real_finalize_state = JobManager._finalize_state

    def noting_finalize_state(self, *args, **kwargs):
        real_finalize_state(self, *args, **kwargs)
        finalized.set()

    monkeypatch.setattr(JobManager, "_finalize_state", noting_finalize_state)
    reads: list[str] = []
    between: list[str] = []

    def a_confirmation_job_ends() -> None:
        job = jobs.submit(
            kind="research.backtest",
            correlation_id="between-reads",
            request=_payload(pack_path, csv_path, confirmation=True, **_over_holdout()),
        )
        assert finalized.wait(10)
        between.append(job.id)

    def read(name: str, value):
        reads.append(name)
        if len(reads) == 1:
            # A confirmation job ends between the route's two reads.
            a_confirmation_job_ends()
        return value

    real_lock_file = app_module.holdout_locks_for_strategy
    real_job_records = JobManager.recorded_holdout_reveals
    monkeypatch.setattr(
        app_module, "holdout_locks_for_strategy", lambda home_, sid: read("lock file", real_lock_file(home_, sid))
    )
    monkeypatch.setattr(
        JobManager, "recorded_holdout_reveals", lambda self, sid: read("job records", real_job_records(self, sid))
    )

    status, body = _locks_route(app, csrf, session)
    assert status == 200 and reads == ["job records", "lock file"]
    _wait_terminal(app, csrf, session, between[0])
    assert _run_record(app, csrf, session, between[0])["holdout_reveal"]["count"] == 2
    # The lock file may be ahead of the job records it was read after, never behind: no caution.
    assert body["reveals_missing"] is False and body["missing_locks"] == []
    assert [(row["reveal_count"], row["job_record_reveal_count"]) for row in body["locks"]] == [(2, 1)]
    status, body = _locks_route(app, csrf, session)
    assert [(row["reveal_count"], row["job_record_reveal_count"]) for row in body["locks"]] == [(2, 2)]
    assert body["reveals_missing"] is False


# ---------------------------------------------------------------------------
# 7. Two workstation processes on one home lose no reveal
# ---------------------------------------------------------------------------

REVEALS_PER_PROCESS = 40
# One writer process: says it is ready, waits for the word, then records its reveals.
_REVEALER = textwrap.dedent(
    """
    import json
    import sys
    from pathlib import Path

    import krellbot.research.holdout_locks as holdout_locks
    from krellbot.research.holdout_locks import HoldoutLockKey, record_holdout_reveal

    # This test pins that no reveal is lost, not the wait's limit: a slow
    # runner must not time a writer out while the other does its 40.
    holdout_locks.STORE_LOCK_TIMEOUT_S = 30.0
    home, tag, count = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
    key = HoldoutLockKey(*sys.argv[4:8])
    scored_from_ms, scored_to_ms = int(sys.argv[8]), int(sys.argv[9])
    print("ready", flush=True)
    sys.stdin.readline()
    counts = []
    for index in range(count):
        reveal = record_holdout_reveal(
            home,
            key,
            revealed_at="2026-11-30T00:00:00Z",
            revealed_by="workstation",
            job_id=f"{tag}-{index}",
            run_id=None,
            receipt_canonical_sha256=None,
            scored_from_ms=scored_from_ms,
            scored_to_ms=scored_to_ms,
        )
        counts.append(reveal.count)
    print(json.dumps(counts), flush=True)
    """
)


def test_two_processes_on_one_home_lose_no_reveal(home: Path) -> None:
    record_holdout_lock(home, KEY, locked_at="2026-11-30T00:00:00Z", job_id="j", run_id=None, **_bounds())
    args = [str(home), *("{tag}", str(REVEALS_PER_PROCESS)), KEY.strategy_id, KEY.venue, KEY.pair, KEY.tf]
    args += [str(HOLDOUT_FROM_MS), str(HOLDOUT_TO_MS)]
    writers = {
        tag: subprocess.Popen(
            [sys.executable, "-c", _REVEALER, *(arg.format(tag=tag) for arg in args)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for tag in ("a", "b")
    }
    try:
        for proc in writers.values():
            assert proc.stdout.readline().strip() == "ready", proc.stderr.read()
        # Both are told to start at once. The file lock serialises them, and
        # they need not interleave: one may well finish all its reveals
        # first. What is pinned is that, however they are scheduled, no
        # reveal is lost and no two share a count.
        for proc in writers.values():
            proc.stdin.write("go\n")
            proc.stdin.flush()
        outputs = {tag: proc.communicate(timeout=120) for tag, proc in writers.items()}
    finally:
        for proc in writers.values():
            if proc.poll() is None:
                proc.kill()
    for tag, (out, err) in outputs.items():
        assert writers[tag].returncode == 0, err

    total = 2 * REVEALS_PER_PROCESS
    returned = sorted(count for out, _err in outputs.values() for count in json.loads(out))
    assert returned == list(range(1, total + 1))
    [lock] = holdout_locks_for_strategy(home, STRATEGY)
    assert [reveal.count for reveal in lock.reveals] == list(range(1, total + 1))
    assert sorted(reveal.job_id for reveal in lock.reveals) == sorted(
        f"{tag}-{index}" for tag in ("a", "b") for index in range(REVEALS_PER_PROCESS)
    )


# ---------------------------------------------------------------------------
# 8. Existing receipts stay byte-identical
# ---------------------------------------------------------------------------


def test_a_lock_changes_no_receipt_and_a_confirmation_run_scores_the_same_bytes(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    cases = _determinism_cases(home)
    window = cases["window"]
    pack = json.loads(Path(window.pack_path).read_text(encoding="utf-8"))
    csv_rows = Path(window.dataset_csv).read_text(encoding="utf-8").splitlines()[1:]
    last_ms = int(csv_rows[-1].split(",")[0])
    tf_ms = int(csv_rows[1].split(",")[0]) - int(csv_rows[0].split(",")[0])
    # Lock the fixture's last two bars, after the "window" case's last bar.
    record_holdout_lock(
        home,
        HoldoutLockKey(pack["id"], "kraken", window.pair or pack["markets"][0]["pair"], pack["timeframe"]),
        holdout_from_ms=last_ms - tf_ms,
        holdout_to_ms=last_ms,
        locked_at="2026-11-30T00:00:00Z",
        job_id="synthetic-job",
        run_id=None,
    )
    service = ResearchService(home)
    locked = holdout_locks_path(home).read_bytes()

    dev = service.run(window)
    assert dev.ok, dev.refusal
    assert receipt_canonical_sha256(dev.legacy_receipt) == PINNED_RECEIPT_DIGESTS["window"]
    declared = service.run(replace(window, holdout_from_ms=last_ms - tf_ms, holdout_to_ms=last_ms))
    assert receipt_canonical_sha256(declared.legacy_receipt) == PINNED_RECEIPT_DIGESTS["window"]

    full = cases["full"]
    assert service.run(full).refusal["code"] == "holdout_overlap"
    confirmed = service.run(replace(full, confirmation=True))
    assert confirmed.ok, confirmed.refusal
    assert receipt_canonical_sha256(confirmed.legacy_receipt) == PINNED_RECEIPT_DIGESTS["full"]
    # The service only read the store.
    assert holdout_locks_path(home).read_bytes() == locked
