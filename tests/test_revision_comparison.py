"""Saved revisions of one strategy side by side, run on the same conditions (V-09, ADR 0809).

``GET /api/v1/jobs/{job_id}/revision-comparison`` puts the open result and
every other saved revision of its strategy that ran on exactly its
conditions side by side: same market and timeframe, dataset bytes, window,
bar times, costs, starting cash and engine. Each column is checked against
its own saved revision, run record, receipt and costs side-car, and names
its revision by when it was saved and where its pack differs. Any other
revision is left out with a reason. Nothing is ranked, no run is started
and no file is written.

All data here is synthetic. None of it is market data or market performance.
"""

from __future__ import annotations

import asyncio
import copy
import gc
import itertools
import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from krellbot import __version__ as ENGINE_VERSION
from krellbot.api import jobs as jobs_module
from krellbot.api import revision_comparison
from krellbot.application.research import holdout_lock_key
from krellbot.application.strategy import StrategyDraftService
from krellbot.research.holdout_locks import holdout_locks_path, record_holdout_lock
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _submit_job
from tests.test_paper_vs_replay_attribution import _tree
from tests.test_research_run_identity import (
    HOUR_MS,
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
    "saved_at",
    "run_id",
    "receipt_canonical_sha256",
    "total_return_pct",
    "max_drawdown_pct",
    "exposure_pct",
    "trade_count",
    "differences",
    "differences_unlisted",
}
FIGURES = ("total_return_pct", "max_drawdown_pct", "exposure_pct", "trade_count")
# The first five saved revisions. On the six synthetic bars every one of them scores a total return and a
# drawdown of its own, and the third and fourth differ from the first in time in market and trades too, so a
# column that showed another revision's figures, the open result's included, could not pass.
SETTINGS = ({}, {"max_account_pct": 80}, {"stop_pct": 3}, {"sma_len": 3}, {"max_account_pct": 40})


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

    def revision(self, number: int, **changes) -> str:
        """Save revision ``number``: the settings SETTINGS gives it, or a label of its own past them."""
        settings = SETTINGS[number] if number < len(SETTINGS) else {"label": f"Synthetic revision {number}"}
        pack = _pack(sma_len=settings.get("sma_len", 2))
        pack["risk"]["max_account_pct"] = settings.get("max_account_pct", 100)
        pack["risk"]["stop"]["pct"] = settings.get("stop_pct", 10)
        if "label" in settings:
            pack["label"] = settings["label"]
        pack.update(changes)
        return self.service.create(pack)["revision_id"]

    def run(self, revision: str, **options) -> str:
        return _run(self.app, *self.auth, _request(None, self.csv, revision_id=revision, **options))

    def seed(self, count: int = 5) -> tuple[list[str], list[str]]:
        """One run of each of ``count`` new saved revisions: (job ids, revision ids), oldest first."""
        revisions = [self.revision(number) for number in range(count)]
        return [self.run(revision) for revision in revisions], revisions

    def compare(self, job_id: str, app=None) -> tuple[int, dict[str, str], dict | None]:
        headers = _read_headers(*self.auth) if app is None else _read_headers(*_bootstrap_session(app))
        status, hdrs, raw, _cookies = asgi_call(
            app or self.app, method="GET", path=f"/api/v1/jobs/{job_id}/revision-comparison", headers=headers
        )
        return status, {k.lower(): v for k, v in hdrs}, (json.loads(raw) if raw else None)

    def costs(self, job_id: str) -> Path:
        return self.home / "research-costs" / f"{job_id}.json"

    def meta(self, revision: str) -> Path:
        return self.service.revision_path(revision).with_name(f"{revision}.meta.json")


def _left_out(body: dict) -> dict[str, str]:
    return {entry["revision_id"]: entry["reason"] for entry in body["left_out"]}


def _job_ids(body: dict) -> list[str]:
    return [column["job_id"] for column in body["columns"]]


def _refusal(reason: str) -> dict:
    return {
        "schema_version": "1",
        "code": "comparison_unavailable",
        "reason": reason,
        "message": "This result cannot be compared with other saved revisions.",
    }


def _lock(home: Path, timeframe: str) -> None:
    """Lock a holdout over the second and third bar, for the strategy's packs that declare ``timeframe``."""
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


