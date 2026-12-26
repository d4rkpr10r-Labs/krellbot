"""Only reads taken while a market was open count as current evidence for a pair (ADR 1164)."""

import pytest

from tests import test_native_pair_review as native
from tests.test_paired_simulation import approve
from tests.test_prediction_replay_refusals import tree

workstation = native.workstation
station = native.station
VENUES = ("kalshi", "polymarket")
READS = ("market", "book", "capture")


def other(venue):
    return "polymarket" if venue == "kalshi" else "kalshi"


def open_after(station, venue, read):
    """Put one read of the venue's capture 1 ms before its market opens. The reference time is at or after opening.

    `market` is the market record and `book` the book. `capture` puts the whole capture, so both reads, before it.
    """
    raw = station.observations[venue]
    captured = raw["captured_at_ms"]
    # One millisecond later, so a Polymarket capture taken at the reference time can open just after it.
    station.batch["at_ms"] = station.study["at_ms"] = station.study["at_ms"] + 1
    raw["market"]["observed_at_ms"] = raw["book"]["observed_at_ms"] = captured
    if read == "capture":
        raw["market"]["open_ts_ms"] = captured + 1
    else:
        raw["market"]["open_ts_ms"] = captured
        raw[read]["observed_at_ms"] = captured - 1


def studies(station, digest):
    """The declaration study and the native study of the same captures."""
    return [
        station.post("paired-simulation", station.study, native=False),
        station.post("paired-simulation", {**station.study, "sha256": digest}),
    ]


@pytest.mark.parametrize("venue", VENUES)
@pytest.mark.parametrize("read", READS)
def test_a_read_from_before_opening_offers_no_quote_and_cannot_be_approved(station, venue, read):
    valid = station.row()["review_sha256"]
    open_after(station, venue, read)
    for native_route in (False, True):
        [row] = station.post("candidates", station.batch, native=native_route)["candidates"]
        assert row["quotes"][venue] == {"status": "ineligible"}
        assert row["quotes"][other(venue)]["status"] == "current"
        assert "unverified_frame" in row["blocked"] and not row["equivalent"] and row["orientation"] == "unknown"
    # The identity has no times in it, so the digest stays the same, and the review blocks the capture.
    review = station.post("rule-review", station.review())
    assert review["sha256"] == valid and review["blocked"] == ["unverified_frame"]
    station.refused("rule-review", station.review(sha256=valid, decision="approve"))
    assert station.post("rule-review", station.review())["decision"] == "unreviewed"


@pytest.mark.parametrize("venue", VENUES)
@pytest.mark.parametrize("read", READS)
def test_both_studies_refuse_only_the_leg_read_before_opening_and_keep_the_other_unmatched(station, venue, read):
    approve(station.home, station.study)
    digest = station.approve()
    open_after(station, venue, read)
    before = tree(station.home)
    for report in studies(station, digest):
        leg = report["legs"][venue]
        assert leg["status"] == "ineligible" and leg["filled"] == "0"
        assert leg["fee"] is None and leg["debit"] is None
        assert report["legs"][other(venue)]["status"] == "filled"
        assert report["basis"] == "unmatched" and report["matched"] == "0"
        assert report["unmatched"] == {venue: "0", other(venue): "5"}
    assert tree(station.home) == before


def test_opening_is_inclusive_and_closing_exclusive_for_both_venues(station):
    close = station.study["at_ms"] + 1
    for venue, raw in station.observations.items():
        captured = raw["captured_at_ms"]
        raw["market"]["open_ts_ms"] = raw["market"]["observed_at_ms"] = raw["book"]["observed_at_ms"] = captured
        station.contracts[venue]["cutoff_ms"] = raw["market"]["close_ts_ms"] = close
    row = station.row()
    assert {v: row["quotes"][v]["status"] for v in VENUES} == {"kalshi": "current", "polymarket": "current"}
    assert row["blocked"] == []
    approve(station.home, station.study)
    digest = station.approve()
    assert [report["matched"] for report in studies(station, digest)] == ["5", "5"]
    station.batch["at_ms"] = station.study["at_ms"] = close
    [row] = station.post("candidates", station.batch)["candidates"]
    assert row["quotes"] == {"kalshi": {"status": "ineligible"}, "polymarket": {"status": "ineligible"}}
    for report in studies(station, digest):
        assert {leg["status"] for leg in report["legs"].values()} == {"ineligible"} and report["matched"] == "0"


@pytest.mark.parametrize("late", VENUES)
def test_each_venue_is_judged_by_its_own_opening_time(station, late):
    # The late venue opens at the reference time, after every read of the other venue. Those reads still count.
    raw = station.observations[late]
    at = station.study["at_ms"]
    raw["captured_at_ms"] = raw["market"]["observed_at_ms"] = raw["book"]["observed_at_ms"] = at
    raw["market"]["open_ts_ms"] = at
    early = station.observations[other(late)]
    assert max(early["market"]["observed_at_ms"], early["book"]["observed_at_ms"]) < at
    row = station.row()
    assert {v: row["quotes"][v]["status"] for v in VENUES} == {"kalshi": "current", "polymarket": "current"}
    approve(station.home, station.study)
    assert station.post("paired-simulation", station.study, native=False)["matched"] == "5"


@pytest.mark.parametrize("value", ["absent", None, "1796256000000", True])
@pytest.mark.parametrize("venue", VENUES)
def test_a_capture_without_a_usable_opening_time_never_reads_as_open(station, venue, value):
    approve(station.home, station.study)
    digest = station.approve()
    market = station.observations[venue]["market"]
    if value == "absent":
        del market["open_ts_ms"]
    else:
        market["open_ts_ms"] = value
    [row] = station.post("candidates", station.batch, native=False)["candidates"]
    assert row["quotes"][venue] == {"status": "invalid"} and "unverified_frame" in row["blocked"]
    report = station.post("paired-simulation", station.study, native=False)
    assert report["legs"][venue]["status"] == "invalid" and report["unmatched"] == {venue: "0", other(venue): "5"}
    # A capture that cannot be read has no identity, so the native study refuses it.
    station.refused("paired-simulation", {**station.study, "sha256": digest})


@pytest.mark.parametrize("reason", ["terms_change", "currency_mismatch", "no_depth", "stale"])
def test_a_more_specific_refusal_still_names_a_leg_read_before_opening(station, reason):
    approve(station.home, station.study)
    open_after(station, "polymarket", "market")
    raw = station.observations["polymarket"]
    if reason == "terms_change":
        raw["market"]["rules_primary"] += " revised"
    elif reason == "currency_mismatch":
        raw["market"]["payoff"]["currency"] = "USD"
    elif reason == "no_depth":
        raw["book"] = None
    else:
        raw["market"]["observed_at_ms"] -= 61_000
    [row] = station.post("candidates", station.batch, native=False)["candidates"]
    assert row["quotes"]["polymarket"] == {"status": reason}
    report = station.post("paired-simulation", station.study, native=False)
    assert report["legs"]["polymarket"]["status"] == reason
    assert report["unmatched"] == {"polymarket": "0", "kalshi": "5"}
