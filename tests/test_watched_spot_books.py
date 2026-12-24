"""Watched pairs have independent local sequences and explicit failed and missed reads."""

import json
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from krellbot.application import spot_capture
from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_capture import SpotCaptureService
from krellbot.data import spot_books
from krellbot.predictions.public_http import PredictionReadError
from krellbot.run.lock import TickLock
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session
from tests.test_paper_vs_replay_attribution import _build_app, _get, _tree
from tests.test_public_spot_books import COINBASE, KRAKEN

NOW = 1_810_000_000_000
PATH = "/api/v1/paper/spot-books"


def _clocked(clock):
    """The real reader with a workstation clock the test controls."""

    def read(venue, pair):
        return {**spot_books.observe(venue, pair), "observed_ms": clock[0]}

    return read


def test_spot_watches_resume_under_independent_budgets_and_archive_a_missing_read(home, monkeypatch):
    clock = [NOW]
    calls = []

    def fetch(host, path):
        calls.append((host, path))
        if clock[0] == NOW + 15_000:
            raise OSError("private path")
        return json.dumps(COINBASE if "coinbase" in host else KRAKEN).encode()

    monkeypatch.setattr(spot_books, "_fetch", fetch)

    def service():
        return SpotCaptureService(home, reader=_clocked(clock), clock_ms=lambda: clock[0])

    for pair in ("ETH-USD", "BTC-USD", "ETH-USD"):
        service().watch("coinbase", pair, True)
    service().watch("kraken", "XBTUSD", True)
    budget = {"spot-kraken": 1, "spot-coinbase": 1}
    for count in (2, 1, 0):
        result = service().run_once(budget)
        assert result["captured"] == count and max(result["attempts"].values()) <= 1
    assert len(calls) == 3
    clock[0] += 15_000
    assert service().run_once({"spot-kraken": 1})["gaps"] == 1
    clock[0] += 45_000
    result = service().run_once({"spot-kraken": 1})
    assert result["gaps"] == result["captured"] == 1
    rows = ObservationStore(home).history("spot-kraken", "XBTUSD")
    assert [r["sequence"] for r in rows] == [1, 2, 3]
    assert rows[0]["sample"]["source_sequence"] is None
    assert rows[1]["sample"] is None and rows[1]["gap"] == "provider_unavailable"
    assert rows[2]["sample"]["asks"] == [["20.01", "2"]] and rows[2]["gap"] == "missed_interval"
    assert ObservationStore(home).history("spot-kraken", "XBTUSD", limit=2) == rows[-2:]
    service().watch("kraken", "XBTUSD", False)
    clock[0] += 15_000
    assert service().run_once({"spot-kraken": 1})["captured"] == 0
    assert ObservationStore(home).history("spot-kraken", "XBTUSD") == rows
    assert not (home / "ops.sqlite").exists() and not (home / "run" / "paper-kraken.json").exists()


def test_recording_controls_require_local_origin_and_csrf_and_never_echo_bad_input(home, monkeypatch):
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(COINBASE).encode())
    before = _tree(home)
    assert _get(app, PATH, session=None)[0] == 403
    assert _get(app, PATH, session=session)[1]["items"] == []
    assert _tree(home) == before

    def post(q, token=csrf, body=b""):
        code, _headers, raw, _ = asgi_call(
            app,
            method="POST",
            path=PATH + "?" + q,
            headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *_auth_headers(token, session)],
            body=body,
        )
        return code, json.loads(raw)

    watch = "action=watch&venue=coinbase&pair=ETH-USD"
    assert post(watch, token="")[0] == 403
    for q in [watch + "&pair=ABC", watch + "&path=private", "action=arm", "action=capture&extra=1"]:
        status, error = post(q)
        assert status == 400 and "private" not in str(error)
    assert post(watch, body=b"{}")[0] == 400
    assert post(watch)[1]["items"][0]["recent"] == []
    status, view = post("action=capture")
    assert status == 200 and view["pass"]["captured"] == 1
    assert view["items"][0]["recent"][0]["source_sequence"] == str(COINBASE["sequence"])
    assert post("action=capture")[1]["pass"]["captured"] == 0
    assert _get(app, PATH, session=session)[1]["items"] == view["items"]
    assert post(watch.replace("watch", "unwatch"))[1]["items"] == []


