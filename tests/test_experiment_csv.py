"""External untrusted research files enter through the gated experiment commands."""

import json

import pytest

from krellbot.data.cache import CSV_HEADER
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import HoldoutLockKey, record_holdout_lock
from tests.test_experiment_api import send
from tests.test_experiment_manifest import options
from tests.test_experiment_verifier import data
from tests.test_markets_read_api import HOST, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact
from tests.test_research_trace_fills import ENTRY_THEN_EXIT_BARS, _pack, _write_inputs

SETTINGS = {"starting_cash": "10000", "costs": options(False)}
MARKET = {"venue": "kraken", "pair": "SUIUSD"}


def attach(home):
    pack, candles = _write_inputs(home, ENTRY_THEN_EXIT_BARS)
    return {"pack": pack.read_text(), "data": candles.read_bytes().decode(), "csv_market": MARKET}


def test_same_research_csv_and_json_reproduce_across_clean_homes(tmp_path):
    producer, receiver = _build_app(tmp_path / "source"), _build_app(tmp_path / "recipient")
    original = attach(tmp_path)
    headers = session(receiver)
    assert send(producer, [HOST], "export", **original, **SETTINGS)[0] == 403
    status, cache, result = send(producer, session(producer), "export", **original, **SETTINGS)
    assert status == 200 and cache["cache-control"] == "no-store"
    doc = result["document"]
    assert result["draft"]["input_sha256"] == manifest.digest(data())
    assert not result["draft"]["embedded"]
    assert all(item not in doc for item in (CSV_HEADER, "SUIUSD", "kraken", "volume", "synthetic-fills", str(tmp_path)))
    assert send(receiver, headers, "verify", document=doc)[0] == 400
    # Different line endings are the same candles. Decimal precision remains significant.
    local = {**original, "data": original["data"].replace("\r\n", "\n").rstrip("\n")}
    assert send(receiver, headers, "verify", document=doc, **local)[2]["status"] == "verified"
    result = send(receiver, headers, "diagnose", document=doc, **local)[2]
    assert result["causality"] == "no_violation_observed" and result["original_sha256"] == manifest.digest(data())
    assert (
        send(receiver, headers, "verify", document=doc, pack=original["pack"], data=json.dumps(data()))[2]["status"]
        == "verified"
    )
    for modified in ({"data": local["data"] + ".0"}, {"csv_market": {**MARKET, "pair": "BTCUSD"}}):
        assert send(receiver, headers, "verify", document=doc, **(local | modified))[0] == 400
    record_holdout_lock(
        tmp_path / "recipient",
        HoldoutLockKey(_pack()["id"], "kraken", "SUIUSD", "1h"),
        holdout_from_ms=1,
        holdout_to_ms=100_000_000,
        locked_at="2026-12-13T00:00:00Z",
        job_id="test",
        run_id=None,
    )
    for action in ("verify", "diagnose"):
        status, _, body = send(receiver, headers, action, document=doc, **local)
        assert status == 409 and body == {"code": "holdout_refused"}


@pytest.mark.parametrize(
    "row",
    [
        "0,1,1,1,1,1,private",
        "=0,1,1,1,1,1",
        "0,1,1,1,1,=private()",
        "0,NaN,1,1,1,1",
        "0,1,1,1,1,2e3",
        "0,1,1,1,1,-1",
        '0,"1",1,1,1,1',
        "0,1,0,1,1,1",
        "0,1,1,1,1,1\n0,1,1,1,1,1",
        "0,1,1,1,1,1\n7200000,1,1,1,1,1",
        "0,1,1,1,1,1\n\n3600000,1,1,1,1,1",
        "0,1,1,1,1,1\r\n3600000,1,1,1,1,1",
    ],
)
def test_refuse_instead_of_skipping_a_malformed_row(tmp_path, row):
    app = _build_app(tmp_path)
    status, _, body = send(
        app,
        session(app),
        "export",
        **SETTINGS,
        pack=json.dumps(_pack()),
        csv_market=MARKET,
        data=CSV_HEADER + "\n" + row,
    )
    assert status == 400 and body == {"code": "invalid_experiment"}


def test_no_extra_fields_paths_event_packs_or_ambiguous_headers(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    original = attach(tmp_path)
    for bad in (
        {"data": "/private/file.csv"},
        {"csv_market": {**MARKET, "path": "/private"}},
        {"csv_market": None},
        {"csv_market": {"venue": "kraken", "pair": "BTCUSD"}},
        {"pack": json.dumps(exact()["pack"])},
        {"data": "\ufeff" + original["data"]},
        {"data": original["data"].replace("close", "private")},
        {"data": json.dumps(data())},
    ):
        status, _, body = send(app, headers, "export", **SETTINGS, **(original | bad))
        assert status == 400 and body == {"code": "invalid_experiment"}
    monkeypatch.setattr(manifest, "MAX_STEPS", 5)
    assert send(app, headers, "export", **SETTINGS, **original)[0] == 400


def test_cache_writer_decimal_notation_round_trips_as_plain_candles(tmp_path):
    from decimal import Decimal

    from krellbot.data.cache import _render_csv
    from tests.test_research_trace_fills import _candles

    bars = _candles(ENTRY_THEN_EXIT_BARS)
    bars[0] = type(bars[0])(0, *([Decimal(90)] * 4), Decimal("1E-8"))
    raw = _render_csv(bars).decode()
    assert "1E-8" in raw
    app = _build_app(tmp_path)
    status, _, result = send(
        app, session(app), "export", **SETTINGS, pack=json.dumps(_pack()), csv_market=MARKET, data=raw
    )
    assert status == 200
    source = data()
    source["candles"][0]["volume"] = "0.00000001"
    assert result["draft"]["input_sha256"] == manifest.digest(source)


def test_shipped_strategy_and_complete_guided_fixture_make_a_detached_draft(tmp_path):
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    pack = (root / "src/krellbot/packs/examples/starter-dual-ma-crossover.json").read_text()
    candles = (root / "tests/fixtures/candles/kraken_SUIUSD_1h_ma_cross_synthetic.csv").read_bytes().decode()
    app = _build_app(tmp_path)
    headers = session(app)
    pair = {"pack": pack, "csv_market": MARKET, "data": candles}
    status, _, result = send(app, headers, "export", **SETTINGS, **pair)
    assert status == 200 and result["draft"]["count"] == 44 and not result["draft"]["embedded"]
    assert send(app, headers, "verify", document=result["document"], **pair)[2]["status"] == "verified"
