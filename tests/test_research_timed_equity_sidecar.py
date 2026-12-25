"""Exact per-bar backtest marks beside the receipt (ADR 0814).

A finished research.backtest job keeps each bar's engine equity mark and its
buy-and-hold reference mark, as exact decimal text, in
``<home>/research-equity/<job_id>.json``, bound to the job, its run id and
its receipt. ``GET /api/v1/jobs/{job_id}/equity`` serves them with each bar's
drawdown and the UTC monthly returns, behind the same gates as the other job
reads. The 13-key receipt, the stored ``{legacy_receipt, trace}`` result, the
run record and every hash are the same with or without the file.

All data here is synthetic. None of it is market data or market performance.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Context, Decimal, localcontext
from pathlib import Path

import pytest

from krellbot.application.research import ResearchRequest, ResearchService
from krellbot.backtest.engine import Backtester
from krellbot.backtest.metrics import buy_and_hold_curve
from tests.test_ns06_api import TEST_PORT
from tests.test_research_trace_fills import (
    _bootstrap_session,
    _build_app,
    _candles,
    _get,
    _pack,
    _read_headers,
    _submit_job,
    _wait_terminal,
    _write_inputs,
)

HOUR = 3_600_000
CASH = Decimal(10000)
COSTS = {"fee_bps": 10, "slippage_bps": 20, "slippage_mult": 1.5}
NOT_FOUND = {"code": "not_found", "message": "job not found"}
UNAVAILABLE = {"code": "equity_unavailable", "message": "This run has no recorded per-bar equity."}
UNREADABLE = {
    "code": "equity_unreadable",
    "message": "This run's per-bar equity cannot be read or does not match this run.",
}
# The receipt's own arithmetic: the 28-digit default context.
RECEIPT_CONTEXT = Context(prec=28, rounding=ROUND_HALF_EVEN)


def _ms(text: str) -> int:
    """Milliseconds since the epoch for a UTC time written ``YYYY-MM-DD HH:MM``."""
    return int(datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp()) * 1000


def _hours(first: str, count: int) -> list[int]:
    start = _ms(first)
    return [start + n * HOUR for n in range(count)]


def _bars(times: list[int]) -> list[tuple]:
    """Synthetic candles that rise and fall, so the sma2 rules trade and the account draws down."""
    rows = []
    previous = None
    for n, ts in enumerate(times):
        swing = n % 18 if (n // 18) % 2 == 0 else 18 - n % 18
        close = Decimal(100) + Decimal(swing) + Decimal((n * 7) % 5) / 10
        opened = close if previous is None else previous
        high = max(opened, close) + Decimal("0.5")
        low = min(opened, close) - Decimal("0.5")
        rows.append((ts, str(opened), str(high), str(low), str(close)))
        previous = close
    return rows


def _inputs(directory: Path, bars) -> tuple[Path, Path]:
    directory.mkdir(parents=True)
    return _write_inputs(directory, bars)


def _run(app, auth: tuple[str, str], inputs: tuple[Path, Path], **payload) -> str:
    pack_path, csv_path = inputs
    request = {"pack_path": str(pack_path), "dataset_csv": str(csv_path), "venue": "kraken", "pair": "SUIUSD"}
    status, job = _submit_job(app, *auth, {**request, **COSTS, **payload})
    assert status == 200, job
    snap = _wait_terminal(app, *auth, job["id"])
    assert snap["state"] == "succeeded", snap
    return job["id"]


def _started(home: Path, bars, **payload):
    """An app over ``home`` with one finished backtest of ``bars``: (app, session, job id)."""
    app = _build_app(home)
    auth = _bootstrap_session(app)
    job = _run(app, auth, _inputs(home / "inputs", bars), **payload)
    return app, auth[1], job


def _equity(app, session: str, job: str):
    status, _headers, body = _get(app, f"/api/v1/jobs/{job}/equity", _read_headers(session))
    return status, body


def _side_car(home: Path, job: str) -> Path:
    return home / "research-equity" / f"{job}.json"


def _seal(path: Path, data: bytes) -> None:
    """Write ``data`` as a side-car body under a matching digest, as the writer would."""
    path.write_bytes(b'{"sha256":"' + hashlib.sha256(data).hexdigest().encode() + b'","body":' + data + b"}")


def _rewrite(path: Path, edit) -> None:
    """Change the side-car's body with ``edit`` and seal it again, so only its contents are wrong."""
    body = json.loads(path.read_bytes())["body"]
    edit(body)
    _seal(path, json.dumps(body, separators=(",", ":")).encode())


