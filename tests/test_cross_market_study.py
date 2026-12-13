"""Three frozen alternatives face one decision clock and the same next book."""

from copy import deepcopy
from decimal import Decimal, localcontext

import pytest

from krellbot.application.cross_market_study import study
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import HoldoutLockKey, LockedHoldoutOverlap, record_holdout_lock
from tests.test_btc_events import AS_OF, DECISION, NOW, candle, mapping, source, stream
from tests.test_prediction_exact_replay import exact


def case(outcome="yes"):
    data = source()
    final = data["observations"][-1]
    final.update(book=None, fees=None)
    final["market"].update(lifecycle="finalized", provider_status="finalized", result=outcome, settled_ts_ms=NOW + 2000)
    pack = exact()["pack"]
    pack["market"]["market_id"] = data["market_id"]
    pack["forecast"].update(probability_yes="0.50", as_of_ms=AS_OF)
    return {
        "recording": data,
        "mapping": mapping(),
        "spot": stream(candle()),
        "pack": pack,
        "decision_ms": DECISION,
        "as_of_ms": AS_OF,
    }


@pytest.mark.parametrize(("outcome", "classification", "payout"), [("yes", "helped", "2"), ("no", "failed", "0")])
def test_three_comparators_and_ordered_fills_match_between_homes(tmp_path, outcome, classification, payout):
    item = case(outcome)
    original = deepcopy(item)
    report = study(tmp_path / "a", [item])
    with localcontext() as context:
        context.prec = 3
        assert study(tmp_path / "b", [item]) == report
    assert item == original
    assert report["study_sha256"] == manifest.digest({k: v for k, v in report.items() if k != "study_sha256"})
    row = report["decisions"][0]
    assert row["effect"] == classification
    assert row["baseline"]["midpoint"] == "0.45"
    assert row["probabilities"] == {"market": "0.45", "spot": "0.55", "removed": "0.50"}
    assert row["input_sha256"] == manifest.digest(item)
    assert row["executions"]["removed"]["sequence"][0]["status"] == "no_trade"
    trace = row["executions"]["spot"]["sequence"]
    assert [r["status"] for r in trace] == ["waiting", "filled", "settled"]
    assert trace[0]["at_ms"] == DECISION and trace[2]["payout"] == payout
    assert trace[1]["fills"][0]["fee"] == "0.035"
    assert report["scores"]["spot"]["paired"] == 1
    loss = Decimal(report["scores"]["spot"]["brier"])
    assert (loss < Decimal(report["scores"]["removed"]["brier"])) == (classification == "helped")
    assert not (tmp_path / "a/ops.sqlite").exists()


@pytest.mark.parametrize("where", ["decision", "post", "repeat", "empty"])
def test_no_execution_from_a_midpoint_missing_or_repeated_depth(tmp_path, where):
    item = case()
    rows = item["recording"]["observations"]
    if where == "repeat":
        rows[1]["book"]["observed_at_ms"] = DECISION
    elif where == "empty":
        for side in ("yes_asks", "yes_bids", "no_asks", "no_bids"):
            rows[1]["book"][side] = []
    else:
        rows[0 if where == "decision" else 1]["book"] = None
    decision = study(tmp_path, [item])["decisions"][0]
    assert decision["effect"] == "helped"
    if where != "decision":
        assert decision["baseline"]["midpoint"] == "0.45"
    for path in decision["executions"].values():
        assert path["skip"] and not path["sequence"]


def test_late_publish_is_labeled_after_the_fact_and_never_traded(tmp_path):
    item = case()
    item["spot"] = stream(candle(at=DECISION + 1))
    row = study(tmp_path, [item])["decisions"][0]
    assert row["effect"] == "too_late"
    assert row["probabilities"]["spot"] is None
    assert row["executions"]["spot"]["skip"] == "no_available_close"
    assert row["executions"]["removed"]["sequence"]
    assert row["executions"]["market"]["sequence"]


