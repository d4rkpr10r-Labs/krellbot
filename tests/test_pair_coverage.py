"""An approved settlement rule cannot create currency or opposing quotes."""

import json
from pathlib import Path

import pytest

from krellbot.application.cross_venue import scan
from krellbot.application.paired_simulation import simulate
from tests import test_prediction_market_workflow as events
from tests.test_cross_venue_candidates import sample
from tests.test_paired_simulation import approve

workstation = events.workstation


@pytest.mark.parametrize(
    "provider,currency", [("kalshi", "pUSD"), ("polymarket", "USD"), ("polymarket", None), ("kalshi", None)]
)
@pytest.mark.parametrize("view", ["quote", "study"])
def test_unsupported_settlement_currency_cannot_be_relabelled(tmp_path, workstation, provider, currency, view):
    _, _, venues = workstation
    query, data = sample(tmp_path, venues)
    approve(tmp_path, data)
    data["observations"][provider]["market"]["payoff"]["currency"] = currency
    if view == "quote":
        [row] = scan(tmp_path, **query)["candidates"]
        assert not row["equivalent"] and "unverified_frame" in row["blocked"]
        # No ask, minimum, fee or cost: nothing is priced in a currency the venue does not settle in.
        assert row["quotes"][provider] == {"status": "currency_mismatch"}
    else:
        report = simulate(tmp_path, **data)
        assert report["basis"] == "unmatched" and report["matched"] == "0"
        leg = report["legs"][provider]
        assert leg["status"] == "currency_mismatch"
        assert leg["debit"] is None and leg["fee"] is None and "currency" not in leg
        # The other leg's valid fill stays visible as exposure.
        other = "kalshi" if provider == "polymarket" else "polymarket"
        assert report["unmatched"] == {provider: "0", other: "5"}


@pytest.mark.parametrize("empty", [True, False], ids=["polymarket_empty", "both_yes_only"])
def test_no_opposing_quotes_preserves_the_declaration_but_never_confirms_a_pair(tmp_path, workstation, empty):
    _, _, venues = workstation
    query, data = sample(tmp_path, venues)
    approve(tmp_path, data)
    p = data["observations"]["polymarket"]["book"]
    p["no_asks"] = []
    if empty:
        p["yes_asks"] = p["yes_bids"] = p["no_bids"] = []
    else:
        # Kalshi's NO asks are its YES bids seen from the other side.
        k = data["observations"]["kalshi"]["book"]
        k["no_asks"] = k["yes_bids"] = []
    [row] = scan(tmp_path, **query)["candidates"]
    quotes = row["quotes"]
    assert quotes["kalshi"]["status"] == quotes["polymarket"]["status"] == "current"
    # Kalshi YES still has its ask, but neither direction has an ask on both venues.
    assert quotes["kalshi"]["yes"]["status"] == "estimated" and quotes["polymarket"]["no"] == {"status": "no_depth"}
    if empty:
        assert quotes["polymarket"]["yes"] == {"status": "no_depth"}
    else:
        assert quotes["kalshi"]["no"] == {"status": "no_depth"} and quotes["polymarket"]["yes"]["status"] == "estimated"
    # The local decision about the rules stands, unblocked. The pair is still not the same bet.
    assert (row["review"], row["blocked"], row["equivalent"], row["orientation"]) == ("approve", [], False, "unknown")
    assert row["declared_orientation"] == {"kalshi": "yes", "polymarket": "yes"}
    # A reviewed study still runs and shows the one leg that fills as exposure.
    report = simulate(tmp_path, **data)
    assert (report["basis"], report["matched"]) == ("unmatched", "0")
    assert report["unmatched"] == {"kalshi": "5", "polymarket": "0"}


def test_one_opposing_direction_is_enough_to_pair(tmp_path, workstation):
    _, _, venues = workstation
    query, data = sample(tmp_path, venues)
    approve(tmp_path, data)
    data["observations"]["polymarket"]["book"]["no_asks"] = []
    [row] = scan(tmp_path, **query)["candidates"]
    quotes = row["quotes"]
    # Kalshi YES has no Polymarket NO to pair with, but Kalshi NO and Polymarket YES both have asks.
    assert quotes["polymarket"]["no"] == {"status": "no_depth"}
    assert quotes["kalshi"]["no"]["status"] == quotes["polymarket"]["yes"]["status"] == "estimated"
    assert row["equivalent"] and row["orientation"] == "same" and row["blocked"] == []


def test_synthetic_market_label_matches_the_supplied_proposition(tmp_path):
    path = Path(__file__).resolve().parents[1] / "frontend/src/features/markets/pairExample.json"
    batch = json.loads(path.read_bytes())
    label = batch["kalshi"][0]["frame"]["market"]["yes_label"]
    assert "BTC" in label and "90,000" in label
    [row] = [c for c in scan(tmp_path, **batch)["candidates"] if c["polymarket"] == "123"]
    # Kalshi YES and Polymarket NO both have asks, so only the missing review keeps the pair apart.
    assert row["quotes"]["kalshi"]["yes"]["status"] == row["quotes"]["polymarket"]["no"]["status"] == "estimated"
    assert row["review"] == "unreviewed" and not row["equivalent"]
