"""The Bayesian search answers the frontend reader is tested on are the server's own (ADR 0712).

``frontend/src/features/research/bayesianSearchAnswers.json`` holds real
``GET /api/v1/jobs/{id}/sweep`` answers for a search that ends in each way a
search can: complete, with a lock past its window and with no lock at all;
with no trial scoring the selection metric; with a failing trial; with every
trial refused by a lock it met, and by declared bounds never locked; with a
lock set while it ran, finished and cancelled; running, and interrupted
mid-search and before its first proposal; cancelled mid-proposal and before
its first proposal; stopped by the time limit between proposals; with a lock
store that cannot be read when it ends, and from before it starts; and with
its last save not written. This module captures them afresh through the real
API and job manager and checks the file still holds them, apart from job ids
and what a release changes (the engine version and the digests built from
it).

After a deliberate change to what the server answers, rebuild the file with
``KRELLBOT_HOME=$(mktemp -d) uv run --no-sync python -c "from
tests.test_bayesian_search_recorded_answers import regenerate; regenerate()"``.

Every candle is synthetic local data and every figure a simulated backtest
figure, never market performance.
"""

from __future__ import annotations

import json
import re
import tempfile
import threading
from pathlib import Path

import pytest

from krellbot.api import jobs as jobs_module
from krellbot.api.jobs import JobManager
from krellbot.application import bayesian_sweep
from krellbot.application.research import ResearchService
from krellbot.research.holdout_locks import holdout_locks_path
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _cancel_job, _submit_job
from tests.test_research_sweep_trial_ledger import (
    SCENARIOS,
    _get,
    _hold_trial,
    _inputs,
    _read_headers,
    _run,
    _sweep,
    _wait_terminal,
)
from tests.test_research_walk_forward import _lock, _lock_elsewhere

ANSWERS = Path(__file__).parents[1] / "frontend/src/features/research/bayesianSearchAnswers.json"
SEARCH = {"model": "gp_ucb_v1", "budget": 3}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class _Home:
    """A fresh home with the sweep fixture, an optional lock, and a session on its app."""

    def __init__(self, root: Path, lock: tuple[int, int] | None = None) -> None:
        self.home = Path(tempfile.mkdtemp(dir=root))
        self.csv, self.pack, self.stamps = _inputs(self.home)
        if lock is not None:
            _lock(self.home, self.stamps[lock[0]], self.stamps[lock[1]])
        self.app = _build_app(self.home)
        self.csrf, self.session = _bootstrap_session(self.app)

    def payload(self, **overrides) -> dict:
        # Two cost scenarios and a budget of three keep each answer small.
        return _sweep(self.pack, self.csv, self.stamps, optimizer=SEARCH, cost_scenarios=SCENARIOS[:2], **overrides)

    def run(self, expect: str = "succeeded", **overrides) -> str:
        return _run(self.app, self.csrf, self.session, self.payload(**overrides), expect=expect)

    def submit(self) -> str:
        status, job = _submit_job(self.app, self.csrf, self.session, self.payload())
        assert status == 200, job
        return job["id"]

    def cancel(self, job_id: str) -> None:
        _cancel_job(self.app, self.csrf, self.session, job_id)

    def wait(self, job_id: str) -> None:
        _wait_terminal(self.app, self.csrf, self.session, job_id)

    def answer(self, job_id: str, app=None) -> dict:
        if app is None:
            app, csrf, session = self.app, self.csrf, self.session
        else:
            csrf, session = _bootstrap_session(app)
        status, body = _get(app, f"/api/v1/jobs/{job_id}/sweep", _read_headers(csrf, session))
        assert status == 200, body
        return body


def _limit_after_one_proposal(monkeypatch, at_limit=None) -> None:
    """The 900 s limit passes when proposal 2 would be made (two trials per proposal)."""

    ticks = {"now": -250.0}

    def clock() -> float:
        ticks["now"] += 250.0
        if ticks["now"] == 1000.0 and at_limit is not None:
            at_limit()
        return ticks["now"]

    monkeypatch.setattr(jobs_module, "_sweep_clock", clock)


