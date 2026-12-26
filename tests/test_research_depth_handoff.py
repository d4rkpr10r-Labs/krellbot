"""A checked Research fill carried into the depth, delay and queue study (M-04b, ADR 0717).

The study is the paper depth-fill study. A Research request names the fill its bar's check compared (job,
bar, run, receipt and book), and the server finds that fill and that book again from the run's own records
before it simulates anything. The order, the book and the run's fee rate travel exactly. Anything else is
refused, and the newest book never stands in for the one checked. Every candle and book here is synthetic
local data, never market data, and every figure is a backtest fixture, never market performance. Books
reach the archive through the capture's own parser with the exchange read replaced, so nothing leaves the
test.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing
from decimal import Decimal as D
from pathlib import Path

import pytest

from krellbot.api.jobs import compute_run_id, receipt_canonical_sha256
from krellbot.application import research_depth
from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_variants import _digest
from krellbot.data import spot_books
from tests.test_ns06_api import TEST_PORT, _post_json, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app
from tests.test_research_recorded_depth import _job
from tests.test_research_trace_fills import ENTRY_THEN_EXIT_BARS, _get, _read_headers, _submit_entry_candle_stop_job

PATH = "/api/v1/paper/depth-fill"
# Bar 3 of the entry-candle-stop run: a buy at its open, then a stop on the same bar, at the run's 10 bps.
OPEN = 10_800_000
QTY = "99.60129601"
ASKS = [("100", "1.5"), ("101", "0.5")]
BIDS = [("99", "8")]
STUDY = {"model": "recorded_latency_v1", "delay_ms": 15_000}
SHOWN = ("status", "requested", "filled", "remaining", "unfilled_because", "fee", "notional", "legs")


@pytest.fixture
def run(home: Path):
    """A succeeded entry-candle-stop backtest and a session: ``(app, csrf, session, job id)``."""
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    return app, csrf, session, _submit_entry_candle_stop_job(home, app, csrf, session)


def _book(monkeypatch, asks, bids, pair: str = "SUIUSD") -> dict:
    """A Kraken book as the capture parses one, from a replaced public read."""
    data = {"asks": [[p, q, 1] for p, q in asks], "bids": [[p, q, 1] for p, q in bids]}
    wire = json.dumps({"error": [], "result": {pair: data}}).encode()
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: wire)
    sample = spot_books.observe("kraken", pair)
    assert sample["status"] == "observed"
    return sample


def _record(home: Path, sample: dict | None, at: int, *, gap=None, pair: str = "SUIUSD") -> None:
    stored = None if sample is None else {**sample, "observed_ms": at, "pair": pair}
    assert ObservationStore(home).append(
        "spot-kraken",
        pair,
        sample=stored,
        gap=gap,
        observed_ms=at,
        next_due_ms=at + 15_000,
        expires_ms=None,
        rules_digest=None,
    )


def _rewrite(home: Path, sequence: int, sample: dict) -> None:
    """Replace one recorded book in place, as a restored or edited archive would."""
    text = json.dumps(sample, sort_keys=True, separators=(",", ":"))
    with closing(sqlite3.connect(ObservationStore(home).path)) as db, db:
        db.execute("UPDATE observation_v1 SET sample=? WHERE provider='spot-kraken' AND sequence=?", (text, sequence))


def _check(app, session: str, job: str, bar: int = OPEN) -> dict:
    """The bar's recorded depth check, as Research shows it."""
    status, _hdrs, body = _get(app, f"/api/v1/jobs/{job}/recorded-depth/{bar}", _read_headers(session))
    assert status == 200 and body["status"] == "compared", body
    return body


def _carried(check: dict) -> dict:
    """The study request for a checked fill: every field exactly as the check states it."""
    return {
        "venue": check["venue"],
        "pair": check["pair"],
        "sequence": check["book"]["sequence"],
        "side": check["order"]["side"],
        "quantity": check["order"]["quantity"],
        "limit": None,
        "research": {
            "job_id": check["job_id"],
            "bar_ts": check["bar_ts"],
            "run_id": check["run_id"],
            "receipt_canonical_sha256": check["receipt_canonical_sha256"],
            "book_sha256": check["book"]["book_sha256"],
        },
    }