def test_five_saved_revisions_sit_side_by_side_without_a_new_run_or_a_write(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed()
    jobs = bench.jobs
    before, listed = _tree(home), len(jobs.list_jobs())
    copied: list[str] = []

    def deepcopy(value, memo=None):
        copied.append(type(value).__name__)
        return copy.deepcopy(value, memo)

    with monkeypatch.context() as patch:
        # The comparison reads stored results and run records in place: it never asks for or makes a copy of one.
        patch.setattr(jobs, "result_for", lambda *_args: 1 / 0)
        patch.setattr(jobs_module, "copy", SimpleNamespace(deepcopy=deepcopy, copy=copy.copy))
        status, headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert headers["cache-control"] == "no-store"
    assert set(copied) == {"JobV1"}
    assert set(body) == BODY_KEYS
    assert (body["schema_version"], body["job_id"], body["basis"], body["strategy_id"]) == (
        "1",
        ids[0],
        "backtest",
        STRATEGY,
    )
    inputs = jobs.run_for(ids[0])["run"]["inputs"]
    costs = json.loads(bench.costs(ids[0]).read_text(encoding="utf-8"))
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
        "slippage_mult": revision_comparison._decimal_text(inputs["slippage_mult"]),
        "engine_version": ENGINE_VERSION,
        "first_bar_ms": 0,
        "last_bar_ms": 5 * HOUR_MS,
        "bar_count": 6,
        "starting_cash": "10000",
    }
    # The starting cash is the exact text the open result's costs side-car states.
    assert costs["starting_cash"] == "10000"
    # The open result first, then the others in the order they ran, newest first: nothing is ranked.
    assert _job_ids(body) == [ids[0], ids[4], ids[3], ids[2], ids[1]]
    assert [column["revision_id"] for column in body["columns"]] == [revisions[i] for i in (0, 4, 3, 2, 1)]
    for column in body["columns"]:
        assert set(column) == COLUMN_KEYS
        run = jobs.run_for(column["job_id"])["run"]
        metrics = jobs._jobs[column["job_id"]].result["legacy_receipt"]["metrics"]
        assert column["run_id"] == run["run_id"]
        assert column["receipt_canonical_sha256"] == run["receipt_canonical_sha256"]
        for name in ("total_return_pct", "max_drawdown_pct", "exposure_pct"):
            assert column[name] == revision_comparison._decimal_text(metrics[name])
        assert column["trade_count"] == metrics["trade_count"]
        meta = json.loads(bench.meta(column["revision_id"]).read_text(encoding="utf-8"))
        assert column["saved_at"] == meta["created_at"]
    # Every column's figures are its own: each figure of the open result differs from at least one other column.
    columns = body["columns"]
    assert len({tuple(column[name] for name in FIGURES) for column in columns}) == 5
    for name in FIGURES:
        assert any(column[name] != columns[0][name] for column in columns[1:]), name
    # Each column names where its saved revision differs from the open result's, as exact JSON text.
    assert [(column["differences"], column["differences_unlisted"]) for column in columns] == [
        ([], 0),
        ([{"path": "risk.max_account_pct", "value": "40", "this_result": "100"}], 0),
        ([{"path": "indicators.sma.len", "value": "3", "this_result": "2"}], 0),
        ([{"path": "risk.stop.pct", "value": "3", "this_result": "10"}], 0),
        ([{"path": "risk.max_account_pct", "value": "80", "this_result": "100"}], 0),
    ]
    assert (body["left_out"], body["unlisted"]) == ([], 0)
    text = json.dumps(body)
    assert "buy_and_hold" not in text and str(home) not in text
    assert _tree(home) == before
    assert len(jobs.list_jobs()) == listed
    # A restarted workstation answers the same: run records name the revision they ran.
    restarted = _build_app(home)
    assert bench.compare(ids[0], app=restarted)[2] == body
    assert _tree(home) == before


OTHER_CSV = "other"


