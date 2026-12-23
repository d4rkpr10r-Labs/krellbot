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


def test_kalshi_fees_round_as_one_paper_order_across_levels(tmp_path, workstation):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    book = data["observations"]["kalshi"]["book"]
    book["yes_asks"] = [
        {"price": "0.55", "quantity": "1"},
        {"price": "0.56", "quantity": "1"},
        {"price": "0.57", "quantity": "3"},
    ]
    book["no_bids"] = [
        {"price": "0.45", "quantity": "1"},
        {"price": "0.44", "quantity": "1"},
        {"price": "0.43", "quantity": "3"},
    ]
    report = simulate(tmp_path, **data)
    leg = report["legs"]["kalshi"]
    # One order carries Kalshi's rounding fee across fills and rebates it in whole $0.0001 steps.
    assert leg["filled"] == "5" and leg["notional"] == "2.82"
    assert leg["fee"] == "0.0861" and leg["debit"] == "2.9061"
    assert [row["fee"] for row in leg["levels"]] == ["0.0174", "0.0172", "0.0515"]
    assert leg["fee_model"] == "kalshi-fees-2026-12-13"
    assert report["legs"]["polymarket"]["fee_model"] == "polymarket-usdc-taker-v1"
    assert report["matched"] == "5"


@pytest.mark.parametrize("deadline", ["waiver_until_ms", "valid_until_ms"])
def test_kalshi_fee_terms_must_still_hold_at_the_study_time(tmp_path, workstation, deadline):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    raw = data["observations"]["kalshi"]
    raw["fees"][deadline] = raw["captured_at_ms"] + 1000
    assert raw["captured_at_ms"] + 1000 <= data["at_ms"]
    report = simulate(tmp_path, **data)
    assert report["legs"]["kalshi"]["filled"] == "0"
    assert report["legs"]["kalshi"]["status"] == "fees_expired"
    assert report["matched"] == "0" and report["unmatched"] == {"kalshi": "0", "polymarket": "5"}


def test_an_active_kalshi_waiver_removes_only_the_kalshi_trade_fee(tmp_path, workstation):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    data["observations"]["kalshi"]["fees"]["waiver_until_ms"] = data["at_ms"] + 1
    legs = simulate(tmp_path, **data)["legs"]
    assert (legs["kalshi"]["fee"], legs["kalshi"]["debit"]) == ("0", "2.5")
    assert (legs["polymarket"]["fee"], legs["polymarket"]["debit"]) == ("0.06", "2.06")


def test_unversioned_kalshi_fee_terms_cannot_back_a_leg(tmp_path, workstation):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    data["observations"]["kalshi"]["fees"] = {"fee_type": "quadratic", "multiplier": "1"}
    report = simulate(tmp_path, **data)
    assert report["legs"]["kalshi"]["status"] == "fees_unverified"
    assert report["unmatched"] == {"kalshi": "0", "polymarket": "5"}


@pytest.mark.parametrize(("provider", "currency"), [("kalshi", "pUSD"), ("polymarket", "USD")])
def test_a_leg_settling_in_another_cash_domain_cannot_fill(tmp_path, workstation, provider, currency):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    data["observations"][provider]["market"]["payoff"]["currency"] = currency
    report = simulate(tmp_path, **data)
    assert report["legs"][provider]["filled"] == "0"
    assert report["legs"][provider]["status"] == "currency_mismatch"
    other = "polymarket" if provider == "kalshi" else "kalshi"
    assert report["matched"] == "0" and report["unmatched"] == {provider: "0", other: "5"}


@pytest.mark.parametrize(
    ("name", "forged"),
    [
        ("Host", "krellbot.example"),
        ("Origin", "https://krellbot.example"),
        ("Cookie", "krellbot_session=forged"),
        ("X-Krellbot-CSRF", "forged"),
    ],
)
def test_paired_route_refuses_a_foreign_or_forged_request(tmp_path, workstation, name, forged):
    app, headers, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    before = tree(tmp_path)
    changed = [(key, forged if key == name else value) for key, value in headers]
    assert changed != headers
    path = "/api/v1/research/paired-simulation"
    assert call(app, path, changed, "POST", json.dumps(data).encode())[0] == 403
    assert tree(tmp_path) == before


def test_paired_route_refuses_unknown_fields_and_an_unreviewed_pair(tmp_path, workstation):
    app, headers, venues = workstation
    data = scenario(tmp_path, venues)
    path = "/api/v1/research/paired-simulation"
    status, _, body = call(app, path, headers, "POST", json.dumps(data).encode())
    assert status == 400 and body["error"] == {
        "code": "invalid_pair",
        "message": "Review both legs and check the paired observations.",
    }
    approve(tmp_path, data)
    assert call(app, path, headers, "POST", json.dumps({**data, "account": "paper"}).encode())[0] == 400
    assert call(app, path, headers, "POST", json.dumps(data).encode())[0] == 200
