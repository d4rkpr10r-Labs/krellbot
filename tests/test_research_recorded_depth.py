"""A Research fill beside the order book recorded at its bar's open (M-03b, ADR 0715).

Every candle and book here is synthetic local data, never market data, and every figure is a backtest
fixture, never market performance. Books reach the archive through the capture's own parser with the
exchange read replaced, so nothing leaves the test.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from krellbot.api.jobs import compute_run_id, receipt_canonical_sha256
from krellbot.application import research_depth
from krellbot.application.observation_store import ObservationStore
from krellbot.data import spot_books
from tests.test_ns06_api import TEST_PORT
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _submit_job
from tests.test_research_trace_fills import (
    ENTRY_THEN_EXIT_BARS,
    _get,
    _read_headers,
    _submit_entry_candle_stop_job,
    _wait_terminal,
    _write_inputs,
)

# Bar 3 of the entry-candle-stop run: a buy at its open, then a stop on the same bar.
OPEN = 10_800_000
QTY = "99.60129601"
PRICE = "100.3000"
ASKS = [("100", "1.5"), ("101", "0.5")]
BIDS = [("99", "8")]
ARCHIVE = Path("markets") / "observations-v1.sqlite3"
# A resting long stopped on a later bar: its only leg there is the stop.
LATER_STOP_BARS = (
    (0, "90", "90", "90", "90"),
    (3_600_000, "90", "90", "90", "90"),
    (7_200_000, "90", "100", "90", "100"),
    (10_800_000, "100", "106", "99", "105"),
    (14_400_000, "105", "105", "80", "85"),
)


@pytest.fixture
def served(home: Path):
    """One app over ``home`` and its session: ``(app, csrf, session)``."""
    app = _build_app(home)
    return (app, *_bootstrap_session(app))


@pytest.fixture
def run(home: Path, served):
    """A succeeded entry-candle-stop backtest: ``(app, job id, read headers)``."""
    app, csrf, session = served
    return app, _submit_entry_candle_stop_job(home, app, csrf, session), _read_headers(session)


def _job(home: Path, served, bars, name: str) -> str:
    """Another succeeded backtest of the synthetic pack on ``bars``, with the same costs."""
    app, csrf, session = served
    directory = home / name
    directory.mkdir()
    pack, csv = _write_inputs(directory, bars)
    request = {"correlation_id": name, "pack_path": str(pack), "dataset_csv": str(csv), "venue": "kraken"}
    status, job = _submit_job(app, csrf, session, {**request, "fee_bps": 10, "slippage_bps": 20, "slippage_mult": 1.5})
    assert status == 200, job
    assert _wait_terminal(app, csrf, session, job["id"])["state"] == "succeeded"
    return job["id"]


def _book(monkeypatch, asks, bids, pair: str = "SUIUSD") -> dict:
    """A Kraken book as the capture parses one, from a replaced public read."""
    data = {"asks": [[p, q, 1] for p, q in asks], "bids": [[p, q, 1] for p, q in bids]}
    wire = json.dumps({"error": [], "result": {pair: data}}).encode()
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: wire)
    sample = spot_books.observe("kraken", pair)
    assert sample["status"] == "observed"
    return sample


def _record(home: Path, sample: dict | None, at: int, *, gap=None, now_ms=None, pair: str = "SUIUSD") -> None:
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
        now_ms=now_ms,
    )


def _depth(app, job: str, headers, bar: object = OPEN, query: str = ""):
    return _get(app, f"/api/v1/jobs/{job}/recorded-depth/{bar}{query}", headers)


def _refused(app, job: str, headers, bar: object = OPEN) -> str:
    status, hdrs, body = _depth(app, job, headers, bar)
    assert (status, hdrs["cache-control"], body["code"]) == (409, "no-store", "depth_comparison_unavailable"), body
    assert set(body) == {"schema_version", "code", "reason", "message"}
    return body["reason"]


def _unknown(app, job: str, headers, bar: object = OPEN) -> dict:
    status, hdrs, body = _depth(app, job, headers, bar)
    assert (status, hdrs["cache-control"], body["status"]) == (200, "no-store", "unknown"), body
    assert body["fill"] is None and body["unused"] is None
    return body


def _tree(home: Path) -> dict[str, bytes]:
    return {path.relative_to(home).as_posix(): path.read_bytes() for path in home.rglob("*") if path.is_file()}


def _reopen(home: Path):
    """The same home after a restart: a new app restores its jobs from disk."""
    app = _build_app(home)
    return app, _read_headers(_bootstrap_session(app)[1])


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


def _side_car(home: Path, kind: str, job: str) -> Path:
    return home / f"research-{kind}" / f"{job}.json"


# ---------------------------------------------------------------------------
# The comparison
# ---------------------------------------------------------------------------


def test_an_opening_buy_walks_the_newest_book_at_or_before_its_open_at_the_runs_fee(home, run, monkeypatch):
    app, job, headers = run
    _record(home, _book(monkeypatch, ASKS, BIDS), OPEN - 500)
    # Deep books a millisecond after the open, and on another pair at the open, are never read.
    _record(home, _book(monkeypatch, [("1", "1000000")], [("0.5", "1000000")]), OPEN + 1)
    _record(home, _book(monkeypatch, [("1", "1000000")], [("0.5", "1")], "ETHUSD"), OPEN, pair="ETHUSD")
    stored_leg = _get(app, f"/api/v1/jobs/{job}/fills", headers)[2]["fills"][str(OPEN)][0]
    record = json.loads((home / "research-jobs" / f"{job}.json").read_bytes())["run"]
    before = _tree(home)

    status, hdrs, body = _depth(app, job, headers)

    assert (status, hdrs["cache-control"]) == (200, "no-store")
    assert {key: body[key] for key in ("job_id", "bar_ts", "venue", "pair", "fee_bps")} == {
        "job_id": job,
        "bar_ts": OPEN,
        "venue": "kraken",
        "pair": "SUIUSD",
        "fee_bps": 10,
    }
    assert (body["run_id"], body["receipt_canonical_sha256"]) == (record["run_id"], record["receipt_canonical_sha256"])
    assert body["order"] == {"side": "buy", "quantity": QTY, "price": PRICE}
    assert body["order"] == {"side": stored_leg["side"], "quantity": stored_leg["qty"], "price": stored_leg["price"]}
    # The stop later on the bar is left out, and nothing about it changes.
    assert body["stop_excluded"] is True
    assert (body["status"], body["reason"]) == ("compared", None)
    assert body["fill"] == {
        "status": "partial",
        "requested": QTY,
        "filled": "2.00000000",
        "remaining": "97.60129601",
        "unfilled_because": "end_of_recorded_depth",
        "fee": "0.2005",
        "notional": "200.5",
        "legs": [
            {"price": "100", "quantity": "1.5", "fee": "0.15"},
            {"price": "101", "quantity": "0.5", "fee": "0.0505"},
        ],
    }
    # Five units of 200 a level would leave volume; here the order took every recorded ask.
    assert body["unused"] == "0"
    book = body["book"]
    assert {key: book[key] for key in ("sequence", "observed_ms", "age_ms", "truncated")} == {
        "sequence": 1,
        "observed_ms": OPEN - 500,
        "age_ms": 500,
        "truncated": False,
    }
    assert len(book["book_sha256"]) == 64
    assert body["fill_model"]["id"] == "depth_constrained"
    # Read only: no file in the home changes, the stop keeps the backtest's quantity, and a restart answers the same.
    assert _tree(home) == before
    assert _get(app, f"/api/v1/jobs/{job}/fills", headers)[2]["fills"][str(OPEN)][1]["qty"] == QTY
    again, again_headers = _reopen(home)
    assert _depth(again, job, again_headers)[2] == body


def test_an_opening_sell_walks_the_bids_and_reports_the_volume_it_left(home, served, monkeypatch):
    app, _csrf, session = served
    headers = _read_headers(session)
    job = _job(home, served, ENTRY_THEN_EXIT_BARS, "exit")
    sell_open = 18_000_000
    _record(home, _book(monkeypatch, [("97", "5")], [("96", "60.5"), ("95", "200")]), sell_open - 15_000)

    status, _hdrs, body = _depth(app, job, headers, sell_open)

    assert status == 200 and body["order"]["side"] == "sell" and body["stop_excluded"] is False
    fill = body["fill"]
    assert (fill["status"], fill["filled"], fill["remaining"], fill["unfilled_because"]) == (
        "filled",
        QTY,
        "0.00000000",
        None,
    )
    assert Decimal(fill["notional"]) == Decimal(96) * Decimal("60.5") + Decimal(95) * (Decimal(QTY) - Decimal("60.5"))
    assert Decimal(fill["fee"]) == Decimal(fill["notional"]) * 10 / 10000
    # Only the bids it walked count: the asks are another side.
    assert body["unused"] == format(Decimal(200) - (Decimal(QTY) - Decimal("60.5")), "f")
    assert body["book"]["age_ms"] == 15_000


@pytest.mark.parametrize(
    ("recorded", "reason", "age"),
    [
        pytest.param([OPEN], None, 0, id="recorded exactly at the open"),
        pytest.param([OPEN - 15_000], None, 15_000, id="exactly 15 s before the open"),
        pytest.param([OPEN - 15_001], "stale", 15_001, id="a millisecond over 15 s before"),
        pytest.param([OPEN + 1], "not_recorded", None, id="a millisecond after the open"),
        pytest.param([], "not_recorded", None, id="no archive at all"),
        pytest.param([OPEN - 15_000, OPEN + 1], None, 15_000, id="a book after the open never replaces one before"),
    ],
)
def test_only_a_book_recorded_at_or_before_the_open_and_at_most_15_s_old_counts(
    home, run, monkeypatch, recorded, reason, age
):
    app, job, headers = run
    sample = _book(monkeypatch, ASKS, BIDS)
    for at in recorded:
        _record(home, sample, at)

    status, _hdrs, body = _depth(app, job, headers)

    assert status == 200 and body["reason"] == reason
    if reason is None:
        assert body["status"] == "compared" and body["book"]["age_ms"] == age
    elif reason == "stale":
        assert body["book"] == {"sequence": 1, "observed_ms": OPEN - age, "age_ms": age} and body["fill"] is None
    else:
        assert body["book"] is None and body["fill"] is None


def test_a_gap_at_the_open_is_unknown_and_an_older_book_never_stands_in(home, run, monkeypatch):
    app, job, headers = run
    sample = _book(monkeypatch, ASKS, BIDS)
    _record(home, sample, OPEN - 9_000)
    _record(home, None, OPEN - 2_000, gap="read_failed")

    assert _unknown(app, job, headers)["reason"] == "gap"


def test_an_old_failed_read_at_the_open_is_a_gap_and_is_never_named_as_a_book(home, run, monkeypatch):
    app, job, headers = run
    sample = _book(monkeypatch, ASKS, BIDS)
    _record(home, sample, OPEN - 35_000)
    _record(home, None, OPEN - 20_000, gap="read_failed")

    body = _unknown(app, job, headers)

    assert (body["reason"], body["book"]) == ("gap", None)


def test_a_book_beside_a_missed_interval_is_still_the_book_at_the_open(home, run, monkeypatch):
    app, job, headers = run
    sample = _book(monkeypatch, ASKS, BIDS)
    _record(home, sample, OPEN - 60_000)
    _record(home, sample, OPEN - 2_000, gap="missed_interval")

    status, _hdrs, body = _depth(app, job, headers)

    assert status == 200 and body["status"] == "compared" and body["book"]["sequence"] == 2


@pytest.mark.parametrize(
    "rows",
    [
        # (observed_ms, now_ms): a now_ms earlier than the last row lets the clock step back.
        pytest.param([(OPEN - 5_000, None), (OPEN - 8_000, OPEN - 8_000)], id="stepped back just after the book"),
        pytest.param([(OPEN + 20_000, None), (OPEN - 3_000, OPEN - 3_000)], id="stepped back just before the book"),
        pytest.param(
            [(OPEN - 9_000, None), (OPEN + 5_000, None), (OPEN - 4_000, OPEN - 4_000)],
            id="a row stepped back between the book and the open",
        ),
        pytest.param(
            [(OPEN - 300_000, None), (OPEN - 600_000, OPEN - 600_000), (OPEN - 3_000, None)],
            id="stepped back two recordings before the book",
        ),
        pytest.param(
            [(OPEN - 2_000, None), (OPEN + 30_000, None), (OPEN + 10_000, OPEN + 10_000)],
            id="a row after the open stepped back before the next one",
        ),
        pytest.param(
            [(OPEN - 40_000, None), (OPEN - 45_000, OPEN - 45_000), (OPEN - 30_000, None), (OPEN - 3_000, None)],
            id="stepped back a few recordings before the book",
        ),
        pytest.param(
            [(OPEN - 3_000, None), (OPEN + 12_000, None), (OPEN + 27_000, None), (OPEN + 20_000, OPEN + 20_000)],
            id="stepped back a few recordings after the book",
        ),
        pytest.param(
            [(OPEN - 20_000, None), (OPEN - 3_000, None)]
            + [(OPEN + 12_000 + 15_000 * k, None) for k in range(70)]
            + [(OPEN - 10_000, OPEN - 10_000)],
            id="a much later row stepped back to just before the book",
        ),
        pytest.param(
            [(OPEN - 3_000, None)]
            + [(OPEN + 12_000 + 15_000 * k, None) for k in range(70)]
            + [(OPEN + 5_000, OPEN + 5_000)],
            id="a much later row stepped back to just after the open",
        ),
    ],
)
def test_a_clock_that_stepped_back_near_the_open_leaves_the_outcome_unknown(home, run, monkeypatch, rows):
    app, job, headers = run
    sample = _book(monkeypatch, ASKS, BIDS)
    for at, now in rows:
        _record(home, sample, at, now_ms=now)

    assert _unknown(app, job, headers)["reason"] == "gap"


@pytest.mark.parametrize(("back", "seen"), [(63, True), (64, False)])
def test_a_clock_step_is_seen_up_to_63_recordings_before_the_book(home, run, monkeypatch, back, seen):
    app, job, headers = run
    sample = _book(monkeypatch, ASKS, BIDS)
    book = 70
    times = [OPEN - 3_000 - 15_000 * (book - n) for n in range(1, book + 1)]
    # The row ``back`` recordings before the book is stamped between the two before it: its clock stepped back.
    stepped = book - back
    times[stepped - 1] = times[stepped - 3] + 7_500
    for n, at in enumerate(times, start=1):
        _record(home, sample, at, now_ms=at if n == stepped else None)

    status, _hdrs, body = _depth(app, job, headers)

    assert status == 200
    if seen:
        assert (body["status"], body["reason"], body["book"]) == ("unknown", "gap", None)
    else:
        assert (body["status"], body["book"]["sequence"]) == ("compared", book)


def test_two_rows_at_one_time_leave_the_outcome_unknown(home, run, monkeypatch):
    app, job, headers = run
    sample = _book(monkeypatch, ASKS, BIDS)
    # The store's own schema refuses this; an archive made without that rule must not pick one at random.
    path = home / ARCHIVE
    path.parent.mkdir(parents=True)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE observation_v1 (provider TEXT, market_id TEXT, sequence INTEGER, observed_ms INTEGER,"
            " next_due_ms INTEGER, expires_ms INTEGER, rules_digest TEXT, gap TEXT, sample TEXT)"
        )
        for sequence in (1, 2):
            row = {**sample, "observed_ms": OPEN - 1_000}
            text = json.dumps(row, sort_keys=True, separators=(",", ":"))
            conn.execute(
                "INSERT INTO observation_v1 VALUES (?,?,?,?,?,?,?,?,?)",
                ("spot-kraken", "SUIUSD", sequence, OPEN - 1_000, OPEN + 14_000, None, None, None, text),
            )
    conn.close()

    assert _unknown(app, job, headers)["reason"] == "gap"


def test_a_long_archive_is_read_around_the_open_only(home, run, monkeypatch):
    app, job, headers = run
    sample = _book(monkeypatch, ASKS, BIDS)
    for at in range(OPEN - 80 * 15_000, OPEN + 80 * 15_000, 15_000):
        _record(home, sample, at)

    status, _hdrs, body = _depth(app, job, headers)

    assert status == 200 and body["status"] == "compared"
    assert (body["book"]["sequence"], body["book"]["age_ms"]) == (81, 0)


def test_every_read_of_the_archive_shares_one_read_transaction(home, run, monkeypatch):
    app, job, headers = run
    _record(home, _book(monkeypatch, ASKS, BIDS), OPEN - 1_000)
    connect, opened = ObservationStore._connect, []

    class Watched:
        def __init__(self, conn: sqlite3.Connection) -> None:
            self.conn, self.statements = conn, []

        def execute(self, sql: str, *args):
            self.statements.append((sql, self.conn.in_transaction))
            return self.conn.execute(sql, *args)

        def close(self) -> None:
            self.conn.close()

    def watched(store: ObservationStore) -> Watched:
        opened.append(Watched(connect(store)))
        return opened[-1]

    monkeypatch.setattr(ObservationStore, "_connect", watched)

    assert _depth(app, job, headers)[2]["status"] == "compared"
    # The store checks its schema on a connection of its own; the pair's rows are all read on one other, inside
    # one transaction, so a write between two reads is never half seen.
    [conn] = [watched for watched in opened if any("provider=?" in sql for sql, _begun in watched.statements)]
    assert conn.statements[0] == ("BEGIN", False) and len(conn.statements) > 2
    assert all(sql.startswith("SELECT") and begun for sql, begun in conn.statements[1:])


def test_a_stop_first_on_the_bar_is_unknown_because_its_time_inside_the_bar_is(home, served, monkeypatch):
    app, _csrf, session = served
    headers = _read_headers(session)
    job = _job(home, served, LATER_STOP_BARS, "stop")
    _record(home, _book(monkeypatch, ASKS, BIDS), 14_400_000 - 1_000)

    body = _unknown(app, job, headers, 14_400_000)

    assert body["reason"] == "stop_timing" and body["book"] is None
    assert body["order"] == {"side": "sell", "quantity": QTY, "price": "89.73000"}


def test_a_book_cut_at_50_levels_is_said_to_be_cut(home, run, monkeypatch):
    app, job, headers = run
    asks = [(str(100 + level), "1") for level in range(51)]
    _record(home, _book(monkeypatch, asks, BIDS), OPEN - 1_000)

    status, _hdrs, body = _depth(app, job, headers)

    assert status == 200 and body["book"]["truncated"] is True
    assert (body["fill"]["filled"], body["fill"]["unfilled_because"]) == ("50.00000000", "end_of_recorded_depth")
    assert len(body["fill"]["legs"]) == 50


@pytest.mark.parametrize(
    ("qty", "reason"),
    [
        pytest.param("0.00000001", None, id="the smallest quantity the engine records"),
        pytest.param("999999999999", None, id="the largest whole quantity the walk takes"),
        pytest.param("1000000000000", "order_out_of_range", id="a quantity the walk cannot take"),
        pytest.param("1." + "1" * 19, "order_out_of_range", id="more decimal places than a book has"),
    ],
)
def test_tiny_and_huge_quantities_are_walked_exactly_or_said_to_be_out_of_range(home, run, monkeypatch, qty, reason):
    app, job, headers = run
    _record(home, _book(monkeypatch, [("100", "999999999999")], BIDS), OPEN - 1_000)
    path = _side_car(home, "fills", job)
    stored = json.loads(path.read_bytes())
    stored["fills"][str(OPEN)][0]["qty"] = qty
    path.write_text(json.dumps(stored), encoding="utf-8")

    status, _hdrs, body = _depth(app, job, headers)

    assert status == 200 and body["reason"] == reason and body["order"]["quantity"] == qty
    if reason is None:
        assert body["fill"]["filled"] == qty and Decimal(body["fill"]["remaining"]) == 0
        assert Decimal(body["fill"]["fee"]) == Decimal(qty) * 100 * 10 / 10000


@pytest.mark.parametrize("fee_bps", [-1, 10_001])
def test_a_fee_rate_the_walk_cannot_take_is_said_to_be_out_of_range(home, run, monkeypatch, fee_bps):
    _app, job, _headers = run
    _record(home, _book(monkeypatch, ASKS, BIDS), OPEN - 1_000)

    def charge(stored: dict) -> None:
        stored["run"]["inputs"]["fee_bps"] = fee_bps
        stored["result"]["legacy_receipt"]["fee_bps"] = fee_bps

    _edit(home, job, charge, reseal=True)
    # Its costs record names that receipt, as one written with it would.
    digest = json.loads((home / "research-jobs" / f"{job}.json").read_bytes())["run"]["receipt_canonical_sha256"]
    _rewrite(lambda doc: doc.update(receipt_canonical_sha256=digest))(_side_car(home, "costs", job))
    app, headers = _reopen(home)

    body = _unknown(app, job, headers)

    assert (body["reason"], body["fee_bps"], body["book"]) == ("fee_out_of_range", fee_bps, None)


# ---------------------------------------------------------------------------
# The route's gate, its order and its refusals
# ---------------------------------------------------------------------------


def test_the_check_needs_a_session_a_loopback_origin_and_a_loopback_host(home, run, monkeypatch):
    app, job, headers = run
    host, cookie = headers
    calls = []
    monkeypatch.setattr(research_depth, "compare", lambda *args: calls.append(args))

    assert _depth(app, job, [host])[0::2] == (403, {"detail": "session required"})
    assert _depth(app, job, [host, ("Cookie", "krellbot_session=invented")])[0::2] == (
        403,
        {"detail": "session required"},
    )
    assert _depth(app, job, [host, cookie, ("Origin", "https://evil.example")])[0::2] == (
        403,
        {"detail": "origin not loopback"},
    )
    assert _depth(app, job, [("Host", "evil.example"), cookie])[0::2] == (403, {"detail": "loopback only"})
    assert _depth(app, job, [("Host", f"127.0.0.1:{TEST_PORT + 1}"), cookie])[0] == 403
    assert calls == []
    methods = {route.path: route.methods for route in app.routes if hasattr(route, "methods")}
    assert methods["/api/v1/jobs/{job_id}/recorded-depth/{bar_ts}"] == {"GET"}


def test_the_bar_time_and_the_job_are_checked_before_anything_is_read(home, run, monkeypatch):
    app, job, headers = run
    calls = []
    monkeypatch.setattr(research_depth, "compare", lambda *args: calls.append(args))

    for bar in ("-1", "01", "1.5", "1e3", "x", "1" * 16, "%20"):
        status, hdrs, body = _depth(app, job, headers, bar)
        assert (status, hdrs["cache-control"], body["code"]) == (400, "no-store", "invalid_depth_request"), bar
    status, hdrs, body = _depth(app, job, headers, query="?price=123")
    assert (status, body["code"]) == (400, "invalid_depth_request")
    status, hdrs, body = _depth(app, "no-such-job", headers)
    assert (status, hdrs["cache-control"], body) == (404, "no-store", {"code": "not_found", "message": "job not found"})
    assert calls == []


def test_the_check_runs_in_a_worker_thread(home, run, monkeypatch):
    app, job, headers = run
    loop_thread = threading.get_ident()
    seen: list[int] = []
    check = research_depth.compare

    def recorded(*args):
        seen.append(threading.get_ident())
        return check(*args)

    monkeypatch.setattr(research_depth, "compare", recorded)

    assert _depth(app, job, headers)[0] == 200
    assert len(seen) == 1 and seen[0] != loop_thread


def test_a_bar_without_exactly_one_row_or_a_fill_is_refused(home, run):
    app, job, headers = run

    assert _refused(app, job, headers, 999) == "no_bar"
    assert _refused(app, job, headers, 0) == "no_fill"
    _edit(home, job, lambda stored: stored["result"]["trace"].append(dict(stored["result"]["trace"][-1])))
    app, headers = _reopen(home)
    assert _refused(app, job, headers) == "repeated_time"


def _declare(low: int, high: int):
    def change(stored: dict) -> None:
        stored["run"]["inputs"]["holdout_from_ms"], stored["run"]["inputs"]["holdout_to_ms"] = low, high

    return change


def _confirmation(stored: dict) -> None:
    stored["run"]["request"]["confirmation"] = True


def _revealed(stored: dict) -> None:
    stored["run"]["holdout_reveal"] = {"recorded": True, "count": 1}


@pytest.mark.parametrize(
    ("change", "reseal", "reason"),
    [
        pytest.param(_confirmation, False, "holdout", id="a confirmation run"),
        pytest.param(_revealed, False, "holdout", id="a recorded reveal"),
        pytest.param(_declare(OPEN, OPEN + 3_600_000), True, "holdout", id="a bar inside the declared holdout"),
        pytest.param(_declare(OPEN - 3_600_000, OPEN), True, "holdout", id="a bar at the declared holdout's end"),
        pytest.param(_declare(OPEN + 3_600_000, OPEN + 7_200_000), True, None, id="a holdout after the bar"),
        pytest.param(_declare(OPEN, OPEN), False, "run_unverified", id="inputs the run id does not name"),
        pytest.param(
            lambda stored: stored["run"]["inputs"].update(holdout_from_ms=0),
            True,
            "run_unverified",
            id="half a holdout",
        ),
        pytest.param(lambda stored: stored["run"].pop("request"), False, "run_unverified", id="no request echo"),
        pytest.param(
            lambda stored: stored["result"]["legacy_receipt"].update(fee_bps=13),
            False,
            "run_unverified",
            id="a receipt that is not the digested one",
        ),
        pytest.param(
            lambda stored: stored["result"]["legacy_receipt"].update(fee_bps=13),
            True,
            "run_unverified",
            id="a receipt stating other inputs than the record",
        ),
        pytest.param(
            lambda stored: stored["result"]["legacy_receipt"].update(note="edited"),
            False,
            "run_unverified",
            id="a receipt changed outside the run inputs",
        ),
        pytest.param(
            lambda stored: (
                stored["run"]["inputs"].update(pair="SUI/USD"),
                stored["result"]["legacy_receipt"].update(pair="SUI/USD"),
            ),
            True,
            "market_unsupported",
            id="a market the recorder cannot watch",
        ),
    ],
)
def test_a_holdout_bar_or_a_record_that_does_not_check_out_is_refused(home, run, monkeypatch, change, reseal, reason):
    _app, job, _headers = run
    _record(home, _book(monkeypatch, ASKS, BIDS), OPEN)
    _edit(home, job, change, reseal=reseal)
    app, headers = _reopen(home)

    if reason is None:
        assert _depth(app, job, headers)[2]["status"] == "compared"
    else:
        assert _refused(app, job, headers) == reason


def test_an_older_receipt_that_does_not_state_every_input_is_still_checked(home, run, monkeypatch):
    _app, job, _headers = run
    _record(home, _book(monkeypatch, ASKS, BIDS), OPEN)
    _edit(home, job, lambda stored: stored["result"]["legacy_receipt"].pop("slippage_mult"), reseal=True)
    # Its costs record names that receipt, as one written with it would.
    digest = json.loads((home / "research-jobs" / f"{job}.json").read_bytes())["run"]["receipt_canonical_sha256"]
    _rewrite(lambda doc: doc.update(receipt_canonical_sha256=digest))(_side_car(home, "costs", job))
    app, headers = _reopen(home)

    assert _depth(app, job, headers)[2]["status"] == "compared"


def _write(name: str, data: bytes):
    def damage(path: Path) -> None:
        path.write_bytes(data)

    damage.__name__ = name
    return damage


def _rewrite(change):
    def damage(path: Path) -> None:
        stored = json.loads(path.read_bytes())
        change(stored)
        path.write_text(json.dumps(stored), encoding="utf-8")

    return damage


def _removed(path: Path) -> None:
    path.unlink()


def _oversized(path: Path) -> None:
    os.truncate(path, 32 * 1024 * 1024 + 1)


def _linked(path: Path) -> None:
    kept = path.with_name("kept.json")
    shutil.copyfile(path, kept)
    path.unlink()
    try:
        os.symlink(kept, path)
    except (OSError, NotImplementedError):
        pytest.skip("this system makes no symlinks here")


def _piped(path: Path) -> None:
    if not hasattr(os, "mkfifo"):
        pytest.skip("named pipes are POSIX")
    path.unlink()
    os.mkfifo(path)


def _repeated_key(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(text[:-1] + ', "job_id": "other"}', encoding="utf-8")


@pytest.mark.parametrize(
    ("kind", "damage"),
    [
        pytest.param("fills", _removed, id="no fills record"),
        pytest.param("fills", _write("damaged", b'{"fills": '), id="a damaged fills record"),
        pytest.param("fills", _repeated_key, id="a repeated key"),
        pytest.param("fills", _oversized, id="a fills record over its bound"),
        pytest.param("fills", _linked, id="a link in place of the fills record"),
        pytest.param("fills", _piped, id="a named pipe in place of the fills record"),
        pytest.param("fills", _rewrite(lambda doc: doc.update(job_id="other")), id="fills naming another job"),
        pytest.param("fills", _rewrite(lambda doc: doc["fills"][str(OPEN)].pop()), id="a leg missing"),
        pytest.param("costs", _removed, id="no costs record"),
        pytest.param("costs", _linked, id="a link in place of the costs record"),
        pytest.param(
            "costs",
            _rewrite(lambda doc: doc.update(receipt_canonical_sha256="0" * 64)),
            id="costs of another receipt",
        ),
    ],
)
def test_a_fills_record_that_is_missing_damaged_or_unbound_is_refused_promptly(home, run, monkeypatch, kind, damage):
    app, job, headers = run
    _record(home, _book(monkeypatch, ASKS, BIDS), OPEN)
    damage(_side_car(home, kind, job))

    assert _within(lambda: _refused(app, job, headers), _side_car(home, kind, job)) == "fills_unverified"


def _within(call, pipe: Path):
    """``call()``'s answer, failing if it is still waiting after 20 s; a waiting reader of ``pipe`` is released."""
    answer: list = []
    worker = threading.Thread(target=lambda: answer.append(call()), daemon=True)
    worker.start()
    worker.join(20)
    if worker.is_alive():
        if hasattr(os, "O_NONBLOCK") and pipe.exists():
            os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
        pytest.fail("the check waited on a file")
    return answer[0]