@pytest.mark.parametrize(
    "reason, options, edit",
    [
        pytest.param("other_market", None, {"venue": "coinbase"}, id="venue"),
        pytest.param("other_market", None, {"pair": "BTCUSD"}, id="pair"),
        pytest.param("other_market", None, {"tf": "4h"}, id="timeframe"),
        pytest.param("other_dataset", {"dataset_csv": OTHER_CSV}, None, id="dataset"),
        pytest.param("other_window", {"from_ms": HOUR_MS}, None, id="from_ms"),
        pytest.param("other_window", {"to_ms": 4 * HOUR_MS}, None, id="to_ms"),
        pytest.param("other_window", None, {"holdout_from_ms": 10 * HOUR_MS}, id="holdout_from_ms"),
        pytest.param("other_window", None, {"holdout_to_ms": 12 * HOUR_MS}, id="holdout_to_ms"),
        pytest.param("other_costs", {"fee_bps": 30}, None, id="fee_bps"),
        pytest.param("other_costs", {"slippage_bps": 40}, None, id="slippage_bps"),
        pytest.param("other_costs", {"slippage_mult": 2.0}, None, id="slippage_mult"),
        pytest.param("other_engine", None, {"engine_version": "0.0.1"}, id="engine"),
        pytest.param("other_starting_cash", {"starting_cash": 50000}, None, id="starting_cash"),
        pytest.param("other_bars", None, "trace", id="bars"),
    ],
)
def test_a_revision_run_on_any_other_condition_is_left_out_with_that_reason(
    home: Path, monkeypatch, reason: str, options: dict | None, edit
) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed(1)
    revision = bench.revision(5)
    if options is not None:
        if options.get("dataset_csv") == OTHER_CSV:
            options = {"dataset_csv": str(_write_csv(home / "other-inputs", "candles.csv", volume="200"))}
        job = bench.jobs._jobs[bench.run(revision, **options)]
    else:
        # A run record that names another input than its run used, or a trace with other bars.
        job = bench.jobs._jobs[bench.run(revision)]
        if edit == "trace":
            job.result = {**job.result, "trace": job.result["trace"][:-1]}
        else:
            job.run["inputs"].update(edit)

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0]]
    assert body["left_out"] == [{"revision_id": revision, "job_id": job.id, "reason": reason}]


def test_starting_cash_written_with_other_trailing_zeros_is_the_same_cash(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed(1)
    tenths = bench.run(bench.revision(1), starting_cash="10000.0")
    cents = bench.run(bench.revision(2), starting_cash="10000.00")
    written = [
        json.loads(bench.costs(job_id).read_text(encoding="utf-8"))["starting_cash"] for job_id in (tenths, cents)
    ]
    assert written == ["10000.0", "10000.00"]

    for opened, columns, text in (
        (ids[0], [ids[0], cents, tenths], "10000"),
        (cents, [cents, tenths, ids[0]], "10000.00"),
    ):
        status, _headers, body = bench.compare(opened)

        assert status == 200, body
        assert _job_ids(body) == columns
        # The condition is stated as the open result's own costs record writes it.
        assert body["conditions"]["starting_cash"] == text


def test_a_revision_run_more_than_once_gets_one_column_from_its_newest_matching_run(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(3)
    again = bench.run(revisions[1])
    # The newest runs of these revisions used other cash or other costs: their older matching runs still stand.
    bench.run(revisions[1], starting_cash=50000)
    bench.run(revisions[2], fee_bps=30)
    # The open result's own revision, run again, adds no column of its own.
    bench.run(revisions[0])

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0], again, ids[2]]
    assert body["left_out"] == []


def test_a_revision_whose_newest_run_fails_a_check_is_shown_from_an_older_run_that_passes(
    home: Path, monkeypatch
) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(2)
    newest = bench.run(revisions[1])
    # Its newest run on these conditions kept no costs record; the run before it did.
    bench.costs(newest).unlink()

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0], ids[1]]
    assert body["left_out"] == []

    # With no run of it that passes, the reason its newest run gives stands.
    bench.costs(ids[1]).write_bytes(b"{}")
    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0]]
    assert body["left_out"] == [{"revision_id": revisions[1], "job_id": newest, "reason": "costs_unavailable"}]

    # Unless the checks run out before that older run: it might have passed, so the revision is not checked.
    monkeypatch.setattr(revision_comparison, "MAX_COLUMNS", 2)
    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert body["left_out"] == [{"revision_id": revisions[1], "job_id": ids[1], "reason": "not_checked"}]


def test_a_revision_a_holdout_covers_is_listed_at_once_and_spends_one_check(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed()
    # Every run of a revision on these conditions meets the same lock over the same bars: one check finds it.
    four_hour = bench.revision(5, timeframe="4h")
    covered = [bench.run(four_hour, timeframe="1h") for _ in range(4)]
    _lock(home, "4h")

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0], ids[4], ids[3], ids[2], ids[1]]
    assert body["left_out"] == [{"revision_id": four_hour, "job_id": covered[-1], "reason": "holdout_overlap"}]

    # When the checks run out, its reason is still the holdout, never "not checked".
    monkeypatch.setattr(revision_comparison, "MAX_COLUMNS", 4)
    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0], ids[4], ids[3]]
    assert body["left_out"] == [
        {"revision_id": four_hour, "job_id": covered[-1], "reason": "holdout_overlap"},
        {"revision_id": revisions[2], "job_id": ids[2], "reason": "not_checked"},
        {"revision_id": revisions[1], "job_id": ids[1], "reason": "not_checked"},
    ]


