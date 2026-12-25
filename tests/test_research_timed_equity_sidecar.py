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

import asyncio
import gc
import hashlib
import json
import math
import threading
from datetime import datetime, timezone
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Context, Decimal, localcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from krellbot.application import timed_equity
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


def _two_cash_runs(home: Path):
    """Two finished flat, cost-free runs of one dataset with 10,000 and 50,000 starting cash.

    The run id leaves the starting cash out, so both share it and their receipt:
    (app, (csrf, session), job with 10,000, job with 50,000).
    """
    inputs = _inputs(home / "inputs", [(n * HOUR, "100", "100", "100", "100") for n in range(24)])
    app = _build_app(home)
    auth = _bootstrap_session(app)
    flat = {"fee_bps": 0, "slippage_bps": 0, "slippage_mult": 1.0}
    left = _run(app, auth, inputs, starting_cash=10000, **flat)
    right = _run(app, auth, inputs, starting_cash=50000, **flat)
    jobs = app.state.krellbot.jobs
    assert jobs.run_for(left)["run"]["run_id"] == jobs.run_for(right)["run"]["run_id"]
    assert jobs.result_for(left) == jobs.result_for(right)
    return app, auth, left, right


async def _get_now(app, path: str, headers) -> tuple[int, dict[str, str], bytes]:
    """One GET on the running event loop, from a client that stays connected until it is answered."""
    unread = [b""]
    answered = asyncio.Event()
    captured: dict = {"status": None, "headers": {}, "body": b""}

    async def receive() -> dict:
        if unread:
            return {"type": "http.request", "body": unread.pop(), "more_body": False}
        await answered.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        if message["type"] == "http.response.start":
            captured["status"] = message["status"]
            captured["headers"] = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in message["headers"]}
        elif message["type"] == "http.response.body":
            captured["body"] += message.get("body", b"")
            if not message.get("more_body", False):
                answered.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "server": ("127.0.0.1", TEST_PORT),
        "client": ("127.0.0.1", 12345),
        "headers": [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in headers],
        "root_path": "",
    }
    await app(scope, receive, send)
    return captured["status"], captured["headers"], captured["body"]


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

    # A read takes at most this many bytes: room for the job's fields and 512 a bar.
    bound = timed_equity._FIXED_BYTES + timed_equity._ROW_BYTES * len(rows)

    def sealed_to(size: int) -> bytes:
        # The same body under its own digest, padded with JSON whitespace to ``size`` bytes.
        raw = json.dumps(json.loads(original)["body"], separators=(",", ":")).encode()
        body = raw[:-1] + b" " * (size - len(b'{"sha256":"","body":}') - 64 - len(raw)) + b"}"
        return b'{"sha256":"' + hashlib.sha256(body).hexdigest().encode() + b'","body":' + body + b"}"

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
        "one byte over the size bound": lambda: path.write_bytes(sealed_to(bound + 1)),
        "an unknown schema": lambda: _rewrite(path, lambda body: body.update(schema_version="2")),
    }
    for name, damage in cases.items():
        damage()
        status, headers, body = _get(app, f"/api/v1/jobs/{job}/equity", _read_headers(session))
        assert (status, body, headers["cache-control"]) == (404, UNREADABLE, "no-store"), name
        # The receipt and the stored result stay readable.
        assert _get(app, f"/api/v1/jobs/{job}/result", _read_headers(session))[0] == 200, name
        path.write_bytes(original)
        assert _equity(app, session, job) == (200, served), name

    # A file of exactly the bound is read.
    path.write_bytes(sealed_to(bound))
    status, at_bound = _equity(app, session, job)
    assert status == 200, at_bound
    assert at_bound["series_sha256"] != served["series_sha256"]
    assert {**at_bound, "series_sha256": None} == {**served, "series_sha256": None}

    path.unlink()
    status, headers, body = _get(app, f"/api/v1/jobs/{job}/equity", _read_headers(session))
    assert (status, body, headers["cache-control"]) == (404, UNAVAILABLE, "no-store")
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


def test_missing_bars_that_start_inside_a_month_withhold_its_return(home: Path) -> None:
    # January from the 30th to the 31st 10:00, then no bar until 1 February 05:00.
    times = _hours("2024-01-30 00:00", 35) + _hours("2024-02-01 05:00", 60)
    app, session, job = _started(home, _bars(times), allow_gaps=True)
    status, body = _equity(app, session, job)
    assert status == 200, body
    months = [(month["month"], month["partial"], month["gap"], month["return_pct"]) for month in body["months"]]
    assert months == [("2024-01", True, True, None), ("2024-02", True, True, None)]