def test_marks_are_the_engine_marks_and_reproduce_the_receipt(home: Path) -> None:
    bars = _bars(_hours("2023-12-20 00:00", 1100))
    app, session, job = _started(home, bars)
    jobs = app.state.krellbot.jobs
    stored = jobs.result_for(job)
    run = jobs.run_for(job)["run"]

    status, headers, body = _get(app, f"/api/v1/jobs/{job}/equity", _read_headers(session))
    assert status == 200, body
    assert headers["cache-control"] == "no-store"
    assert set(body) == {
        "schema_version",
        "job_id",
        "basis",
        "run_id",
        "receipt_canonical_sha256",
        "series_sha256",
        "rows",
        "months",
    }
    assert (body["schema_version"], body["job_id"], body["basis"]) == ("1", job, "backtest")
    assert body["run_id"] == run["run_id"]
    assert body["receipt_canonical_sha256"] == run["receipt_canonical_sha256"]
    rows = body["rows"]
    assert [row[0] for row in rows] == [bar["bar_ts"] for bar in stored["trace"]] == [bar[0] for bar in bars]

    # Exactly the engine's marks: the ledger's equity and the receipt's buy-and-hold reference.
    records = Backtester(_pack(), _candles(bars), starting_cash=CASH, **COSTS).run()
    held = buy_and_hold_curve(records, CASH, COSTS["fee_bps"], COSTS["slippage_bps"], COSTS["slippage_mult"])
    expected = [(r.ts_ms, r.equity, mark) for r, (_ts, mark) in zip(records, held, strict=True)]
    assert [(ts, Decimal(equity), Decimal(mark)) for ts, equity, mark, _dd in rows] == expected
    # Nothing fills before the second bar's open, so both lines start at the starting cash.
    assert Decimal(rows[0][1]) == CASH == Decimal(rows[0][2])

    metrics = stored["legacy_receipt"]["metrics"]
    # The last marks value an open position at its close with no exit fee, as the receipt does.
    assert float((Decimal(rows[-1][1]) / CASH - 1) * 100) == metrics["total_return_pct"]
    assert float((Decimal(rows[-1][2]) / CASH - 1) * 100) == metrics["buy_and_hold"]["total_return_pct"]
    # Each drawdown is (running peak - mark) / peak * 100; the deepest is the receipt's.
    drawdowns = [Decimal(row[3]) for row in rows]
    assert drawdowns[0] == 0 and metrics["max_drawdown_pct"] > 0
    assert float(max(drawdowns)) == metrics["max_drawdown_pct"]

    # UTC months by bar open time. The first starts from the first mark, each later one
    # from the previous month's last mark, so the months compound to the receipt's per_year.
    months = body["months"]
    assert [month["month"] for month in months] == ["2023-12", "2024-01", "2024-02"]
    assert [(month["partial"], month["gap"]) for month in months] == [(True, False), (False, False), (True, False)]
    marks = {ts: Decimal(equity) for ts, equity, _mark, _dd in rows}
    with localcontext(RECEIPT_CONTEXT):
        january = (marks[_ms("2024-01-31 23:00")] / marks[_ms("2023-12-31 23:00")] - 1) * 100
    assert Decimal(months[1]["return_pct"]) == january
    by_year: dict[str, list[Decimal]] = {}
    for month in months:
        by_year.setdefault(month["month"][:4], []).append(Decimal(month["return_pct"]))
    assert set(by_year) == set(metrics["per_year"])
    for year, returns in by_year.items():
        growth = math.prod(1 + value / 100 for value in returns)
        assert math.isclose(float((growth - 1) * 100), metrics["per_year"][year], rel_tol=1e-12, abs_tol=1e-12)


def test_series_survives_a_restart_and_a_home_backup_restore(home: Path, tmp_path_factory, fresh_keyring) -> None:
    from krellbot.storage import home_backup

    app, session, job = _started(home, _bars(_hours("2024-01-30 00:00", 120)))
    status, before = _equity(app, session, job)
    assert status == 200, before

    restarted = _build_app(home)
    _csrf, again = _bootstrap_session(restarted)
    assert _equity(restarted, again, job) == (200, before)

    # A home backup keeps the series with its job, like the other research side-cars.
    archive = tmp_path_factory.mktemp("archive") / "home.tar.gz"
    manifest = home_backup.create(home, archive, now=1_700_000_000)
    assert f"research-equity/{job}.json" in {entry["path"] for entry in manifest["files"]}
    restored_home = tmp_path_factory.mktemp("restore") / "home"
    home_backup.restore(archive, restored_home)
    restored = _build_app(restored_home)
    _csrf, other = _bootstrap_session(restored)
    assert _equity(restored, other, job) == (200, before)


