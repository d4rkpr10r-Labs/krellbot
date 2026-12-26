"""The opt-in expanded walk-forward: more folds and trials, the same rules, and trial checkpoints (ADR 0710).

``profile: "expanded_v1"`` lets a walk-forward run up to 16 folds and 256
trials a fold. Without it every cap, file and view stays as it was. Each
expanded trial rewrites one small progress file, and a full save at each fold
boundary absorbs them. A restart reads progress files back only whole and only
when every check passes. So a crash, a bad file, a cancel or a full disk never
changes a recorded trial or counts one twice, and nothing resumes.

Every candle below is synthetic local data, never market data, and every
number is a simulated backtest figure, never market performance.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import threading
from pathlib import Path

import pytest

from krellbot.api import fold_progress
from krellbot.api import jobs as jobs_module
from krellbot.api.jobs import JobManager
from krellbot.application import research_walk_forward as wf
from krellbot.application.research import ResearchService
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _get_job, _submit_job
from tests.test_research_sweep_trial_ledger import _scored_windows, _wait_terminal
from tests.test_research_walk_forward import (
    _hold,
    _lock,
    _lock_elsewhere,
    _reveal_count,
    _run,
    _walk_forward,
    _walk_forward_body,
    _wf_inputs,
)

EXPANDED = "expanded_v1"
# 64 declared variants: the pack format's own cap.
GRID_64 = [
    {"path": "risk.max_account_pct", "type": "integer", "values": [10, 20, 30, 40, 50, 60, 80, 100]},
    {"path": "risk.stop.pct", "type": "number", "values": [2, 3, 4, 5, 10, 20, 30, 50]},
]
# 40 variants: three progress files a fold (16, 16 and 8 trials).
GRID_40 = [
    {"path": "risk.stop.pct", "type": "number", "values": [2, 3, 4, 5, 10, 20, 30, 50]},
    {"path": "risk.max_account_pct", "type": "integer", "values": [20, 40, 60, 80, 100]},
]
GRID_2 = [{"path": "risk.stop.pct", "type": "number", "values": [2, 4]}]
FOUR_COSTS = [{"fee_bps": fee, "slippage_bps": slip} for fee in (10, 20) for slip in (5, 10)]


def _two_folds(pack: Path, csv: Path, stamps: list[int], **overrides) -> dict:
    """Two folds over bars 0 to 13: six in-sample bars and four out-of-sample bars each."""

    return _walk_forward(pack, csv, stamps, to_ms=stamps[13], **overrides)


def _sixteen_folds(pack: Path, csv: Path, stamps: list[int], **overrides) -> dict:
    """Sixteen folds over bars 0 to 21: six in-sample bars and one out-of-sample bar each."""

    return _walk_forward(pack, csv, stamps, profile=EXPANDED, out_of_sample_bars=1, **overrides)


def _text(view: dict) -> str:
    """A view as the bytes a client compares: key order kept."""

    return json.dumps(view)


def _same_but_id(first: str, first_id: str, second: str, second_id: str) -> bool:
    return first.replace(first_id, "<job>") == second.replace(second_id, "<job>")


def _view(app, job_id: str) -> dict:
    """The walk-forward view the route serves (its body keys are pinned in the default suite)."""

    return app.state.krellbot.jobs.walk_forward_for(job_id)["walk_forward"]


def _progress_files(home: Path, job_id: str) -> list[str]:
    return sorted(path.name for path in (home / "research-sweeps" / job_id).glob("progress-*"))


def _stop(manager: JobManager) -> None:
    manager._stop.set()
    manager._wake.set()
    for worker in manager._workers:
        worker.join(timeout=5)


class _Recorder:
    """What a walk-forward held in memory at each save, and its files around every write and delete.

    ``states`` lists the view of the in-memory ledger and folds after each
    progress file and each full save, in order: what an uninterrupted run had
    recorded at that point. ``snapshots`` holds the sweep store's files just
    before and just after every atomic write and every progress file deleted,
    and once more with a write's temporary file left behind: every state a
    crash can leave on disk. ``after_trial`` maps ``(fold, index)`` to the
    files right after that trial's progress file was written.
    """

    def __init__(self, home: Path, monkeypatch) -> None:
        self.root = home / "research-sweeps"
        self.refs: dict[str, tuple[dict, dict]] = {}
        self.states: list[str] = []
        self.trial_state: dict[tuple[int, int], int] = {}
        self.snapshots: list[dict[str, bytes]] = []
        self.after_trial: dict[tuple[int, int], dict[str, bytes]] = {}
        real_persist = JobManager._persist_walk_forward
        real_checkpoint = fold_progress.checkpoint
        real_write = jobs_module.atomic_write

        def persist(manager, job_id, ledger, document):
            self.refs.setdefault(job_id, (ledger, document))
            written = real_persist(manager, job_id, ledger, document)
            self.states.append(_text(wf.walk_forward_view(ledger, document)))
            return written

        def checkpoint(directory, job_id, fold, ledger, results):
            path = real_checkpoint(directory, job_id, fold, ledger, results)
            self.states.append(_text(wf.walk_forward_view(*self.refs[job_id])))
            index = results["trials"][ledger["records"][-1]["trial_id"]]["index"]
            self.trial_state[(fold, index)] = len(self.states) - 1
            self.after_trial[(fold, index)] = self.files()
            return path

        def write(path, data, mode=0o600):
            inside = self.root in Path(path).parents
            if inside:
                before = self.files()
                self.snapshots.append(before)
                self.snapshots.append({**before, Path(path).relative_to(self.root).as_posix() + ".tmp": data})
            real_write(path, data, mode)
            if inside:
                self.snapshots.append(self.files())

        def discard(paths):
            for path in list(paths):
                path.unlink(missing_ok=True)
                self.snapshots.append(self.files())

        monkeypatch.setattr(JobManager, "_persist_walk_forward", persist)
        monkeypatch.setattr(fold_progress, "checkpoint", checkpoint)
        monkeypatch.setattr(fold_progress, "atomic_write", write)
        monkeypatch.setattr(jobs_module, "atomic_write", write)
        monkeypatch.setattr(fold_progress, "discard", discard)

    def files(self) -> dict[str, bytes]:
        if not self.root.exists():
            return {}
        found = [path for path in self.root.rglob("*") if path.is_file()]
        return {path.relative_to(self.root).as_posix(): path.read_bytes() for path in found}


def _reader(tmp_path: Path) -> tuple[JobManager, Path]:
    home = tmp_path / "reader"
    home.mkdir()
    return JobManager(home=home, runner=lambda _request: pytest.fail("a reader never runs a job")), home


def _recovered(reader: JobManager, home: Path, job_id: str, files: dict[str, bytes]) -> tuple[dict, dict] | None:
    """What a restarted Krellbot reads from exactly ``files``."""

    root = home / "research-sweeps"
    shutil.rmtree(root, ignore_errors=True)
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    return reader._read_walk_forward(job_id)


def _assert_each_trial_counted_once(ledger: dict, document: dict) -> None:
    ids = [record["trial_id"] for record in ledger["records"]]
    assert len(ids) == len(set(ids))
    rows = [row for fold in document["folds"] for row in fold["sweep"]["trials"].values()]
    assert {row["trial_id"] for row in rows if row["state"] != "not_run"} == set(ids)
    runs = wf.walk_forward_run_records(document)
    assert len(runs) == len({run["run_id"] for run in runs})


# ---------------------------------------------------------------------------
# 1. Without the profile nothing changes; with it only the caps do
# ---------------------------------------------------------------------------


def test_without_the_profile_the_default_caps_and_files_stand(home: Path) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_64)
    app = _build_app(home, runner=lambda payload: {"ok": True, "result_ref": "fixture"})
    auth = _bootstrap_session(app)
    two_costs = _walk_forward(pack, csv, stamps, fee_bps=None, slippage_bps=None, cost_scenarios=FOUR_COSTS[:2])
    status, body = _submit_job(app, *auth, two_costs)
    assert (status, body["code"]) == (400, "walk_forward_too_large")
    assert "at most 64 are allowed" in body["message"]
    status, body = _submit_job(app, *auth, _walk_forward(pack, csv, stamps, out_of_sample_bars=1))
    assert (status, body["code"]) == (400, "walk_forward_too_many_folds")
    assert "At most 8 folds are allowed" in body["message"]
    for profile in (True, None, "expanded_v2", ""):
        status, body = _submit_job(app, *auth, {**_walk_forward(pack, csv, stamps), "profile": profile})
        assert (status, body["code"]) == (400, "invalid_walk_forward")


def test_the_profile_changes_no_byte_of_a_walk_forward_within_the_default_caps(home: Path) -> None:
    csv, pack, stamps = _wf_inputs(home)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    plain = _run(app, *auth, _walk_forward(pack, csv, stamps))
    expanded = _run(app, *auth, _walk_forward(pack, csv, stamps, profile=EXPANDED))
    # The default view and files carry no profile, and no progress file is ever written.
    assert "profile" not in _walk_forward_body(app, *auth, plain)["walk_forward"]
    folder = home / "research-sweeps" / plain
    assert sorted(path.name for path in folder.iterdir()) == ["ledger.json", "walk-forward.json"]
    assert "profile" not in json.loads((folder / "walk-forward.json").read_bytes())
    manager = app.state.krellbot.jobs
    plain_view = manager.walk_forward_for(plain)["walk_forward"]
    expanded_view = manager.walk_forward_for(expanded)["walk_forward"]
    assert expanded_view.pop("profile") == EXPANDED
    assert _same_but_id(_text(plain_view), plain, _text(expanded_view), expanded)
    assert _progress_files(home, expanded) == []


# ---------------------------------------------------------------------------
# 2. The caps and the holdout
# ---------------------------------------------------------------------------


def test_the_profile_admits_16_folds_of_256_trials_and_refuses_one_more_or_the_final_window_s_holdout(
    home: Path,
) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_64)
    app = _build_app(home, runner=lambda payload: {"ok": True, "result_ref": "fixture"})
    auth = _bootstrap_session(app)
    payload = _sixteen_folds(pack, csv, stamps, fee_bps=None, slippage_bps=None, cost_scenarios=FOUR_COSTS)

    status, body = _submit_job(
        app, *auth, {**payload, "cost_scenarios": FOUR_COSTS + [{"fee_bps": 5, "slippage_bps": 5}]}
    )
    assert (status, body["code"]) == (400, "walk_forward_too_large")
    assert "would run 320 trials" in body["message"] and "at most 256 are allowed" in body["message"]
    status, body = _submit_job(app, *auth, {**payload, "to_ms": stamps[22]})
    assert (status, body["code"]) == (400, "walk_forward_too_many_folds")
    assert "would run 17 folds" in body["message"] and "At most 16 folds" in body["message"]
    _lock(home, stamps[21], stamps[23])
    status, body = _submit_job(app, *auth, payload)
    assert (status, body["code"]) == (400, "holdout_overlap")
    assert body["message"].startswith("Fold 16's out-of-sample window overlaps")
    assert _reveal_count(home) == 0
    status, body = _submit_job(app, *auth, {**payload, "to_ms": stamps[20], "in_sample_bars": 5})
    assert status == 200, body


def test_the_runner_refuses_a_lock_over_the_sixteenth_fold_before_any_trial(home: Path, monkeypatch) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_2)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    # The lock arrives after the submit check.
    monkeypatch.setattr(JobManager, "walk_forward_submit_refusal", lambda _self, _payload: None)
    _lock(home, stamps[21], stamps[21])
    monkeypatch.setattr(ResearchService, "_run", lambda *_a, **_k: pytest.fail("no trial may run"))
    job_id = _run(app, *auth, _sixteen_folds(pack, csv, stamps), expect="failed")
    error = _get_job(app, *auth, job_id)[1]["error"]
    assert error["code"] == "holdout_overlap"
    assert error["message"].startswith("Fold 16's out-of-sample window overlaps the holdout locked for sma-cross")
    assert not (home / "research-sweeps").exists() and _reveal_count(home) == 0


def test_sixteen_folds_score_in_order_and_a_restart_reads_the_same_view(home: Path) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_2)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    _lock(home, stamps[22], stamps[23])
    key = _run(app, *auth, _sixteen_folds(pack, csv, stamps))
    view = app.state.krellbot.jobs.walk_forward_for(key)
    result = view["walk_forward"]
    assert result["profile"] == EXPANDED
    assert result["trial_count"] == len(result["ledger"]) == 32
    assert [f["fold"] for f in result["folds"]] == list(range(1, 17))
    assert all(f["out_of_sample_result"]["status"] == "scored" for f in result["folds"])
    assert _reveal_count(home) == 0 and _progress_files(home, key) == []
    restarted = JobManager(home=home, runner=lambda _request: pytest.fail("a restored job never runs"))
    try:
        assert restarted.walk_forward_for(key) == view
        assert len(restarted._jobs[key].member_runs) == 32 + 16
    finally:
        _stop(restarted)


def test_a_lock_set_after_fold_eight_over_the_final_window_stops_before_fold_nine_scores(
    home: Path, monkeypatch
) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_2)
    windows = _scored_windows(monkeypatch)
    original = JobManager._run_sweep_trial
    locked: list[str] = []

    def trial(self, sweep_trial, *args, **kwargs):
        if sweep_trial.trial_id == "f09-t01" and not locked:
            # Another Krellbot on this home locks the bar only fold 16 would score.
            _lock_elsewhere(home, stamps[21], stamps[21])
            locked.append(sweep_trial.trial_id)
        return original(self, sweep_trial, *args, **kwargs)

    monkeypatch.setattr(JobManager, "_run_sweep_trial", trial)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    key = _run(app, *auth, _sixteen_folds(pack, csv, stamps), expect="failed")
    assert _get_job(app, *auth, key)[1]["error"]["code"] == "holdout_locked_mid_run"
    folds = _view(app, key)["folds"]
    assert [f["out_of_sample_result"]["status"] for f in folds] == ["scored"] * 8 + ["refused"] * 8
    assert {(t["state"], t["code"]) for f in folds[9:] for t in f["sweep"]["trials"]} == {
        ("cancelled", "holdout_locked_mid_run")
    }
    # Fold 9's in-sample trials ran before the guard; no out-of-sample bar after fold 8's was scored.
    assert max(last for _first, last, _confirmation in windows) == stamps[13]
    assert not any(confirmation for *_window, confirmation in windows)
    assert _reveal_count(home) == 0 and _progress_files(home, key) == []


# ---------------------------------------------------------------------------
# 3. Checkpoints
# ---------------------------------------------------------------------------


def test_a_crash_at_any_write_reads_back_as_the_uninterrupted_run_at_its_last_saved_trial(
    home: Path, tmp_path_factory, monkeypatch
) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_40)
    recorder = _Recorder(home, monkeypatch)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    key = _run(app, *auth, _two_folds(pack, csv, stamps, profile=EXPANDED))
    final = app.state.krellbot.jobs.walk_forward_for(key)["walk_forward"]
    assert final["complete"] and len(final["ledger"]) == 80
    assert recorder.states[-1] == _text(wf.walk_forward_view(*app.state.krellbot.jobs._read_walk_forward(key)))
    # Each fold wrote three progress files, rewritten after each trial, and the full saves removed them all.
    assert len(recorder.trial_state) == 80 and _progress_files(home, key) == []

    reader, reader_home = _reader(tmp_path_factory.mktemp("crash"))
    seen, checked = -1, 0
    try:
        for files in recorder.snapshots:
            if f"{key}/walk-forward.json" not in files:
                continue
            stored = _recovered(reader, reader_home, key, files)
            assert stored is not None
            position = recorder.states.index(_text(wf.walk_forward_view(*stored)))
            # A later crash never reads further back than an earlier one.
            assert position >= seen
            seen = position
            _assert_each_trial_counted_once(*stored)
            checked += 1
    finally:
        _stop(reader)
    assert checked > 250 and seen == len(recorder.states) - 1


def _rewrite(data: bytes, change) -> bytes:
    """A progress file with ``change`` applied to its block and a digest that matches again."""

    wrapper = json.loads(data)
    change(wrapper["block"])
    wrapper["sha256"] = fold_progress._digest(wrapper["block"])
    return json.dumps(wrapper).encode("utf-8")


def _edit_metric(data: bytes) -> bytes:
    wrapper = json.loads(data)
    wrapper["block"]["rows"][0]["metrics"]["total_return_pct"] = 99.0
    return json.dumps(wrapper).encode("utf-8")


def _older_format(data: bytes) -> bytes:
    block = json.loads(data)["block"]
    return json.dumps({"records": block["records"], "rows": block["rows"], "coverage": block["coverage"]}).encode()


DAMAGE = {
    "truncated": lambda data: data[: len(data) // 2],
    "not_json": lambda _data: b"\x00\xff not json",
    "edited_without_its_digest": _edit_metric,
    "another_job": lambda data: _rewrite(data, lambda block: block.update(job_id="AAAAAAAAAAAAAAAA")),
    "another_position": lambda data: _rewrite(data, lambda block: block.update(offset=block["offset"] + 16)),
    "older_format": _older_format,
    "over_the_size_cap": lambda data: data + b" " * fold_progress.MAX_BYTES,
    "a_trial_out_of_order": lambda data: _rewrite(data, lambda block: block["rows"].reverse()),
    "a_record_of_another_state": lambda data: _rewrite(data, lambda block: block["records"][0].update(state="failed")),
}


@pytest.mark.parametrize("damage", sorted(DAMAGE))
@pytest.mark.parametrize("offset", [0, 16])
def test_a_bad_progress_file_is_ignored_whole_and_never_changes_a_recorded_trial(
    home: Path, tmp_path_factory, monkeypatch, damage: str, offset: int
) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_40)
    recorder = _Recorder(home, monkeypatch)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    key = _run(app, *auth, _two_folds(pack, csv, stamps, profile=EXPANDED))
    # Fold 1 after its 20th trial: a full progress file of 16 trials and one of 4.
    files = dict(recorder.after_trial[(1, 19)])
    assert sorted(name for name in files if "progress" in name) == [
        f"{key}/progress-1-0.json",
        f"{key}/progress-1-16.json",
    ]
    name = f"{key}/progress-1-{offset}.json"
    files[name] = DAMAGE[damage](files[name])
    reader, reader_home = _reader(tmp_path_factory.mktemp("damage"))
    try:
        stored = _recovered(reader, reader_home, key, files)
    finally:
        _stop(reader)
    assert stored is not None
    # A bad second file leaves the first file's 16 trials; a bad first file leaves the full save alone.
    expected = recorder.states[recorder.trial_state[(1, 15)]] if offset else recorder.states[0]
    assert _text(wf.walk_forward_view(*stored)) == expected
    _assert_each_trial_counted_once(*stored)


def test_a_cancel_mid_fold_saves_each_trial_once_and_matches_the_default_profile(home: Path, monkeypatch) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_40)
    original = JobManager._run_sweep_trial

    def trial(self, sweep_trial, *args, **kwargs):
        # The cancel arrives while fold 1's 21st trial runs: that trial keeps no result.
        if sweep_trial.trial_id == "f01-t21":
            self.cancel(next(iter(self._running)))
        return original(self, sweep_trial, *args, **kwargs)

    monkeypatch.setattr(JobManager, "_run_sweep_trial", trial)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    views = {}
    for profile in (None, EXPANDED):
        key = _run(app, *auth, _two_folds(pack, csv, stamps, profile=profile), expect="cancelled")
        view = _view(app, key)
        assert view.pop("profile", None) == profile
        views[key] = _text(view)
        assert _progress_files(home, key) == []
        states = [record["state"] for record in view["ledger"]]
        assert states == ["succeeded"] * 20 + ["cancelled"] * 60
        assert {f["out_of_sample_result"]["status"] for f in view["folds"]} == {"not_scored"}
        assert _get_job(app, *auth, key)[1]["progress"] == {"done": 20, "total": 80, "unit": "trial"}
    (plain, plain_view), (expanded, expanded_view) = views.items()
    assert _same_but_id(plain_view, plain, expanded_view, expanded)


def test_progress_files_that_cannot_be_written_fall_back_to_full_saves_with_the_same_result(
    home: Path, monkeypatch
) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_40)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    steady = _run(app, *auth, _two_folds(pack, csv, stamps, profile=EXPANDED))
    attempts: list[Path] = []

    def full_disk(path, data, mode=0o600):
        attempts.append(path)
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(fold_progress, "atomic_write", full_disk)
    fallen_back = _run(app, *auth, _two_folds(pack, csv, stamps, profile=EXPANDED))
    assert len(attempts) == 80 and _progress_files(home, fallen_back) == []
    manager = app.state.krellbot.jobs
    assert _same_but_id(
        _text(manager.walk_forward_for(steady)), steady, _text(manager.walk_forward_for(fallen_back)), fallen_back
    )


def test_a_full_disk_mid_fold_fails_the_walk_forward_and_keeps_every_trial_saved_before_it(
    home: Path, monkeypatch
) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_40)
    recorder = _Recorder(home, monkeypatch)
    recording_write = fold_progress.atomic_write
    full = threading.Event()

    def write(path, data, mode=0o600):
        if full.is_set() and recorder.root in Path(path).parents:
            raise OSError(errno.ENOSPC, "No space left on device")
        recording_write(path, data, mode)

    original = JobManager._run_sweep_trial

    def trial(self, sweep_trial, *args, **kwargs):
        if sweep_trial.trial_id == "f01-t21":
            full.set()
        return original(self, sweep_trial, *args, **kwargs)

    monkeypatch.setattr(fold_progress, "atomic_write", write)
    monkeypatch.setattr(jobs_module, "atomic_write", write)
    monkeypatch.setattr(JobManager, "_run_sweep_trial", trial)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    key = _run(app, *auth, _two_folds(pack, csv, stamps, profile=EXPANDED), expect="failed")
    assert _get_job(app, *auth, key)[1]["error"]["code"] == "walk_forward_not_saved"
    assert _progress_files(home, key) == ["progress-1-0.json", "progress-1-16.json"]
    stored = app.state.krellbot.jobs._read_walk_forward(key)
    assert _text(wf.walk_forward_view(*stored)) == recorder.states[recorder.trial_state[(1, 19)]]
    _assert_each_trial_counted_once(*stored)


def test_after_a_failed_fold_boundary_save_the_next_trial_saves_in_full_so_a_crash_keeps_both_folds(
    home: Path, tmp_path_factory, monkeypatch
) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_40)
    recorder = _Recorder(home, monkeypatch)
    recording_persist = JobManager._persist_walk_forward
    failed: list[str] = []

    def persist(self, job_id, ledger, document):
        # Fold 1's boundary save fails once, as when a read holds walk-forward.json open on Windows.
        if not failed and document["folds"][0]["out_of_sample_result"]["status"] != "not_run":
            failed.append(job_id)
            return False
        return recording_persist(self, job_id, ledger, document)

    monkeypatch.setattr(JobManager, "_persist_walk_forward", persist)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    key = _run(app, *auth, _two_folds(pack, csv, stamps, profile=EXPANDED))
    assert failed == [key] and _progress_files(home, key) == []
    # A crash right after fold 2's 20th trial.
    files = recorder.after_trial[(2, 19)]
    reader, reader_home = _reader(tmp_path_factory.mktemp("crash"))
    try:
        stored = _recovered(reader, reader_home, key, files)
    finally:
        _stop(reader)
    assert _counts(stored) == (60, 60)
    assert stored[1]["folds"][0]["out_of_sample_result"]["status"] != "not_run"
    assert _text(wf.walk_forward_view(*stored)) == recorder.states[recorder.trial_state[(2, 19)]]
    _assert_each_trial_counted_once(*stored)
    # Fold 2's first trial saved in full, and that save deleted fold 1's progress files.
    assert sorted(name for name in files if "progress" in name) == [
        f"{key}/progress-2-0.json",
        f"{key}/progress-2-16.json",
    ]


def test_while_full_saves_keep_failing_each_trial_still_writes_its_progress_file(
    home: Path, tmp_path_factory, monkeypatch
) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_40)
    recorder = _Recorder(home, monkeypatch)
    recording_persist, recording_checkpoint = JobManager._persist_walk_forward, fold_progress.checkpoint
    saves: list[bool] = []

    def persist(self, job_id, ledger, document):
        # Every full save after the job's first one fails.
        saves.append(recording_persist(self, job_id, ledger, document) if not saves else False)
        return saves[-1]

    def checkpoint(directory, job_id, fold, ledger, results):
        # Fold 1's 6th trial cannot write its progress file, and the full save it falls back to fails too.
        if (fold, results["trials"][ledger["records"][-1]["trial_id"]]["index"]) == (1, 5):
            raise OSError(errno.EIO, "Input/output error")
        return recording_checkpoint(directory, job_id, fold, ledger, results)

    monkeypatch.setattr(JobManager, "_persist_walk_forward", persist)
    monkeypatch.setattr(fold_progress, "checkpoint", checkpoint)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    key = _run(app, *auth, _two_folds(pack, csv, stamps, profile=EXPANDED), expect="failed")
    assert _get_job(app, *auth, key)[1]["error"]["code"] == "walk_forward_not_saved"
    assert saves[0] is True and not any(saves[1:])
    # A crash right after fold 1's 20th trial still reads its 20 trials from the progress files.
    assert (1, 19) in recorder.after_trial
    reader, reader_home = _reader(tmp_path_factory.mktemp("crash"))
    try:
        stored = _recovered(reader, reader_home, key, recorder.after_trial[(1, 19)])
    finally:
        _stop(reader)
    assert _counts(stored) == (20, 20)
    assert _text(wf.walk_forward_view(*stored)) == recorder.states[recorder.trial_state[(1, 19)]]
    _assert_each_trial_counted_once(*stored)


def test_a_restart_mid_fold_reads_each_saved_trial_once_and_never_resumes(home: Path, monkeypatch) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_40)
    recorder = _Recorder(home, monkeypatch)
    runs = {"count": 0}

    def twenty_first(_request) -> bool:
        runs["count"] += 1
        return runs["count"] == 21

    entered, release = _hold(monkeypatch, twenty_first)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    original = app.state.krellbot.jobs
    restored = None
    try:
        status, job = _submit_job(app, *auth, _two_folds(pack, csv, stamps, profile=EXPANDED))
        assert status == 200 and entered.wait(20), job
        key = job["id"]
        # Progress reads in trials while the expanded fold runs.
        assert _get_job(app, *auth, key)[1]["progress"] == {"done": 20, "total": 80, "unit": "trial"}
        # The pack and the dataset change before the restart: a restart reads only what was saved.
        pack.write_text(pack.read_text(encoding="utf-8").replace('"risk"', '"risk" '), encoding="utf-8")
        with csv.open("a", encoding="utf-8") as stream:
            stream.write(csv.read_text(encoding="utf-8").splitlines()[-1] + "\n")
        restored = JobManager(home=home, runner=lambda _request: pytest.fail("a restored job never runs"))
        assert restored.get(key).state == "interrupted"
        stored = restored._read_walk_forward(key)
        assert _text(wf.walk_forward_view(*stored)) == recorder.states[recorder.trial_state[(1, 19)]]
        _assert_each_trial_counted_once(*stored)
        assert restored.walk_forward_for(key)["state"] == "interrupted"
        member_runs = restored._jobs[key].member_runs
        assert len(member_runs) == 20 and len({run["run_id"] for run in member_runs}) == 20
        assert _reveal_count(home) == 0
        original.cancel(key)
    finally:
        release.set()
        if restored is not None:
            _stop(restored)
    _wait_terminal(app, *auth, key)


def test_two_expanded_walk_forwards_run_one_after_the_other_with_their_own_progress_files(
    home: Path, monkeypatch
) -> None:
    monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", "2")
    csv, pack, stamps = _wf_inputs(home, GRID_40)
    order: list[str] = []
    real_checkpoint = fold_progress.checkpoint

    def checkpoint(directory, job_id, fold, ledger, results):
        order.append(job_id)
        return real_checkpoint(directory, job_id, fold, ledger, results)

    monkeypatch.setattr(fold_progress, "checkpoint", checkpoint)
    entered, release = _hold(monkeypatch, lambda _request: True)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    try:
        first = _submit_job(app, *auth, _two_folds(pack, csv, stamps, profile=EXPANDED))[1]["id"]
        assert entered.wait(20)
        second = _submit_job(app, *auth, _two_folds(pack, csv, stamps, profile=EXPANDED))[1]["id"]
        # Two workers are free, but a walk-forward runs alone.
        assert _get_job(app, *auth, second)[1]["state"] == "queued"
    finally:
        release.set()
    for key in (first, second):
        assert _wait_terminal(app, *auth, key)["state"] == "succeeded"
        assert _progress_files(home, key) == []
    assert order == [first] * 80 + [second] * 80
    manager = app.state.krellbot.jobs
    assert _same_but_id(_text(manager.walk_forward_for(first)), first, _text(manager.walk_forward_for(second)), second)


def test_a_progress_file_too_large_to_read_back_is_never_written(home: Path, monkeypatch) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_40)
    monkeypatch.setattr(fold_progress, "MAX_BYTES", 2_000)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    key = _run(app, *auth, _two_folds(pack, csv, stamps, profile=EXPANDED))
    view = _view(app, key)
    assert view["complete"] and len(view["ledger"]) == 80 and _progress_files(home, key) == []


def test_progress_names_are_whole_numbers_only(tmp_path: Path) -> None:
    assert fold_progress.progress_path(tmp_path, 16, 240) == tmp_path / "progress-16-240.json"
    for fold, offset in ((0, 0), ("1", 0), (1, -16), (1, "../x"), (True, 0)):
        with pytest.raises(ValueError):
            fold_progress.progress_path(tmp_path, fold, offset)


def test_a_full_progress_file_stays_far_under_its_size_cap(home: Path, monkeypatch) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_40)
    sizes: list[int] = []
    real_write = fold_progress.atomic_write

    def write(path, data, mode=0o600):
        sizes.append(len(data))
        real_write(path, data, mode)

    monkeypatch.setattr(fold_progress, "atomic_write", write)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    _run(app, *auth, _two_folds(pack, csv, stamps, profile=EXPANDED))
    assert len(sizes) == 80 and max(sizes) * 8 < fold_progress.MAX_BYTES


def _counts(stored: tuple[dict, dict] | None) -> tuple[int, int] | None:
    """How many trials a read shows recorded, across every fold, and how many ledger records."""

    if stored is None:
        return None
    ledger, document = stored
    rows = [row for fold in document["folds"] for row in fold["sweep"]["trials"].values()]
    return sum(1 for row in rows if row["state"] != "not_run"), len(ledger["records"])


# Where a read is held while the job saves: (the save that starts the race, the save it waits out, the pause).
RACES = {
    # The progress files are deleted after the first full save was read and before they are.
    "progress_files_deleted_after_the_full_save_was_read": ("fold_1", "fold_1", ("progress", 1)),
    # The full save lands after the progress files were read.
    "full_save_written_after_the_progress_files_were_read": ("fold_1", "fold_1", ("file", 3)),
    # The full save lands between the folds and the ledger of the second read.
    "full_save_written_between_the_folds_and_the_ledger": ("fold_1", "fold_1", ("file", 4)),
    # The full save lands between the ledger and the folds of the first read.
    "full_save_written_between_the_ledger_and_the_folds": ("fold_1", "fold_1", ("file", 2)),
    # The last fold's save and the final save both land between the ledger and the folds of the first read.
    "two_saves_between_the_ledger_and_the_folds_the_last_complete": ("fold_2", "complete", ("file", 2)),
}


@pytest.mark.parametrize("race", sorted(RACES))
def test_a_read_racing_a_full_save_never_shows_fewer_trials_than_one_before_it(
    home: Path, monkeypatch, race: str
) -> None:
    start, release, (point, at) = RACES[race]
    csv, pack, stamps = _wf_inputs(home, GRID_40)
    real_persist, real_discard = JobManager._persist_walk_forward, fold_progress.discard
    real_read, real_text = fold_progress._read, jobs_module._sweep_file_text
    paused, saved = threading.Event(), threading.Event()
    out: dict = {"progress": 0, "file": 0, "releasing": False}

    def hold(kind: str) -> None:
        # Only the racing read pauses, once, at its chosen point, until the job's save and deletes are done.
        if threading.current_thread().name != "racer":
            return
        out[kind] += 1
        if (kind, out[kind]) == (point, at):
            paused.set()
            assert saved.wait(30), "the job never saved while the read was held"

    def read(path):
        hold("progress")
        return real_read(path)

    def text(path):
        hold("file")
        return real_text(path)

    def phase(document: dict) -> str | None:
        if document.get("complete") is True:
            return "complete"
        results = [fold["out_of_sample_result"]["status"] for fold in document["folds"]]
        return f"fold_{sum(status != 'not_run' for status in results)}"

    def persist(self, job_id, ledger, document):
        if phase(document) == start and "racer" not in out:
            out["before"] = _counts(self._read_walk_forward(job_id))
            racer = threading.Thread(
                name="racer", target=lambda: out.__setitem__("racing", _counts(self._read_walk_forward(job_id)))
            )
            out["racer"] = racer
            racer.start()
            assert paused.wait(30), "the racing read never reached its pause"
        out["releasing"] = "racer" in out and phase(document) == release
        return real_persist(self, job_id, ledger, document)

    def discard(paths):
        real_discard(paths)
        if out["releasing"]:
            saved.set()
            # The read must race the selected full save, but not the next
            # fold's trials. Otherwise trial 41 can legitimately be visible.
            out["racer"].join(30)
            assert not out["racer"].is_alive(), "the racing read did not finish after the save"

    monkeypatch.setattr(JobManager, "_persist_walk_forward", persist)
    monkeypatch.setattr(fold_progress, "discard", discard)
    monkeypatch.setattr(fold_progress, "_read", read)
    monkeypatch.setattr(jobs_module, "_sweep_file_text", text)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    key = _run(app, *auth, _two_folds(pack, csv, stamps, profile=EXPANDED))
    out["racer"].join(30)
    after = _counts(app.state.krellbot.jobs._read_walk_forward(key))
    # Before the save the fold in flight was all in progress files; the save adds no trial.
    assert out["before"] == ((40, 40) if start == "fold_1" else (80, 80))
    assert out["racing"] == out["before"]
    assert after == (80, 80)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes need POSIX")
def test_a_progress_file_that_is_not_a_regular_file_is_ignored_without_waiting(
    home: Path, tmp_path_factory, monkeypatch
) -> None:
    csv, pack, stamps = _wf_inputs(home, GRID_40)
    recorder = _Recorder(home, monkeypatch)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    key = _run(app, *auth, _two_folds(pack, csv, stamps, profile=EXPANDED))
    reader, reader_home = _reader(tmp_path_factory.mktemp("fifo"))
    root = reader_home / "research-sweeps"
    # Fold 1 after its 20th trial, its first progress file a named pipe that no one writes.
    for name, data in recorder.after_trial[(1, 19)].items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        if name != f"{key}/progress-1-0.json":
            (root / name).write_bytes(data)
    fifo = root / key / "progress-1-0.json"
    os.mkfifo(fifo)
    out: dict = {}
    worker = threading.Thread(target=lambda: out.__setitem__("stored", reader._read_walk_forward(key)), daemon=True)
    try:
        worker.start()
        worker.join(30)
        if worker.is_alive():
            # Let the stuck read go before failing, so the suite can end.
            os.close(os.open(fifo, os.O_RDWR))
            pytest.fail("a named pipe called like a progress file held the read")
    finally:
        _stop(reader)
    # The pipe is no block of trials: fold 1 reads as its full save alone, and the later file is not used.
    assert _text(wf.walk_forward_view(*out["stored"])) == recorder.states[0]