def test_bars_closer_together_than_the_timeframe_withhold_every_months_return(home: Path) -> None:
    # An hourly run whose bars are 30 minutes apart, from 31 January 12:00 to 2 February 13:30.
    times = [_ms("2024-01-31 12:00") + n * HOUR // 2 for n in range(100)]
    app, session, job = _started(home, _bars(times))
    status, body = _equity(app, session, job)
    assert status == 200, body
    assert [row[0] for row in body["rows"]] == times
    months = [(month["month"], month["gap"], month["return_pct"]) for month in body["months"]]
    assert months == [("2024-01", True, None), ("2024-02", True, None)]


def test_marks_keep_only_what_a_read_accepts(home: Path) -> None:
    first, last = timed_equity._FIRST_MS, timed_equity._LAST_MS
    widest, finest, zero = Decimal("9" * 64), Decimal("0." + "0" * 127 + "1"), Decimal("0E-128")

    def kept(*bars) -> list | None:
        """``marks`` of one record and buy-and-hold mark per ``(time, equity, held)``."""
        records = [SimpleNamespace(ts_ms=ts, equity=equity) for ts, equity, _held in bars]
        return timed_equity.marks(records, [(ts, held) for ts, _equity, held in bars])

    rows = kept((first, widest, finest), (last - 1, zero, widest))
    assert rows == [(first, "9" * 64, "0." + "0" * 127 + "1"), (last - 1, "0." + "0" * 128, "9" * 64)]
    # One step past each bound keeps no rows at all.
    for bar in (
        (first - 1, Decimal(1), Decimal(1)),
        (last, Decimal(1), Decimal(1)),
        (first, Decimal("1" + "0" * 64), Decimal(1)),  # 65 digits before the point
        (first, Decimal(1), Decimal("1E-129")),  # a first digit 129 places after it
        (first, Decimal("0.1" + "0" * 127 + "1"), Decimal(1)),  # 129 digits after it
        (first, Decimal("0E-129"), Decimal(1)),
        (first, Decimal("NaN"), Decimal(1)),
        (first, Decimal(1), Decimal("Infinity")),
        (first, 10000, Decimal(1)),  # not a decimal
    ):
        assert kept(bar) is None, bar
    one = [SimpleNamespace(ts_ms=first, equity=Decimal(1))]
    assert timed_equity.marks(one, []) is None
    assert timed_equity.marks([], []) is None
    too_many = timed_equity.MAX_ROWS + 1
    assert timed_equity.marks(one * too_many, [(first, Decimal(1))] * too_many) is None
    assert timed_equity.encode([rows[0]] * too_many) is None
    assert timed_equity.encode([]) is None

    # What is kept at the bounds reads back exactly.
    run = {"run_id": "a" * 64, "receipt_canonical_sha256": "b" * 64, "inputs": {"tf": "1h"}}
    assert timed_equity.write(home, "job", run, timed_equity.encode(rows))
    series, why = timed_equity.read(home, "job", run, [{"bar_ts": first}, {"bar_ts": last - 1}])
    assert why is None, why
    assert [row[:3] for row in series["rows"]] == [list(row) for row in rows]
    # A run id or receipt digest that is not 64 lowercase hex digits, or a job id that is no file name, writes nothing.
    for job_id, other in (
        ("other", {**run, "run_id": "A" * 64}),
        ("other", {**run, "receipt_canonical_sha256": None}),
        ("../job", run),
        ("other", None),
    ):
        assert not timed_equity.write(home, job_id, other, timed_equity.encode(rows)), (job_id, other)
    assert not timed_equity.write(home, "other", run, None)
    assert sorted(p.name for p in (home / "research-equity").iterdir()) == ["job.json"]


def test_a_month_that_starts_at_zero_has_no_return_and_the_series_still_reads(home: Path) -> None:
    # Daily marks: 0 then 100 in January, 50 through February ending at 0, then 10 and 20 in March.
    day = 86_400_000
    start = _ms("2024-01-30 00:00")
    marks = ["0", "100"] + ["50"] * 28 + ["0", "10", "20"]
    rows = [(start + n * day, mark, mark) for n, mark in enumerate(marks)]
    run = {"run_id": "a" * 64, "receipt_canonical_sha256": "b" * 64, "inputs": {"tf": "1d"}}
    assert timed_equity.write(home, "job", run, timed_equity.encode(rows))
    series, why = timed_equity.read(home, "job", run, [{"bar_ts": ts} for ts, _mark, _held in rows])
    assert why is None, why
    # No drawdown while the peak is 0; then the fall from the peak of 100.
    drawdowns = [row[3] for row in series["rows"]]
    assert drawdowns[0] is None
    assert [Decimal(value) for value in drawdowns[1:]] == [0] + [50] * 28 + [100, 90, 80]
    # January starts from its first mark, 0, and March from February's last, 0: neither has a return.
    months = [(month["month"], month["gap"], month["return_pct"]) for month in series["months"]]
    assert months == [("2024-01", False, None), ("2024-02", False, "-100"), ("2024-03", False, None)]


def test_drawdowns_and_monthly_returns_do_not_depend_on_the_callers_decimal_context(home: Path) -> None:
    app, session, job = _started(home, _bars(_hours("2024-01-30 00:00", 120)))
    status, expected = _equity(app, session, job)
    assert status == 200, expected
    with localcontext(Context(prec=6, rounding=ROUND_DOWN)):
        assert _equity(app, session, job) == (200, expected)


def test_series_is_encoded_outside_the_manager_lock_and_written_once_under_it(home: Path, monkeypatch) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    jobs = app.state.krellbot.jobs
    free, held = [], []
    real_encode, real_write = timed_equity.encode, timed_equity.write

    def encoding(rows):
        # The job's worker can take the manager lock here, so it does not hold it: routes are not kept waiting.
        took = jobs._lock.acquire(timeout=10)
        if took:
            jobs._lock.release()
        free.append(took)
        return real_encode(rows)

    def writing(*args, **kwargs):
        # The manager lock is held: no route can read the job as succeeded before the file exists.
        held.append(jobs._lock.locked())
        return real_write(*args, **kwargs)

    monkeypatch.setattr(timed_equity, "encode", encoding)
    monkeypatch.setattr(timed_equity, "write", writing)
    job = _run(app, auth, _inputs(home / "inputs", _bars(_hours("2024-01-30 00:00", 120))))
    assert (free, held) == ([True], [True])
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
    app, auth, left, right = _two_cash_runs(home)
    restarted = _build_app(home)
    _csrf, again = _bootstrap_session(restarted)
    for service, session in ((app, auth[1]), (restarted, again)):
        assert Decimal(_equity(service, session, left)[1]["rows"][0][1]) == 10000
        assert Decimal(_equity(service, session, right)[1]["rows"][0][1]) == 50000


def test_the_file_of_another_job_with_the_same_run_and_receipt_reads_unreadable(home: Path) -> None:
    app, auth, left, right = _two_cash_runs(home)
    # Only the job id the file names tells the two apart: its run id and receipt digest are the left job's too.
    _side_car(home, left).write_bytes(_side_car(home, right).read_bytes())
    assert _equity(app, auth[1], left) == (404, UNREADABLE)
    assert Decimal(_equity(app, auth[1], right)[1]["rows"][0][1]) == 50000


@pytest.mark.parametrize(
    "edit",
    [
        pytest.param(lambda record: record["run"]["inputs"].update(fee_bps=999), id="run inputs"),
        pytest.param(
            lambda record: record["result"]["legacy_receipt"]["metrics"].update(total_return_pct=99.0),
            id="stored receipt",
        ),
    ],
)
def test_a_job_record_that_no_longer_names_its_run_or_receipt_reads_unreadable(home: Path, edit) -> None:
    app, session, job = _started(home, _bars(_hours("2024-01-30 00:00", 120)))
    assert _equity(app, session, job)[0] == 200
    # Change the stored record, not the series: the file still names the record's run id and receipt digest.
    record_path = home / "research-jobs" / f"{job}.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    edit(record)
    record_path.write_text(json.dumps(record), encoding="utf-8")
    restarted = _build_app(home)
    _csrf, again = _bootstrap_session(restarted)
    assert _equity(restarted, again, job) == (404, UNREADABLE)


def test_equity_reads_take_turns_and_end_their_turn_when_their_worker_ends(home: Path, monkeypatch) -> None:
    app, session, job = _started(home, _bars(_hours("2024-01-30 00:00", 120)))
    jobs = app.state.krellbot.jobs
    path, headers = f"/api/v1/jobs/{job}/equity", _read_headers(session)
    expected = _equity(app, session, job)
    release = threading.Event()
    guard = threading.Lock()
    count = {"reads": 0, "reading": 0, "most": 0, "lookups": 0}
    signal: dict = {}
    real_read, real_get = jobs.equity_for, jobs.get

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
                    raise RuntimeError("the first read was never released")
                raise RuntimeError("the read of a cancelled request failed")
            if number == 3:
                raise RuntimeError("the read failed")
            return real_read(job_id)
        finally:
            with guard:
                count["reading"] -= 1

    def get(job_id):
        # Called on the event loop just before a request waits for its turn.
        count["lookups"] += 1
        signal["lookup"](count["lookups"])
        return real_get(job_id)

    monkeypatch.setattr(jobs, "equity_for", read)
    monkeypatch.setattr(jobs, "get", get)
    seen: dict = {}

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda _loop, context: seen.setdefault("unhandled", []).append(context["message"]))
        reading, waiting = asyncio.Event(), {2: asyncio.Event(), 3: asyncio.Event()}
        signal["reading"] = lambda: loop.call_soon_threadsafe(reading.set)
        signal["lookup"] = lambda number: waiting[number].set() if number in waiting else None
        first = asyncio.ensure_future(_get_now(app, path, headers))
        try:
            await asyncio.wait_for(reading.wait(), 30)
            # The first request is cancelled while its read runs: its turn lasts until its worker is done.
            first.cancel()
            await asyncio.wait([first], timeout=30)
            second = asyncio.ensure_future(_get_now(app, path, headers))
            await asyncio.wait_for(waiting[2].wait(), 30)
            # A request cancelled while it waits for its turn never reads. The server does not
            # cancel a request whose client has gone: that one still waits, reads in its turn and finishes.
            cancelled_while_waiting = asyncio.ensure_future(_get_now(app, path, headers))
            await asyncio.wait_for(waiting[3].wait(), 30)
            cancelled_while_waiting.cancel()
            await asyncio.wait([cancelled_while_waiting], timeout=30)
            seen["reads while the first worker runs"] = count["reads"]
            seen["second waiting"] = not second.done()
        finally:
            release.set()
        seen["first cancelled"] = first.cancelled()
        seen["second"] = await asyncio.wait_for(second, 30)
        # A read that raises ends its turn too: the server error reaches the app's caller.
        with pytest.raises(RuntimeError, match="the read failed"):
            await asyncio.wait_for(_get_now(app, path, headers), 30)
        seen["next"] = await asyncio.wait_for(_get_now(app, path, headers), 30)
        # The cancelled request's failed read was seen, so nothing reports it unretrieved.
        gc.collect()
        await asyncio.sleep(0)

    asyncio.run(scenario())

    assert seen["first cancelled"]
    assert "unhandled" not in seen, seen.get("unhandled")
    assert seen["reads while the first worker runs"] == 1
    assert seen["second waiting"]
    for status, answer_headers, raw in (seen["second"], seen["next"]):
        assert (status, json.loads(raw), answer_headers["cache-control"]) == (200, expected[1], "no-store")
    # Four reads for five requests: the request cancelled while it waited read nothing, and no two reads overlapped.
    assert (count["reads"], count["most"]) == (4, 1)


