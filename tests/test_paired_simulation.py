"""Paired studies cannot assume the missing side executed."""

import json
from decimal import Decimal

import pytest

from krellbot.application.paired_simulation import simulate
from krellbot.application.rule_mapping import RuleReview
from krellbot.predictions.replay import capture
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import call
from tests.test_prediction_replay_refusals import tree
from tests.test_rule_mapping import pair

workstation = events.workstation


def scenario(home, venues):
    contracts = pair()
    contracts["kalshi"]["market_id"] = events.KALSHI_ID
    observations = {}
    for provider, terms in contracts.items():
        raw = capture(home, provider, terms["market_id"], venues)["observations"][0]
        raw["market"]["rules_primary"] = terms["rules"]
        raw["market"]["rules_secondary"] = "" if provider == "kalshi" else terms["source"]
        raw["market"]["close_ts_ms"] = terms["cutoff_ms"]
        observations[provider] = raw
    return {
        "contracts": contracts,
        "observations": observations,
        "at_ms": venues.ms,
        "quantity": "5",
        "kalshi_side": "yes",
    }


def approve(home, data):
    review = RuleReview(home)
    preview = review.inspect(data["contracts"])
    review.decide(data["contracts"], preview["sha256"], "approve")


def test_local_review_is_required_and_both_cash_domains_stay_separate(workstation, tmp_path):
    app, headers, venues = workstation
    data = scenario(tmp_path, venues)
    with pytest.raises(ValueError):
        simulate(tmp_path, **data)
    approve(tmp_path, data)
    before = tree(tmp_path)
    report = simulate(tmp_path, **data)
    assert report["matched"] == "5" and report["unmatched"] == {"kalshi": "0", "polymarket": "0"}
    assert report["basis"] == "recorded_depth"
    for p, side in (("kalshi", "yes"), ("polymarket", "no")):
        leg = report["legs"][p]
        assert leg["side"] == side and leg["status"] == "filled"
        assert Decimal(leg["fee"]) > 0
        assert Decimal(leg["debit"]) == Decimal(leg["fee"]) + Decimal(leg["notional"])
    assert "profit" not in report and "combined_cash" not in report
    path = "/api/v1/research/paired-simulation"
    body = json.dumps(data).encode()
    assert call(app, path, headers[:-1], "POST", body)[0] == 403
    assert call(app, path, headers, "POST", body)[2] == report
    assert tree(tmp_path) == before


@pytest.mark.parametrize(
    "reason", ["no_depth", "fees_unknown", "stale", "quote_only", "rule_change", "closed", "missing"]
)
def test_missing_or_invalid_leg_cannot_complete_a_pair(tmp_path, workstation, reason):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    event = data["observations"]["polymarket"]
    if reason == "missing":
        data["observations"]["polymarket"] = None
    elif reason == "quote_only":
        data["observations"]["polymarket"] = {"quote": "0.42", "observed_ms": data["at_ms"]}
    elif reason == "no_depth":
        event["book"]["no_asks"] = []
    elif reason == "fees_unknown":
        event["fees"] = None
    elif reason == "rule_change":
        event["market"]["rules_primary"] += " different"
    elif reason == "stale":
        event["book"]["observed_at_ms"] -= 61000
    elif reason == "closed":
        event["market"]["close_ts_ms"] = data["at_ms"]
    result = simulate(tmp_path, **data)
    assert result["legs"]["polymarket"]["filled"] == "0"
    assert result["matched"] == "0" and result["unmatched"] == {"kalshi": "5", "polymarket": "0"}
    if reason == "quote_only":
        assert result["legs"]["polymarket"]["status"] == "quote_only"
        assert result["basis"] == "quote_only"


def test_depth_is_limited_and_order_can_be_reversed(tmp_path, workstation):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    data.update(kalshi_side="no", quantity="10")
    raw = data["observations"]["polymarket"]
    raw["book"]["yes_asks"][0]["quantity"] = "6"
    result = simulate(tmp_path, **data)
    assert result["matched"] == "6"
    assert result["legs"]["polymarket"]["side"] == "yes"
    assert result["unmatched"]["kalshi"] == "4"
    raw["book"]["instrument"]["yes_asset_id"] = "123"
    assert simulate(tmp_path, **data)["unmatched"]["kalshi"] == "10"


def test_a_settlement_tick_cannot_back_a_paired_fill_even_with_open_flag(tmp_path, workstation):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    raw = data["observations"]["polymarket"]
    raw["market"]["settled_ts_ms"] = raw["captured_at_ms"]
    report = simulate(tmp_path, **data)
    assert report["unmatched"]["kalshi"] == "5"
    assert report["legs"]["polymarket"]["filled"] == "0"


def test_disordered_ladder_cannot_offer_only_its_favorable_first_row(tmp_path, workstation):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    raw = data["observations"]["polymarket"]
    raw["book"]["no_asks"].append({"price": "0.35", "quantity": "10"})
    assert simulate(tmp_path, **data)["matched"] == "0"


def test_no_price_uses_native_yes_grid_without_changing_debit(tmp_path, workstation):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    data["kalshi_side"] = "no"
    raw = data["observations"]["kalshi"]
    raw["market"]["price_grid"]["bands"] = [
        {"start": "0", "end": "0.5", "step": "0.01"},
        {"start": "0.5", "end": "1", "step": "0.05"},
    ]
    raw["book"]["yes_bids"][0]["price"] = "0.41"
    raw["book"]["no_asks"][0]["price"] = "0.59"
    leg = simulate(tmp_path, **data)["legs"]["kalshi"]
    assert leg["filled"] == "5"
    assert leg["notional"] == "2.95"


def test_substep_dust_does_not_hide_a_valid_second_level(tmp_path, workstation):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    raw = data["observations"]["polymarket"]
    raw["market"]["quantity_rule"]["step"] = "1"
    raw["book"]["no_asks"].insert(0, {"price": "0.39", "quantity": "0.1"})
    assert simulate(tmp_path, **data)["matched"] == "5"
