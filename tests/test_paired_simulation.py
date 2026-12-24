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


def market(data, provider="polymarket"):
    return data["observations"][provider]["market"]


def book(data, provider="polymarket"):
    return data["observations"][provider]["book"]


def statuses(report):
    return {provider: leg["status"] for provider, leg in report["legs"].items()}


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
    # The fee terms used, in the shape a paper order records them.
    assert report["legs"]["kalshi"]["fee_schedule"] == {"fee_type": "quadratic", "multiplier": "1"}
    assert report["legs"]["polymarket"]["fee_schedule"] == {"rate": "0.05"}
    assert "profit" not in report and "combined_cash" not in report
    path = "/api/v1/research/paired-simulation"
    body = json.dumps(data).encode()
    assert call(app, path, headers[:-1], "POST", body)[0] == 403
    assert call(app, path, headers, "POST", body)[2] == report
    assert tree(tmp_path) == before


@pytest.mark.parametrize(
    ("reason", "status"),
    [
        ("no_depth", "no_depth"),
        ("fees_unknown", "fees_unknown"),
        ("stale", "stale"),
        ("quote_only", "quote_only"),
        ("rule_change", "terms_change"),
        # A close moved to the study time no longer matches the reviewed cutoff,
        # so the term check refuses it before eligibility is asked.
        ("close_moved_to_study_time", "terms_change"),
        ("missing", "missing"),
    ],
)
def test_missing_or_invalid_leg_cannot_complete_a_pair(tmp_path, workstation, reason, status):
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
    elif reason == "close_moved_to_study_time":
        event["market"]["close_ts_ms"] = data["at_ms"]
    result = simulate(tmp_path, **data)
    leg = result["legs"]["polymarket"]
    assert leg["filled"] == "0" and leg["status"] == status
    assert result["matched"] == "0" and result["unmatched"] == {"kalshi": "5", "polymarket": "0"}
    assert result["basis"] == ("quote_only" if reason == "quote_only" else "unmatched")
    if reason == "quote_only":
        # The quote is the price of this leg's own side.
        assert leg["side"] == "no" and leg["quoted_price"] == "0.42"


@pytest.mark.parametrize(
    "change",
    [
        lambda data: market(data).update(provider_status="closed", lifecycle="closed"),
        lambda data: market(data).update(provider_status="not_accepting_orders", lifecycle="paused"),
        lambda data: market(data).update(is_combination=True),
        lambda data: market(data).update(open_ts_ms=data["at_ms"] + 1),
        lambda data: data.update(at_ms=data["observations"]["polymarket"]["captured_at_ms"] - 1),
    ],
    ids=["closed", "paused", "combination", "not_yet_open", "captured_after_study_time"],
)
def test_a_market_that_cannot_trade_at_the_study_time_cannot_fill(tmp_path, workstation, change):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    change(data)
    report = simulate(tmp_path, **data)
    assert statuses(report) == {"kalshi": "filled", "polymarket": "ineligible"}
    assert report["matched"] == "0" and report["basis"] == "unmatched"
    assert report["unmatched"] == {"kalshi": "5", "polymarket": "0"}


def test_a_market_past_its_reviewed_close_cannot_fill(tmp_path, workstation):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    for provider, terms in data["contracts"].items():
        terms["cutoff_ms"] = data["at_ms"]
        market(data, provider)["close_ts_ms"] = data["at_ms"]
    approve(tmp_path, data)
    report = simulate(tmp_path, **data)
    assert statuses(report) == {"kalshi": "ineligible", "polymarket": "ineligible"}
    assert report["matched"] == "0" and report["basis"] == "unmatched"


