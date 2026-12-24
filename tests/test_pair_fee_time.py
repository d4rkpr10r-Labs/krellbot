"""Kalshi fee terms price a pair until the exact millisecond a waiver ends or a known fee change starts."""

import pytest

from krellbot.application.cross_venue import scan
from krellbot.application.paired_simulation import simulate
from krellbot.predictions.fees import WAIVER_MODEL
from tests import test_prediction_market_workflow as events
from tests.test_cross_venue_candidates import sample
from tests.test_paired_simulation import approve

workstation = events.workstation

DEADLINES = ["waiver_until_ms", "valid_until_ms"]
# One millisecond before the deadline, then the deadline itself.
OFFSETS = [-1, 0]


def approved_pair(tmp_path, venues, deadline, offset, kalshi_side="yes"):
    """An approved pair whose Kalshi fee terms end 1 ms after the sample's study time, studied `offset` ms from that end.

    Also returns the same pair without the deadline, as the charges before it.
    """
    query, data = sample(tmp_path, venues)
    approve(tmp_path, data)
    terms = data["observations"]["kalshi"]["fees"]
    assert terms["model_version"] == WAIVER_MODEL and deadline not in terms
    ends = data["at_ms"] + 1
    query["at_ms"] = data["at_ms"] = ends + offset
    data["kalshi_side"] = kalshi_side
    before = scan(tmp_path, **query)["candidates"], simulate(tmp_path, **data)
    terms[deadline] = ends
    assert data["observations"]["kalshi"]["captured_at_ms"] < ends
    return query, data, ends, before


@pytest.mark.parametrize("offset", OFFSETS)
@pytest.mark.parametrize("deadline", DEADLINES)
def test_kalshi_quotes_keep_their_charge_until_the_deadline_millisecond_then_show_only_the_ask(
    tmp_path, workstation, deadline, offset
):
    _, _, venues = workstation
    query, _, ends, ([plain], _) = approved_pair(tmp_path, venues, deadline, offset)
    [item] = scan(tmp_path, **query)["candidates"]
    # The review of settlement terms stays as it was. Fee terms never decide it.
    assert (item["review"], item["equivalent"], item["orientation"], item["blocked"]) == ("approve", True, "same", [])
    assert item["quotes"]["kalshi"]["status"] == item["quotes"]["polymarket"]["status"] == "current"
    # Polymarket fee terms have no deadline, so its quotes keep their price.
    assert item["quotes"]["polymarket"] == plain["quotes"]["polymarket"]
    for side in ("yes", "no"):
        quote, charged = item["quotes"]["kalshi"][side], plain["quotes"]["kalshi"][side]
        assert charged["status"] == "estimated" and charged["fee"] != "0"
        if offset < 0:
            # Until the deadline the terms still hold, and the quote says when they end.
            held = {**charged, "fee_schedule": {**charged["fee_schedule"], deadline: str(ends)}}
            if deadline == "waiver_until_ms":
                # No trade fee during the waiver, so one order of the minimum costs exactly its price.
                held.update(fee="0", cost={"yes": "0.005", "no": "0.006"}[side])
            assert quote == held
        else:
            assert quote == {
                "status": "fees_expired",
                "ask": charged["ask"],
                "minimum": "0.01",
                "fee": None,
                "cost": None,
                "fee_schedule": None,
                "currency": "USD",
            }


@pytest.mark.parametrize("kalshi_side", ["yes", "no"])
@pytest.mark.parametrize("offset", OFFSETS)
@pytest.mark.parametrize("deadline", DEADLINES)
def test_a_kalshi_leg_fills_until_the_deadline_millisecond_then_leaves_polymarket_unmatched(
    tmp_path, workstation, deadline, offset, kalshi_side
):
    _, _, venues = workstation
    _, data, ends, (_, plain) = approved_pair(tmp_path, venues, deadline, offset, kalshi_side)
    report = simulate(tmp_path, **data)
    kalshi, polymarket = report["legs"]["kalshi"], report["legs"]["polymarket"]
    charged = plain["legs"]["kalshi"]
    assert plain["matched"] == "5" and charged["fee"] != "0"
    # The Polymarket leg buys the same recorded depth at the same price either way.
    assert polymarket == plain["legs"]["polymarket"] and polymarket["filled"] == "5"
    if offset < 0:
        held = {**charged, "fee_schedule": {**charged["fee_schedule"], deadline: str(ends)}}
        if deadline == "waiver_until_ms":
            # No trade fee during the waiver, so the one level and the leg cost exactly their price.
            [level] = charged["levels"]
            held.update(
                fee="0", debit=charged["notional"], levels=[{**level, "fee": "0", "debit": charged["notional"]}]
            )
        assert kalshi == held
        assert (report["matched"], report["unmatched"]) == ("5", {"kalshi": "0", "polymarket": "0"})
    else:
        assert kalshi == {"side": kalshi_side, "filled": "0", "status": "fees_expired", "debit": None, "fee": None}
        # Nothing on Kalshi partners the Polymarket fill, so all of it shows as unmatched.
        assert (report["basis"], report["matched"]) == ("unmatched", "0")
        assert report["unmatched"] == {"kalshi": "0", "polymarket": "5"}