def _typed(request: dict) -> dict:
    """The same order and book typed by hand, with no Research reference."""
    return {key: value for key, value in request.items() if key != "research"}


def _referring(request: dict, **changes) -> dict:
    return {**request, "research": {**request["research"], **changes}}


def _study(app, csrf: str, session: str, request: dict):
    status, headers, body, _ = _post_json(app, PATH, request, headers=_auth_headers(csrf, session))
    return status, {k.lower(): v for k, v in headers}, json.loads(body)


def _refused(app, csrf: str, session: str, request: dict) -> None:
    status, headers, body = _study(app, csrf, session, request)
    assert (status, headers["cache-control"], body) == (409, "no-store", {"code": "recorded_depth_unavailable"})


def _tree(home: Path) -> dict[str, bytes]:
    return {path.relative_to(home).as_posix(): path.read_bytes() for path in home.rglob("*") if path.is_file()}


def _reopen(home: Path):
    """The same home after a restart: a new app restores its jobs from disk."""
    app = _build_app(home)
    return (app, *_bootstrap_session(app))


def test_a_checked_fill_is_studied_on_its_own_book_at_the_runs_fee_however_old_that_book_is(home, run, monkeypatch):
    app, csrf, session, job = run
    book = _book(monkeypatch, ASKS, BIDS)
    _record(home, book, OPEN - 500)
    # Seventy-two newer recordings: the checked book is no longer among the pair's latest 64.
    for n in range(1, 73):
        _record(home, book, OPEN - 500 + 15_000 * n)
    check = _check(app, session, job)
    request = _carried(check)
    before = _tree(home)

    status, headers, row = _study(app, csrf, session, request)

    assert (status, headers["cache-control"]) == (200, "no-store")
    shown = ("venue", "pair", "sequence", "observed_ms", "side", "limit", "fee_bps", "book_sha256")
    assert {key: row[key] for key in shown} == {
        "venue": "kraken",
        "pair": "SUIUSD",
        "sequence": 1,
        "observed_ms": OPEN - 500,
        "side": "buy",
        "limit": None,
        "fee_bps": 10,
        "book_sha256": check["book"]["book_sha256"],
    }
    # The quantity is the fills record's own text, and the walk is the check's, to the digit.
    assert row["requested"] == QTY
    assert {key: row[key] for key in SHOWN} == check["fill"]
    # The receipt names where the fill came from, inside its digest.
    assert row["research"] == {
        "job_id": job,
        "bar_ts": OPEN,
        "run_id": check["run_id"],
        "receipt_canonical_sha256": check["receipt_canonical_sha256"],
    }
    assert row["receipt_sha256"] == _digest({key: value for key, value in row.items() if key != "receipt_sha256"})
    # The same order typed by hand still meets the latest-64 rule, so it cannot reach this book.
    _refused(app, csrf, session, _typed(request))
    # Nothing is written, and a restart answers the same.
    assert _tree(home) == before
    assert _study(*_reopen(home), request)[2] == row


def test_a_checked_sell_is_studied_on_the_bids_it_was_checked_against(home, monkeypatch):
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # The entry-then-exit run sells its whole position at this bar's open, at the run's 10 bps.
    job, sell_open = _job(home, (app, csrf, session), ENTRY_THEN_EXIT_BARS, "exit"), 18_000_000
    _record(home, _book(monkeypatch, [("97", "5")], [("96", "60.5"), ("95", "200")]), sell_open - 15_000)
    check = _check(app, session, job, sell_open)
    request = _carried(check)
    assert (request["side"], request["quantity"]) == ("sell", QTY)

    status, _hdrs, row = _study(app, csrf, session, {**request, "sensitivity": STUDY})

    assert status == 200 and (row["side"], row["fee_bps"], row["research"]["bar_ts"]) == ("sell", 10, sell_open)
    # The bids, best first, exactly as the check walked them; the asks are another side.
    assert {key: row[key] for key in SHOWN} == check["fill"]
    assert [leg["price"] for leg in row["legs"]] == ["96", "95"]
    assert D(row["cash_delta"]) == D(row["notional"]) - D(row["fee"])
    assert [v["status"] for v in row["sensitivity"]["variants"][:2]] == ["partial", "filled"]
    # The check compared a sell, so a buy of the same quantity is not that fill.
    _refused(app, csrf, session, {**request, "side": "buy"})


