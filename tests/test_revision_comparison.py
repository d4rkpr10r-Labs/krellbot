"""Saved revisions of one strategy side by side, run on the same conditions (V-09, ADR 0809).

``GET /api/v1/jobs/{job_id}/revision-comparison`` puts the open result and
every other saved revision of its strategy that ran on exactly its
conditions side by side: same market and timeframe, dataset bytes, window,
bar times, costs, starting cash and engine. Each column is checked against
its own saved revision, run record, receipt and per-bar equity file. Any
other revision is left out with a reason. Nothing is ranked, no run is
started and no file is written.

All data here is synthetic. None of it is market data or market performance.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import __version__ as ENGINE_VERSION
from krellbot.api import jobs as jobs_module
from krellbot.api import revision_comparison
from krellbot.application import timed_equity
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _submit_job
from tests.test_paper_vs_replay_attribution import _tree
from tests.test_research_run_identity import (
    HOUR_MS,
    StrategyDraftService,
    _block_runs_for,
    _bootstrap_session,
    _build_app,
    _pack,
    _read_headers,
    _request,
    _run,
    _wait_state,
    _wait_terminal,
    _write_csv,
)
from tests.test_research_timed_equity_sidecar import _get_now

STRATEGY = "synthetic-run-identity"
BODY_KEYS = {"schema_version", "job_id", "basis", "strategy_id", "conditions", "columns", "left_out", "unlisted"}
COLUMN_KEYS = {
    "job_id",
    "revision_id",
    "run_id",
    "receipt_canonical_sha256",
    "final_equity",
    "total_return_pct",
    "max_drawdown_pct",
    "exposure_pct",
    "trade_count",
}


class _Bench:
    """One app over ``home`` with a dataset and a draft store: runs saved revisions and compares them.

    With ``monkeypatch``, job times tick one second per reading, so every job
    is created at its own second and "newest first" is the order the runs were
    made. Without it (the browser spec's seed, e2e/revision-comparison.spec.ts)
    jobs keep real times.
    """

    def __init__(self, home: Path, monkeypatch=None) -> None:
        if monkeypatch is not None:
            start = datetime(2026, 12, 1, tzinfo=timezone.utc)
            ticks = itertools.count()
            monkeypatch.setattr(
                jobs_module,
                "_now_iso",
                lambda: (start + timedelta(seconds=next(ticks))).isoformat().replace("+00:00", "Z"),
            )
        self.home = home
        self.service = StrategyDraftService(home=home)
        self.csv = _write_csv(home / "inputs", "candles.csv")
        self.app = _build_app(home)
        self.auth = _bootstrap_session(self.app)
        self.jobs = self.app.state.krellbot.jobs

    def revision(self, stop: int, **changes) -> str:
        pack = _pack()
        pack["risk"]["stop"]["pct"] = stop
        pack.update(changes)
        return self.service.create(pack)["revision_id"]

    def run(self, revision: str, **options) -> str:
        return _run(self.app, *self.auth, _request(None, self.csv, revision_id=revision, **options))

    def seed(self, stops=(6, 7, 8, 9, 10)) -> tuple[list[str], list[str]]:
        """One run of a new saved revision per stop: (job ids, revision ids), oldest first."""
        revisions = [self.revision(stop) for stop in stops]
        return [self.run(revision) for revision in revisions], revisions

    def compare(self, job_id: str, app=None) -> tuple[int, dict[str, str], dict | None]:
        headers = _read_headers(*self.auth) if app is None else _read_headers(*_bootstrap_session(app))
        status, hdrs, raw, _cookies = asgi_call(
            app or self.app, method="GET", path=f"/api/v1/jobs/{job_id}/revision-comparison", headers=headers
        )
        return status, {k.lower(): v for k, v in hdrs}, (json.loads(raw) if raw else None)

    def equity(self, job_id: str) -> dict:
        status, _hdrs, raw, _cookies = asgi_call(
            self.app, method="GET", path=f"/api/v1/jobs/{job_id}/equity", headers=_read_headers(*self.auth)
        )
        assert status == 200, raw
        return json.loads(raw)

    def side_car(self, job_id: str) -> Path:
        return self.home / "research-equity" / f"{job_id}.json"


def _exact(value) -> str:
    return format(Decimal(repr(value)), "f")


def _left_out(body: dict) -> dict[str, str]:
    return {entry["revision_id"]: entry["reason"] for entry in body["left_out"]}


def _refusal(reason: str) -> dict:
    return {
        "schema_version": "1",
        "code": "comparison_unavailable",
        "reason": reason,
        "message": "This result cannot be compared with other saved revisions.",
    }


def test_five_saved_revisions_sit_side_by_side_without_a_new_run_or_a_write(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed()
    jobs = bench.jobs
    expected_series = {job: bench.equity(job) for job in ids}
    before, listed = _tree(home), len(jobs.list_jobs())
    # The comparison reads the stored results in place; it never asks for a copy of one.
    monkeypatch.setattr(jobs, "result_for", lambda *_args: 1 / 0)

    status, headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert headers["cache-control"] == "no-store"
    assert set(body) == BODY_KEYS
    assert (body["schema_version"], body["job_id"], body["basis"], body["strategy_id"]) == (
        "1",
        ids[0],
        "backtest",
        STRATEGY,
    )
    inputs = jobs.run_for(ids[0])["run"]["inputs"]
    assert body["conditions"] == {
        "venue": "kraken",
        "pair": "SUIUSD",
        "tf": "1h",
        "data_manifest_sha256": inputs["data_manifest_sha256"],
        "from_ms": 0,
        "to_ms": 5 * HOUR_MS,
        "holdout_from_ms": None,
        "holdout_to_ms": None,
        "fee_bps": 10,
        "slippage_bps": 20,
        "slippage_mult": _exact(inputs["slippage_mult"]),
        "engine_version": ENGINE_VERSION,
        "first_bar_ms": 0,
        "last_bar_ms": 5 * HOUR_MS,
        "bar_count": 6,
        "starting_cash": expected_series[ids[0]]["rows"][0][1],
    }
    assert Decimal(body["conditions"]["starting_cash"]) == 10000
    # The open result first, then the others in the order they ran, newest first: nothing is ranked.
    assert [column["job_id"] for column in body["columns"]] == [ids[0], ids[4], ids[3], ids[2], ids[1]]
    assert [column["revision_id"] for column in body["columns"]] == [revisions[i] for i in (0, 4, 3, 2, 1)]
    for column in body["columns"]:
        assert set(column) == COLUMN_KEYS
        run = jobs.run_for(column["job_id"])["run"]
        receipt = jobs._jobs[column["job_id"]].result["legacy_receipt"]
        metrics = receipt["metrics"]
        assert column["run_id"] == run["run_id"]
        assert column["receipt_canonical_sha256"] == run["receipt_canonical_sha256"]
        assert column["final_equity"] == expected_series[column["job_id"]]["rows"][-1][1]
        assert column["total_return_pct"] == _exact(metrics["total_return_pct"])
        assert column["max_drawdown_pct"] == _exact(metrics["max_drawdown_pct"])
        assert column["exposure_pct"] == _exact(metrics["exposure_pct"])
        assert column["trade_count"] == metrics["trade_count"]
    assert (body["left_out"], body["unlisted"]) == ([], 0)
    text = json.dumps(body)
    assert "buy_and_hold" not in text and str(home) not in text
    assert _tree(home) == before
    assert len(jobs.list_jobs()) == listed
    # A restarted workstation answers the same: run records name the revision they ran.
    restarted = _build_app(home)
    assert bench.compare(ids[0], app=restarted)[2] == body
    assert _tree(home) == before


def test_revisions_run_on_other_conditions_are_left_out_with_their_reason(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed()
    other_csv = _write_csv(home / "other-inputs", "candles.csv", volume="200")
    other = {
        "other_starting_cash": {"starting_cash": 50000},
        "other_costs": {"fee_bps": 30},
        "other_window": {"to_ms": 4 * HOUR_MS},
        "other_dataset": {"dataset_csv": str(other_csv)},
    }
    expected: dict[str, str] = {}
    for stop, (reason, options) in enumerate(other.items(), start=11):
        revision = bench.revision(stop)
        bench.run(revision, **options)
        expected[revision] = reason
    # A run record that names another market or engine, or a trace with other bars.
    for stop, (reason, edit) in enumerate(
        (
            ("other_market", lambda job: job.run["inputs"].update(pair="BTCUSD")),
            ("other_engine", lambda job: job.run["inputs"].update(engine_version="0.0.1")),
            ("other_bars", lambda job: job.result.update(trace=job.result["trace"][:-1])),
        ),
        start=21,
    ):
        revision = bench.revision(stop)
        edit(bench.jobs._jobs[bench.run(revision)])
        expected[revision] = reason

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert [column["revision_id"] for column in body["columns"]] == [revisions[i] for i in (0, 4, 3, 2, 1)]
    assert _left_out(body) == expected
    # Newest first, one entry per revision, and no figure of a left-out run.
    assert [entry["revision_id"] for entry in body["left_out"]] == list(reversed(expected))
    assert all(set(entry) == {"revision_id", "job_id", "reason"} for entry in body["left_out"])


def test_a_revision_run_more_than_once_gets_one_column_from_its_newest_matching_run(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(stops=(6, 7, 8))
    again = bench.run(revisions[1])
    # The newest runs of these revisions used other cash or other costs: their older matching runs still stand.
    bench.run(revisions[1], starting_cash=50000)
    bench.run(revisions[2], fee_bps=30)
    # The open result's own revision, run again, adds no column of its own.
    bench.run(revisions[0])

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert [column["job_id"] for column in body["columns"]] == [ids[0], again, ids[2]]
    assert body["left_out"] == []


def test_a_revision_whose_stored_files_no_longer_check_out_is_left_out(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(stops=(6, 7, 8, 9, 10, 11))
    jobs = bench.jobs
    # An altered receipt, and a run record that no longer hashes to its run id.
    jobs._jobs[ids[1]].result["legacy_receipt"]["metrics"]["trade_count"] = 999
    jobs._jobs[ids[2]].run["run_id"] = "0" * 64
    # Saved revision bytes changed since the run.
    revision_file = bench.service.revision_path(revisions[3])
    revision_file.write_bytes(revision_file.read_bytes() + b" ")
    # A damaged per-bar equity file, and a run that kept none, as a run made before files were kept.
    sealed = bench.side_car(ids[4]).read_bytes()
    bench.side_car(ids[4]).write_bytes(sealed[:11] + (b"1" if sealed[11:12] == b"0" else b"0") + sealed[12:])
    bench.side_car(ids[5]).unlink()

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert [column["job_id"] for column in body["columns"]] == [ids[0]]
    assert _left_out(body) == {
        revisions[5]: "equity_unavailable",
        revisions[4]: "equity_unreadable",
        revisions[3]: "revision_unverified",
        revisions[2]: "run_unverified",
        revisions[1]: "run_unverified",
    }
    assert "999" not in json.dumps(body)


def test_an_equity_file_deleted_while_the_comparison_reads_leaves_only_its_revision_out(
    home: Path, monkeypatch
) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(stops=(6, 7, 8))
    real_read = timed_equity.read

    def read(home_dir, job_id, run, trace):
        if job_id == ids[1]:
            bench.side_car(job_id).unlink()
        return real_read(home_dir, job_id, run, trace)

    monkeypatch.setattr(timed_equity, "read", read)

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert [column["job_id"] for column in body["columns"]] == [ids[0], ids[2]]
    assert _left_out(body) == {revisions[1]: "equity_unavailable"}


def test_runs_still_going_are_compared_only_once_they_finish(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed(stops=(6, 7))
    late = bench.revision(8)
    entered, release = _block_runs_for(monkeypatch, bench.service.revision_path(late))
    try:
        status, job = _submit_job(bench.app, *bench.auth, _request(None, bench.csv, revision_id=late))
        assert status == 200, job
        assert entered.wait(10)
        _wait_state(bench.app, *bench.auth, job["id"], "running")
        running = bench.compare(ids[0])[2]
        assert [column["job_id"] for column in running["columns"]] == [ids[0], ids[1]]
        assert running["left_out"] == [{"revision_id": late, "job_id": job["id"], "reason": "not_finished"}]
        assert bench.compare(job["id"])[:3:2] == (409, _refusal("not_finished"))
    finally:
        release.set()
    assert _wait_terminal(bench.app, *bench.auth, job["id"])["state"] == "succeeded"
    finished = bench.compare(ids[0])[2]
    assert [column["job_id"] for column in finished["columns"]] == [ids[0], job["id"], ids[1]]


def test_a_later_holdout_lock_or_a_confirmation_run_keeps_every_figure_of_its_run_out(home: Path, monkeypatch) -> None:
    from krellbot.application.research import holdout_lock_key
    from krellbot.research.holdout_locks import holdout_locks_path, record_holdout_lock

    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed(stops=(6, 7, 8))
    jobs = bench.jobs
    # A revision of the same strategy that declares another timeframe meets the lock of that timeframe.
    four_hour = bench.revision(9, timeframe="4h")
    covered = bench.run(four_hour, timeframe="1h")
    confirmed = bench.run(bench.revision(10))
    jobs._jobs[confirmed].run["request"]["confirmation"] = True

    def lock(timeframe: str) -> None:
        key = holdout_lock_key({**_pack(), "timeframe": timeframe}, venue="kraken", pair="SUIUSD", timeframe="1h")
        record_holdout_lock(
            home,
            key,
            holdout_from_ms=HOUR_MS,
            holdout_to_ms=2 * HOUR_MS,
            locked_at="2026-11-30T00:00:00Z",
            job_id="source",
            run_id=None,
        )

    def compared(job_id: str):
        before = _tree(home)
        answer = bench.compare(job_id)
        assert _tree(home) == before
        return answer

    lock("4h")
    status, _headers, body = compared(ids[0])
    assert status == 200, body
    assert [column["job_id"] for column in body["columns"]] == [ids[0], ids[2], ids[1]]
    assert _left_out(body) == {
        jobs.run_for(confirmed)["run"]["request"]["revision_id"]: "confirmation_run",
        four_hour: "holdout_overlap",
    }
    text = json.dumps(body)
    for hidden in (covered, confirmed):
        assert jobs.run_for(hidden)["run"]["run_id"] not in text
    assert compared(confirmed)[:3:2] == (409, _refusal("confirmation_run"))
    assert compared(covered)[:3:2] == (409, _refusal("holdout_overlap"))

    # A lock over the open result's own bars refuses the whole comparison, and so do locks that cannot be read.
    lock("1h")
    assert compared(ids[0])[:3:2] == (409, _refusal("holdout_overlap"))
    holdout_locks_path(home).write_text("{not json", encoding="utf-8")
    status, headers, body = compared(ids[0])
    assert (status, body, headers["cache-control"]) == (409, _refusal("holdout_locks_unreadable"), "no-store")


def test_a_result_that_cannot_be_compared_is_refused_with_its_reason(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(stops=(6, 7, 8, 9, 10, 11))
    jobs = bench.jobs
    pack_file = home / "packs-by-path" / "pack.json"
    pack_file.parent.mkdir()
    pack_file.write_text(json.dumps(_pack()), encoding="utf-8")
    by_path = _run(bench.app, *bench.auth, _request(pack_file, bench.csv))
    missing = home / "inputs" / "missing.csv"
    failed = _run(bench.app, *bench.auth, _request(None, missing, revision_id=revisions[0]), expect="failed")
    jobs._jobs[ids[1]].result["legacy_receipt"]["metrics"]["trade_count"] = 999
    revision_file = bench.service.revision_path(revisions[2])
    revision_file.write_bytes(revision_file.read_bytes() + b" ")
    bench.side_car(ids[3]).unlink()
    bench.side_car(ids[4]).write_bytes(b"{}")
    jobs._jobs[ids[5]].run["request"]["confirmation"] = True

    for job_id, reason in (
        (by_path, "not_a_saved_revision"),
        (failed, "not_succeeded"),
        (ids[1], "run_unverified"),
        (ids[2], "revision_unverified"),
        (ids[3], "equity_unavailable"),
        (ids[4], "equity_unreadable"),
        (ids[5], "confirmation_run"),
    ):
        status, headers, body = bench.compare(job_id)
        assert (status, body, headers["cache-control"]) == (409, _refusal(reason), "no-store"), job_id
    status, headers, body = bench.compare("unknown-job")
    assert (status, body, headers["cache-control"]) == (
        404,
        {"code": "not_found", "message": "job not found"},
        "no-store",
    )
    real_get = jobs.get

    def as_batch(job_id):
        snap = real_get(job_id)
        snap.kind = "research.batch"
        return snap

    monkeypatch.setattr(jobs, "get", as_batch)
    assert bench.compare(ids[0])[:3:2] == (409, _refusal("not_a_backtest"))


def test_comparison_route_keeps_the_gates_of_the_fills_route(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed(stops=(6,))
    session = bench.auth[1]
    host = ("Host", f"127.0.0.1:{TEST_PORT}")
    for headers in (
        [host],
        [host, ("Cookie", "krellbot_session=invented")],
        [host, ("Cookie", f"krellbot_session={session}"), ("Origin", "https://example.com")],
        [("Host", "example.com"), ("Cookie", f"krellbot_session={session}")],
    ):
        compared = asgi_call(
            bench.app, method="GET", path=f"/api/v1/jobs/{ids[0]}/revision-comparison", headers=headers
        )
        fills = asgi_call(bench.app, method="GET", path=f"/api/v1/jobs/{ids[0]}/fills", headers=headers)
        assert compared[0] == fills[0] == 403, headers
        assert compared[2] == fills[2], headers
    # Read-only, like its siblings: a read-only Tailscale session may read it and nothing more.
    methods = {route.path: route.methods for route in bench.app.routes if hasattr(route, "methods")}
    assert methods["/api/v1/jobs/{job_id}/revision-comparison"] == methods["/api/v1/jobs/{job_id}/fills"] == {"GET"}


def test_at_most_eight_revisions_are_checked_and_the_rest_are_listed_unchecked(home: Path, monkeypatch) -> None:
    assert (revision_comparison.MAX_COLUMNS, revision_comparison.MAX_LEFT_OUT) == (8, 32)
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed()
    monkeypatch.setattr(revision_comparison, "MAX_COLUMNS", 3)
    monkeypatch.setattr(revision_comparison, "MAX_LEFT_OUT", 1)
    reads: list[str] = []
    real_read = bench.jobs.equity_for

    def equity_for(job_id):
        reads.append(job_id)
        return real_read(job_id)

    monkeypatch.setattr(bench.jobs, "equity_for", equity_for)

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert [column["job_id"] for column in body["columns"]] == [ids[0], ids[4], ids[3]]
    assert reads == [ids[0], ids[4], ids[3]]
    assert body["left_out"] == [{"revision_id": revisions[2], "job_id": ids[2], "reason": "not_checked"}]
    assert body["unlisted"] == 1


def test_bar_by_bar_checks_count_against_the_same_cap_however_many_runs_match(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(stops=(6, 7, 8, 9, 10, 11))
    monkeypatch.setattr(revision_comparison, "MAX_COLUMNS", 3)
    # The newest other run's bars differ: its bar-by-bar check still counts against the cap.
    trace = bench.jobs._jobs[ids[5]].result["trace"]
    bench.jobs._jobs[ids[5]].result = {**bench.jobs._jobs[ids[5]].result, "trace": trace[1:] + [trace[0]]}
    compared: list[int] = []
    real_same_bars = revision_comparison._same_bars

    def same_bars(trace, anchor):
        compared.append(len(trace))
        return real_same_bars(trace, anchor)

    monkeypatch.setattr(revision_comparison, "_same_bars", same_bars)

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert len(compared) == 2
    assert [column["job_id"] for column in body["columns"]] == [ids[0], ids[4]]
    assert _left_out(body) == {
        revisions[5]: "other_bars",
        revisions[3]: "not_checked",
        revisions[2]: "not_checked",
        revisions[1]: "not_checked",
    }


def test_one_comparison_at_a_time_and_it_reads_equity_in_the_per_bar_turn(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed(stops=(6, 7))
    jobs = bench.jobs
    headers = _read_headers(*bench.auth)
    comparison, equity = f"/api/v1/jobs/{ids[0]}/revision-comparison", f"/api/v1/jobs/{ids[1]}/equity"
    expected = bench.compare(ids[0])[2]
    expected_equity = bench.equity(ids[1])
    release = threading.Event()
    guard = threading.Lock()
    count = {"reads": 0, "reading": 0, "most": 0}
    signal: dict = {}
    real_read = jobs.equity_for

    def read(job_id):
        with guard:
            count["reads"] += 1
            number = count["reads"]
            count["reading"] += 1
            count["most"] = max(count["most"], count["reading"])
        try:
            if number == 1:
                signal["reading"]()
                if not release.wait(60):
                    raise RuntimeError("the comparison was never released")
            return real_read(job_id)
        finally:
            with guard:
                count["reading"] -= 1

    monkeypatch.setattr(jobs, "equity_for", read)
    seen: dict = {}

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        reading = asyncio.Event()
        signal["reading"] = lambda: loop.call_soon_threadsafe(reading.set)
        first = asyncio.ensure_future(_get_now(bench.app, comparison, headers))
        try:
            await asyncio.wait_for(reading.wait(), 30)
            # A second comparison is refused at once, and a per-bar read waits for the comparison's turn.
            seen["second"] = await asyncio.wait_for(_get_now(bench.app, comparison, headers), 30)
            per_bar = asyncio.ensure_future(_get_now(bench.app, equity, headers))
            await asyncio.sleep(0.2)
            seen["per-bar waiting"] = not per_bar.done()
            seen["reads while the comparison holds the turn"] = count["reads"]
        finally:
            release.set()
        seen["first"] = await asyncio.wait_for(first, 30)
        seen["per-bar"] = await asyncio.wait_for(per_bar, 30)
        # The turn is given back once the comparison's worker is done.
        seen["next"] = await asyncio.wait_for(_get_now(bench.app, comparison, headers), 30)

    asyncio.run(scenario())

    status, answer_headers, raw = seen["second"]
    assert (status, answer_headers["cache-control"]) == (429, "no-store")
    assert json.loads(raw) == {
        "schema_version": "1",
        "code": "comparison_busy",
        "message": "Another comparison is still being worked out. Try again when it finishes.",
    }
    assert seen["per-bar waiting"]
    assert seen["reads while the comparison holds the turn"] == 1
    for status, answer_headers, raw in (seen["first"], seen["next"]):
        assert (status, json.loads(raw), answer_headers["cache-control"]) == (200, expected, "no-store")
    status, answer_headers, raw = seen["per-bar"]
    assert (status, json.loads(raw)) == (200, expected_equity)
    assert count["most"] == 1


@pytest.mark.parametrize("value, text", [(1e-07, "0.0000001"), (12.5, "12.5"), (-3.0, "-3.0"), (7, "7")])
def test_receipt_figures_are_served_as_the_exact_digits_the_receipt_states(value, text) -> None:
    assert revision_comparison._decimal_text(value) == text
    assert revision_comparison._decimal_text(float("nan")) is None
    assert revision_comparison._decimal_text(True) is None