@pytest.mark.parametrize("budget", [{"coinbase": 1}, {"spot-kraken": True}, {"spot-coinbase": -1}])
def test_budget_and_page_boundaries_fail_closed(home, budget):
    with pytest.raises(ValueError):
        SpotCaptureService(home).run_once(budget)
    with pytest.raises(ValueError):
        ObservationStore(home).history("spot-kraken", "XBTUSD", limit=False)


def test_source_sequence_regression_is_never_used_as_current_depth(home, monkeypatch):
    clock = [NOW]
    sequence = [100]
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(dict(COINBASE, sequence=sequence[0])).encode())
    service = SpotCaptureService(home, reader=_clocked(clock), clock_ms=lambda: clock[0])
    service.watch("coinbase", "ETH-USD", True)
    assert service.run_once({"spot-coinbase": 1})["captured"] == 1
    for later in (99, 100, 99):
        clock[0] += 15_000
        sequence[0] = later
        service.run_once({"spot-coinbase": 1})
    rows = ObservationStore(home).history("spot-coinbase", "ETH-USD")
    assert [(r["gap"], r["sample"] and r["sample"]["source_sequence"]) for r in rows] == [
        (None, "100"),
        ("source_regression", None),
        (None, "100"),
        ("source_regression", None),
    ]


def test_a_reply_stamped_at_or_before_the_last_observation_is_a_gap_not_a_silent_drop(home, monkeypatch):
    clock = [NOW]
    stamp = [NOW]
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(KRAKEN).encode())

    def read(venue, pair):
        return {**spot_books.observe(venue, pair), "observed_ms": stamp[0]}

    service = SpotCaptureService(home, reader=read, clock_ms=lambda: clock[0])
    service.watch("kraken", "XBTUSD", True)
    assert service.run_once({"spot-kraken": 1})["captured"] == 1
    clock[0] += 15_000
    # The reply carries the earlier time, as after a clock step during the read.
    assert service.run_once({"spot-kraken": 1})["gaps"] == 1
    clock[0] += 15_000
    stamp[0] = clock[0] + 1
    assert service.run_once({"spot-kraken": 1})["gaps"] == 1
    rows = ObservationStore(home).history("spot-kraken", "XBTUSD")
    assert [(r["sequence"], r["observed_ms"], r["gap"]) for r in rows] == [
        (1, NOW, None),
        (2, NOW + 15_000, "read_failed"),
        (3, NOW + 30_000, "read_failed"),
    ]
    assert rows[1]["sample"] is None and rows[2]["sample"] is None


def test_an_unusable_reader_result_is_that_pairs_gap_and_the_pass_goes_on(home, monkeypatch):
    def read(venue, pair):
        if pair == "BTC-USD":
            raise RuntimeError("/private/bug")
        return {**spot_books.observe(venue, pair), "observed_ms": NOW}

    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(COINBASE).encode())
    service = SpotCaptureService(home, reader=read, clock_ms=lambda: NOW)
    for pair in ("BTC-USD", "ETH-USD"):
        service.watch("coinbase", pair, True)
    result = service.run_once({"spot-coinbase": 2})
    assert result["captured"] == 1 and result["gaps"] == 1
    (failed,) = ObservationStore(home).history("spot-coinbase", "BTC-USD")
    assert failed["gap"] == "read_failed" and failed["sample"] is None and "private" not in json.dumps(failed)


def test_offline_mode_reads_no_spot_book(home, monkeypatch):
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: pytest.fail("Attempted public read"))
    service = SpotCaptureService(home)
    service.watch("kraken", "XBTUSD", True)
    with pytest.raises(PredictionReadError) as refused:
        service.run_once({"spot-kraken": 1})
    assert refused.value.code == "prediction_offline"
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, _headers, raw, _ = asgi_call(
        app,
        method="POST",
        path=PATH + "?action=capture",
        headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *_auth_headers(csrf, session)],
        body=b"",
    )
    assert status == 403 and json.loads(raw)["code"] == "prediction_offline"