@pytest.mark.parametrize(
    ("provider", "field", "value", "status"),
    [
        ("polymarket", "rules_secondary", "Another reference index", "source_change"),
        ("polymarket", "close_ts_ms", pair()["polymarket"]["cutoff_ms"] + 1, "terms_change"),
        ("kalshi", "close_ts_ms", pair()["kalshi"]["cutoff_ms"] + 1, "terms_change"),
        # Kalshi's secondary rules join its rule text, so unreviewed extra text refuses the leg.
        ("kalshi", "rules_secondary", "If the index is unavailable, use its successor.", "terms_change"),
    ],
)
def test_each_capture_must_carry_the_reviewed_source_close_and_rule_text(
    tmp_path, workstation, provider, field, value, status
):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    market(data, provider)[field] = value
    report = simulate(tmp_path, **data)
    other = "kalshi" if provider == "polymarket" else "polymarket"
    assert statuses(report) == {provider: status, other: "filled"}
    assert report["matched"] == "0" and report["unmatched"] == {provider: "0", other: "5"}


def test_kalshi_rule_text_is_its_primary_and_secondary_rules_joined_by_a_blank_line(tmp_path, workstation):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    secondary = "If the index is unavailable, use its successor."
    joined = data["contracts"]["kalshi"]["rules"] + "\n\n" + secondary
    for terms in data["contracts"].values():
        terms["rules"] = joined
    market(data, "kalshi")["rules_secondary"] = secondary
    market(data)["rules_primary"] = joined
    approve(tmp_path, data)
    report = simulate(tmp_path, **data)
    assert statuses(report) == {"kalshi": "filled", "polymarket": "filled"} and report["matched"] == "5"


def captures(home, venues):
    ids = {"kalshi": events.KALSHI_ID, "polymarket": "123"}
    return {provider: capture(home, provider, key, venues)["observations"][0] for provider, key in ids.items()}


@pytest.mark.parametrize(("source", "status"), [("shared", "source_change"), ("polymarket", "terms_change")])
def test_a_paraphrased_review_cannot_pair_unedited_captures(tmp_path, workstation, source, status):
    _, _, venues = workstation
    observations = captures(tmp_path, venues)
    own = {provider: raw["market"] for provider, raw in observations.items()}
    # Each venue keeps its own wording and close time.
    assert own["kalshi"]["rules_primary"] != own["polymarket"]["rules_primary"]
    assert own["kalshi"]["close_ts_ms"] != own["polymarket"]["close_ts_ms"]
    contracts = pair()
    contracts["kalshi"]["market_id"] = events.KALSHI_ID
    if source == "polymarket":
        for terms in contracts.values():
            terms["source"] = own["polymarket"]["rules_secondary"]
    assert all(contracts["kalshi"]["rules"] not in (m["rules_primary"], m["rules_secondary"]) for m in own.values())
    data = {
        "contracts": contracts,
        "observations": observations,
        "at_ms": venues.ms,
        "quantity": "5",
        "kalshi_side": "yes",
    }
    approve(tmp_path, data)
    report = simulate(tmp_path, **data)
    assert statuses(report) == {"kalshi": "terms_change", "polymarket": status}
    assert report["matched"] == "0" and report["basis"] == "unmatched"
    assert report["unmatched"] == {"kalshi": "0", "polymarket": "0"}


@pytest.mark.parametrize("wording", ["kalshi", "polymarket"])
def test_reviewing_one_venues_own_wording_still_leaves_the_other_leg_unmatched(tmp_path, workstation, wording):
    _, _, venues = workstation
    observations = captures(tmp_path, venues)
    own = observations[wording]["market"]
    rules = own["rules_primary"]
    if wording == "kalshi":
        rules = "\n\n".join(filter(None, (rules, own["rules_secondary"])))
    terms = {
        **pair()["kalshi"],
        "rules": rules,
        "source": observations["polymarket"]["market"]["rules_secondary"],
        "cutoff_ms": own["close_ts_ms"],
    }
    contracts = {"kalshi": {**terms, "market_id": events.KALSHI_ID}, "polymarket": {**terms, "market_id": "123"}}
    data = {
        "contracts": contracts,
        "observations": observations,
        "at_ms": venues.ms,
        "quantity": "5",
        "kalshi_side": "yes",
    }
    approve(tmp_path, data)
    report = simulate(tmp_path, **data)
    other = "polymarket" if wording == "kalshi" else "kalshi"
    assert statuses(report) == {wording: "filled", other: "terms_change"}
    assert report["matched"] == "0" and report["basis"] == "unmatched"
    assert report["unmatched"] == {wording: "5", other: "0"}


