"""Each contractual term and the operator's review bind a research pair."""

import json

import pytest

from krellbot.application.rule_mapping import RuleReview
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app


def pair():
    terms = {
        "rules": "Settle from the published reference close.",
        "source": "BTC Reference Index",
        "timezone": "UTC",
        "cutoff_ms": 1800000000000,
        "orientation": "yes",
        "void": "refund",
        "settlement": "binary USD 1 at 00:00 UTC",
    }
    return {"kalshi": {"market_id": "KXBTC-1", **terms}, "polymarket": {"market_id": "123", **terms}}


def test_manual_exact_mapping_is_local_revocable_and_digest_bound(tmp_path):
    contracts = pair()
    review = RuleReview(tmp_path)
    before = review.inspect(contracts)
    assert not before["equivalent"] and before["decision"] == "unreviewed"
    assert not list(tmp_path.iterdir())
    assert before["terms"]["kalshi"]["rule_sha256"] == before["terms"]["polymarket"]["rule_sha256"]
    review.decide(contracts, before["sha256"], "approve")
    assert RuleReview(tmp_path).inspect(contracts)["equivalent"]
    contracts["kalshi"]["market_id"] = "KXBTC-2"
    assert not review.inspect(contracts)["equivalent"]
    with pytest.raises(ValueError):
        review.decide(contracts, before["sha256"], "approve")
    again = review.decide(pair(), before["sha256"], "reject")
    assert not again["equivalent"] and again["decision"] == "reject"
    assert not RuleReview(tmp_path).inspect(pair())["equivalent"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("rules", "Settle from the published reference CLOSE."),
        ("source", "different index"),
        ("timezone", "America/New_York"),
        ("cutoff_ms", 1800000000001),
        ("orientation", "no"),
        ("void", "split"),
        ("settlement", "USDC at midnight"),
        ("void", None),
        ("rules", ""),
    ],
)
def test_a_single_mismatch_or_unknown_cannot_be_overridden(tmp_path, field, value):
    contracts = pair()
    contracts["polymarket"][field] = value
    review = RuleReview(tmp_path)
    before = review.inspect(contracts)
    assert not before["equivalent"] and field in before["blocked"]
    with pytest.raises(ValueError):
        review.decide(contracts, before["sha256"], "approve")
    assert not list(tmp_path.iterdir())


def test_an_imported_decision_or_changed_local_file_is_not_a_review(tmp_path):
    review = RuleReview(tmp_path)
    contracts = pair()
    with pytest.raises(ValueError):
        review.inspect({**contracts, "decision": "approve"})
    before = review.inspect(contracts)
    review.decide(contracts, before["sha256"], "approve")
    [path] = list(tmp_path.rglob("*.json"))
    path.write_text(json.dumps({"decision": "approve", "sha256": before["sha256"]}))
    assert review.inspect(contracts)["decision"] == "unverifiable"
    assert not review.inspect(contracts)["equivalent"]


def test_review_requires_session_and_explicit_action(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    url = "/api/v1/research/rule-review"

    def post(h, **action):
        body = json.dumps({"contracts": pair(), **action}).encode()
        return call(
            app, url, [*h, ("Content-Length", str(len(body))), ("Content-Type", "application/json")], "POST", body
        )

    assert post(headers[:-1])[0] == 403
    first = post(headers)[2]
    assert not first["equivalent"]
    assert post(headers, decision="approve")[0] == 400
    assert post(headers, decision="approve", sha256=first["sha256"])[2]["equivalent"]
    assert post(headers, decision="arm", sha256=first["sha256"])[0] == 400


def test_ambiguous_local_decision_is_unverifiable(tmp_path):
    review = RuleReview(tmp_path)
    contracts = pair()
    review.decide(contracts, review.inspect(contracts)["sha256"], "approve")
    [path] = list(tmp_path.rglob("*.json"))
    path.write_bytes(b'{"decision":"reject",' + path.read_bytes()[1:])
    assert review.inspect(contracts)["decision"] == "unverifiable"
    assert not review.inspect(contracts)["equivalent"]
