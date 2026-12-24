"""Watched pairs have independent local sequences and explicit failed and missed reads."""

import json

import pytest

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