def test_a_research_delay_counts_from_the_bar_open_and_a_typed_one_from_its_snapshot(home, run, monkeypatch):
    app, csrf, session, job = run
    book = _book(monkeypatch, ASKS, BIDS)
    for at in (OPEN - 500, OPEN + 14_500, OPEN + 29_500, OPEN + 44_500):
        _record(home, book, at)
    request = _carried(_check(app, session, job))

    status, _hdrs, row = _study(app, csrf, session, {**request, "sensitivity": STUDY})

    assert status == 200 and row["sensitivity"]["baseline_sha256"] == row["receipt_sha256"]
    # The book 15 s after the checked one is only 14.5 s after the open, so the first eligible book is the next.
    assert [
        (v["delay_ms"], v["levels"], v["sequence"], v["effective_delay_ms"]) for v in row["sensitivity"]["variants"]
    ] == [(0, 1, 1, 0), (0, 50, 1, 0), (15_000, 1, 3, 29_500), (15_000, 50, 3, 29_500)]
    # The same book chosen by hand: the delay counts from the snapshot, at the paper venue's taker rate.
    status, _hdrs, typed = _study(app, csrf, session, {**_typed(request), "sensitivity": STUDY})
    assert status == 200 and typed["fee_bps"] == 40 and "research" not in typed
    assert [(v["sequence"], v["effective_delay_ms"]) for v in typed["sensitivity"]["variants"][2:]] == [(2, 15_000)] * 2


def test_a_research_study_shares_the_checked_book_in_arrival_order_at_the_runs_fee(home, run, monkeypatch):
    app, csrf, session, job = run
    _record(home, _book(monkeypatch, ASKS, BIDS), OPEN - 500)
    queue = {"model": "fifo_takers_v1", "ahead": "1.5", "repeats": 2}

    status, _hdrs, row = _study(app, csrf, session, {**_carried(_check(app, session, job)), "queue": queue})

    assert status == 200 and row["fee_bps"] == 10
    assert (row["queue"]["ahead"], row["queue"]["ahead_filled"], row["queue"]["order_quantity"]) == ("1.5", "1.5", QTY)
    # The competing order takes the best level, so the first order gets the half unit left and the second none.
    assert [(D(o["filled"]), D(o["remaining"])) for o in row["queue"]["orders"]] == [
        (D("0.5"), D(QTY) - D("0.5")),
        (0, D(QTY)),
    ]
    assert all(D(leg["fee"]) == D(leg["price"]) * D(leg["quantity"]) * 10 / 10_000 for leg in row["legs"])


def test_a_gap_after_the_checked_book_leaves_only_the_delayed_rows_unknown(home, run, monkeypatch):
    app, csrf, session, job = run
    book = _book(monkeypatch, ASKS, BIDS)
    _record(home, book, OPEN - 500)
    _record(home, None, OPEN + 14_500, gap="provider_unavailable")
    _record(home, book, OPEN + 29_500)

    status, _hdrs, row = _study(app, csrf, session, {**_carried(_check(app, session, job)), "sensitivity": STUDY})

    assert status == 200
    variants = row["sensitivity"]["variants"]
    assert [(v["status"], v["sequence"]) for v in variants[:2]] == [("partial", 1), ("partial", 1)]
    assert [(v["status"], v["reason"]) for v in variants[2:]] == [("unavailable", "gap")] * 2


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda r: {**r, "side": "sell"}, id="the other side"),
        pytest.param(lambda r: {**r, "quantity": QTY + "0"}, id="the same quantity written another way"),
        pytest.param(lambda r: {**r, "quantity": "99.6"}, id="a rounded quantity"),
        pytest.param(lambda r: {**r, "sequence": 2}, id="the next book"),
        pytest.param(lambda r: {**r, "venue": "coinbase", "pair": "ETH-USD"}, id="another market"),
        pytest.param(lambda r: _referring(r, book_sha256="0" * 64), id="another book's digest"),
        pytest.param(lambda r: _referring(r, run_id="0" * 64), id="another run"),
        pytest.param(lambda r: _referring(r, receipt_canonical_sha256="0" * 64), id="another receipt"),
        pytest.param(lambda r: _referring(r, bar_ts=0), id="a bar without a fill"),
        pytest.param(lambda r: _referring(r, bar_ts=OPEN + 1), id="a time that is no bar"),
        pytest.param(lambda r: _referring(r, job_id="no-such-job"), id="a job Krellbot does not have"),
    ],
)
def test_anything_but_the_checked_fill_on_the_checked_book_is_refused(home, run, monkeypatch, change):
    app, csrf, session, job = run
    book = _book(monkeypatch, ASKS, BIDS)
    _record(home, book, OPEN - 500)
    _record(home, book, OPEN + 14_500)
    request = _carried(_check(app, session, job))
    assert _study(app, csrf, session, request)[0] == 200
    before = _tree(home)

    _refused(app, csrf, session, change(request))

    assert _tree(home) == before