def test_a_revision_whose_saved_file_is_gone_is_listed_at_once_and_spends_one_check(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed()
    gone = bench.revision(5)
    runs = [bench.run(gone) for _ in range(7)]
    bench.service.revision_path(gone).unlink()

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0], ids[4], ids[3], ids[2], ids[1]]
    assert body["left_out"] == [{"revision_id": gone, "job_id": runs[-1], "reason": "revision_unverified"}]

    # A newer run that fails a check of its own does not hide why no run of the revision can pass.
    bench.jobs._jobs[runs[-1]].result["legacy_receipt"]["metrics"]["trade_count"] = 999
    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0], ids[4], ids[3], ids[2], ids[1]]
    assert body["left_out"] == [{"revision_id": gone, "job_id": runs[-2], "reason": "revision_unverified"}]


def test_runs_naming_a_saved_revision_of_another_strategy_spend_one_check(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed()
    elsewhere = bench.revision(6, id="another-strategy")
    extra = bench.revision(5)
    runs = [bench.run(extra) for _ in range(7)]
    # Every run listed names the open result's strategy, so none of them can be a run of another strategy's pack.
    for job_id in runs:
        bench.jobs._jobs[job_id].run["request"]["revision_id"] = elsewhere

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0], ids[4], ids[3], ids[2], ids[1]]
    assert body["left_out"] == [{"revision_id": elsewhere, "job_id": runs[-1], "reason": "revision_unverified"}]


def test_a_receipt_sealed_again_with_a_negative_trade_count_is_left_out(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(2)
    job = bench.jobs._jobs[ids[1]]
    receipt = job.result["legacy_receipt"]
    receipt["metrics"]["trade_count"] = -1
    # Its run record and costs record name the new digest: only the count itself is wrong.
    digest = jobs_module.receipt_canonical_sha256(receipt)
    job.run["receipt_canonical_sha256"] = digest
    costs = json.loads(bench.costs(ids[1]).read_text(encoding="utf-8"))
    bench.costs(ids[1]).write_text(json.dumps({**costs, "receipt_canonical_sha256": digest}), encoding="utf-8")

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0]]
    assert body["left_out"] == [{"revision_id": revisions[1], "job_id": ids[1], "reason": "run_unverified"}]


def test_left_out_revisions_are_listed_by_their_newest_run_newest_first(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed(1)
    window, costs, locked, cash = (
        bench.revision(1),
        bench.revision(2),
        bench.revision(3, timeframe="4h"),
        bench.revision(4),
    )
    bench.run(window, to_ms=4 * HOUR_MS)
    other_costs = bench.run(costs, fee_bps=30)
    # The newest run of a revision gives its reason, not an older run on other conditions still.
    newest = bench.run(window, fee_bps=30)
    covered = bench.run(locked, timeframe="1h")
    other_cash = bench.run(cash, starting_cash=50000)
    real_costs = bench.jobs.costs_side_car

    def costs_side_car(job_id):
        # Taken after this run's own lock check: only the last read of the locks hides it.
        if job_id == covered:
            _lock(home, "4h")
        return real_costs(job_id)

    monkeypatch.setattr(bench.jobs, "costs_side_car", costs_side_car)

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0]]
    assert body["left_out"] == [
        {"revision_id": cash, "job_id": other_cash, "reason": "other_starting_cash"},
        {"revision_id": locked, "job_id": covered, "reason": "holdout_overlap"},
        {"revision_id": window, "job_id": newest, "reason": "other_costs"},
        {"revision_id": costs, "job_id": other_costs, "reason": "other_costs"},
    ]


def test_a_run_whose_record_names_another_revision_is_never_shown_as_that_revision(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(3)
    jobs = bench.jobs
    record = jobs._jobs[ids[2]].run
    figure = revision_comparison._decimal_text(
        jobs._jobs[ids[2]].result["legacy_receipt"]["metrics"]["total_return_pct"]
    )
    never_run = bench.revision(5)
    # The run id does not cover the request: only the pack the run scored ties it to the revision its record names.
    record["request"]["revision_id"] = never_run

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0], ids[1]]
    assert body["left_out"] == [{"revision_id": never_run, "job_id": ids[2], "reason": "revision_unverified"}]
    assert record["run_id"] not in json.dumps(body)
    assert figure not in [column["total_return_pct"] for column in body["columns"]]

    # Named as a revision with a run of its own, that revision is shown from its own run.
    record["request"]["revision_id"] = revisions[1]
    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0], ids[1]]
    assert body["left_out"] == []
    assert record["run_id"] not in json.dumps(body)
    assert figure not in [column["total_return_pct"] for column in body["columns"]]