@pytest.mark.parametrize("invalid", ["wrong_pack", "duplicate", "changed_rules", "future_prior", "foreign_result"])
def test_unbound_cases_cannot_enter_a_frozen_study(tmp_path, invalid):
    item = case()
    if invalid == "wrong_pack":
        item["pack"]["market"]["market_id"] = "WRONG"
    elif invalid == "changed_rules":
        item["recording"]["observations"][1]["market"]["rules_primary"] = "changed"
    elif invalid == "future_prior":
        item["pack"]["forecast"]["as_of_ms"] = DECISION + 1
    elif invalid == "foreign_result":
        item["outcome"] = "yes"
    with pytest.raises(ValueError):
        study(tmp_path, [item, item] if invalid == "duplicate" else [item])


def test_unresolved_outcomes_and_missing_spot_are_not_reported_as_failed(tmp_path):
    item = case()
    item["recording"]["observations"].pop()
    assert study(tmp_path, [item])["decisions"][0]["effect"] == "unknown"
    item = case()
    item["spot"] = stream()
    assert study(tmp_path, [item])["decisions"][0]["effect"] == "unavailable"


def test_receiving_holdout_policy_applies_before_study(tmp_path):
    item = case()
    record_holdout_lock(
        tmp_path,
        HoldoutLockKey(item["pack"]["id"], "kraken", "BTCUSD", "1h"),
        holdout_from_ms=NOW - 10,
        holdout_to_ms=NOW + 1000,
        locked_at="2026-12-13T00:00:00Z",
        job_id="x",
        run_id=None,
    )
    with pytest.raises(LockedHoldoutOverlap):
        study(tmp_path, [item])


def test_score_edge_uses_the_same_three_way_sample_even_with_one_missing_input(tmp_path):
    a, b = case(), case("no")
    b["spot"] = stream()
    b["pack"]["market"]["market_id"] = b["recording"]["market_id"] = "KXBTC-OTHER"
    for raw in b["recording"]["observations"]:
        raw["market"]["id"]["market_ticker"] = "KXBTC-OTHER"
    report = study(tmp_path, [a, b])
    assert report["scores"]["removed"]["n"] == 2 and report["scores"]["spot"]["n"] == 1
    assert {summary["n"] for summary in report["common_scores"].values()} == {1}
    assert report["common_scores"]["spot"]["brier"] == "0.2025"
    assert report["common_scores"]["removed"]["brier"] == "0.25"


def test_backdated_final_label_is_unscored(tmp_path):
    item = case()
    item["recording"]["observations"][-1]["market"]["settled_ts_ms"] = DECISION
    row = study(tmp_path, [item])["decisions"][0]
    assert row["target_yes"] is None and row["effect"] == "unknown"


def test_late_but_obsolete_data_is_unavailable(tmp_path):
    from tests.test_btc_events import HOUR

    item = case()
    item["spot"] = stream(candle(at=DECISION + 1, start=NOW - 4 * HOUR))
    assert study(tmp_path, [item])["decisions"][0]["effect"] == "unavailable"


def test_missing_venue_and_invalid_publication_identity_are_safe_refusals(tmp_path):
    bad = case()
    bad["mapping"]["venue"] = []
    with pytest.raises(ValueError):
        study(tmp_path, [bad])
    bad = case()
    del bad["recording"]["observations"][0]["captured_at_ms"]
    with pytest.raises(ValueError):
        study(tmp_path, [bad])


def test_withheld_forecast_cannot_be_unmasked_by_an_offline_study(tmp_path, monkeypatch):
    from krellbot.application.forecasts import ForecastRegistry

    item = case()
    monkeypatch.setattr(ForecastRegistry, "rows", lambda _: [{**item["pack"]["market"], "outcome": "withheld"}])
    with pytest.raises(ValueError):
        study(tmp_path, [item])


@pytest.mark.parametrize("index", [0, 1, 2])
@pytest.mark.parametrize(("key", "value"), [("is_combination", True), ("settlement_bounds", "unsupported")])
def test_nonbinary_or_changed_terms_never_receive_a_study_score(tmp_path, index, key, value):
    item = case()
    item["recording"]["observations"][index]["market"][key] = value
    with pytest.raises(ValueError):
        study(tmp_path, [item])