def test_receipt_result_and_run_record_are_the_same_when_the_series_cannot_be_written(home: Path) -> None:
    inputs = _inputs(home / "inputs", _bars(_hours("2024-01-30 00:00", 120)))
    seen = {}
    for name in ("kept", "blocked"):
        own = home / name
        own.mkdir()
        if name == "blocked":
            # A file where the series folder would go: the write fails, the job does not.
            (own / "research-equity").write_text("not a folder", encoding="utf-8")
        app = _build_app(own)
        auth = _bootstrap_session(app)
        job = _run(app, auth, inputs)
        jobs = app.state.krellbot.jobs
        run = jobs.run_for(job)["run"]
        _status, _headers, result = _get(app, f"/api/v1/jobs/{job}/result", _read_headers(auth[1]))
        seen[name] = {
            "stored": jobs.result_for(job),
            "result": result,
            "run_id": run["run_id"],
            "receipt": run["receipt_canonical_sha256"],
            "equity": _equity(app, auth[1], job),
        }
    kept, blocked = seen["kept"], seen["blocked"]
    for key in ("stored", "result", "run_id", "receipt"):
        assert kept[key] == blocked[key], key
    assert len(kept["stored"]["legacy_receipt"]["equity_curve"]) <= 64
    assert kept["equity"][0] == 200
    assert blocked["equity"] == (404, UNAVAILABLE)


def test_only_the_nominal_run_builds_marks_and_they_leave_receipt_and_detail_alone(home: Path) -> None:
    bars = _bars(_hours("2024-01-30 00:00", 132))
    pack_path, csv_path = _inputs(home / "inputs", bars)
    request = ResearchRequest(pack_path=pack_path, dataset_csv=csv_path, venue="kraken", pair="SUIUSD")
    service = ResearchService(home=home)
    control = service.run(request, with_analytics=False)
    result = service.run(request, with_analytics=True)
    assert control.ok and result.ok
    assert control.timed_equity is None
    assert result.legacy_receipt == control.legacy_receipt
    assert len(result.legacy_receipt["equity_curve"]) == 64
    assert result.detail == control.detail
    assert [row[0] for row in result.timed_equity] == [bar[0] for bar in bars]


def test_missing_damaged_stale_or_foreign_series_reads_unavailable_and_the_receipt_stands(home: Path) -> None:
    inputs = _inputs(home / "inputs", _bars(_hours("2024-01-30 00:00", 120)))
    app = _build_app(home)
    auth = _bootstrap_session(app)
    job = _run(app, auth, inputs)
    other = _run(app, auth, inputs, starting_cash="20000")
    session = auth[1]
    path = _side_car(home, job)
    original = path.read_bytes()
    status, served = _equity(app, session, job)
    assert status == 200, served
    rows = json.loads(original)["body"]["rows"]

    def changed_digit() -> bytes:
        # The last digit of the last bar's equity, so the file still parses.
        text = rows[-1][1].encode()
        at = original.rindex(b'"' + text + b'"') + len(text)
        return original[:at] + str((int(original[at : at + 1]) + 1) % 10).encode() + original[at + 1 :]

    def padded(body: dict) -> bytes:
        # Valid JSON under a matching digest, but longer than any series of this many bars.
        return json.dumps(body, separators=(",", ":")).encode()[:-1] + b" " * (600 * len(rows)) + b"}"

    cases = {
        "a changed digit": lambda: path.write_bytes(changed_digit()),
        "a cut-off file": lambda: path.write_bytes(original[:-7]),
        "not JSON": lambda: path.write_bytes(b"{"),
        "another receipt": lambda: _rewrite(path, lambda body: body.update(receipt_canonical_sha256="0" * 64)),
        "another run": lambda: _rewrite(path, lambda body: body.update(run_id="1" * 64)),
        "another job's file": lambda: path.write_bytes(_side_car(home, other).read_bytes()),
        "a missing bar": lambda: _rewrite(path, lambda body: body["rows"].pop()),
        "a moved bar time": lambda: _rewrite(path, lambda body: body["rows"][1].__setitem__(0, body["rows"][1][0] + 1)),
        "an exponent": lambda: _rewrite(path, lambda body: body["rows"][0].__setitem__(1, "1E+4")),
        "not a number": lambda: _rewrite(path, lambda body: body["rows"][0].__setitem__(2, "NaN")),
        "an oversized file": lambda: _seal(path, padded(json.loads(original)["body"])),
        "an unknown schema": lambda: _rewrite(path, lambda body: body.update(schema_version="2")),
    }
    for name, damage in cases.items():
        damage()
        assert _equity(app, session, job) == (404, UNREADABLE), name
        # The receipt and the stored result stay readable.
        assert _get(app, f"/api/v1/jobs/{job}/result", _read_headers(session))[0] == 200, name
        path.write_bytes(original)
        assert _equity(app, session, job) == (200, served), name

    path.unlink()
    assert _equity(app, session, job) == (404, UNAVAILABLE)
    assert _equity(app, session, "unknown-job") == (404, NOT_FOUND)


