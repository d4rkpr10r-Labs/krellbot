"""On request, the depth study lists the pair's latest 64 recordings as they were recorded (M-04b, ADR 0717).

The recorder's status lists only the newest five recordings of a pair, while a study may use any of the
latest 64. The list is one bounded read of the archive's primary key: each recording's place, time and
gap kind, oldest first, with gaps, failed reads and clock steps left as they are. No book is parsed, so an
unreadable book is listed and refuses only itself when chosen. Every book here is synthetic local data,
never market data.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import pytest

from krellbot.application.observation_store import ObservationStore
from krellbot.data import spot_books
from tests.test_ns06_api import TEST_PORT, _post_json, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session
from tests.test_paper_vs_replay_attribution import _build_app
from tests.test_public_spot_books import COINBASE
from tests.test_research_recorded_depth import ARCHIVE, _archive_dir, _archive_link, _archive_pipe, _within
from tests.test_research_trace_fills import _get, _read_headers

PATH = "/api/v1/paper/depth-fill/snapshots"
QUERY = "?venue=coinbase&pair=ETH-USD"
AT = 1789999900000


@pytest.fixture
def served(home: Path, monkeypatch):
    """An app, its session, and a function that records Coinbase ETH-USD rows as the recorder writes them."""
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(COINBASE).encode())
    sample = spot_books.observe("coinbase", "ETH-USD")
    assert sample["status"] == "observed"

    def record(at: int, *, gap: str | None = None, now_ms: int | None = None) -> None:
        book = None if gap in ("provider_unavailable", "read_failed") else {**sample, "observed_ms": at}
        assert ObservationStore(home).append(
            "spot-coinbase",
            "ETH-USD",
            sample=book,
            gap=gap,
            observed_ms=at,
            next_due_ms=at + 15_000,
            expires_ms=None,
            rules_digest=None,
            now_ms=now_ms,
        )

    record.app, record.csrf, record.session = app, csrf, session
    return record


def _listed(record, query: str = QUERY, headers=None):
    return _get(record.app, PATH + query, headers if headers is not None else _read_headers(record.session))


def _tree(home: Path) -> dict[str, bytes]:
    return {path.relative_to(home).as_posix(): path.read_bytes() for path in home.rglob("*") if path.is_file()}


def _seventy(record) -> list[dict]:
    """Seventy recordings with two failed reads, a missed interval and a clock that stepped back."""
    expected = []
    for sequence in range(1, 71):
        at = AT + 15_000 * sequence
        gap = {10: "provider_unavailable", 20: "read_failed", 30: "missed_interval"}.get(sequence)
        if sequence == 40:
            # The clock stepped back 20 s: this row follows the one before in sequence with an earlier time.
            at -= 35_000
            record(at, now_ms=at)
        else:
            record(at, gap=gap)
        expected.append({"sequence": sequence, "observed_ms": at, "gap": gap})
    return expected


def test_the_latest_64_recordings_are_listed_oldest_first_as_they_were_recorded(home, served):
    expected = _seventy(served)
    before = _tree(home)

    status, headers, body = _listed(served)

    assert (status, headers["cache-control"]) == (200, "no-store")
    assert body == {"schema_version": "1", "venue": "coinbase", "pair": "ETH-USD", "snapshots": expected[6:]}
    # The stepped row keeps its own time, earlier than the row before it, and its place.
    stepped = body["snapshots"][33]
    assert stepped["sequence"] == 40 and stepped["observed_ms"] < body["snapshots"][32]["observed_ms"]
    assert _tree(home) == before


def test_the_list_is_one_read_of_at_most_64_rows_through_the_primary_key(home, served):
    _seventy(served)
    statements: list[tuple[str, tuple]] = []
    connect = ObservationStore._connect

    class Recorded:
        def __init__(self, conn):
            self.conn = conn

        def execute(self, sql, params=()):
            statements.append((sql, tuple(params)))
            return self.conn.execute(sql, params)

        def close(self):
            self.conn.close()

    def recorded(self):
        return Recorded(connect(self))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ObservationStore, "_connect", recorded)
        assert len(_listed(served)[2]["snapshots"]) == 64

    reads = [(sql, params) for sql, params in statements if "LIMIT 0" not in sql]
    assert len(reads) == 1
    sql, params = reads[0]
    assert params == ("spot-coinbase", "ETH-USD", 64) and "sample" not in sql
    with closing(sqlite3.connect(ObservationStore(home).path)) as db:
        plan = " ".join(row[3] for row in db.execute("EXPLAIN QUERY PLAN " + sql, params))
    assert "USING PRIMARY KEY" in plan and "TEMP B-TREE" not in plan and not plan.startswith("SCAN"), plan


def test_a_recording_in_progress_is_not_listed_until_it_is_committed(home, served):
    _seventy(served)
    with closing(sqlite3.connect(ObservationStore(home).path, isolation_level=None)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute(
            "INSERT INTO observation_v1 VALUES ('spot-coinbase','ETH-USD',71,?,?,NULL,NULL,'read_failed',NULL)",
            (AT + 15_000 * 71, AT + 15_000 * 72),
        )
        status, _headers, body = _listed(served)
        writer.execute("ROLLBACK")

    assert status == 200 and [row["sequence"] for row in body["snapshots"]] == list(range(7, 71))


def test_a_listed_snapshot_that_leaves_the_latest_64_is_refused_never_swapped(home, served):
    _seventy(served)
    oldest = _listed(served)[2]["snapshots"][0]
    order = {"venue": "coinbase", "pair": "ETH-USD", "side": "buy", "quantity": "1", "limit": None}
    headers = _auth_headers(served.csrf, served.session)

    status, _hdrs, body, _ = _post_json(
        served.app, "/api/v1/paper/depth-fill", {**order, "sequence": 7}, headers=headers
    )
    assert status == 200 and json.loads(body)["observed_ms"] == oldest["observed_ms"]
    # The recorder writes on: sequence 7 is no longer among the latest 64, so the same choice is refused.
    served(AT + 15_000 * 71)
    status, _hdrs, body, _ = _post_json(
        served.app, "/api/v1/paper/depth-fill", {**order, "sequence": 7}, headers=headers
    )
    assert (status, json.loads(body)) == (409, {"code": "recorded_depth_unavailable"})
    assert _listed(served)[2]["snapshots"][0]["sequence"] == 8


def test_an_unreadable_book_is_listed_as_recorded_and_refuses_only_itself(home, served):
    for n in range(3):
        served(AT + 15_000 * n)
    with closing(sqlite3.connect(ObservationStore(home).path)) as db, db:
        db.execute("UPDATE observation_v1 SET sample='{' WHERE provider='spot-coinbase' AND sequence=2")

    status, _headers, body = _listed(served)

    assert status == 200 and [(row["sequence"], row["gap"]) for row in body["snapshots"]] == [
        (1, None),
        (2, None),
        (3, None),
    ]


def test_a_gap_kind_this_version_does_not_know_is_listed_but_a_time_that_is_no_number_refuses_the_list(home, served):
    for n in range(2):
        served(AT + 15_000 * n)
    with closing(sqlite3.connect(ObservationStore(home).path)) as db, db:
        db.execute("UPDATE observation_v1 SET gap='paused_by_a_later_version', sample=NULL WHERE sequence=2")

    assert [row["gap"] for row in _listed(served)[2]["snapshots"]] == [None, "paused_by_a_later_version"]

    with closing(sqlite3.connect(ObservationStore(home).path)) as db, db:
        db.execute("UPDATE observation_v1 SET observed_ms='soon' WHERE sequence=1")
    status, headers, body = _listed(served)
    assert (status, headers["cache-control"], body) == (409, "no-store", {"code": "recorded_depth_unavailable"})


@pytest.mark.parametrize(
    "damage",
    [
        pytest.param("UPDATE observation_v1 SET sequence='second' WHERE sequence=2", id="a place that is no number"),
        pytest.param("UPDATE observation_v1 SET gap=x'7061757365' WHERE sequence=2", id="a gap kind that is no text"),
        pytest.param(
            "UPDATE observation_v1 SET sequence='second', gap=x'7061757365' WHERE sequence=2", id="both in one row"
        ),
    ],
)
def test_a_listed_row_whose_place_or_gap_kind_is_damaged_refuses_the_list(home, served, damage):
    for n in range(3):
        served(AT + 15_000 * n)
    with closing(sqlite3.connect(ObservationStore(home).path)) as db, db:
        db.execute(damage)

    status, headers, body = _listed(served)

    assert (status, headers["cache-control"], body) == (409, "no-store", {"code": "recorded_depth_unavailable"})


@pytest.mark.parametrize(
    "damage",
    [
        pytest.param(_archive_dir, id="a folder"),
        pytest.param(_archive_pipe, id="a named pipe"),
        pytest.param(_archive_link, id="a link"),
    ],
)
def test_an_archive_that_is_not_a_regular_file_is_never_opened_and_the_list_is_refused(home, served, damage):
    # As the Research check treats it (ADR 0715): a pipe would block the read, and a link or folder is no
    # archive this workstation keeps.
    damage(home)

    status, headers, body = _within(lambda: _listed(served), home / ARCHIVE)

    assert (status, headers["cache-control"], body) == (409, "no-store", {"code": "recorded_depth_unavailable"})


def test_a_pair_with_no_recordings_lists_none_and_a_missing_archive_is_refused(home, served):
    status, headers, body = _listed(served)
    assert (status, headers["cache-control"], body) == (409, "no-store", {"code": "recorded_depth_unavailable"})
    served(AT)

    status, _headers, body = _listed(served, "?venue=coinbase&pair=BTC-USD")

    assert (status, body["snapshots"]) == (200, [])


def test_the_list_meets_the_session_origin_and_host_gate_and_odd_requests_before_any_read(home, served, monkeypatch):
    served(AT)
    monkeypatch.setattr(ObservationStore, "_connect", lambda _self: pytest.fail("archive opened"))
    host, cookie = _read_headers(served.session)

    assert _listed(served, headers=[host])[0::2] == (403, {"detail": "session required"})
    assert _listed(served, headers=[host, cookie, ("Origin", "https://evil.example")])[0::2] == (
        403,
        {"detail": "origin not loopback"},
    )
    assert _listed(served, headers=[("Host", "evil.example"), cookie])[0::2] == (403, {"detail": "loopback only"})
    for query in (
        "",
        "?venue=coinbase",
        "?pair=ETH-USD",
        "?venue=coinbase&pair=ETH-USD&limit=1000",
        "?venue=coinbase&venue=kraken&pair=ETH-USD",
        "?venue=coinbase&pair=ETH%2FUSD",
        "?venue=binance&pair=ETH-USD",
        "?venue=coinbase&pair=" + "A" * 300,
    ):
        status, headers, body = _listed(served, query)
        assert (status, headers["cache-control"], body) == (400, "no-store", {"code": "invalid_depth_snapshots"}), query
    # A body on a read is refused too.
    status, _hdrs, raw, _ = asgi_call(
        served.app,
        method="GET",
        path=PATH + QUERY,
        body=b"{}",
        headers=[("Host", f"127.0.0.1:{TEST_PORT}"), cookie, ("Content-Length", "2")],
    )
    assert (status, json.loads(raw)) == (400, {"code": "invalid_depth_snapshots"})
    methods = {route.path: route.methods for route in served.app.routes if hasattr(route, "methods")}
    assert methods[PATH] == {"GET"}


def test_the_list_is_read_off_the_event_loop(home, served, monkeypatch):
    served(AT)
    # The test harness runs the event loop on this thread.
    loop_thread = threading.current_thread()
    on_loop: list[bool] = []
    connect = ObservationStore._connect

    def tracked(self):
        on_loop.append(threading.current_thread() is loop_thread)
        return connect(self)

    monkeypatch.setattr(ObservationStore, "_connect", tracked)

    assert _listed(served)[0] == 200
    assert on_loop and not any(on_loop)
