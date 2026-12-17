"""A reported open status alone cannot establish an eligible market observation."""

from copy import deepcopy

import pytest

from krellbot.application import joint_paper
from krellbot.application.btc_events import bind, forecast
from krellbot.application.cross_market_study import study
from krellbot.application.forecast_scores import baseline, frame_baseline, score
from krellbot.application.observation_store import ObservationStore
from krellbot.predictions.replay import capture
from tests.test_btc_events import AS_OF, DECISION, NOW, candle, mapping, source, stream
from tests.test_cross_market_study import case
from tests.test_forecast_split import event
from tests.test_joint_pack import example
from tests.test_polymarket_public_binary_markets import Transport


def _declaration(tape):
    raw = tape["observations"][0]["market"]
    return event(tape["market_id"], DECISION, NOW + 1801, raw["event_ticker"], provider=tape["provider"])


@pytest.mark.parametrize("bad", ["preopen", "early_market", "early_book", "closed_capture", "wrong_unit"])
def test_a_skipped_execution_cannot_hide_an_invalid_btc_observation(tmp_path, bad):
    item = case()
    rows = item["recording"]["observations"]
    rows[1]["book"] = None
    for row in rows:
        row["market"]["open_ts_ms"] = DECISION + 1 if bad == "preopen" else NOW
        if bad == "wrong_unit":
            row["market"]["payoff"]["currency"] = "pUSD"
        if bad == "closed_capture":
            row["market"]["close_ts_ms"] = NOW + 1
    if bad == "closed_capture":
        rows[0]["captured_at_ms"] = NOW + 1
    if bad == "early_market":
        rows[0]["market"]["observed_at_ms"] = NOW - 1
    if bad == "early_book":
        rows[0]["book"]["observed_at_ms"] = NOW - 1
    with pytest.raises(ValueError):
        study(tmp_path, [item])
    assert not (tmp_path / "ops.sqlite").exists()


def test_an_opening_postponed_at_the_decision_invalidates_the_study(tmp_path):
    item = case()
    rows = item["recording"]["observations"]
    change = deepcopy(rows[0])
    change["captured_at_ms"] = change["market"]["observed_at_ms"] = DECISION
    change["market"]["open_ts_ms"] = DECISION + 1
    change["book"] = None
    rows.insert(1, change)
    with pytest.raises(ValueError):
        study(tmp_path, [item])


@pytest.mark.parametrize("source", ["market", "book"])
def test_preopening_evidence_after_the_decision_cannot_fill_an_order(tmp_path, source):
    item = case()
    later = item["recording"]["observations"][1]
    later["market"]["open_ts_ms"] = NOW + 500
    later[source]["observed_at_ms"] = NOW + 400
    with pytest.raises(ValueError, match="trading window"):
        study(tmp_path, [item])
    pack, inputs = example()
    inputs["recording"] = item["recording"]
    with pytest.raises(ValueError, match="trading window"):
        joint_paper.replay(tmp_path, pack, inputs)
    assert not (tmp_path / "ops.sqlite").exists()


@pytest.mark.parametrize(
    ("condition", "skip"),
    [("missing", "missing_later_depth"), ("cutoff", "too_late"), ("final", "missing_later_depth")],
)
def test_nonexecuting_frames_preserve_skips_and_the_final_outcome(tmp_path, condition, skip):
    item = case()
    rows = item["recording"]["observations"]
    if condition == "missing":
        rows[1]["book"] = None
    elif condition == "cutoff":
        item["mapping"]["cutoff_ms"] = rows[1]["captured_at_ms"]
    else:
        rows.pop(1)
    result = study(tmp_path, [item])["decisions"][0]
    assert result["target_yes"] == "1"
    assert all(path == {"skip": skip, "sequence": []} for path in result["executions"].values())


@pytest.mark.parametrize("bad", ["preopen", "early_market", "early_book", "closed", "wrong_unit", "combination"])
def test_an_unusable_midpoint_leaves_the_forecast_unmatched(bad):
    tape = source()
    row = _declaration(tape)
    raw = tape["observations"][0]
    market = raw["market"]
    market["open_ts_ms"] = NOW
    assert frame_baseline(row, raw)["midpoint"] == "0.45"
    if bad == "preopen":
        market["open_ts_ms"] = DECISION + 1
    if bad == "early_market":
        market["observed_at_ms"] = NOW - 1
    if bad == "early_book":
        raw["book"]["observed_at_ms"] = NOW - 1
    if bad == "closed":
        market["close_ts_ms"] = DECISION
    if bad == "wrong_unit":
        market["payoff"]["currency"] = "pUSD"
    if bad == "combination":
        market["is_combination"] = True
    report = score([{**row, "baseline": frame_baseline(row, raw), "group": "btc"}])
    assert report["unmatched"] == report["n"] == 1
    assert report["paired"] == 0 and report["midpoint_brier"] is None


def test_valid_prior_at_opening_retains_the_late_decision_skip():
    tape = source()
    tape["observations"][0]["market"].update(open_ts_ms=NOW, close_ts_ms=DECISION)
    terms = bind(tape, mapping(), decision_ms=DECISION, as_of_ms=AS_OF)
    result = forecast(terms, stream(candle()), decision_ms=DECISION, as_of_ms=AS_OF)
    assert result["skip_reason"] == "past_cutoff" and result["probability_yes"] is None


def test_polymarket_requires_its_own_unit_for_both_binding_and_scoring(tmp_path, monkeypatch):
    monkeypatch.setattr("time.time_ns", lambda: NOW * 1_000_000)
    tape = capture(tmp_path, "polymarket", "123", Transport())
    raw = tape["observations"][0]
    raw["market"]["rules_primary"] = "BTC/USD test index above $100 at cutoff."
    row = _declaration(tape)
    assert frame_baseline(row, raw) is not None
    assert bind(tape, mapping(), decision_ms=DECISION, as_of_ms=AS_OF)["payoff_currency"] == "pUSD"
    raw["market"]["payoff"]["currency"] = "USD"
    assert frame_baseline(row, raw) is None
    with pytest.raises(ValueError):
        bind(tape, mapping(), decision_ms=DECISION, as_of_ms=AS_OF)


def test_an_invalid_latest_observation_does_not_fall_back_to_older_depth(tmp_path):
    tape = source()
    tape["observations"] = tape["observations"][:1]
    row = _declaration(tape)
    store = ObservationStore(tmp_path)
    for stamp in (NOW, AS_OF):
        raw = tape["observations"][0]
        raw["captured_at_ms"] = stamp
        if stamp == AS_OF:
            raw["market"]["open_ts_ms"] = DECISION + 1
        store.append(
            "kalshi",
            tape["market_id"],
            sample=tape,
            observed_ms=stamp,
            next_due_ms=stamp + 1,
            expires_ms=None,
            rules_digest=None,
        )
        if stamp == NOW:
            assert baseline(store, row)["midpoint"] == "0.45"
    assert baseline(store, row) is None
