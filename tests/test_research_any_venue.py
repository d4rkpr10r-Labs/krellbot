"""Research backtests a strategy on whichever paper venue its pack trades.

All candles are the synthetic J10 fixtures, never market data. The tests use
the real job runner and research service behind the guarded ASGI routes.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.test_ns04_research_service import PACK_DICT
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _submit_job
from tests.test_ns09_research_api import _get_result, _wait_for_terminal

CANDLES = Path(__file__).parent / "fixtures" / "candles"
BINANCE_CSV = CANDLES / "j10_binance_BTCUSDT_1h_rally_crash_chop_synthetic.csv"
COINBASE_CSV = CANDLES / "j10_coinbase_ETH-USD_1h_rally_crash_chop_synthetic.csv"

BINANCE_MARKET = {"venue": "binance", "pair": "BTCUSDT"}
COINBASE_MARKET = {"venue": "coinbase", "pair": "ETH-USD"}
KRAKEN_MARKET = {"venue": "kraken", "pair": "SUIUSD"}


@pytest.fixture
def guarded(home, monkeypatch, fresh_keyring):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "0")
    monkeypatch.chdir(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    def run(markets: list[dict], dataset: Path, **extra):
        pack_path = home / "pack.json"
        pack_path.write_text(json.dumps({**PACK_DICT, "markets": markets}), encoding="utf-8")
        payload = {"pack_path": str(pack_path), "dataset_csv": str(dataset), **extra}
        status, submitted = _submit_job(app, csrf, session, payload)
        assert status == 200, submitted
        final = _wait_for_terminal(app, csrf, session, submitted["id"], timeout=10)
        result_status, result = _get_result(app, csrf, session, submitted["id"])
        return final, result_status, result

    return run


def test_binance_pack_backtests_with_no_venue_sent(guarded):
    final, result_status, result = guarded([BINANCE_MARKET], BINANCE_CSV)
    assert final["state"] == "succeeded", final
    assert result_status == 200
    assert result["legacy_receipt"]["venue"] == "binance"
    assert result["legacy_receipt"]["pair"] == "BTCUSDT"


def test_coinbase_pack_backtests_with_no_venue_sent(guarded):
    final, result_status, result = guarded([COINBASE_MARKET], COINBASE_CSV)
    assert final["state"] == "succeeded", final
    assert result_status == 200
    assert result["legacy_receipt"]["venue"] == "coinbase"
    assert result["legacy_receipt"]["pair"] == "ETH-USD"


def test_binance_pack_backtests_with_its_venue_and_pair_sent(guarded):
    final, _, result = guarded([BINANCE_MARKET], BINANCE_CSV, venue="binance", pair="BTCUSDT")
    assert final["state"] == "succeeded", final
    assert result["legacy_receipt"]["venue"] == "binance"


def test_binance_backtest_charges_the_binance_taker_fee_when_none_is_sent(guarded):
    final, _, result = guarded([BINANCE_MARKET], BINANCE_CSV)
    assert final["state"] == "succeeded", final
    assert result["legacy_receipt"]["fee_bps"] == 10


def test_kraken_pack_still_backtests_with_no_venue_sent(guarded):
    final, _, result = guarded([KRAKEN_MARKET], BINANCE_CSV)
    assert final["state"] == "succeeded", final
    assert result["legacy_receipt"]["venue"] == "kraken"
    assert result["legacy_receipt"]["fee_bps"] == 40


def test_several_markets_with_no_venue_are_refused_naming_each(guarded):
    final, result_status, _ = guarded([BINANCE_MARKET, COINBASE_MARKET], BINANCE_CSV)
    assert final["state"] == "failed", final
    assert final["error"] == {
        "code": "pack_has_several_markets",
        "message": "This strategy trades on several markets: binance BTCUSDT, coinbase ETH-USD. Pick one.",
    }
    assert result_status == 404


def test_several_markets_run_the_one_the_venue_names(guarded):
    final, _, result = guarded([BINANCE_MARKET, COINBASE_MARKET], COINBASE_CSV, venue="coinbase")
    assert final["state"] == "succeeded", final
    assert result["legacy_receipt"]["venue"] == "coinbase"
    assert result["legacy_receipt"]["pair"] == "ETH-USD"


def test_several_markets_with_a_pair_that_names_one_run_that_market(guarded):
    final, _, result = guarded([BINANCE_MARKET, COINBASE_MARKET], BINANCE_CSV, pair="BTCUSDT")
    assert final["state"] == "succeeded", final
    assert result["legacy_receipt"]["venue"] == "binance"


def test_a_venue_the_pack_has_no_market_for_is_refused_naming_its_markets(guarded):
    final, result_status, _ = guarded([BINANCE_MARKET], BINANCE_CSV, venue="kraken")
    assert final["state"] == "failed", final
    assert final["error"] == {
        "code": "pack_has_no_market",
        "message": "This strategy has no market on kraken. Its markets: binance BTCUSDT.",
    }
    assert result_status == 404


def test_a_venue_that_does_not_exist_is_refused_in_the_same_words(guarded):
    final, _, _ = guarded([BINANCE_MARKET, COINBASE_MARKET], BINANCE_CSV, venue="nowhere")
    assert final["state"] == "failed", final
    assert final["error"]["code"] == "pack_has_no_market"
    assert final["error"]["message"] == (
        "This strategy has no market on nowhere. Its markets: binance BTCUSDT, coinbase ETH-USD."
    )


def test_a_run_with_no_venue_to_test_is_refused_in_plain_words(home, tmp_path):
    from krellbot.application.research import ResearchRequest, ResearchService

    pack_path = tmp_path / "pack.json"
    pack_path.write_text(json.dumps({**PACK_DICT, "markets": [BINANCE_MARKET]}), encoding="utf-8")
    result = ResearchService(home=home).run(ResearchRequest(pack_path=pack_path, venue="", dataset_csv=BINANCE_CSV))
    assert result.ok is False
    assert result.refusal == {"code": "pack_has_no_market", "message": "This strategy names no market to test."}


def test_a_pack_with_an_empty_market_list_is_refused_as_an_invalid_pack(guarded):
    final, result_status, _ = guarded([], BINANCE_CSV)
    assert final["state"] == "failed", final
    assert final["error"]["code"] == "invalid_pack"
    assert result_status == 404


def test_a_missing_pack_is_still_refused_as_missing_when_no_venue_is_sent(home, monkeypatch, fresh_keyring):
    monkeypatch.chdir(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, submitted = _submit_job(
        app, csrf, session, {"pack_path": str(home / "gone.json"), "dataset_csv": str(BINANCE_CSV)}
    )
    assert status == 200, submitted
    final = _wait_for_terminal(app, csrf, session, submitted["id"], timeout=10)
    assert final["state"] == "failed", final
    assert final["error"]["code"] == "missing_pack"