def capture(root: Path) -> dict[str, dict]:
    """Every recorded answer, captured afresh under ``root``."""

    answers: dict[str, dict] = {}
    # A lock past the window (bars 22 and 23) is met by every trial and covers none of their bars.
    beyond = (22, 23)

    at = _Home(root, beyond)
    answers["complete"] = at.answer(at.run())
    answers["null_metric"] = at.answer(at.run(selection_metric="cagr_pct"))

    # No lock on the home: every trial runs, and none writes a lock.
    at = _Home(root)
    answers["no_lock"] = at.answer(at.run())
    # Declared bounds inside the window: every trial is refused, so none writes the lock they declare.
    at = _Home(root)
    answers["declared_bounds_never_locked"] = at.answer(
        at.run(holdout_from_ms=at.stamps[15], holdout_to_ms=at.stamps[16])
    )
    # A lock store that cannot be read from the start: every trial is refused.
    at = _Home(root)
    holdout_locks_path(at.home).parent.mkdir(parents=True, exist_ok=True)
    holdout_locks_path(at.home).write_text("{", encoding="utf-8")
    answers["lock_store_unreadable_before_the_search"] = at.answer(at.run())

    with pytest.MonkeyPatch.context() as mp:
        at = _Home(root, beyond)
        persist = JobManager._persist_sweep

        def unsaved_end(self, job_id, ledger, results):
            # The save that writes the holdout entry, the search's last, fails.
            return False if results.get("holdout") is not None else persist(self, job_id, ledger, results)

        mp.setattr(JobManager, "_persist_sweep", unsaved_end)
        answers["final_save_failed"] = at.answer(at.run(expect="failed"))

    with pytest.MonkeyPatch.context() as mp:
        at = _Home(root, beyond)
        original = ResearchService.run

        def boom(self, request, **kwargs):
            risk = (request.pack or {}).get("risk", {})
            if (risk.get("stop", {}).get("pct"), risk.get("max_account_pct")) == (2, 25):
                raise RuntimeError("boom")
            return original(self, request, **kwargs)

        mp.setattr(ResearchService, "run", boom)
        answers["failing_trial"] = at.answer(at.run())

    # The window (bars 3 to 21) reaches a lock on bars 15 and 16 set before the search.
    at = _Home(root, (15, 16))
    answers["window_reaches_lock"] = at.answer(at.run())

    for name, cancel in (("lock_set_mid_search", False), ("lock_set_mid_search_cancelled", True)):
        with pytest.MonkeyPatch.context() as mp:
            at = _Home(root)
            entered, release, _started = _hold_trial(mp, 50, 100)
            job_id = at.submit()
            try:
                assert entered.wait(20)
                # Another Krellbot locks bars 20 and 21 while proposal 2's first trial is held.
                _lock_elsewhere(at.home, at.stamps[20], at.stamps[21])
                if cancel:
                    at.cancel(job_id)
            finally:
                release.set()
            at.wait(job_id)
            answers[name] = at.answer(job_id)

    with pytest.MonkeyPatch.context() as mp:
        at = _Home(root, beyond)
        entered, release, _started = _hold_trial(mp, 50, 100)
        job_id = at.submit()
        try:
            assert entered.wait(20)
            answers["running"] = at.answer(job_id)
            answers["interrupted"] = at.answer(job_id, _build_app(at.home))
            at.cancel(job_id)
        finally:
            release.set()
        at.wait(job_id)
        answers["cancelled_mid_proposal"] = at.answer(job_id)

    with pytest.MonkeyPatch.context() as mp:
        at = _Home(root, beyond)
        _limit_after_one_proposal(mp)
        answers["time_limit_between_proposals"] = at.answer(at.run(expect="failed"))

    with pytest.MonkeyPatch.context() as mp:
        at = _Home(root, beyond)
        _limit_after_one_proposal(mp, lambda: holdout_locks_path(at.home).write_text("{", encoding="utf-8"))
        answers["lock_store_unreadable"] = at.answer(at.run(expect="failed"))

    with pytest.MonkeyPatch.context() as mp:
        at = _Home(root, beyond)
        held, go = threading.Event(), threading.Event()
        propose = bayesian_sweep.propose

        def held_propose(*args, **kwargs):
            held.set()
            assert go.wait(20)
            return propose(*args, **kwargs)

        mp.setattr(bayesian_sweep, "propose", held_propose)
        job_id = at.submit()
        try:
            assert held.wait(20)
            answers["interrupted_before_first_proposal"] = at.answer(job_id, _build_app(at.home))
            at.cancel(job_id)
        finally:
            go.set()
        at.wait(job_id)
        answers["cancelled_before_first_proposal"] = at.answer(job_id)
    return answers