def test_a_checked_book_replaced_or_removed_since_is_refused_and_never_swapped(home, run, monkeypatch):
    app, csrf, session, job = run
    book = _book(monkeypatch, ASKS, BIDS)
    _record(home, book, OPEN - 10_000)
    _record(home, book, OPEN - 500)
    request = _carried(_check(app, session, job))
    assert request["sequence"] == 2

    # Replaced in place: same place and time, other levels.
    deeper = _book(monkeypatch, [("100", "500")], BIDS)
    _rewrite(home, 2, {**deeper, "observed_ms": OPEN - 500, "pair": "SUIUSD"})
    _refused(app, csrf, session, request)
    # Removed: the older book that is now the newest at the open is never used in its place.
    with closing(sqlite3.connect(ObservationStore(home).path)) as db, db:
        db.execute("DELETE FROM observation_v1 WHERE provider='spot-kraken' AND sequence=2")
    assert _get(app, f"/api/v1/jobs/{job}/recorded-depth/{OPEN}", _read_headers(session))[2]["book"]["sequence"] == 1
    _refused(app, csrf, session, request)


def test_a_book_replaced_between_the_check_and_the_study_is_refused(home, run, monkeypatch):
    app, csrf, session, job = run
    _record(home, _book(monkeypatch, ASKS, BIDS), OPEN - 500)
    request = _carried(_check(app, session, job))
    deeper = _book(monkeypatch, [("100", "500")], BIDS)
    compare = research_depth.compare

    def then_replaced(*args):
        # The run's records still name the checked book; the archive changes before the study reads it.
        found = compare(*args)
        _rewrite(home, 1, {**deeper, "observed_ms": OPEN - 500, "pair": "SUIUSD"})
        return found

    monkeypatch.setattr(research_depth, "compare", then_replaced)

    _refused(app, csrf, session, request)


def _edit(home: Path, job: str, change, *, reseal: bool = False) -> None:
    """Change the stored job record, then optionally make the run record bind it again."""
    path = home / "research-jobs" / f"{job}.json"
    stored = json.loads(path.read_bytes())
    change(stored)
    if reseal:
        run = stored["run"]
        run["receipt_canonical_sha256"] = receipt_canonical_sha256(stored["result"]["legacy_receipt"])
        run["run_id"] = compute_run_id(**run["inputs"])
    path.write_text(json.dumps(stored), encoding="utf-8")


def _confirmation(home: Path, job: str) -> None:
    _edit(home, job, lambda stored: stored["run"]["request"].update(confirmation=True))


def _holdout(home: Path, job: str) -> None:
    def declare(stored: dict) -> None:
        stored["run"]["inputs"].update(holdout_from_ms=OPEN, holdout_to_ms=OPEN + 3_600_000)

    _edit(home, job, declare, reseal=True)


def _unchecked(home: Path, job: str) -> None:
    _edit(home, job, lambda stored: stored["result"]["legacy_receipt"].update(note="edited"))


def _fills_gone(home: Path, job: str) -> None:
    (home / "research-fills" / f"{job}.json").unlink()


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(_confirmation, id="a confirmation run"),
        pytest.param(_holdout, id="a bar inside the declared holdout"),
        pytest.param(_unchecked, id="a receipt that no longer checks out"),
        pytest.param(_fills_gone, id="a fills record that is gone"),
    ],
)
def test_a_bar_its_check_would_now_refuse_cannot_be_studied(home, run, monkeypatch, change):
    app, _csrf, session, job = run
    _record(home, _book(monkeypatch, ASKS, BIDS), OPEN - 500)
    request = _carried(_check(app, session, job))

    change(home, job)

    _refused(*_reopen(home), request)