@pytest.mark.parametrize(
    ("observed", "status"),
    [
        (lambda data: market(data).update(observed_at_ms=data["at_ms"] - 60001), "stale"),
        (lambda data: market(data).update(observed_at_ms=data["at_ms"] - 60000), "filled"),
        (lambda data: book(data).update(observed_at_ms=data["at_ms"] - 60000), "filled"),
    ],
    ids=["market_past_60s_beside_fresh_book", "market_at_60s", "book_at_60s"],
)
def test_book_and_market_must_each_be_at_most_sixty_seconds_old(tmp_path, workstation, observed, status):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    observed(data)
    assert statuses(simulate(tmp_path, **data)) == {"kalshi": "filled", "polymarket": status}


@pytest.mark.parametrize(("age", "status"), [(60001, "invalid_quote"), (-1, "invalid_quote"), (60000, "quote_only")])
def test_a_quote_must_be_at_most_sixty_seconds_old_and_not_after_the_study_time(tmp_path, workstation, age, status):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    data["observations"]["polymarket"] = {"quote": "0.42", "observed_ms": data["at_ms"] - age}
    report = simulate(tmp_path, **data)
    assert statuses(report) == {"kalshi": "filled", "polymarket": status}
    assert report["matched"] == "0" and report["basis"] == ("quote_only" if status == "quote_only" else "unmatched")


@pytest.mark.parametrize(
    "change",
    [
        # Deep levels that a five-contract sweep never reaches still refuse the leg.
        lambda data: book(data)["no_asks"].append({"price": "0.405", "quantity": "1"}),
        lambda data: book(data)["no_bids"].append({"price": "0.105", "quantity": "1"}),
        lambda data: book(data)["no_bids"].append({"price": "0.35", "quantity": "1"}),
    ],
    ids=["off_grid_ask", "off_grid_bid", "unordered_bids"],
)
def test_one_malformed_level_on_the_legs_side_refuses_the_whole_leg(tmp_path, workstation, change):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    change(data)
    report = simulate(tmp_path, **data)
    assert statuses(report) == {"kalshi": "filled", "polymarket": "invalid_depth"} and report["matched"] == "0"


@pytest.mark.parametrize("bid", ["0.40", "0.41"], ids=["locked", "crossed"])
def test_a_locked_or_crossed_book_cannot_fill(tmp_path, workstation, bid):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    book(data)["no_bids"][0]["price"] = bid
    report = simulate(tmp_path, **data)
    assert statuses(report) == {"kalshi": "filled", "polymarket": "crossed"} and report["matched"] == "0"


@pytest.mark.parametrize(
    ("quantity", "expected"),
    [
        # Polymarket's captured minimum order is 5; Kalshi's is 0.01.
        ("4.99", {"kalshi": "filled", "polymarket": "quantity_rule"}),
        # Both venues count in steps of 0.01.
        ("5.001", {"kalshi": "quantity_rule", "polymarket": "quantity_rule"}),
    ],
)
def test_quantity_must_fit_each_venues_step_and_minimum(tmp_path, workstation, quantity, expected):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    data["quantity"] = quantity
    report = simulate(tmp_path, **data)
    assert statuses(report) == expected and report["matched"] == "0"
    assert report["legs"]["polymarket"]["filled"] == "0"


