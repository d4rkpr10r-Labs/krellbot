"""A discovery score cannot overrule the local rule reviewer."""

import json
from decimal import Decimal

import pytest

from krellbot.application.cross_venue import scan
from krellbot.application.rule_mapping import RuleReview
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import call
from tests.test_paired_simulation import approve, scenario

workstation = events.workstation


def sample(home, venues):
    s = scenario(home, venues)
    rows = {
        p: [{"title": "Will BTC exceed $90,000 by Friday?", "terms": terms, "frame": s["observations"][p]}]
        for p, terms in s["contracts"].items()
    }
    return {**rows, "at_ms": s["at_ms"], "exclude": []}, s


def test_match_binds_review_and_quotes_cannot_imply_execution(tmp_path, workstation):
    app, headers, venues = workstation
    query, s = sample(tmp_path, venues)
    before = scan(tmp_path, **query)
    [item] = before["candidates"]
    assert not item["equivalent"] and item["review"] == "unreviewed"
    assert item["orientation"] == "same" and item["basis"] == "quote_only"
    assert item["quotes"]["kalshi"]["yes"]["currency"] == "USD"
    assert item["quotes"]["polymarket"]["no"]["currency"] == "pUSD"
    for venue, side in (("kalshi", "yes"), ("polymarket", "no")):
        terms = item["quotes"][venue][side]
        assert Decimal(terms["fee"]) > 0
        assert Decimal(terms["cost"]) == Decimal(terms["ask"]) * Decimal(terms["size"]) + Decimal(terms["fee"])
    assert "profit" not in json.dumps(item)
    approve(tmp_path, s)
    [next_item] = scan(tmp_path, **query)["candidates"]
    assert next_item["equivalent"] and next_item["review"] == "approve"
    expiry = query["at_ms"] + 61000
    query["at_ms"] = expiry
    stale = scan(tmp_path, **query)["candidates"][0]
    assert stale["quotes"] == {"kalshi": None, "polymarket": None}
    path = "/api/v1/research/candidates"
    body = json.dumps(query).encode()
    assert call(app, path, headers[:-1], "POST", body)[0] == 403
    assert call(app, path, headers, "POST", body)[2]["candidates"] == [stale]


def test_inversion_unknown_fees_mismatches_and_exclusions_are_independent(tmp_path, workstation):
    _, _, venues = workstation
    query, s = sample(tmp_path, venues)
    second = query["polymarket"][0]
    second["title"] = "Will BTC stay below $90000 by Friday?"
    second["terms"]["orientation"] = "no"
    second["frame"]["fees"] = None
    [item] = scan(tmp_path, **query)["candidates"]
    assert item["orientation"] == "inverted" and "orientation" in item["blocked"]
    assert not item["equivalent"]
    assert item["quotes"]["polymarket"]["yes"]["fee"] is None
    assert item["quotes"]["polymarket"]["yes"]["cost"] is None
    assert item["quotes"]["kalshi"]["yes"]["fee"] is not None
    key = [s["contracts"][p]["market_id"] for p in ("kalshi", "polymarket")]
    assert not scan(tmp_path, **{**query, "exclude": [key]})["candidates"]
    RuleReview(tmp_path).decide(s["contracts"], item["review_sha256"], "reject")
    assert not scan(tmp_path, **query)["candidates"]


def test_unrelated_market_and_different_threshold_not_matched_even_on_similar_questions(tmp_path, workstation):
    _, _, venues = workstation
    query, _ = sample(tmp_path, venues)
    for title in ("What will the unemployment rate be?", "Will BTC exceed $95,000 by Friday?"):
        query["polymarket"][0]["title"] = title
        assert scan(tmp_path, **query)["candidates"] == []
    for count in (2, 17):
        with pytest.raises(ValueError):
            scan(tmp_path, **{**query, "kalshi": query["kalshi"] * count})


def test_revised_terms_cannot_borrow_an_old_approval(tmp_path, workstation):
    _, _, venues = workstation
    query, s = sample(tmp_path, venues)
    approve(tmp_path, s)
    query["polymarket"][0]["frame"]["market"]["rules_primary"] = "updated after review"
    [item] = scan(tmp_path, **query)["candidates"]
    assert not item["equivalent"]
    assert item["quotes"]["polymarket"] is None
