"""Only prices observed during trading can support pair review or simulated exposure."""

import pytest

from tests import test_native_pair_review as native
from tests.test_paired_simulation import approve
from tests.test_prediction_replay_refusals import tree

workstation = native.workstation
station = native.station


def _preopening(batch, review, simulation, venue, source):
    raw = simulation["observations"][venue]
    captured = raw["captured_at_ms"]
    batch["at_ms"] = review["at_ms"] = simulation["at_ms"] = simulation["at_ms"] + 1
    raw["market"]["observed_at_ms"] = raw["book"]["observed_at_ms"] = captured
    if source == "capture":
        raw["market"]["open_ts_ms"] = captured + 1
    else:
        raw["market"]["open_ts_ms"] = captured
        raw[source]["observed_at_ms"] = captured - 1


@pytest.mark.parametrize("venue", ["kalshi", "polymarket"])
@pytest.mark.parametrize("source", ["market", "book", "capture"])
def test_preopening_snapshot_cannot_offer_a_quote_or_authorize_native_review(tmp_path, station, venue, source):
    batch, review, simulation, post = station
    [valid] = post("candidates", batch)["candidates"]
    _preopening(batch, review, simulation, venue, source)
    before = tree(tmp_path)
    for mode in (None, native.MODE):
        [candidate] = post("candidates", batch, mode=mode)["candidates"]
        assert not candidate["equivalent"] and not candidate["opposing_asks"]
        assert candidate["quotes"][venue] is None and "unverified_frame" in candidate["blocked"]
    post("rule-review", {**review, "sha256": valid["review_sha256"], "decision": "approve"}, expect=400)
    assert tree(tmp_path) == before


@pytest.mark.parametrize("venue", ["kalshi", "polymarket"])
@pytest.mark.parametrize("source", ["market", "book", "capture"])
def test_both_simulations_keep_the_other_leg_unmatched_on_preopening_depth(tmp_path, station, venue, source):
    batch, review, simulation, post = station
    approve(tmp_path, simulation)
    digest = native.confirmed(batch, review, post)
    _preopening(batch, review, simulation, venue, source)
    before = tree(tmp_path)
    for mode, data in ((None, simulation), (native.MODE, {**simulation, "sha256": digest})):
        report = post("paired-simulation", data, mode=mode)
        bad = report["legs"][venue]
        other = "polymarket" if venue == "kalshi" else "kalshi"
        assert bad["status"] == "ineligible" and bad["filled"] == "0"
        assert bad["fee"] is None and bad["debit"] is None
        assert report["basis"] == "unmatched" and report["matched"] == "0"
        assert report["unmatched"] == {venue: "0", other: "5"}
    assert tree(tmp_path) == before


def test_opening_is_inclusive_and_closing_exclusive_for_both_venues(station):
    batch, review, simulation, post = station
    for raw in simulation["observations"].values():
        raw["market"]["open_ts_ms"] = raw["market"]["observed_at_ms"] = raw["captured_at_ms"]
        raw["book"]["observed_at_ms"] = raw["captured_at_ms"]
    simulation["sha256"] = native.confirmed(batch, review, post)
    assert post("paired-simulation", simulation)["matched"] == "5"
    batch["at_ms"] = simulation["at_ms"] = simulation["contracts"]["kalshi"]["cutoff_ms"]
    [expired] = post("candidates", batch)["candidates"]
    assert expired["quotes"] == {"kalshi": None, "polymarket": None}
    report = post("paired-simulation", simulation)
    assert all(leg["status"] == "ineligible" and leg["filled"] == "0" for leg in report["legs"].values())


@pytest.mark.parametrize("reason", ["no_depth", "stale", "unsupported_currency"])
def test_more_specific_evidence_failures_survive_the_opening_check(tmp_path, station, reason):
    batch, review, simulation, post = station
    approve(tmp_path, simulation)
    _preopening(batch, review, simulation, "polymarket", "market")
    raw = simulation["observations"]["polymarket"]
    if reason == "no_depth":
        raw["book"] = None
    elif reason == "stale":
        raw["market"]["observed_at_ms"] -= 61_000
    else:
        raw["market"]["payoff"]["currency"] = "USD"
    report = post("paired-simulation", simulation, mode=None)
    assert report["legs"]["polymarket"]["status"] == reason
    assert report["unmatched"] == {"polymarket": "0", "kalshi": "5"}