def test_a_revision_whose_stored_files_no_longer_check_out_is_left_out(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(9)
    jobs = bench.jobs
    # An altered receipt, and a run record that no longer hashes to its run id.
    jobs._jobs[ids[1]].result["legacy_receipt"]["metrics"]["trade_count"] = 999
    jobs._jobs[ids[2]].run["run_id"] = "0" * 64
    # Saved revision bytes changed since the run.
    revision_file = bench.service.revision_path(revisions[3])
    revision_file.write_bytes(revision_file.read_bytes() + b" ")
    # A costs side-car that names another receipt, and one that states no usable starting cash.
    named = json.loads(bench.costs(ids[4]).read_text(encoding="utf-8"))
    bench.costs(ids[4]).write_text(json.dumps({**named, "receipt_canonical_sha256": "1" * 64}), encoding="utf-8")
    zero = json.loads(bench.costs(ids[5]).read_text(encoding="utf-8"))
    bench.costs(ids[5]).write_text(json.dumps({**zero, "starting_cash": "0"}), encoding="utf-8")
    # A run that kept no costs side-car, as runs made before they were kept, and a damaged one.
    bench.costs(ids[6]).unlink()
    bench.costs(ids[7]).write_bytes(b'{"starting_cash": "10000"')
    # A succeeded job whose stored result holds no receipt.
    jobs._jobs[ids[8]].result = {**jobs._jobs[ids[8]].result, "legacy_receipt": None}

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0]]
    assert _left_out(body) == {
        revisions[8]: "run_unverified",
        revisions[7]: "costs_unavailable",
        revisions[6]: "costs_unavailable",
        revisions[5]: "costs_unverified",
        revisions[4]: "costs_unverified",
        revisions[3]: "revision_unverified",
        revisions[2]: "run_unverified",
        revisions[1]: "run_unverified",
    }
    assert "999" not in json.dumps(body)


def test_a_revision_whose_meta_is_damaged_keeps_its_column_without_a_saved_time(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(2)
    bench.meta(revisions[1]).write_text("{not json", encoding="utf-8")

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert [column["saved_at"] for column in body["columns"]][1:] == [None]
    assert body["columns"][0]["saved_at"] is not None


def test_a_saved_time_in_any_other_form_than_the_store_writes_is_not_shown(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(2)
    meta_file = bench.meta(revisions[1])
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    # Nothing seals the meta, and the screen reads a saved time only in the form the store writes.
    for created_at in (
        "2026-12-01 00:00:05",
        "2026-12-01T00:00:05+00:00",
        "2026-12-01T00:00:05.5Z",
        "2026-12-01T00:00:05Z and more",
        1764547205,
    ):
        meta_file.write_text(json.dumps({**meta, "created_at": created_at}), encoding="utf-8")

        status, _headers, body = bench.compare(ids[0])

        assert status == 200, body
        assert [column["saved_at"] for column in body["columns"]][1:] == [None], created_at
    meta_file.write_text(json.dumps(meta), encoding="utf-8")
    assert bench.compare(ids[0])[2]["columns"][1]["saved_at"] == meta["created_at"]


def test_a_pack_value_that_cannot_be_served_as_text_is_listed_by_its_path_alone(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed(1)
    # A saved label can hold a lone surrogate (a "\ud800" escape), which no UTF-8 answer can carry.
    other = bench.run(bench.revision(5, label="Lone \ud800 label"))

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0], other]
    assert (body["columns"][1]["differences"], body["columns"][1]["differences_unlisted"]) == ([{"path": "label"}], 0)


def test_files_deleted_while_the_comparison_reads_leave_only_their_revisions_out(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(4)
    real_costs = bench.jobs.costs_side_car
    real_saved = StrategyDraftService.saved_revision

    def costs_side_car(job_id):
        if job_id == ids[1]:
            bench.costs(job_id).unlink()
        return real_costs(job_id)

    def saved_revision(service, revision_id):
        if revision_id == revisions[2]:
            service.revision_path(revision_id).unlink()
        return real_saved(service, revision_id)

    monkeypatch.setattr(bench.jobs, "costs_side_car", costs_side_car)
    monkeypatch.setattr(StrategyDraftService, "saved_revision", saved_revision)

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0], ids[3]]
    assert _left_out(body) == {revisions[2]: "revision_unverified", revisions[1]: "costs_unavailable"}


