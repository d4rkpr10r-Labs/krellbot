"""As-of BTC/USD research uses available publications, never the eventual revised close."""

from copy import deepcopy

import pytest

from krellbot.application.btc_events import Skip, bind, forecast
from krellbot.predictions.edge import MAX_AGE_MS
from krellbot.predictions.replay import _digest
from tests.test_prediction_record_replay import NOW, observation, recording

HOUR = 3600000
DECISION = NOW + 101
AS_OF = NOW + 100
TICKER = "KXBTC-TEST"


def frame(at, *, finalized=False, **market):
    row = observation(at, finalized=finalized)
    m = row["market"]
    m["id"]["market_ticker"] = TICKER
    m.update(
        {
            "title": "Mock Bitcoin threshold",
            "event_ticker": "KXBTC",
            "rules_primary": "BTC/USD test index above $100 at cutoff.",
            "yes_label": "Above 100",
            "close_ts_ms": NOW + 1800,
            **market,
        }
    )
    return row


def source(*frames):
    tape = recording(*(frames or (frame(NOW), frame(NOW + 1000), frame(NOW + 2000))))
    tape["market_id"] = TICKER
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


def skipped(reason, call, *args, **kwargs):
    with pytest.raises(Skip) as caught:
        call(*args, **kwargs)
    assert caught.value.reason == reason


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


def evidence(tape, rows, terms=None):
    bound = bind(tape, terms or mapping(), decision_ms=DECISION, as_of_ms=AS_OF)
    return bound, forecast(bound, stream(*rows), decision_ms=DECISION, as_of_ms=AS_OF)


def test_whole_evidence_is_identical_with_or_without_everything_after_the_decision():
    known = [frame(NOW - 40_000), frame(NOW)]
    later = [
        frame(DECISION, rules_primary="BTC/USD test index below $100 at cutoff."),
        frame(NOW + 1000, yes_label="Below 100", close_ts_ms=NOW + 900),
        frame(NOW + 2000, finalized=True),
    ]
    provisional = candle("150", at=NOW + 50, start=NOW)
    pre = [candle("99", at=NOW - 20), candle(), provisional]
    post = [
        candle("80", at=DECISION),  # A correction of the latest bar, published at the decision.
        candle("81", at=NOW + HOUR + 1, start=NOW),  # The provisional bar's final close.
        candle("82", at=NOW + HOUR + 1, start=NOW),  # An ambiguous pair, both after the decision.
        candle("83", at=NOW + 3 * HOUR, start=NOW + HOUR),
    ]
    before = evidence(source(*known), pre)
    assert before[1]["probability_yes"] == "0.60"
    assert evidence(source(*known, *later), pre + post) == before
    assert evidence(source(*known, *later), post + pre) == before
    empty = evidence(source(*known), [provisional])
    assert empty[1]["skip_reason"] == "no_available_close"
    assert evidence(source(*known, *later), [provisional, *post]) == empty


def test_future_market_revision_never_rewrites_the_bound_pre_decision_rules():
    tape = source()
    expected = contract()
    tape["observations"][1]["market"]["rules_primary"] = "other contract"
    assert bind(tape, mapping(), decision_ms=DECISION, as_of_ms=AS_OF) == expected
    tape["observations"][0]["market"]["rules_primary"] = "other contract"
    updated = bind(tape, mapping(), decision_ms=DECISION, as_of_ms=AS_OF)
    assert updated["rules_digest"] != expected["rules_digest"]
    assert updated["payoff_currency"] == "USD" and updated["event_ticker"] == "KXBTC"
    assert updated["close_ms"] == NOW + 1800
    assert updated["source"] == "Fixture" and updated["captured_at_ms"] == NOW