class _OutOfMemoryForLists:
    """``json`` for the series module, out of memory for any list it is asked to encode: the rows."""

    loads = staticmethod(json.loads)

    @staticmethod
    def dumps(value, **options):
        text = json.dumps(value, **options)
        if text.startswith("["):
            raise MemoryError("encoding the rows")
        return text


def _out_of_memory(*_args, **_kwargs):
    raise MemoryError("writing the file")


@pytest.mark.parametrize("short_of_memory", ["encoding the rows", "writing the file"])
def test_a_series_that_runs_out_of_memory_never_decides_its_job(home: Path, monkeypatch, short_of_memory: str) -> None:
    inputs = _inputs(home / "inputs", _bars(_hours("2024-01-30 00:00", 120)))
    app = _build_app(home)
    auth = _bootstrap_session(app)
    jobs = app.state.krellbot.jobs
    kept = _run(app, auth, inputs)
    if short_of_memory == "encoding the rows":
        monkeypatch.setattr(timed_equity, "json", _OutOfMemoryForLists)
    else:
        monkeypatch.setattr(timed_equity, "atomic_write", _out_of_memory)
    job = _run(app, auth, inputs)
    # It succeeds with the result of the run that kept its series, and the manager finishes it as usual:
    # its fill models, recorded after the series, are there too.
    assert jobs.result_for(job) == jobs.result_for(kept)
    assert jobs.fill_models_for(kept) is not None
    assert jobs.fill_models_for(job) == jobs.fill_models_for(kept)
    assert _equity(app, auth[1], job) == (404, UNAVAILABLE)
    assert not _side_car(home, job).exists()


@pytest.mark.parametrize("job_id", ["..%2F..%2Fdatasets", "a.b", "%2e%2e"])
def test_equity_route_never_reads_outside_its_side_car_directory(home: Path, job_id: str) -> None:
    app = _build_app(home)
    _csrf, session = _bootstrap_session(app)
    (home / "datasets.json").write_text("{}", encoding="utf-8")
    assert _equity(app, session, job_id) == (404, NOT_FOUND)
