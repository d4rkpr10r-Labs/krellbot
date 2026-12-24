"""As-of BTC/USD research uses available publications, never the eventual revised close."""

from copy import deepcopy
from decimal import Decimal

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
        ("ambiguous_publication", [candle("99", at=NOW + 50), candle(), candle("98", at=NOW + 50)]),
    ],
)
def test_missing_forming_stale_or_ambiguous_input_has_no_probability(reason, rows):
    output = project(rows)
    assert output["probability_yes"] is None and output["spot"] is None and output["skip_reason"] == reason


def test_only_an_ambiguous_used_row_skips_and_identical_rows_are_not_ambiguous():
    expected = project([candle()])
    assert expected["probability_yes"] == "0.60"
    assert project([candle(), candle()]) == expected
    old_bar = [candle("1", at=NOW - 20, start=NOW - 2 * HOUR), candle("2", at=NOW - 20, start=NOW - 2 * HOUR)]
    assert project([*old_bar, candle()]) == expected
    old_revision = [candle("98", at=NOW + 1), candle("99", at=NOW + 1)]
    assert project([*old_revision, candle()]) == expected


def test_readings_and_candles_after_the_limit_never_count_against_the_caps():
    alone = bind(source(frame(NOW)), mapping(), decision_ms=DECISION, as_of_ms=AS_OF)
    crowded = source(frame(NOW), *[frame(DECISION)] * 10_000)
    assert bind(crowded, mapping(), decision_ms=DECISION, as_of_ms=AS_OF) == alone
    with pytest.raises(ValueError) as caught:
        bind(source(*[frame(NOW)] * 10_001), mapping(), decision_ms=DECISION, as_of_ms=AS_OF)
    assert not isinstance(caught.value, Skip)
    expected = project([candle()])
    assert project([candle(), *[candle(at=DECISION)] * 100_000]) == expected
    with pytest.raises(ValueError) as caught:
        project([candle()] * 100_001)
    assert not isinstance(caught.value, Skip)


def test_a_row_after_the_limit_is_ignored_whatever_it_holds_and_a_row_that_cannot_be_placed_is_refused():
    alone = bind(source(frame(NOW)), mapping(), decision_ms=DECISION, as_of_ms=AS_OF)
    for junk in (
        {"captured_at_ms": DECISION},
        {k: v for k, v in frame(DECISION).items() if k != "book"},
        frame(DECISION, title=5),
        {**frame(DECISION), "extra": 1},
    ):
        assert bind(source(frame(NOW), junk), mapping(), decision_ms=DECISION, as_of_ms=AS_OF) == alone
    expected = project([candle()])
    for junk in (
        {"received_ms": DECISION},
        candle("garbage", at=DECISION),
        candle(at=DECISION, start=True),
        candle(at=DECISION, start=NOW + 7),
        {**candle(at=DECISION), "extra": 1},
    ):
        assert project([candle(), junk]) == expected
    unplaced = (
        {**frame(NOW), "captured_at_ms": "later"},
        {k: v for k, v in frame(NOW).items() if k != "captured_at_ms"},
    )
    for junk in (*unplaced, "not a frame", None):
        with pytest.raises(ValueError) as caught:
            bind(source(frame(NOW), junk), mapping(), decision_ms=DECISION, as_of_ms=AS_OF)
        assert not isinstance(caught.value, Skip)
    earlier = {k: v for k, v in frame(NOW - 1000).items() if k != "book"}
    for junk in (earlier, frame(NOW - 1000, title=5)):
        with pytest.raises(ValueError) as caught:
            bind(source(junk, frame(NOW)), mapping(), decision_ms=DECISION, as_of_ms=AS_OF)
        assert not isinstance(caught.value, Skip)
    for junk in (
        {"ts_ms": NOW - HOUR, "received_ms": 10**20, "close": "1"},
        {"ts_ms": NOW - HOUR, "close": "1"},
        candle(at=True),
        "not a row",
        candle("garbage", at=NOW + 50, start=NOW),  # Provisional, but at or before the limit.
        candle(at=NOW + 50, start=NOW - HOUR + 7),  # Not aligned to the hour.
        {**candle(at=NOW + 50, start=NOW), "extra": 1},
    ):
        with pytest.raises(ValueError) as caught:
            project([candle(), junk])
        assert not isinstance(caught.value, Skip)