def test_bound_rule_digest_is_the_capture_archive_digest_and_covers_orientation_wording(tmp_path):
    from krellbot.application.capture import INTERVAL_MS, CaptureService
    from krellbot.application.observation_store import ObservationStore

    labels = iter(["Above 100", "Below 100"])
    clock = [NOW]

    def read(home, provider, market):
        return source(frame(clock[0], yes_label=next(labels), close_ts_ms=NOW + HOUR))

    for at in (NOW, NOW + INTERVAL_MS):
        clock[0] = at
        CaptureService(tmp_path, reader=read, clock_ms=lambda: clock[0]).run_once(
            {"kalshi": 1}, keys=[("kalshi", TICKER)]
        )
    tape = CaptureService(tmp_path, clock_ms=lambda: clock[0]).recording("kalshi", TICKER)
    first, second = ObservationStore(tmp_path).history("kalshi", TICKER)
    assert first["rules_digest"] != second["rules_digest"]
    for row in (first, second):
        decision = row["observed_ms"] + 1
        bound = bind(tape, mapping(cutoff_ms=NOW + HOUR), decision_ms=decision, as_of_ms=decision)
        assert bound["rules_digest"] == row["rules_digest"]
        assert bound["frame_sha256"] == _digest(row["sample"]["observations"][0])


@pytest.mark.parametrize(
    "reason,rows",
    [
        ("no_available_close", []),
        ("no_available_close", [candle(start=NOW)]),
        ("stale_close", [candle(start=NOW - 4 * HOUR)]),
        ("ambiguous_publication", [candle(), candle("99")]),
        ("ambiguous_publication", [candle(at=NOW - 20, start=NOW - 2 * HOUR), candle()] * 2),
    ],
)
def test_missing_forming_stale_or_ambiguous_input_has_no_probability(reason, rows):
    output = project(rows)
    assert output["probability_yes"] is None and output["spot"] is None and output["skip_reason"] == reason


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


@pytest.mark.parametrize("reference", ["unknown", " N/A ", "null", "missing", "unverifiable", "?", ""])
def test_placeholder_reference_is_a_named_skip(reference):
    skipped("unknown_reference", contract, reference=reference)


@pytest.mark.parametrize(
    "reason,market",
    [
        ("settlement_bounds_unsupported", {"settlement_bounds": "floor"}),
        ("before_open_time", {"open_ts_ms": DECISION + 1}),
        ("past_close_time", {"close_ts_ms": DECISION}),
        ("not_open", {"provider_status": "closed", "lifecycle": "closed"}),
        ("combination_market", {"is_combination": True}),
        (
            "unsupported_payoff",
            {"payoff": {"model": "unsupported", "notional": "1", "currency": "USD", "unsupported_reason": "scalar"}},
        ),
        ("missing_rules", {"rules_primary": " "}),
    ],
)
def test_contract_that_cannot_take_a_forecast_is_a_named_skip(reason, market):
    tape = source(frame(NOW, **market))
    skipped(reason, bind, tape, mapping(), decision_ms=DECISION, as_of_ms=AS_OF)


def test_settled_stale_duplicated_or_absent_contract_reading_is_a_named_skip():
    terms = mapping(cutoff_ms=NOW + HOUR)
    skipped("outcome_known", bind, source(frame(NOW, finalized=True)), terms, decision_ms=DECISION, as_of_ms=AS_OF)
    tape = source(frame(NOW, close_ts_ms=NOW + HOUR))
    late = NOW + MAX_AGE_MS + 1
    skipped("stale_contract_observation", bind, tape, terms, decision_ms=late, as_of_ms=late)
    assert bind(tape, terms, decision_ms=late - 1, as_of_ms=late - 1)["captured_at_ms"] == NOW
    twice = source(frame(NOW), frame(NOW, rules_primary="BTC/USD test index below $100 at cutoff."))
    skipped("ambiguous_contract_observation", bind, twice, terms, decision_ms=DECISION, as_of_ms=AS_OF)
    skipped("no_contract_observation", bind, source(frame(DECISION)), terms, decision_ms=DECISION, as_of_ms=AS_OF)


def test_wrong_feed_or_unsafe_prices_fail_closed():
    for bad in (
        stream(candle("1e999")),
        stream(candle("NaN")),
        stream(candle("Infinity")),
        stream(candle(at=True)),
        stream(candle(start=True)),
        stream(candle(at=253402300800000)),
        stream({**candle(), "extra": 1}),
        {**stream(candle()), "venue": "coinbase"},
        {**stream(candle()), "timeframe": "4h"},
    ):
        with pytest.raises(ValueError) as caught:
            forecast(contract(), bad, decision_ms=DECISION, as_of_ms=AS_OF)
        assert not isinstance(caught.value, Skip)