def test_marks_too_long_to_serve_are_never_written(home: Path) -> None:
    # Every mark of this run has more than 128 digits after the point when written out.
    app, session, job = _started(home, _bars(_hours("2024-01-30 00:00", 120)), starting_cash="1E-200")
    written = [p.relative_to(home).as_posix() for p in home.rglob("*")]
    assert not [name for name in written if "research-equity" in name]
    assert _equity(app, session, job) == (404, UNAVAILABLE)
    assert app.state.krellbot.jobs.result_for(job)["legacy_receipt"]["metrics"]["total_return_pct"] == 0.0


def test_series_file_is_named_by_its_job_beside_the_other_side_cars(home: Path) -> None:
    _app, _session, job = _started(home, _bars(_hours("2024-01-30 00:00", 120)))
    # A short path, like research-fills/<job_id>.json: well inside Windows' 260-character
    # limit under any usual home. Nothing else is written there, no temporary file either.
    written = sorted(p.relative_to(home).as_posix() for p in home.rglob("*"))
    assert [name for name in written if "research-equity" in name] == ["research-equity", f"research-equity/{job}.json"]
    assert (home / "research-fills" / f"{job}.json").is_file()


def test_a_repeated_bar_time_keeps_every_row_and_withholds_that_months_return(home: Path) -> None:
    times = _hours("2024-01-30 00:00", 96)
    times.insert(70, times[69])  # 2024-02-01 21:00 twice
    app, session, job = _started(home, _bars(times))
    status, body = _equity(app, session, job)
    assert status == 200, body
    trace = app.state.krellbot.jobs.result_for(job)["trace"]
    assert [row[0] for row in body["rows"]] == [bar["bar_ts"] for bar in trace] == times
    assert all(row[3] is not None for row in body["rows"])
    months = [(month["month"], month["gap"], month["return_pct"] is None) for month in body["months"]]
    assert months == [("2024-01", False, False), ("2024-02", True, True)]


def test_months_follow_utc_bar_times_and_never_bridge_missing_bars(home: Path) -> None:
    # January from the 30th, all of February, no bar in March, then two days of April.
    times = _hours("2024-01-30 00:00", 744) + _hours("2024-04-01 00:00", 35)
    app, session, job = _started(home, _bars(times), allow_gaps=True)
    status, body = _equity(app, session, job)
    assert status == 200, body
    months = body["months"]
    # A month with no bar has no row.
    assert [month["month"] for month in months] == ["2024-01", "2024-02", "2024-04"]
    # February is whole: its last bar closes as March begins, so the missing bars start after it.
    # April's start would bridge March, so it has no return.
    assert [(month["partial"], month["gap"]) for month in months] == [(True, False), (False, False), (True, True)]
    marks = {ts: Decimal(equity) for ts, equity, _mark, _dd in body["rows"]}
    with localcontext(RECEIPT_CONTEXT):
        january = (marks[_ms("2024-01-31 23:00")] / marks[times[0]] - 1) * 100
        february = (marks[_ms("2024-02-29 23:00")] / marks[_ms("2024-01-31 23:00")] - 1) * 100
    assert Decimal(months[0]["return_pct"]) == january
    assert Decimal(months[1]["return_pct"]) == february
    assert months[2]["return_pct"] is None


def test_drawdowns_and_monthly_returns_do_not_depend_on_the_callers_decimal_context(home: Path) -> None:
    app, session, job = _started(home, _bars(_hours("2024-01-30 00:00", 120)))
    status, expected = _equity(app, session, job)
    assert status == 200, expected
    with localcontext(Context(prec=6, rounding=ROUND_DOWN)):
        assert _equity(app, session, job) == (200, expected)


