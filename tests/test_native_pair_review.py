"""Consent to a contract review must not transfer when both market and book ids change."""

import json
from copy import deepcopy

import pytest

from krellbot.application.rule_mapping import RuleReview
from tests import test_prediction_market_workflow as events
from tests.test_cross_venue_candidates import sample
from tests.test_markets_read_api import call
from tests.test_paired_simulation import approve
from tests.test_prediction_replay_refusals import tree

workstation = events.workstation
MODE = "native-pair/v2"
HEADER = "X-Krellbot-Pair-Review"


@pytest.fixture
def station(tmp_path, workstation):
    app, auth, venues = workstation
    batch, simulation = sample(tmp_path, venues)
    review = {k: simulation[k] for k in ("contracts", "observations", "at_ms")}

    def post(route, body, *, mode=MODE, expect=200):
        headers = auth + ([(HEADER, mode)] if mode is not None else [])
        prefix = "/api/v1/research/native-v2/" if mode is not None else "/api/v1/research/"
        status, _, result = call(app, prefix + route, headers, "POST", json.dumps(body).encode())
        assert status == expect, result
        return result

    return batch, review, simulation, post


def test_declaration_consent_is_never_native_consent(tmp_path, station):
    batch, review, simulation, post = station
    approve(tmp_path, simulation)
    legacy = RuleReview(tmp_path).inspect(review["contracts"])
    assert legacy["equivalent"] and legacy["review_scope"] == "declarations_only"
    assert post("paired-simulation", simulation, mode=None)["review_scope"] == "declarations_only"
    [row] = post("candidates", batch)["candidates"]
    assert row["review_scope"] == MODE and row["review"] == "unreviewed"
    assert not row["equivalent"] and row["review_sha256"] != legacy["sha256"]
    post("paired-simulation", simulation, expect=400)
    post("paired-simulation", {**simulation, "sha256": legacy["sha256"]}, expect=400)
    post("rule-review", {**review, "decision": "approve", "sha256": legacy["sha256"]}, expect=400)
    post("candidates", batch, mode="native-pair/v3", expect=400)


def confirmed(batch, review, post):
    [row] = post("candidates", batch)["candidates"]
    digest = row["review_sha256"]
    assert post("rule-review", review)["sha256"] == digest
    result = post("rule-review", {**review, "decision": "approve", "sha256": digest})
    assert result["review_scope"] == MODE and result["equivalent"]
    return digest


@pytest.mark.parametrize("change", ["tokens", "condition", "yes_label", "event", "label_missing", "book_only"])
def test_native_changes_require_new_exact_approval(station, change):
    batch, review, simulation, post = station
    digest = confirmed(batch, review, post)
    market = review["observations"]["kalshi"]["market"]
    raw = review["observations"]["polymarket"]
    if change == "yes_label":
        market["yes_label"] += " changed"
    elif change == "label_missing":
        market["yes_label"] = "unknown"
    elif change == "event":
        market["event_ticker"] = "KX-OTHER"
    elif change == "book_only":
        raw["book"]["instrument"]["condition_id"] = "0x" + "ea" * 32
    else:
        for native in (raw["instrument"], raw["book"]["instrument"]):
            if change == "tokens":
                native["yes_asset_id"], native["no_asset_id"] = native["no_asset_id"], native["yes_asset_id"]
            else:
                native["condition_id"] = "0x" + "ea" * 32
    [row] = post("candidates", batch)["candidates"]
    assert not row["equivalent"] and row["review"] == "unreviewed"
    assert row["review_sha256"] != digest
    if change in ("label_missing", "book_only"):
        assert row["blocked"]
    post("paired-simulation", {**simulation, "sha256": digest}, expect=400)
    post("rule-review", {**review, "sha256": digest, "decision": "approve"}, expect=400)


def test_prices_change_while_native_identity_stays_pinned_and_revocable(tmp_path, station):
    batch, review, simulation, post = station
    digest = confirmed(batch, review, post)
    before = tree(tmp_path)
    review["observations"]["polymarket"]["book"]["no_asks"][0]["quantity"] = "2"
    [row] = post("candidates", batch)["candidates"]
    assert row["equivalent"] and row["review_sha256"] == digest
    report = post("paired-simulation", {**simulation, "sha256": digest})
    assert report["matched"] == "2" and report["unmatched"]["kalshi"] == "3"
    assert report["review_scope"] == MODE and report["review_sha256"] == digest
    assert tree(tmp_path) == before
    other = deepcopy(simulation)
    post("rule-review", {**review, "sha256": digest, "decision": "reject"})
    assert post("candidates", batch)["candidates"] == []
    post("paired-simulation", {**other, "sha256": digest}, expect=400)


def test_native_scope_never_bypasses_orientation_or_stale_frame(station):
    batch, review, _, post = station
    review["contracts"]["polymarket"]["orientation"] = "no"
    [row] = post("candidates", batch)["candidates"]
    assert not row["equivalent"] and row["orientation"] == "inverted"
    post("rule-review", {**review, "sha256": row["review_sha256"], "decision": "approve"}, expect=400)
    review["contracts"]["polymarket"]["orientation"] = "yes"
    batch["at_ms"] += 61_000
    review["at_ms"] = batch["at_ms"]
    [row] = post("candidates", batch)["candidates"]
    assert not row["equivalent"] and row["blocked"]
    post("rule-review", {**review, "sha256": row["review_sha256"], "decision": "approve"}, expect=400)


@pytest.mark.parametrize(
    ("requested", "first", "second", "matched", "unmatched", "fee", "debit"),
    [
        ("5", "2", "3", "2", "3", "0.024", "0.824"),
        ("6.99", "2", "5", "2", "4.99", "0.024", "0.824"),
        ("7", "2", "5", "7", "0", "0.08448", "2.93448"),
        ("10", "5", "5", "10", "0", "0.12048", "4.17048"),
    ],
)
def test_each_new_purchase_must_meet_the_minimum_after_a_partial_fill(
    tmp_path, station, requested, first, second, matched, unmatched, fee, debit
):
    batch, review, simulation, post = station
    raw = simulation["observations"]["polymarket"]
    assert raw["market"]["quantity_rule"]["minimum"] == "5"
    raw["book"]["no_asks"] = [{"price": "0.40", "quantity": first}, {"price": "0.41", "quantity": second}]
    query = {**simulation, "quantity": requested, "sha256": confirmed(batch, review, post)}
    before = tree(tmp_path)
    report = post("paired-simulation", query)
    assert report["basis"] == "recorded_depth" and report["matched"] == matched
    assert report["unmatched"] == {"kalshi": unmatched, "polymarket": "0"}
    leg = report["legs"]["polymarket"]
    assert (leg["filled"], leg["fee"], leg["debit"]) == (matched, fee, debit)
    if matched == requested:
        assert leg["status"] == "filled" and "next_order_minimum" not in leg
        assert [row["quantity"] for row in leg["levels"]] == [first, second]
    else:
        assert leg["status"] == "partial" and leg["next_order_minimum"] == "5"
        assert leg["levels"] == [{"price": "0.4", "quantity": first, "debit": debit}]
    assert post("paired-simulation", query) == report
    assert tree(tmp_path) == before