def test_runs_still_going_are_compared_only_once_they_finish(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed(2)
    late = bench.revision(2)
    entered, release = _block_runs_for(monkeypatch, bench.service.revision_path(late))
    try:
        status, job = _submit_job(bench.app, *bench.auth, _request(None, bench.csv, revision_id=late))
        assert status == 200, job
        assert entered.wait(10)
        _wait_state(bench.app, *bench.auth, job["id"], "running")
        running = bench.compare(ids[0])[2]
        assert _job_ids(running) == [ids[0], ids[1]]
        assert running["left_out"] == [{"revision_id": late, "job_id": job["id"], "reason": "not_finished"}]
        assert bench.compare(job["id"])[:3:2] == (409, _refusal("not_finished"))
    finally:
        release.set()
    assert _wait_terminal(bench.app, *bench.auth, job["id"])["state"] == "succeeded"
    finished = bench.compare(ids[0])[2]
    assert _job_ids(finished) == [ids[0], job["id"], ids[1]]


def test_a_run_still_going_for_another_strategy_is_never_listed(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed(2)
    other = bench.revision(5, id="synthetic-other-strategy")
    entered, release = _block_runs_for(monkeypatch, bench.service.revision_path(other))
    try:
        status, job = _submit_job(bench.app, *bench.auth, _request(None, bench.csv, revision_id=other))
        assert status == 200, job
        assert entered.wait(10)
        _wait_state(bench.app, *bench.auth, job["id"], "running")
        status, _headers, running = bench.compare(ids[0])
    finally:
        release.set()

    assert status == 200, running
    assert (_job_ids(running), running["left_out"]) == ([ids[0], ids[1]], [])
    assert _wait_terminal(bench.app, *bench.auth, job["id"])["state"] == "succeeded"
    assert bench.compare(ids[0])[2] == running


def test_a_later_holdout_lock_or_a_confirmation_run_keeps_every_figure_of_its_run_out(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed(3)
    jobs = bench.jobs
    # A revision of the same strategy that declares another timeframe meets the lock of that timeframe.
    four_hour = bench.revision(3, timeframe="4h")
    covered = bench.run(four_hour, timeframe="1h")
    confirmed = bench.run(bench.revision(4))
    jobs._jobs[confirmed].run["request"]["confirmation"] = True

    def compared(job_id: str):
        before = _tree(home)
        answer = bench.compare(job_id)
        assert _tree(home) == before
        return answer

    _lock(home, "4h")
    status, _headers, body = compared(ids[0])
    assert status == 200, body
    assert _job_ids(body) == [ids[0], ids[2], ids[1]]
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
    _lock(home, "1h")
    assert compared(ids[0])[:3:2] == (409, _refusal("holdout_overlap"))
    holdout_locks_path(home).write_text("{not json", encoding="utf-8")
    status, headers, body = compared(ids[0])
    assert (status, body, headers["cache-control"]) == (409, _refusal("holdout_locks_unreadable"), "no-store")


def test_a_holdout_lock_taken_while_the_columns_are_read_hides_what_it_covers(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed(2)
    four_hour = bench.revision(2, timeframe="4h")
    covered = bench.run(four_hour, timeframe="1h")
    real_costs = bench.jobs.costs_side_car
    takes: dict[str, str] = {}

    def costs_side_car(job_id):
        # Read after its run's own lock check: a lock taken now is one only the last read of the locks sees.
        if job_id in takes:
            _lock(home, takes.pop(job_id))
        return real_costs(job_id)

    monkeypatch.setattr(bench.jobs, "costs_side_car", costs_side_car)

    takes[covered] = "4h"
    status, _headers, body = bench.compare(ids[0])
    assert status == 200, body
    assert _job_ids(body) == [ids[0], ids[1]]
    assert _left_out(body) == {four_hour: "holdout_overlap"}
    assert bench.jobs.run_for(covered)["run"]["run_id"] not in json.dumps(body)

    # A lock taken over the open result's bars while the comparison reads refuses the whole comparison.
    takes[ids[0]] = "1h"
    assert bench.compare(ids[0])[:3:2] == (409, _refusal("holdout_overlap"))


def test_a_result_that_cannot_be_compared_is_refused_with_its_reason(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(6)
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
    bench.costs(ids[3]).unlink()
    bench.costs(ids[4]).write_bytes(b"{}")
    jobs._jobs[ids[5]].run["request"]["confirmation"] = True

    for job_id, reason in (
        (by_path, "not_a_saved_revision"),
        (failed, "not_succeeded"),
        (ids[1], "run_unverified"),
        (ids[2], "revision_unverified"),
        (ids[3], "costs_unavailable"),
        (ids[4], "costs_unverified"),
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
    ids, _revisions = bench.seed(1)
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


def test_runs_made_in_the_same_second_keep_one_order_by_job_id_after_a_restart(home: Path, monkeypatch) -> None:
    bench = _Bench(home)
    monkeypatch.setattr(jobs_module, "_now_iso", lambda: "2026-12-01T00:00:00Z")
    ids, _revisions = bench.seed(4)

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0], *sorted(ids[1:])]
    assert bench.compare(ids[0], app=_build_app(home))[2] == body


def test_at_most_eight_revisions_are_checked_and_the_rest_are_listed_unchecked(home: Path, monkeypatch) -> None:
    assert (revision_comparison.MAX_COLUMNS, revision_comparison.MAX_LEFT_OUT) == (8, 32)
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed()
    monkeypatch.setattr(revision_comparison, "MAX_COLUMNS", 3)
    monkeypatch.setattr(revision_comparison, "MAX_LEFT_OUT", 1)
    reads: list[str] = []
    real_read = bench.jobs.costs_side_car

    def costs_side_car(job_id):
        reads.append(job_id)
        return real_read(job_id)

    monkeypatch.setattr(bench.jobs, "costs_side_car", costs_side_car)

    status, _headers, body = bench.compare(ids[0])

    assert status == 200, body
    assert _job_ids(body) == [ids[0], ids[4], ids[3]]
    assert reads == [ids[0], ids[4], ids[3]]
    assert body["left_out"] == [{"revision_id": revisions[2], "job_id": ids[2], "reason": "not_checked"}]
    assert body["unlisted"] == 1


def test_bar_by_bar_checks_count_against_the_same_cap_however_many_runs_match(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, revisions = bench.seed(6)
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
    assert _job_ids(body) == [ids[0], ids[4]]
    assert _left_out(body) == {
        revisions[5]: "other_bars",
        revisions[3]: "not_checked",
        revisions[2]: "not_checked",
        revisions[1]: "not_checked",
    }


def _blocked_comparisons(monkeypatch, failures: dict[int, str]):
    """Replace the comparison with one whose first call waits for ``release``; a numbered call in ``failures`` raises.

    Returns (calls, release, signal): ``signal["comparing"]`` is called from the worker as the first call starts.
    """
    calls = {"count": 0}
    release = threading.Event()
    signal: dict = {}
    real_compare = revision_comparison.compare

    def compare(home_dir, jobs, job_id):
        calls["count"] += 1
        number = calls["count"]
        if number == 1:
            signal["comparing"]()
            if not release.wait(60):
                raise RuntimeError("the first comparison was never released")
        if number in failures:
            raise RuntimeError(failures[number])
        return real_compare(home_dir, jobs, job_id)

    monkeypatch.setattr(revision_comparison, "compare", compare)
    return calls, release, signal


def test_one_comparison_runs_at_a_time_and_a_per_bar_read_never_waits_for_it(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed(2)
    headers = _read_headers(*bench.auth)
    comparison, equity = f"/api/v1/jobs/{ids[0]}/revision-comparison", f"/api/v1/jobs/{ids[1]}/equity"
    expected = bench.compare(ids[0])[2]
    expected_equity = asgi_call(bench.app, method="GET", path=equity, headers=headers)[2]
    calls, release, signal = _blocked_comparisons(monkeypatch, {})
    seen: dict = {}

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        comparing = asyncio.Event()
        signal["comparing"] = lambda: loop.call_soon_threadsafe(comparing.set)
        first = asyncio.ensure_future(_get_now(bench.app, comparison, headers))
        try:
            await asyncio.wait_for(comparing.wait(), 30)
            # A second comparison is refused at once; a per-bar read is answered while the comparison runs.
            seen["second"] = await asyncio.wait_for(_get_now(bench.app, comparison, headers), 30)
            seen["per-bar"] = await asyncio.wait_for(_get_now(bench.app, equity, headers), 30)
            seen["first still comparing"] = not first.done()
        finally:
            release.set()
        seen["first"] = await asyncio.wait_for(first, 30)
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
    assert seen["first still comparing"]
    assert seen["per-bar"][0] == 200 and seen["per-bar"][2] == expected_equity
    for status, answer_headers, raw in (seen["first"], seen["next"]):
        assert (status, json.loads(raw), answer_headers["cache-control"]) == (200, expected, "no-store")
    # The refused request compared nothing.
    assert calls["count"] == 2


def test_a_comparison_cancelled_while_it_runs_keeps_its_turn_until_its_worker_ends(home: Path, monkeypatch) -> None:
    bench = _Bench(home, monkeypatch)
    ids, _revisions = bench.seed(2)
    path, headers = f"/api/v1/jobs/{ids[0]}/revision-comparison", _read_headers(*bench.auth)
    expected = bench.compare(ids[0])[2]
    calls, release, signal = _blocked_comparisons(
        monkeypatch, {1: "the comparison of a cancelled request failed", 2: "the comparison failed"}
    )
    seen: dict = {}

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda _loop, context: seen.setdefault("unhandled", []).append(context["message"]))
        comparing = asyncio.Event()
        signal["comparing"] = lambda: loop.call_soon_threadsafe(comparing.set)
        first = asyncio.ensure_future(_get_now(bench.app, path, headers))
        try:
            await asyncio.wait_for(comparing.wait(), 30)
            # The request is cancelled while its worker compares: its turn lasts until that worker is done.
            first.cancel()
            await asyncio.wait([first], timeout=30)
            seen["while its worker runs"] = await asyncio.wait_for(_get_now(bench.app, path, headers), 30)
        finally:
            release.set()
        seen["first cancelled"] = first.cancelled()
        # No comparison ever waits for the turn: ask until the cancelled request's worker has given it back.
        for _attempt in range(3000):
            try:
                answer = await asyncio.wait_for(_get_now(bench.app, path, headers), 30)
            except RuntimeError as failed:
                # A comparison that raises ends its turn too: the server error reaches the app's caller.
                seen["failed"] = str(failed)
                break
            assert answer[0] == 429, answer
            await asyncio.sleep(0.01)
        seen["next"] = await asyncio.wait_for(_get_now(bench.app, path, headers), 30)
        # The cancelled request's failed comparison was seen, so nothing reports it unretrieved.
        gc.collect()
        await asyncio.sleep(0)

    asyncio.run(scenario())

    assert seen["first cancelled"]
    assert "unhandled" not in seen, seen.get("unhandled")
    assert seen["while its worker runs"][0] == 429
    assert seen["failed"] == "the comparison failed"
    status, answer_headers, raw = seen["next"]
    assert (status, json.loads(raw), answer_headers["cache-control"]) == (200, expected, "no-store")
    # Three comparisons for every request that took the turn; the refused ones compared nothing.
    assert calls["count"] == 3


def test_a_column_lists_where_its_pack_differs_field_by_field_within_bounds() -> None:
    differences = revision_comparison._differences
    this_result = {
        "entry": ["close", "crosses_above", "sma"],
        "label": "Synthetic",
        "risk": {"max_account_pct": 100, "stop": {"pct": 10}},
    }
    other = {
        "entry": ["close", "crosses_below", "sma", "volume"],
        "extra": None,
        "label": "S" * 70,
        "risk": {"max_account_pct": 100.0, "stop": {"pct": 7}},
    }
    # In path order: a value each side has, a list item and a field only one side has (None where absent).
    assert differences(this_result, other) == (
        [
            {"path": "entry[1]", "value": '"crosses_below"', "this_result": '"crosses_above"'},
            {"path": "entry[3]", "value": '"volume"', "this_result": None},
            {"path": "extra", "value": "null", "this_result": None},
        ],
        # label, risk.max_account_pct (100.0 is not 100) and risk.stop.pct are counted, not listed.
        3,
    )
    # A value too long to show is listed by its path alone; a path too long to show is only counted.
    long_key = "k" * (revision_comparison.MAX_PATH_CHARS + 1)
    assert differences(
        {"a": 1, long_key: 1, "c": "x", "d": [1]}, {"a": 2, long_key: 2, "c": "y" * 70, "d": {"k": 1}}
    ) == (
        [
            {"path": "a", "value": "2", "this_result": "1"},
            {"path": "c"},
            {"path": "d", "value": '{"k":1}', "this_result": "[1]"},
        ],
        1,
    )
    # So is a path no UTF-8 answer can carry, and a value that cannot be served lists its path alone.
    assert differences({"\ud800": 1, "b": "é"}, {"\ud800": 2, "b": "\udfff"}) == ([{"path": "b"}], 1)
    # Any depth is walked, without recursion; a value too deep to write out is listed by its path alone.
    deep: dict = {}
    level = deep
    for _ in range(5000):
        level["k"] = {}
        level = level["k"]
    assert differences(deep, {}) == ([{"path": "k"}], 0)
    assert differences(this_result, dict(this_result)) == ([], 0)


@pytest.mark.parametrize("value, text", [(1e-07, "0.0000001"), (12.5, "12.5"), (-3.0, "-3.0"), (7, "7")])
def test_receipt_figures_are_served_as_the_exact_digits_the_receipt_states(value, text) -> None:
    assert revision_comparison._decimal_text(value) == text
    assert revision_comparison._decimal_text(float("nan")) is None
    assert revision_comparison._decimal_text(True) is None