@pytest.mark.parametrize("outcome", [{"result": "yes"}, {"settlement_value": "1"}], ids=["result", "settlement_value"])
def test_a_recorded_result_or_settlement_value_alone_refuses_the_leg(tmp_path, workstation, outcome):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    market(data).update(outcome)
    report = simulate(tmp_path, **data)
    assert statuses(report) == {"kalshi": "filled", "polymarket": "settlement"} and report["matched"] == "0"


def test_polymarket_tokens_of_another_market_are_refused(tmp_path, workstation):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    raw = data["observations"]["polymarket"]
    # The frame and its book agree, but neither names the reviewed market.
    raw["instrument"]["market_id"] = raw["book"]["instrument"]["market_id"] = "124"
    report = simulate(tmp_path, **data)
    assert statuses(report) == {"kalshi": "filled", "polymarket": "invalid"} and report["matched"] == "0"


def test_kalshi_prices_with_trailing_zeros_fill_as_their_plain_value(tmp_path, workstation):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    data["quantity"] = "5.01"
    plain = simulate(tmp_path, **data)["legs"]["kalshi"]
    padded = book(data, "kalshi")
    padded["yes_asks"][0]["price"] = padded["no_bids"][0]["price"] = "0.500000"
    leg = simulate(tmp_path, **data)["legs"]["kalshi"]
    assert leg == plain and (leg["status"], leg["fee"], leg["debit"]) == ("filled", "0.0877", "2.5927")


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
    assert report["legs"]["polymarket"]["status"] == "settlement"


def test_disordered_ladder_cannot_offer_only_its_favorable_first_row(tmp_path, workstation):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    raw = data["observations"]["polymarket"]
    raw["book"]["no_asks"].append({"price": "0.35", "quantity": "10"})
    report = simulate(tmp_path, **data)
    assert report["matched"] == "0"
    assert report["legs"]["polymarket"]["status"] == "invalid_depth"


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
    report = simulate(tmp_path, **data)
    assert report["matched"] == "5"
    # The 0.1 contract of dust is below the step and is skipped, not bought.
    leg = report["legs"]["polymarket"]
    assert leg["levels"] == [{"price": "0.4", "quantity": "5", "fee": "0.06", "debit": "2.06"}]
    assert (leg["notional"], leg["debit"]) == ("2", "2.06")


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


@pytest.mark.parametrize("ends", ["before", "at"])
@pytest.mark.parametrize("deadline", ["waiver_until_ms", "valid_until_ms"])
def test_kalshi_fee_terms_must_still_hold_at_the_study_time(tmp_path, workstation, deadline, ends):
    _, _, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    raw = data["observations"]["kalshi"]
    raw["fees"][deadline] = raw["captured_at_ms"] + 1000 if ends == "before" else data["at_ms"]
    assert raw["captured_at_ms"] < raw["fees"][deadline] <= data["at_ms"]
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
    # The zero fee shows the waiver behind it.
    assert legs["kalshi"]["fee_schedule"] == {
        "fee_type": "quadratic",
        "multiplier": "1",
        "waiver_until_ms": str(data["at_ms"] + 1),
    }
    assert legs["polymarket"]["fee_schedule"] == {"rate": "0.05"}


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


def test_quantity_and_study_time_have_upper_bounds(tmp_path, workstation):
    app, headers, venues = workstation
    data = scenario(tmp_path, venues)
    approve(tmp_path, data)
    largest = simulate(tmp_path, **{**data, "quantity": "1000000"})
    assert statuses(largest) == {"kalshi": "partial", "polymarket": "partial"} and largest["matched"] == "20"
    assert simulate(tmp_path, **{**data, "at_ms": 253402300799999})["at_ms"] == 253402300799999
    path = "/api/v1/research/paired-simulation"
    for change in ({"quantity": "1000001"}, {"at_ms": 253402300800000}):
        with pytest.raises(ValueError):
            simulate(tmp_path, **{**data, **change})
        assert call(app, path, headers, "POST", json.dumps({**data, **change}).encode())[0] == 400