def test_a_running_pass_on_one_exchange_holds_neither_the_watchlist_nor_the_other_exchange(home, monkeypatch):
    monkeypatch.setattr(spot_books, "_fetch", lambda host, path: json.dumps(KRAKEN).encode())
    service = SpotCaptureService(home, reader=_clocked([NOW]), clock_ms=lambda: NOW)
    service.watch("kraken", "XBTUSD", True)
    service.watch("coinbase", "ETH-USD", True)
    with TickLock(home, "spot-capture-coinbase") as held:
        assert held
        service.watch("kraken", "SUIUSD", True)
        result = service.run_once({"spot-kraken": 2, "spot-coinbase": 1})
    assert result["busy"] == ["coinbase"] and result["attempts"] == {"spot-kraken": 2, "spot-coinbase": 0}
    assert ObservationStore(home).history("spot-coinbase", "ETH-USD") == []


def test_spot_rows_leave_every_prediction_reader_unchanged(home, monkeypatch):
    from krellbot.application.capture import CaptureService, capture_coverage, observation_age
    from tests.test_observation_capture import sample, watch
    from tests.test_prediction_record_replay import NOW as AT

    watch(home, names=["KX-0"])
    CaptureService(home, reader=lambda h, p, m: sample(m, AT), clock_ms=lambda: AT).run_once({"kalshi": 1})
    store = ObservationStore(home)
    before = (
        capture_coverage(home),
        observation_age(home, store, AT + 5),
        CaptureService(home).recording("kalshi", "KX-0"),
    )
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(KRAKEN).encode())
    spot = SpotCaptureService(home, reader=_clocked([AT]), clock_ms=lambda: AT)
    spot.watch("kraken", "XBTUSD", True)
    assert spot.run_once({"spot-kraken": 1})["captured"] == 1
    after = (
        capture_coverage(home),
        observation_age(home, store, AT + 5),
        CaptureService(home).recording("kalshi", "KX-0"),
    )
    assert after == before


def test_an_unreadable_recording_stays_listed_so_it_can_be_unwatched_and_echoes_nothing(home):
    service = SpotCaptureService(home)
    service.watch("coinbase", "ETH-USD", True)
    service.watch("kraken", "XBTUSD", True)
    ObservationStore(home).append(
        "spot-coinbase",
        "ETH-USD",
        sample=None,
        observed_ms=NOW,
        rules_digest=None,
        next_due_ms=NOW + 15000,
        expires_ms=None,
        gap="/home/private/note",
    )
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, body = _get(app, PATH, session=session)
    assert status == 200 and "private" not in json.dumps(body)
    assert body["items"] == [
        {"venue": "coinbase", "pair": "ETH-USD", "recent": None},
        {"venue": "kraken", "pair": "XBTUSD", "recent": []},
    ]
    status, _headers, raw, _ = asgi_call(
        app,
        method="POST",
        path=PATH + "?action=unwatch&venue=coinbase&pair=ETH-USD",
        headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *_auth_headers(csrf, session)],
        body=b"",
    )
    assert status == 200 and [i["pair"] for i in json.loads(raw)["items"]] == ["XBTUSD"]


def _post(app, csrf, session, query):
    status, _headers, raw, _ = asgi_call(
        app,
        method="POST",
        path=PATH + "?" + query,
        headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *_auth_headers(csrf, session)],
        body=b"",
    )
    return status, json.loads(raw)


