"""As-of BTC/USD research uses available publications, never the eventual revised close."""

from copy import deepcopy

import pytest

from krellbot.application.btc_events import bind, forecast
from tests.test_prediction_record_replay import NOW, observation, recording

HOUR = 3600000
DECISION = NOW + 101
AS_OF = NOW + 100


def source():
    tape = recording(observation(NOW), observation(NOW + 1000), observation(NOW + 2000))
    tape["market_id"] = "KXBTC-TEST"
    for row in tape["observations"]:
        m = row["market"]
        m["id"]["market_ticker"] = tape["market_id"]
        m.update(
            title="Mock Bitcoin threshold",
            event_ticker="KXBTC",
            rules_primary="BTC/USD test index above $100 at cutoff.",
            yes_label="Above 100",
            close_ts_ms=NOW + 1800,
        )
    return tape


def mapping(**changes):
    return {
        "reference": "Synthetic BTC/USD test index",
        "timezone": "UTC",
        "cutoff_ms": NOW + 1800,
        "strike_usd": "100",
        "comparison": "above",
        "venue": "kraken",
        "pair": "BTCUSD",
        "timeframe": "1h",
        **changes,
    }


def contract(**changes):
    return bind(source(), mapping(**changes), decision_ms=DECISION, as_of_ms=AS_OF)


def candle(close="101", at=NOW + 5, start=NOW - HOUR):
    return {"ts_ms": start, "received_ms": at, "close": close}


def stream(*rows):
    return {"venue": "kraken", "pair": "BTCUSD", "timeframe": "1h", "candles": list(rows)}


def project(rows, **terms):
    return forecast(contract(**terms), stream(*rows), decision_ms=DECISION, as_of_ms=AS_OF)


def test_late_first_publish_or_revision_cannot_change_any_earlier_evidence():
    row = candle()
    earlier = project([row])
    assert earlier["probability_yes"] == "0.60"
    assert earlier["reference"] == "Synthetic BTC/USD test index"
    assert earlier["cutoff_ms"] == NOW + 1800
    assert earlier["spot"] == {**row, "closed_ms": NOW}
    assert earlier["model"] == "btc-threshold-proxy-v1"
    delayed = candle("90", at=DECISION)
    assert project([delayed, row]) == earlier
    assert project([delayed]) == project([])
    assert project([candle("94", at=AS_OF), row])["probability_yes"] == "0.40"
    assert project([row], comparison="below")["probability_yes"] == "0.40"
    assert project([candle("100")])["probability_yes"] == "0.50"


def test_future_market_revision_never_rewrites_the_bound_pre_decision_rules():
    tape = source()
    expected = contract()
    tape["observations"][1]["market"]["rules_primary"] = "other contract"
    assert bind(tape, mapping(), decision_ms=DECISION, as_of_ms=AS_OF) == expected
    tape["observations"][0]["market"]["rules_primary"] = "other contract"
    updated = bind(tape, mapping(), decision_ms=DECISION, as_of_ms=AS_OF)
    assert updated["rules_sha256"] != expected["rules_sha256"]
    assert updated["payoff_currency"] == "USD" and updated["event_ticker"] == "KXBTC"
    assert updated["close_ms"] == NOW + 1800


@pytest.mark.parametrize(
    "reason,rows",
    [
        ("no_available_close", []),
        ("no_available_close", [candle(start=NOW)]),
        ("stale_close", [candle(start=NOW - 4 * HOUR)]),
    ],
)
def test_missing_forming_or_stale_input_has_no_probability(reason, rows):
    output = project(rows)
    assert output["probability_yes"] is None and output["skip_reason"] == reason


@pytest.mark.parametrize(
    "changes",
    [
        {"reference": "unknown"},
        {"timezone": "EST"},
        {"cutoff_ms": True},
        {"strike_usd": "-1"},
        {"comparison": "maybe"},
        {"venue": "unverified"},
        {"pair": "BTCUSDT"},
        {"timeframe": "30s"},
    ],
)
def test_undeclared_or_wrong_reference_is_refused(changes):
    with pytest.raises(ValueError):
        contract(**changes)


def test_wrong_venue_ambiguous_revision_or_unsafe_prices_fail_closed():
    for bad in (
        stream(candle(), candle("99")),
        stream(candle("1e999")),
        stream(candle(at=True)),
        {**stream(candle()), "venue": "coinbase"},
    ):
        with pytest.raises(ValueError):
            forecast(contract(), bad, decision_ms=DECISION, as_of_ms=AS_OF)


def test_contract_anchor_is_time_bound_and_skips_at_the_exact_cutoff():
    with pytest.raises(ValueError):
        bind(source(), mapping(), decision_ms=NOW, as_of_ms=NOW)
    with pytest.raises(ValueError):
        bind(source(), mapping(), decision_ms=DECISION, as_of_ms=DECISION + 1)
    original = deepcopy(source())
    anchor = bind(original, mapping(cutoff_ms=DECISION), decision_ms=DECISION, as_of_ms=AS_OF)
    result = forecast(anchor, stream(candle()), decision_ms=DECISION, as_of_ms=AS_OF)
    assert result["probability_yes"] is None and result["skip_reason"] == "past_cutoff"
    assert original == source()


def test_polymarket_binds_condition_tokens_and_declared_reference_separately(tmp_path, monkeypatch):
    from krellbot.predictions.replay import capture
    from tests.test_polymarket_public_binary_markets import Transport

    monkeypatch.setattr("time.time_ns", lambda: NOW * 1000000)
    data = capture(tmp_path, "polymarket", "123", Transport())
    frame = data["observations"][0]
    frame["market"]["rules_primary"] = "BTC/USD test index above $100 at cutoff."
    bound = bind(data, mapping(), decision_ms=DECISION, as_of_ms=AS_OF)
    assert bound["provider"] == "polymarket" and bound["payoff_currency"] == "pUSD"
    assert forecast(bound, stream(candle()), decision_ms=DECISION, as_of_ms=AS_OF)["probability_yes"] == "0.60"
    frame["book"]["instrument"]["no_asset_id"] = "99"
    with pytest.raises(ValueError):
        bind(data, mapping(), decision_ms=DECISION, as_of_ms=AS_OF)


def test_unknown_mapping_field_or_rebound_decision_is_not_used_as_a_forecast():
    terms = contract()
    terms["reference"] = "different"
    with pytest.raises(ValueError):
        forecast(terms, stream(candle()), decision_ms=DECISION, as_of_ms=AS_OF)
    with pytest.raises(ValueError):
        forecast(contract(), stream(candle()), decision_ms=DECISION + 1, as_of_ms=AS_OF)
    with pytest.raises(ValueError):
        contract(execute="never")