def rehash(terms, **changes):
    changed = {k: v for k, v in {**terms, **changes}.items() if k != "contract_sha256"}
    return {
        **changed,
        "contract_sha256": _digest(changed) if all(type(v) in (str, int) for v in changed.values()) else "0",
    }


def test_malformed_input_is_a_value_error_before_any_skip_and_forecast_never_raises_a_skip():
    placeholder = mapping(reference="unknown")
    for call in (
        lambda: bind(source(), placeholder, decision_ms=DECISION, as_of_ms=DECISION + 5),
        lambda: bind(source(), placeholder, decision_ms=True, as_of_ms=True),
        lambda: bind({"x": 1}, placeholder, decision_ms=DECISION, as_of_ms=AS_OF),
        lambda: bind(source(), mapping(reference="unknown", timezone="EST"), decision_ms=DECISION, as_of_ms=AS_OF),
        lambda: bind(source(), mapping(reference=5), decision_ms=DECISION, as_of_ms=AS_OF),
        lambda: bind(source(), mapping(reference="index\nB"), decision_ms=DECISION, as_of_ms=AS_OF),
        lambda: bind(source(), mapping(reference="x" * 1025), decision_ms=DECISION, as_of_ms=AS_OF),
    ):
        with pytest.raises(ValueError) as caught:
            call()
        assert not isinstance(caught.value, Skip)
    terms = contract()
    for changes in (
        {"strike_usd": Decimal("100.5")},
        {"reference": {"a"}},
        {"close_ms": True},
        {"captured_at_ms": DECISION + 999},
        {"captured_at_ms": AS_OF + 1},
        {"provider": "elsewhere"},
    ):
        with pytest.raises(ValueError) as caught:
            forecast(rehash(terms, **changes), stream(candle()), decision_ms=DECISION, as_of_ms=AS_OF)
        assert not isinstance(caught.value, Skip)
    unknown = forecast(rehash(terms, reference="unknown"), stream(candle()), decision_ms=DECISION, as_of_ms=AS_OF)
    assert unknown["probability_yes"] is None and unknown["skip_reason"] == "unknown_reference"
    past = bind(source(), mapping(cutoff_ms=DECISION), decision_ms=DECISION, as_of_ms=AS_OF)
    with pytest.raises(ValueError):
        forecast(past, stream(candle("garbage")), decision_ms=DECISION, as_of_ms=AS_OF)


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


def without_book_instrument(row):
    del row["book"]["instrument"]


def instrument(value):
    def damage(row):
        row["instrument"] = row["book"]["instrument"] = value

    return damage


def other_book_tokens(row):
    row["book"]["instrument"]["no_asset_id"] = "99"


@pytest.mark.parametrize("damage", [without_book_instrument, instrument(5), instrument(None)])
@pytest.mark.parametrize("damaged", ["earlier", "latest"])
@pytest.mark.parametrize("reference", ["Synthetic BTC/USD test index", "unknown"])
def test_polymarket_reading_or_book_without_a_well_formed_token_identity_is_refused_not_skipped(
    tmp_path, monkeypatch, damage, damaged, reference
):
    earlier = polymarket(tmp_path, monkeypatch, NOW)["observations"][0]
    latest = polymarket(tmp_path, monkeypatch, NOW + 50)
    damage(earlier if damaged == "earlier" else latest["observations"][0])
    tape = {**latest, "observations": [earlier, *latest["observations"]]}
    with pytest.raises(ValueError) as caught:
        bind(tape, mapping(reference=reference), decision_ms=DECISION, as_of_ms=AS_OF)
    assert not isinstance(caught.value, Skip)


@pytest.mark.parametrize("damaged", ["earlier", "latest"])
def test_polymarket_well_formed_book_with_other_tokens_is_a_named_skip(tmp_path, monkeypatch, damaged):
    earlier = polymarket(tmp_path, monkeypatch, NOW)["observations"][0]
    latest = polymarket(tmp_path, monkeypatch, NOW + 50)
    other_book_tokens(earlier if damaged == "earlier" else latest["observations"][0])
    tape = {**latest, "observations": [earlier, *latest["observations"]]}
    skipped("outcome_token_mismatch", bind, tape, mapping(), decision_ms=DECISION, as_of_ms=AS_OF)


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
