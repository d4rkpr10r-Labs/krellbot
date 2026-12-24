"""The synthetic pair example in the Markets panel comes from real captures and passes the real research routes.

The routes' answers to it are kept beside it, so the panel's own tests check those exact answers.
To rebuild both files after a capture or route change, run from the repository root:
``PYTHONPATH=src python -c "from tests.test_pair_study_example import save; save()"``
"""

import json
import os
import tempfile
import time
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

import pytest

from krellbot.predictions.replay import capture
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_market_workflow import KALSHI_ID, VenueFixtures
from tests.test_prediction_replay_refusals import tree

EXAMPLE = Path(__file__).parents[1] / "frontend/src/features/markets/pairExample.json"
ANSWERS = EXAMPLE.with_name("pairExampleAnswers.json")
CANDIDATES = "/api/v1/research/candidates"
REVIEW = "/api/v1/research/rule-review"
STUDY = "/api/v1/research/paired-simulation"
RULES = "YES if the synthetic BTC index closes above 90,000 at the cutoff. Otherwise NO."
SOURCE = "Synthetic BTC index"
CUTOFF = "2026-12-31T00:00:00Z"
CUTOFF_MS = 1798675200000
WAIVER_MS = 1796860800000
TERMS = {
    "rules": RULES,
    "source": SOURCE,
    "timezone": "UTC",
    "cutoff_ms": CUTOFF_MS,
    "orientation": "yes",
    "void": "Refund if the index is not published",
    "settlement": "One unit of the venue's own cash per winning contract",
}


class _Venues(VenueFixtures):
    """The fake public venues, with three Kalshi YES contracts offered and room for five on Polymarket."""

    def get_json(self, url):
        body = super().get_json(url)
        if urlsplit(url).path.endswith("/markets/" + KALSHI_ID + "/orderbook"):
            # Kalshi's YES asks are its NO bids seen from the other side.
            body["orderbook_fp"]["no_dollars"] = [["0.5000", "3.00"]]
        return body


def example():
    """Capture one Kalshi and one Polymarket market through the real capture code, as a person would."""
    venues = _Venues()
    venues.kalshi.update(
        yes_sub_title="Synthetic BTC above 90,000",
        rules_primary=RULES,
        rules_secondary="",
        close_time=CUTOFF,
        latest_expiration_time="2027-01-01T00:00:00Z",
        fee_waiver_expiration_time="2026-12-10T00:00:00Z",
    )
    venues.poly.row.update(
        question="Synthetic BTC above 90,000 at the cutoff?",
        description=RULES,
        resolutionSource=SOURCE,
        endDate=CUTOFF,
    )
    with (
        tempfile.TemporaryDirectory() as home,
        mock.patch.dict(os.environ),
        mock.patch.object(time, "time", lambda: venues.ms / 1000),
        mock.patch.object(time, "time_ns", lambda: venues.ms * 1_000_000),
    ):
        os.environ.pop("KRELLBOT_PREDICTIONS_OFFLINE", None)
        frames = {
            provider: capture(home, provider, market_id, venues)["observations"][0]
            for provider, market_id in (("kalshi", KALSHI_ID), ("polymarket", "123"))
        }
    opposite = {
        **TERMS,
        "market_id": "124",
        "rules": "YES if the synthetic BTC index closes at or below 90,000 at the cutoff. Otherwise NO.",
        "orientation": "no",
    }
    return {
        "at_ms": venues.ms,
        "exclude": [],
        "kalshi": [
            {
                "title": "Will synthetic BTC close above 90,000 at the cutoff?",
                "terms": {**TERMS, "market_id": KALSHI_ID},
                "frame": frames["kalshi"],
            }
        ],
        "polymarket": [
            {
                "title": "Synthetic BTC above 90,000 at the cutoff?",
                "terms": {**TERMS, "market_id": "123"},
                "frame": frames["polymarket"],
            },
            # The opposite question, with no capture. It pairs up for review but cannot be approved.
            {"title": "Will synthetic BTC stay below 90,000 at the cutoff?", "terms": opposite, "frame": None},
        ],
    }


def answers(home, raw):
    """What the real routes answer to each step the Markets panel takes with the example, in order."""
    batch = json.loads(raw)
    app = _build_app(home)
    headers = session(app)

    def post(path, body):
        status, _, answer = call(app, path, headers, "POST", body)
        assert status == 200, answer
        if "reviewed_ms" in answer:
            # The review time is the wall clock. The file keeps a fixed one.
            answer["reviewed_ms"] = batch["at_ms"] + 60_000
        return answer

    contracts = {p: batch[p][0]["terms"] for p in ("kalshi", "polymarket")}
    result = {"candidates": post(CANDIDATES, raw)}
    digest = result["candidates"]["candidates"][0]["review_sha256"]
    decision = {"contracts": contracts, "sha256": digest, "decision": "approve"}
    result["approve"] = post(REVIEW, json.dumps(decision).encode())
    result["approved"] = post(CANDIDATES, raw)
    study = {
        "contracts": contracts,
        "observations": {p: batch[p][0]["frame"] for p in ("kalshi", "polymarket")},
        "at_ms": batch["at_ms"],
        "quantity": "5",
        "kalshi_side": "yes",
    }
    result["study"] = post(STUDY, json.dumps(study).encode())
    result["reject"] = post(REVIEW, json.dumps({**decision, "decision": "reject"}).encode())
    result["rejected"] = post(CANDIDATES, raw)
    return result


