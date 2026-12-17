"""Watched pairs have independent local sequences and explicit failed and missed reads."""

import json

import pytest

from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_capture import SpotCaptureService
from krellbot.data import spot_books
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session
from tests.test_paper_vs_replay_attribution import _build_app, _get, _tree
from tests.test_public_spot_books import COINBASE, KRAKEN

NOW = 1_810_000_000_000
PATH = "/api/v1/paper/spot-books"


def test_spot_watches_resume_under_independent_budgets_and_archive_a_missing_read(home, monkeypatch):
    clock = NOW
    calls = []

    def fetch(host, path):
        calls.append((host, path))
        if clock == NOW + 15_000:
            raise OSError("private path")
        return json.dumps(COINBASE if "coinbase" in host else KRAKEN).encode()

    monkeypatch.setattr(spot_books, "_fetch", fetch)

    def read(venue, pair):
        return {**spot_books.observe(venue, pair), "observed_ms": clock}

    def service():
        return SpotCaptureService(home, reader=read, clock_ms=lambda: clock)

    for pair in ("ETH-USD", "BTC-USD", "ETH-USD"):
        service().watch("coinbase", pair, True)
    service().watch("kraken", "XBTUSD", True)
    budget = {"spot-kraken": 1, "spot-coinbase": 1}
    for count in (2, 1, 0):
        result = service().run_once(budget)
        assert result["captured"] == count and max(result["attempts"].values()) <= 1
    assert len(calls) == 3
    clock += 15_000
    assert service().run_once({"spot-kraken": 1})["gaps"] == 1
    clock += 45_000
    result = service().run_once({"spot-kraken": 1})
    assert result["gaps"] == result["captured"] == 1
    rows = ObservationStore(home).history("spot-kraken", "XBTUSD")
    assert [r["sequence"] for r in rows] == [1, 2, 3]
    assert rows[0]["sample"]["source_sequence"] is None
    assert rows[1]["sample"] is None and rows[1]["gap"] == "provider_unavailable"
    assert rows[2]["sample"]["asks"] == [["20.01", "2"]] and rows[2]["gap"] == "missed_interval"
    assert ObservationStore(home).history("spot-kraken", "XBTUSD", limit=2) == rows[-2:]
    service().watch("kraken", "XBTUSD", False)
    clock += 15_000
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

    def post(q, token=csrf):
        code, _headers, body, _ = asgi_call(
            app,
            method="POST",
            path=PATH + "?" + q,
            headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *_auth_headers(token, session)],
            body=b"",
        )
        return code, json.loads(body)

    watch = "action=watch&venue=coinbase&pair=ETH-USD"
    assert post(watch, token="")[0] == 403
    for q in [watch + "&pair=ABC", watch + "&path=private", "action=arm", "action=capture&extra=1"]:
        status, error = post(q)
        assert status == 400 and "private" not in str(error)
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
    clock = NOW
    sequence = 100

    def read(venue, pair):
        return {**spot_books.observe(venue, pair), "observed_ms": clock}

    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(dict(COINBASE, sequence=sequence)).encode())
    service = SpotCaptureService(home, reader=read, clock_ms=lambda: clock)
    service.watch("coinbase", "ETH-USD", True)
    assert service.run_once({"spot-coinbase": 1})["captured"] == 1
    clock += 15_000
    sequence = 99
    assert service.run_once({"spot-coinbase": 1})["gaps"] == 1
    row = ObservationStore(home).history("spot-coinbase", "ETH-USD", limit=1)[0]
    assert row["sample"] is None and row["gap"] == "source_regression"


def test_archive_corruption_never_displays_a_gap_as_verified_or_echoes_private_notes(home):
    service = SpotCaptureService(home)
    service.watch("coinbase", "ETH-USD", True)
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
    _, session = _bootstrap_session(app)
    status, body = _get(app, PATH, session=session)
    assert status == 409 and "private" not in str(body)
