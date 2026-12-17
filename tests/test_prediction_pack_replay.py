"""Dated v2 strategies use the same isolated order path as a manual replay."""

import json

import pytest

from krellbot.pack.event_contract import pack_from_run
from krellbot.predictions.replay import replay
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_pack_runs import revision
from tests.test_prediction_record_replay import NOW, PATH, TICKER, observation, recording, strategy


def threshold_pack(price="0.50"):
    pack = pack_from_run(strategy(provider="kalshi", market_id=TICKER, run_id="threshold"))
    pack["entry"] = {"kind": "threshold", "leg": "yes", "max_price": price}
    pack["risk"]["per_run_capital"] = "7.2500"
    return pack


def test_same_recording_compares_exact_revisions_and_funds_neither_in_the_workstation(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    frames = recording(observation(NOW), observation(NOW + 1000), observation(NOW + 2000, finalized=True))
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    def post(pack):
        payload = json.dumps({"recording": frames, "strategy": {"pack": pack}}).encode()
        response, _, result = call(app, PATH, headers, "POST", payload)
        assert response == 200, result
        assert result["pack_id"] == pack["id"]
        assert result["strategy_sha256"] == revision(pack)
        return result

    traded = post(threshold_pack())
    assert [e["status"] for e in traded["events"]] == ["waiting", "filled", "settled"]
    assert traded["events"][0]["quotes"] == {
        "yes_asks": "0.50",
        "yes_bids": "0.40",
        "no_asks": "0.60",
        "no_bids": "0.50",
    }
    assert traded["events"][1]["intent"] == "buy_yes"
    assert traded["events"][1]["cash"] == "6.215"
    assert traded["events"][2]["quotes"] == {}
    assert traded["account"]["orders"][0]["provenance"]["pack_revision"] == traded["strategy_sha256"]
    assert traded["account"]["funding"] == "7.25"
    assert traded["net_pnl"] == "0.965"
    skipped = post(threshold_pack("0.49"))
    assert skipped["sha256"] == traded["sha256"]
    assert skipped["strategy_sha256"] != traded["strategy_sha256"]
    assert skipped["events"][0]["reason"] == "ask_above_threshold"
    assert not skipped["account"]["orders"]
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


def test_only_closed_replay_positions_report_net_pnl_and_stale_quotes_are_hidden():
    stale = observation(NOW + 70000)
    stale["book"]["observed_at_ms"] = NOW
    result = replay(recording(observation(NOW), observation(NOW + 1000), stale), {"pack": threshold_pack()})
    assert result["account"]["positions"][0]["quantity"] == "2"
    assert result["net_pnl"] is None
    assert result["events"][-1]["quotes"] == {}


def test_mean_reversion_and_bid_exit_both_require_later_recorded_depth():
    pack = threshold_pack()
    pack["entry"] = {"kind": "mean_reversion", "leg": "yes", "lookback": 2, "drop": "0.02"}
    pack["risk"]["take_profit"] = "0.62"
    frames = []
    for ask, bid in [(54, 40), (52, 40), (50, 40), (49, 40), (70, 65), (70, 65)]:
        frame = observation(NOW + 1000 * len(frames))
        prices = {"yes_asks": ask, "yes_bids": bid, "no_bids": 100 - ask, "no_asks": 100 - bid}
        for side, cents in prices.items():
            frame["book"][side][0]["price"] = f"0.{cents:02}"
        frames.append(frame)
    result = replay(recording(*frames), {"pack": pack})
    events = result["events"]
    assert [e["status"] for e in events] == ["no_trade", "no_trade", "waiting", "filled", "waiting", "filled"]
    assert events[2]["limit_price"] == "0.50"
    assert events[3]["order"]["fills"][0]["price"] == "0.49"
    assert events[4]["intent"] == "sell_yes"
    assert events[5]["reason"] == "take_profit"
    assert result["account"]["realized_pnl"] == "0.32"
    assert result["net_pnl"] == "0.2531"


def test_replay_never_retargets_or_redates_a_pack_or_silently_drops_fields():
    frames = recording(observation(NOW), observation(NOW + 1000))
    for market in ({"provider": "kalshi", "market_id": "OTHER"}, {"provider": "polymarket", "market_id": "123"}):
        with pytest.raises(ValueError, match="match the recorded provider"):
            replay(frames, {"pack": {**threshold_pack(), "market": market}})
    future = threshold_pack()
    future["forecast"]["as_of_ms"] = NOW + 1
    with pytest.raises(ValueError, match="forecast"):
        replay(frames, {"pack": future})
    for invalid in ({"pack": threshold_pack(), "quantity": "10"}, {"pack": threshold_pack("1.01")}):
        with pytest.raises(ValueError, match="valid version 2"):
            replay(frames, invalid)