def save():
    EXAMPLE.write_text(json.dumps(example(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    with tempfile.TemporaryDirectory() as home:
        replies = answers(Path(home), EXAMPLE.read_bytes())
    ANSWERS.write_text(json.dumps(replies, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def test_the_shipped_pair_example_is_rebuilt_from_real_captures():
    assert json.loads(EXAMPLE.read_text(encoding="utf-8")) == example()


def by_pair(body):
    return {(item["kalshi"], item["polymarket"]): item for item in body["candidates"]}


def test_the_shipped_pair_example_passes_the_real_shortlist_review_and_study(tmp_path, monkeypatch):
    monkeypatch.setattr("urllib.request.build_opener", lambda *a, **k: pytest.fail("provider request"))
    before = tree(tmp_path)
    replies = answers(tmp_path, EXAMPLE.read_bytes())
    # The panel's own tests replay these exact answers.
    assert json.loads(ANSWERS.read_text(encoding="utf-8")) == replies

    assert replies["candidates"]["pairs_considered"] == 2
    pairs = by_pair(replies["candidates"])
    item, other = pairs[(KALSHI_ID, "123")], pairs[(KALSHI_ID, "124")]
    # Both captures pass the study's checks. Nothing is the same bet until the exact pair is approved.
    assert (item["review"], item["equivalent"], item["orientation"], item["blocked"]) == (
        "unreviewed",
        False,
        "unknown",
        [],
    )
    assert item["declared_orientation"] == {"kalshi": "yes", "polymarket": "yes"}
    kalshi, polymarket = item["quotes"]["kalshi"], item["quotes"]["polymarket"]
    assert kalshi["status"] == polymarket["status"] == "current"
    # The Kalshi fee is waived, and the fee terms say until when.
    assert kalshi["yes"] == {
        "status": "estimated",
        "ask": "0.5",
        "minimum": "0.01",
        "fee": "0",
        "cost": "0.005",
        "fee_schedule": {"fee_type": "quadratic", "multiplier": "1", "waiver_until_ms": str(WAIVER_MS)},
        "currency": "USD",
    }
    assert polymarket["no"]["status"] == "estimated" and polymarket["no"]["currency"] == "pUSD"
    assert polymarket["no"]["minimum"] == "5" and polymarket["no"]["fee_schedule"] == {"rate": "0.05"}
    # The opposite question: its declaration differs, its rules differ and it has no capture.
    assert other["declared_orientation"] == {"kalshi": "yes", "polymarket": "no"}
    assert other["blocked"] == ["orientation", "rules", "unverified_frame"]
    assert other["quotes"]["polymarket"] == {"status": "missing"} and other["orientation"] == "unknown"

    assert replies["approve"]["equivalent"] and replies["approve"]["sha256"] == item["review_sha256"]
    approved = by_pair(replies["approved"])[(KALSHI_ID, "123")]
    assert approved["equivalent"] and approved["orientation"] == "same" and approved["review"] == "approve"

    report = replies["study"]
    # Three contracts on Kalshi, five on Polymarket: two Polymarket contracts have no partner.
    assert (report["basis"], report["matched"], report["unmatched"]) == (
        "recorded_depth",
        "3",
        {"kalshi": "0", "polymarket": "2"},
    )
    legs = report["legs"]
    assert (legs["kalshi"]["status"], legs["kalshi"]["filled"], legs["kalshi"]["fee"]) == ("partial", "3", "0")
    assert legs["kalshi"]["fee_schedule"]["waiver_until_ms"] == str(WAIVER_MS)
    assert (legs["polymarket"]["side"], legs["polymarket"]["filled"]) == ("no", "5")
    assert (legs["kalshi"]["currency"], legs["polymarket"]["currency"]) == ("USD", "pUSD")

    assert not replies["reject"]["equivalent"] and replies["reject"]["decision"] == "reject"
    assert list(by_pair(replies["rejected"])) == [(KALSHI_ID, "124")]
    # Only the review record and its lock were written. No order, run or ledger.
    written = set(tree(tmp_path)) - set(before)
    assert written == {Path("markets/rule-reviews", item["review_sha256"] + ".json"), Path("run/contract-review.lock")}