def test_a_sequence_reset_leaves_one_gap_and_recording_continues_from_the_new_sequence(home, monkeypatch):
    clock = [NOW]
    sequence = [1_000_000]
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(dict(COINBASE, sequence=sequence[0])).encode())
    service = SpotCaptureService(home, reader=_clocked(clock), clock_ms=lambda: clock[0])
    service.watch("coinbase", "ETH-USD", True)
    assert service.run_once({"spot-coinbase": 1})["captured"] == 1
    # The exchange restarts its numbering, then one stale reply arrives between two current books.
    for later in (10, 11, 12, 9, 13):
        clock[0] += 15_000
        sequence[0] = later
        service.run_once({"spot-coinbase": 1})
    rows = ObservationStore(home).history("spot-coinbase", "ETH-USD")
    assert [(r["gap"], r["sample"] and r["sample"]["source_sequence"]) for r in rows] == [
        (None, "1000000"),
        ("source_regression", None),
        (None, "11"),
        (None, "12"),
        ("source_regression", None),
        (None, "13"),
    ]


def _replies(home, monkeypatch, replies):
    """Record one Coinbase pair once per interval. Each reply is an exchange sequence, or "fail"."""
    clock, reply = [NOW], [None]

    def fetch(host, path):
        if reply[0] == "fail":
            raise ConnectionResetError("private")
        return json.dumps(dict(COINBASE, sequence=reply[0])).encode()

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    service = SpotCaptureService(home, reader=_clocked(clock), clock_ms=lambda: clock[0])
    service.watch("coinbase", "ETH-USD", True)
    for reply[0] in replies:
        service.run_once({"spot-coinbase": 1})
        clock[0] += 15_000
    rows = ObservationStore(home).history("spot-coinbase", "ETH-USD")
    return [(r["gap"], r["sample"] and r["sample"]["source_sequence"]) for r in rows]


def test_a_sequence_reset_with_failed_reads_around_it_still_keeps_every_later_book(home, monkeypatch):
    # Failed reads hold no book, so the check looks past them: to the reset's gap, or to the newest book.
    assert _replies(home, monkeypatch, [1_000_000, 10, "fail", 12, "fail", 14, "fail", 13, 16]) == [
        (None, "1000000"),
        ("source_regression", None),
        ("provider_unavailable", None),
        (None, "12"),
        ("provider_unavailable", None),
        (None, "14"),
        ("provider_unavailable", None),
        ("source_regression", None),
        (None, "16"),
    ]


def test_the_sequence_check_looks_back_only_so_far_past_gaps_with_no_book(home, monkeypatch):
    assert spot_capture.LOOK_BACK == 1_000
    monkeypatch.setattr(spot_capture, "LOOK_BACK", 2)
    # Past the bound there is nothing to compare with, so 50 is kept. 40 is then compared with it.
    assert _replies(home, monkeypatch, [100, "fail", "fail", 50, 40]) == [
        (None, "100"),
        ("provider_unavailable", None),
        ("provider_unavailable", None),
        (None, "50"),
        ("source_regression", None),
    ]


def test_a_book_this_version_cannot_read_neither_raises_nor_holds_up_the_exchange(home, monkeypatch):
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(COINBASE).encode())
    clock = [NOW]
    service = SpotCaptureService(home, reader=_clocked(clock), clock_ms=lambda: clock[0])
    for pair in ("BTC-USD", "ETH-USD", "SOL-USD"):
        service.watch("coinbase", pair, True)
    store = ObservationStore(home)
    for pair in ("BTC-USD", "SOL-USD"):
        # Due first. Another version wrote it without an exchange sequence.
        foreign = {"status": "observed", "venue": "coinbase", "pair": pair, "observed_ms": NOW - 30_000, "v": 2}
        store.append(
            "spot-coinbase",
            pair,
            sample={**foreign, "source_sequence": None},
            observed_ms=NOW - 30_000,
            rules_digest=None,
            next_due_ms=NOW - 15_000,
            expires_ms=None,
        )
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute("UPDATE observation_v1 SET sample='{' WHERE market_id='SOL-USD'")
    for _ in range(2):
        result = service.run_once({"spot-coinbase": 3})
        assert result["attempts"]["spot-coinbase"] == 3 and result["captured"] == 3
        clock[0] += 15_000
    for pair in ("BTC-USD", "SOL-USD"):
        rows = store.history("spot-coinbase", pair, limit=2)
        assert [r["sample"]["source_sequence"] for r in rows] == [str(COINBASE["sequence"])] * 2
    assert len(store.history("spot-coinbase", "ETH-USD")) == 2


