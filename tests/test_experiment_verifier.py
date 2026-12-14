"""Round-trip against two unrelated homes. No claim is trusted from a resealed manifest."""

from decimal import Decimal

import pytest

from krellbot.application.experiment_verifier import record, verify
from krellbot.backtest.engine import Backtester
from krellbot.pack.event_contract import pack_from_run
from krellbot.predictions.replay import capture
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import HoldoutLockKey, LockedHoldoutOverlap, record_holdout_lock
from tests import test_prediction_market_workflow as events
from tests.test_experiment_manifest import options
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_record_replay import strategy
from tests.test_research_trace_fills import ENTRY_CANDLE_STOP_BARS, ENTRY_THEN_EXIT_BARS, _candles, _pack

workstation = events.workstation


def data(bars=ENTRY_THEN_EXIT_BARS):
    return {
        "format": "krellbot.candles.v1",
        "venue": "kraken",
        "pair": "SUIUSD",
        "timeframe": "1h",
        "candles": [
            {"ts_ms": ts, "open": o, "high": h, "low": low, "close": close, "volume": "100"}
            for ts, o, h, low, close in bars
        ],
    }


def spot(home, source):
    return record(home, _pack(), source, starting_cash="10000", costs=options(False))


def seal(body):
    body["sequence_sha256"] = manifest.digest(body["sequence"])
    del body["manifest_sha256"]
    body["manifest_sha256"] = manifest.digest(body)
    return manifest.decode(manifest.encode(body))


@pytest.mark.parametrize("bars", (ENTRY_CANDLE_STOP_BARS, ENTRY_THEN_EXIT_BARS))
def test_spot_reproduces_the_real_bar_ledger_and_both_stop_legs(tmp_path, bars):
    body = spot(tmp_path / "producer", data(bars))
    rows = body["sequence"]
    baseline = Backtester(_pack(), _candles(bars), fee_bps=40, slippage_bps=5).run()
    assert [Decimal(row["cash"]) for row in rows] == [bar.cash_after for bar in baseline]
    assert [Decimal(row["quantity"]) for row in rows] == [bar.qty_after for bar in baseline]
    fills = [f for step in rows for f in step["fills"]]
    assert [f["side"] for f in fills] == ["buy", "sell"]
    assert fills[-1]["is_stop"] == (bars == ENTRY_CANDLE_STOP_BARS)
    assert Decimal(rows[-1]["fees"]) == sum(Decimal(f["fee"]) for f in fills)
    assert verify(tmp_path / "fresh", manifest.decode(manifest.encode(body)), data(bars))["status"] == "verified"


def test_reordered_actions_fail_at_first_even_with_identical_cash_and_final_ledger(tmp_path):
    body = spot(tmp_path / "producer", data())
    rows = body["sequence"]
    assert rows[2]["reason"] == "entry" and rows[4]["reason"] == "exit"
    rows[2]["reason"], rows[4]["reason"] = rows[4]["reason"], rows[2]["reason"]
    mismatch = verify(tmp_path / "fresh", seal(body), data())
    assert (mismatch["status"], mismatch["reason"], mismatch["index"]) == ("mismatch", "decision", 2)
    assert mismatch["expected"]["reason"] == "exit" and mismatch["actual"]["reason"] == "entry"


def test_event_round_trip_with_fees_settlement_and_cash_hash(tmp_path):
    body = record(tmp_path / "producer", exact()["pack"], tape())
    assert body["ledger_sha256"] == "a29388559716f88271cf483c915c4e421b485702b62377f724707308e8dc1e2e"
    assert [row["status"] for row in body["sequence"]] == ["waiting", "filled", "settled"]
    assert body["sequence"][1]["fills"][0]["fee"] == "0.035"
    assert body["sequence"][-1]["cash"] == "5.165"
    assert body["sequence"][-1]["payout"] == "2"
    fresh = tmp_path / "fresh"
    assert verify(fresh, manifest.decode(manifest.encode(body)), tape())["status"] == "verified"
    assert not (fresh / "ops.sqlite").exists()


def test_native_no_fill_and_queue_assumptions_survive_polymarket_import(workstation, tmp_path):
    _, _, venues = workstation
    market = events.config("polymarket")["market_id"]
    source = capture(tmp_path, "polymarket", market, venues)
    source["observations"] += capture(tmp_path, "polymarket", market, venues)["observations"]
    config = strategy(quantity="5", probability_yes="0.10")
    pack = pack_from_run(dict(config, run_id="sample", provider="polymarket", market_id=market))
    body = record(tmp_path, pack, source, execution={"latency_ms": 0, "queue_ahead": "19"})
    fill = body["sequence"][1]["fills"][0]
    assert (fill["side"], fill["quantity"]) == ("buy_no", "1")
    assert verify(tmp_path / "fresh", body, source)["status"] == "verified"


@pytest.mark.parametrize(
    ("field", "reason"),
    [("fees", "fees"), ("quantity", "quantity"), ("payout", "settlement"), ("cash", "cash"), ("fills", "fill")],
)
def test_tampered_event_evidence_fails_at_first_divergence(tmp_path, field, reason):
    body = record(tmp_path, exact()["pack"], tape())
    body["sequence"][1][field] = [] if field == "fills" else "9"
    body["sequence"][2]["reason"] = "later"
    result = verify(tmp_path / "fresh", seal(body), tape())
    assert (result["status"], result["reason"], result["index"]) == ("mismatch", reason, 1)


@pytest.mark.parametrize("field", ("version", "uv_lock_sha256", "input", "ledger"))
def test_disagreement_outside_rows_cannot_pass(tmp_path, field):
    source = data()
    body = spot(tmp_path, source)
    if field == "input":
        source["candles"][0]["volume"] = "200"
    elif field == "ledger":
        body["ledger_sha256"] = "a" * 64
    else:
        body["engine"][field] = "a" * 64 if field == "uv_lock_sha256" else "0.0.1"
    result = verify(tmp_path / "fresh", seal(body), source)
    assert result["status"] == "mismatch" and result["index"] is None


def test_holdout_preserved_without_importing_local_lock_or_bypassing_receiving_lock(tmp_path):
    def lock(home, start):
        record_holdout_lock(
            home,
            HoldoutLockKey(_pack()["id"], "kraken", "SUIUSD", "1h"),
            holdout_from_ms=start,
            holdout_to_ms=100_000_000,
            locked_at="2026-12-13T00:00:00Z",
            job_id="cold",
            run_id=None,
        )

    lock(tmp_path, 90_000_000)
    body = spot(tmp_path, data())
    assert body["holdout"]["from_ms"] == 90_000_000
    fresh = tmp_path / "fresh"
    assert verify(fresh, body, data())["status"] == "verified"
    lock(fresh, 1)
    with pytest.raises(LockedHoldoutOverlap):
        spot(fresh, data())
    with pytest.raises(LockedHoldoutOverlap):
        verify(fresh, body, data())


@pytest.mark.parametrize("field", ("timeframe", "source", "bad_price", "timestamp", "duplicate", "market"))
def test_spot_rejects_unbound_data_and_wrong_identity(tmp_path, field):
    source = data()
    if field == "duplicate":
        source["candles"][1]["ts_ms"] = 0
    elif field == "bad_price":
        source["candles"][1]["high"] = "1e9999"
    elif field == "timestamp":
        source["candles"][1]["ts_ms"] = True
    elif field == "market":
        source["pair"] = "BTCUSD"
    else:
        source[field] = "2h"
    with pytest.raises(ValueError):
        spot(tmp_path, source)