def _archive_dir(home: Path) -> None:
    (home / ARCHIVE).mkdir(parents=True)


def _archive_pipe(home: Path) -> None:
    if not hasattr(os, "mkfifo"):
        pytest.skip("named pipes are POSIX")
    (home / ARCHIVE).parent.mkdir(parents=True)
    os.mkfifo(home / ARCHIVE)


def _archive_link(home: Path) -> None:
    other = home / "elsewhere"
    ObservationStore(other)
    (home / ARCHIVE).parent.mkdir(parents=True)
    try:
        os.symlink(other / ARCHIVE, home / ARCHIVE)
    except (OSError, NotImplementedError):
        pytest.skip("this system makes no symlinks here")


def _archive_text(home: Path) -> None:
    (home / ARCHIVE).parent.mkdir(parents=True)
    (home / ARCHIVE).write_bytes(b"not an archive")


@pytest.mark.parametrize(
    "damage",
    [
        pytest.param(_archive_dir, id="a folder"),
        pytest.param(_archive_pipe, id="a named pipe"),
        pytest.param(_archive_link, id="a link"),
        pytest.param(_archive_text, id="a file that is not an archive"),
    ],
)
def test_an_archive_that_is_not_a_regular_sqlite_file_is_unknown_and_never_waits(home, run, damage):
    app, job, headers = run
    damage(home)

    body = _within(lambda: _unknown(app, job, headers), home / ARCHIVE)

    assert body["reason"] == "read_failed" and body["book"] is None