def test_after_the_clock_steps_back_a_pair_is_read_again_and_its_rows_stay_in_sequence(home, monkeypatch):
    year = 365 * 86_400_000
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(KRAKEN).encode())
    clock = [NOW + year]
    service = SpotCaptureService(home, reader=_clocked(clock), clock_ms=lambda: clock[0])
    service.watch("kraken", "XBTUSD", True)
    assert service.run_once({"spot-kraken": 1})["captured"] == 1
    # The clock was a year ahead. Once it is corrected, a pair that is due comes first, then XBTUSD.
    clock[0] = NOW
    service.watch("kraken", "XXBTZUSD", True)
    first = service.run_once({"spot-kraken": 1})
    assert first["attempts"]["spot-kraken"] == 1 and first["backlog"]["spot-kraken"] == 1
    clock[0] += 1_000
    assert service.run_once({"spot-kraken": 1})["captured"] == 1
    clock[0] += 15_000
    assert service.run_once({"spot-kraken": 2})["captured"] == 2
    rows = ObservationStore(home).history("spot-kraken", "XBTUSD")
    assert [(r["sequence"], r["observed_ms"], r["gap"]) for r in rows] == [
        (1, NOW + year, None),
        (2, NOW + 1_000, None),
        (3, NOW + 16_000, None),
    ]


def test_a_manual_pass_reads_each_exchange_on_its_own_and_holds_only_that_exchanges_lock(home, monkeypatch):
    monkeypatch.setattr(
        spot_books, "_fetch", lambda host, path: json.dumps(COINBASE if "coinbase" in host else KRAKEN).encode()
    )
    coinbase_read = threading.Event()
    seen = []

    def read(venue, pair):
        if venue == "kraken":
            # A slow Kraken read. Coinbase is read meanwhile, then its lock is free again. The limits
            # end only a pass that reads the exchanges in turn, never a slow runner.
            seen.append(coinbase_read.wait(30))
            deadline = time.monotonic() + 30
            while True:
                with TickLock(home, "spot-capture-coinbase") as free:
                    if free:
                        break
                if time.monotonic() > deadline:
                    seen.append(False)
                    break
                time.sleep(0.01)
        else:
            coinbase_read.set()
        return {**spot_books.observe(venue, pair), "observed_ms": NOW}

    service = SpotCaptureService(home, reader=read, clock_ms=lambda: NOW)
    service.watch("kraken", "XBTUSD", True)
    service.watch("coinbase", "ETH-USD", True)
    result = service.run_once({"spot-kraken": 1, "spot-coinbase": 1})
    assert result["captured"] == 2 and seen == [True]


def test_an_unreadable_watch_list_says_so_and_a_new_list_keeps_the_old_file(home, monkeypatch):
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: pytest.fail("Attempted public read"))
    newer = json.dumps([["spot-kraken", "XBTUSD"], ["spot-binance", "BTCUSDT"]]).encode()
    (home / "markets").mkdir(parents=True, exist_ok=True)
    (home / "markets" / "spot-watch-v1.json").write_bytes(newer)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    watch = "action=watch&venue=kraken&pair=XBTUSD"
    assert _get(app, PATH, session=session) == (409, {"code": "spot_watchlist_unreadable"})
    for query in ("action=capture", watch, watch.replace("watch", "unwatch")):
        assert _post(app, csrf, session, query) == (409, {"code": "spot_watchlist_unreadable"})
    status, view = _post(app, csrf, session, "action=reset")
    assert status == 200 and view["items"] == []
    (kept,) = (home / "markets").glob("spot-watch-v1.unreadable-*.json")
    assert kept.read_bytes() == newer
    assert _post(app, csrf, session, watch)[1]["items"] == [{"venue": "kraken", "pair": "XBTUSD", "recent": []}]
    # A readable list is never set aside.
    assert _post(app, csrf, session, "action=reset")[1]["items"][0]["pair"] == "XBTUSD"
    assert len(list((home / "markets").glob("spot-watch-v1.unreadable-*.json"))) == 1
    service = SpotCaptureService(home)
    for n in range(63):
        service.watch("kraken", f"P{n:03d}USD", True)
    assert _post(app, csrf, session, "action=watch&venue=kraken&pair=SUIUSD") == (409, {"code": "spot_watchlist_full"})
    with TickLock(home, "spot-watchlist") as held:
        assert held
        assert _post(app, csrf, session, watch.replace("watch", "unwatch")) == (409, {"code": "spot_watchlist_busy"})