def _stable(value):
    """``value`` without what differs between captures or releases: job ids, the engine version, digests."""

    if isinstance(value, dict):
        return {
            key: (
                "<job>"
                if key in ("job_id", "experiment_id") and isinstance(item, str)
                else "<version>"
                if key == "engine_version" and isinstance(item, str)
                else _stable(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_stable(item) for item in value]
    if isinstance(value, str) and _SHA256.match(value):
        return "<sha256>"
    return value


def regenerate() -> None:
    with tempfile.TemporaryDirectory() as root:
        answers = capture(Path(root))
    ANSWERS.write_text(json.dumps(answers, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def test_the_readers_recorded_answers_are_what_the_server_answers(tmp_path: Path) -> None:
    recorded = json.loads(ANSWERS.read_text(encoding="utf-8"))
    fresh = capture(tmp_path)
    assert sorted(recorded) == sorted(fresh)
    for name in fresh:
        assert _stable(recorded[name]) == _stable(fresh[name]), name


def test_the_recorded_answers_cover_every_holdout_entry_a_search_writes() -> None:
    recorded = json.loads(ANSWERS.read_text(encoding="utf-8"))
    entries = {
        name: None if body["sweep"]["holdout"] is None else body["sweep"]["holdout"]["code"]
        for name, body in recorded.items()
    }
    assert entries == {
        "complete": "optimizer_development_only",
        "null_metric": "optimizer_development_only",
        # No lock exists: the full sweep's no-lock code, also for declared bounds no trial locked.
        "no_lock": "holdout_not_locked",
        "declared_bounds_never_locked": "holdout_not_locked",
        # A trial that raised: which bars it scored is unknown while a lock exists.
        "failing_trial": "best_trial_scored_holdout",
        "window_reaches_lock": "optimizer_development_only",
        "lock_set_mid_search": "best_trial_scored_holdout",
        "lock_set_mid_search_cancelled": "best_trial_scored_holdout",
        "running": None,
        "interrupted": None,
        "cancelled_mid_proposal": "optimizer_development_only",
        "time_limit_between_proposals": "optimizer_development_only",
        "lock_store_unreadable": "holdout_locks_unreadable",
        "lock_store_unreadable_before_the_search": "holdout_locks_unreadable",
        "interrupted_before_first_proposal": None,
        "cancelled_before_first_proposal": "optimizer_development_only",
        # The save that writes the entry failed, so the last one written has none.
        "final_save_failed": None,
    }
    # None of them is a score or a reveal, and a finished search always has its entry.
    assert all(
        body["sweep"]["holdout"] is None
        or (
            body["sweep"]["holdout"]["status"] in ("no_lock", "not_scored", "refused")
            and body["sweep"]["holdout"]["reveal"] is None
        )
        for body in recorded.values()
    )
    assert all(
        body["sweep"]["holdout"] is not None
        for body in recorded.values()
        if body["sweep"]["complete"] or body["state"] == "succeeded"
    )