def _post_raw(app, csrf: str, session: str, body: bytes):
    headers = [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Content-Type", "application/json"),
        ("Content-Length", str(len(body))),
        *_auth_headers(csrf, session),
    ]
    status, hdrs, raw, _ = asgi_call(app, method="POST", path=PATH, body=body, headers=headers)
    return status, {k.lower(): v for k, v in hdrs}, json.loads(raw)


def test_hostile_research_requests_are_refused_before_anything_is_read(home, run, monkeypatch):
    app, csrf, session, job = run
    _record(home, _book(monkeypatch, ASKS, BIDS), OPEN - 500)
    good = _carried(_check(app, session, job))
    monkeypatch.setattr(research_depth, "compare", lambda *_: pytest.fail("read before the request was checked"))
    monkeypatch.setattr(ObservationStore, "_connect", lambda _self: pytest.fail("archive opened"))
    hostile = [
        {**good, "research": None},
        {**good, "research": [good["research"]]},
        {**good, "research": job},
        {**good, "research": {**good["research"], "price": "100.3000"}},
        {**good, "research": {key: value for key, value in good["research"].items() if key != "book_sha256"}},
        _referring(good, job_id="../" + job),
        _referring(good, job_id=job + "/x"),
        _referring(good, job_id="x" * 65),
        _referring(good, job_id=""),
        _referring(good, job_id=7),
        _referring(good, bar_ts=-1),
        _referring(good, bar_ts=True),
        _referring(good, bar_ts=float(OPEN)),
        _referring(good, bar_ts=str(OPEN)),
        _referring(good, bar_ts=10**15),
        _referring(good, run_id=good["research"]["run_id"].upper()),
        _referring(good, run_id=good["research"]["run_id"][:-1]),
        _referring(good, book_sha256=good["research"]["book_sha256"] + "0"),
        _referring(good, receipt_canonical_sha256=None),
        _referring(good, book_sha256="g" * 64),
        # The checked order had no limit, and no recorded sequence is this large.
        {**good, "limit": "101"},
        {**good, "sequence": 2**63},
    ]
    for body in hostile:
        status, headers, answer = _study(app, csrf, session, body)
        assert (status, headers["cache-control"], answer) == (400, "no-store", {"code": "invalid_depth_scenario"}), body
    # A key repeated inside the reference, and a body over the route's limit.
    repeated = json.dumps(good)[:-2] + ', "job_id": "other"}}'
    assert _post_raw(app, csrf, session, repeated.encode())[0::2] == (400, {"code": "invalid_depth_scenario"})
    padded = _referring(good, job_id="x" * 3000)
    assert _study(app, csrf, session, padded)[0::2] == (413, {"code": "depth_request_too_large"})
    # The gate comes first: no CSRF token, no study.
    status, _hdrs, body, _ = _post_json(app, PATH, good, headers=_auth_headers("", session))
    assert (status, json.loads(body)) == (403, {"detail": "csrf required"})


def test_a_research_study_reads_the_run_and_the_archive_off_the_event_loop(home, run, monkeypatch):
    app, csrf, session, job = run
    _record(home, _book(monkeypatch, ASKS, BIDS), OPEN - 500)
    request = _carried(_check(app, session, job))
    # The test harness runs the event loop on this thread.
    loop_thread = threading.current_thread()
    on_loop: list[bool] = []
    compare, connect = research_depth.compare, ObservationStore._connect

    def compared(*args):
        on_loop.append(threading.current_thread() is loop_thread)
        return compare(*args)

    def tracked(self):
        on_loop.append(threading.current_thread() is loop_thread)
        return connect(self)

    monkeypatch.setattr(research_depth, "compare", compared)
    monkeypatch.setattr(ObservationStore, "_connect", tracked)

    status, _hdrs, row = _study(app, csrf, session, {**request, "sensitivity": STUDY})

    assert status == 200 and row["research"]["job_id"] == job
    assert len(on_loop) >= 3 and not any(on_loop)