@pytest.mark.parametrize(
    ("book", "reason"),
    [
        pytest.param({"bids": [["101", "1"]]}, "invalid_book", id="a crossed book"),
        pytest.param({"asks": [["101", "1"], ["100", "1"]]}, "invalid_book", id="asks out of order"),
        pytest.param({"max_levels_per_side": 10}, "invalid_book", id="a book kept to another depth"),
        pytest.param({"padding": "x" * (256 * 1024)}, "invalid_book", id="a sample far larger than a book"),
    ],
)
def test_a_recorded_book_that_fails_its_checks_is_unknown(home, run, monkeypatch, book, reason):
    app, job, headers = run
    _record(home, {**_book(monkeypatch, ASKS, BIDS), **book}, OPEN - 1_000)

    assert _unknown(app, job, headers)["reason"] == reason


def test_a_row_whose_sample_is_not_json_is_unknown(home, run, monkeypatch):
    app, job, headers = run
    _record(home, _book(monkeypatch, ASKS, BIDS), OPEN - 1_000)
    with sqlite3.connect(home / ARCHIVE) as conn:
        conn.execute("UPDATE observation_v1 SET sample='{not json'")
    conn.close()

    assert _unknown(app, job, headers)["reason"] == "invalid_book"


@pytest.mark.parametrize(
    ("kind", "state", "reason"),
    [
        ("research.batch", "succeeded", "not_a_backtest"),
        ("research.backtest", "running", "not_finished"),
        ("research.backtest", "failed", "not_succeeded"),
    ],
)
def test_only_a_finished_single_backtest_is_compared(home, kind, state, reason):
    jobs = SimpleNamespace(get=lambda _job_id: SimpleNamespace(kind=kind, state=state))

    assert research_depth.compare(home, jobs, "job", OPEN) == (None, reason)


def test_an_archive_another_connection_holds_locked_is_unknown(home, run, monkeypatch):
    app, job, headers = run
    _record(home, _book(monkeypatch, ASKS, BIDS), OPEN - 1_000)

    def locked(_store):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(ObservationStore, "_connect", locked)

    assert _unknown(app, job, headers)["reason"] == "read_failed"