def test_a_watch_list_nested_too_deep_to_parse_is_unreadable_and_can_be_set_aside(home, monkeypatch):
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: pytest.fail("Attempted public read"))
    (home / "markets").mkdir(parents=True, exist_ok=True)
    (home / "markets" / "spot-watch-v1.json").write_bytes(b"[" * 100_000)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    assert _get(app, PATH, session=session) == (409, {"code": "spot_watchlist_unreadable"})
    status, view = _post(app, csrf, session, "action=reset")
    assert status == 200 and view["items"] == []


def test_a_watch_list_path_that_cannot_be_opened_is_named_as_such_and_left_as_it_is(home, monkeypatch):
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: pytest.fail("Attempted public read"))
    listed = home / "markets" / "spot-watch-v1.json"
    listed.mkdir(parents=True)  # A folder where the file belongs.
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    watch = "action=watch&venue=kraken&pair=XBTUSD"
    unavailable = (409, {"code": "spot_watchlist_unavailable"})
    assert _get(app, PATH, session=session) == unavailable
    for query in ("action=capture", "action=reset", watch, watch.replace("watch", "unwatch")):
        assert _post(app, csrf, session, query) == unavailable
    # A new list cannot replace it, so nothing is set aside.
    assert listed.is_dir() and [p.name for p in listed.parent.iterdir()] == [listed.name]
    listed.rmdir()
    assert _get(app, PATH, session=session) == (200, {"schema_version": "1", "items": []})
    SpotCaptureService(home).watch("kraken", "XBTUSD", True)
    read_bytes = Path.read_bytes

    def refused(path):
        if path == listed:
            raise PermissionError(13, "Permission denied")
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", refused)
    assert _get(app, PATH, session=session) == unavailable
    assert _post(app, csrf, session, "action=reset") == unavailable
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert json.loads(listed.read_bytes()) == [["spot-kraken", "XBTUSD"]]


_INTERRUPTED_WRITE = r"""
import os, sqlite3, sys
conn = sqlite3.connect(sys.argv[1], isolation_level=None)
conn.execute("PRAGMA cache_size=2")
conn.execute("BEGIN IMMEDIATE")
for i in range(2000):
    conn.execute(
        "INSERT INTO observation_v1 VALUES ('spot-kraken','XBTUSD',?,?,?,NULL,NULL,'read_failed',NULL)", (i + 1, i + 1, i + 2)
    )
os._exit(9)
"""


def test_record_due_books_repairs_an_interrupted_archive_write_that_stops_reading(home, monkeypatch):
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(KRAKEN).encode())
    store = ObservationStore(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # A writer killed in a transaction leaves a journal that only a later writer can roll back.
    subprocess.run([sys.executable, "-c", _INTERRUPTED_WRITE, str(store.path)], check=False, timeout=60)
    assert Path(f"{store.path}-journal").exists()
    assert _get(app, PATH, session=session) == (200, {"schema_version": "1", "items": []})
    assert _post(app, csrf, session, "action=watch&venue=kraken&pair=XBTUSD") == (
        409,
        {"code": "spot_capture_unavailable"},
    )
    assert _get(app, PATH, session=session)[0] == 409
    status, view = _post(app, csrf, session, "action=capture")
    assert status == 200 and view["pass"]["captured"] == 1
    assert [r["gap"] for r in view["items"][0]["recent"]] == [None]