def test_series_is_written_once_before_the_job_reads_succeeded(home: Path, monkeypatch) -> None:
    from krellbot.application import timed_equity

    app = _build_app(home)
    auth = _bootstrap_session(app)
    jobs = app.state.krellbot.jobs
    held = []
    real = timed_equity.write

    def watched(*args, **kwargs):
        # The manager lock is held: no route can read the job as succeeded before the file exists.
        held.append(jobs._lock.locked())
        return real(*args, **kwargs)

    monkeypatch.setattr(timed_equity, "write", watched)
    job = _run(app, auth, _inputs(home / "inputs", _bars(_hours("2024-01-30 00:00", 120))))
    assert held == [True]
    assert sorted(p.name for p in (home / "research-equity").iterdir()) == [f"{job}.json"]


def test_equity_route_keeps_the_gates_of_the_fills_route(home: Path) -> None:
    app, session, job = _started(home, _bars(_hours("2024-01-30 00:00", 120)))
    host = ("Host", f"127.0.0.1:{TEST_PORT}")
    for headers in (
        [host],
        [host, ("Cookie", "krellbot_session=invented")],
        [*_read_headers(session), ("Origin", "https://example.com")],
        [("Host", "example.com"), ("Cookie", f"krellbot_session={session}")],
    ):
        equity = _get(app, f"/api/v1/jobs/{job}/equity", headers)
        fills = _get(app, f"/api/v1/jobs/{job}/fills", headers)
        assert equity[0] == fills[0] == 403, headers
        assert equity[2] == fills[2], headers
    # Read-only, like its siblings: a read-only Tailscale session may read it and nothing more.
    methods = {route.path: route.methods for route in app.routes if hasattr(route, "methods")}
    assert methods["/api/v1/jobs/{job_id}/equity"] == methods["/api/v1/jobs/{job_id}/fills"] == {"GET"}


def test_only_a_succeeded_backtest_that_recorded_marks_has_a_series(home: Path) -> None:
    def runner_without_marks(_request):
        return {"ok": True, "result_ref": "ref", "legacy_receipt": {"engine_version": "t"}, "trace": []}

    def refusing_runner(_request):
        return {"ok": False, "code": "invalid_dataset", "message": "dataset missing"}

    for runner, state in ((runner_without_marks, "succeeded"), (refusing_runner, "failed")):
        app = _build_app(home, runner=runner)
        csrf, session = _bootstrap_session(app)
        _status, job = _submit_job(app, csrf, session, {"correlation_id": state})
        assert _wait_terminal(app, csrf, session, job["id"])["state"] == state
        assert _equity(app, session, job["id"]) == (404, UNAVAILABLE)


def test_runs_with_one_receipt_keep_their_own_cash_marks(home: Path) -> None:
    inputs = _inputs(home / "inputs", [(n * HOUR, "100", "100", "100", "100") for n in range(24)])
    app = _build_app(home)
    auth = _bootstrap_session(app)
    flat = {"fee_bps": 0, "slippage_bps": 0, "slippage_mult": 1.0}
    left = _run(app, auth, inputs, starting_cash=10000, **flat)
    right = _run(app, auth, inputs, starting_cash=50000, **flat)
    jobs = app.state.krellbot.jobs
    # The run id leaves the starting cash out, so both runs share it and their receipt.
    assert jobs.run_for(left)["run"]["run_id"] == jobs.run_for(right)["run"]["run_id"]
    assert jobs.result_for(left) == jobs.result_for(right)
    restarted = _build_app(home)
    _csrf, again = _bootstrap_session(restarted)
    for service, session in ((app, auth[1]), (restarted, again)):
        assert Decimal(_equity(service, session, left)[1]["rows"][0][1]) == 10000
        assert Decimal(_equity(service, session, right)[1]["rows"][0][1]) == 50000


@pytest.mark.parametrize("job_id", ["..%2F..%2Fdatasets", "a.b", "%2e%2e"])
def test_equity_route_never_reads_outside_its_side_car_directory(home: Path, job_id: str) -> None:
    app = _build_app(home)
    _csrf, session = _bootstrap_session(app)
    (home / "datasets.json").write_text("{}", encoding="utf-8")
    assert _equity(app, session, job_id) == (404, NOT_FOUND)