def test_malformed_recording_is_refused_not_skipped():
    for bad in (
        {**source(), "source": "Somewhere"},
        {**source(), "observations": [frame(NOW), "not a frame"]},
        {**source(), "observations": [{**frame(NOW), "captured_at_ms": True}]},
        {**source(), "provider": ["kalshi"]},
        {**source(), "provider": "polymarket", "source": "Polymarket public data"},
        {k: v for k, v in source().items() if k != "source"},
        source(frame(NOW, title=5)),
        source({k: v for k, v in frame(NOW).items() if k != "book"}),
    ):
        with pytest.raises(ValueError) as caught:
            bind(bad, mapping(), decision_ms=DECISION, as_of_ms=AS_OF)
        assert not isinstance(caught.value, Skip)


def test_contract_anchor_is_time_bound_and_skips_at_the_exact_cutoff():
    skipped("no_contract_observation", bind, source(), mapping(), decision_ms=NOW, as_of_ms=NOW)
    for decision, as_of in ((DECISION, DECISION + 1), (True, True), (DECISION, True), (253402300800000, AS_OF)):
        with pytest.raises(ValueError):
            bind(source(), mapping(), decision_ms=decision, as_of_ms=as_of)
    original = deepcopy(source())
    anchor = bind(original, mapping(cutoff_ms=DECISION), decision_ms=DECISION, as_of_ms=AS_OF)
    result = forecast(anchor, stream(candle()), decision_ms=DECISION, as_of_ms=AS_OF)
    assert result["probability_yes"] is None and result["skip_reason"] == "past_cutoff"
    assert original == source()


def polymarket(tmp_path, monkeypatch, at):
    from krellbot.predictions.replay import capture
    from tests.test_polymarket_public_binary_markets import Transport

    monkeypatch.setattr("time.time_ns", lambda: at * 1000000)
    data = capture(tmp_path, "polymarket", "123", Transport())
    data["observations"][0]["market"]["rules_primary"] = "BTC/USD test index above $100 at cutoff."
    return data


def swap(row):
    for instrument in (row["instrument"], row["book"]["instrument"]):
        instrument["yes_asset_id"], instrument["no_asset_id"] = instrument["no_asset_id"], instrument["yes_asset_id"]


def test_polymarket_binds_condition_tokens_and_declared_reference_separately(tmp_path, monkeypatch):
    data = polymarket(tmp_path, monkeypatch, NOW)
    bound = bind(data, mapping(), decision_ms=DECISION, as_of_ms=AS_OF)
    assert bound["provider"] == "polymarket" and bound["payoff_currency"] == "pUSD"
    assert bound["source"] == "Polymarket public data"
    assert forecast(bound, stream(candle()), decision_ms=DECISION, as_of_ms=AS_OF)["probability_yes"] == "0.60"
    later = polymarket(tmp_path, monkeypatch, DECISION)["observations"][0]
    swap(later)
    with_later = {**data, "observations": [*data["observations"], later]}
    assert bind(with_later, mapping(), decision_ms=DECISION, as_of_ms=AS_OF) == bound
    newer = polymarket(tmp_path, monkeypatch, NOW + 50)["observations"][0]
    swap(data["observations"][0])
    mixed = {**data, "observations": [*data["observations"], newer]}
    skipped("outcome_token_mismatch", bind, mixed, mapping(), decision_ms=DECISION, as_of_ms=AS_OF)
    newer["book"]["instrument"]["no_asset_id"] = "99"
    alone = {**data, "observations": [newer]}
    skipped("outcome_token_mismatch", bind, alone, mapping(), decision_ms=DECISION, as_of_ms=AS_OF)


def test_unknown_mapping_field_or_rebound_decision_is_not_used_as_a_forecast():
    terms = contract()
    terms["reference"] = "different"
    with pytest.raises(ValueError):
        forecast(terms, stream(candle()), decision_ms=DECISION, as_of_ms=AS_OF)
    with pytest.raises(ValueError):
        forecast(contract(), stream(candle()), decision_ms=DECISION + 1, as_of_ms=AS_OF)
    with pytest.raises(ValueError):
        contract(execute="never")
    for key in ("reference", "contract_sha256", "close_ms"):
        partial = {k: v for k, v in contract().items() if k != key}
        with pytest.raises(ValueError):
            forecast(partial, stream(candle()), decision_ms=DECISION, as_of_ms=AS_OF)
    with pytest.raises(ValueError):
        forecast(None, stream(candle()), decision_ms=DECISION, as_of_ms=AS_OF)
