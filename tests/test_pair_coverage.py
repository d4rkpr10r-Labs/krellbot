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


@pytest.mark.parametrize("provider,currency", [("kalshi", "pUSD"), ("polymarket", "USD"), ("polymarket", None)])
@pytest.mark.parametrize("view", ["quote", "study"])
def test_unsupported_settlement_currency_cannot_be_relabelled(tmp_path, workstation, provider, currency, view):
    _, _, venues = workstation
    query, data = sample(tmp_path, venues)
    approve(tmp_path, data)
    data["observations"][provider]["market"]["payoff"]["currency"] = currency
    if view == "quote":
        [row] = scan(tmp_path, **query)["candidates"]
        assert not row["equivalent"] and "unverified_frame" in row["blocked"]
        assert row["quotes"][provider] is None
    else:
        report = simulate(tmp_path, **data)
        assert report["basis"] == "unmatched" and report["matched"] == "0"
        leg = report["legs"][provider]
        assert leg["status"] == "unsupported_currency"
        assert leg["debit"] is None and leg["fee"] is None and "currency" not in leg
        other = "kalshi" if provider == "polymarket" else "polymarket"
        assert report["unmatched"] == {provider: "0", other: "5"}


@pytest.mark.parametrize("empty", [True, False])
def test_no_opposing_quotes_preserves_the_declaration_but_never_confirms_a_pair(tmp_path, workstation, empty):
    _, _, venues = workstation
    query, data = sample(tmp_path, venues)
    approve(tmp_path, data)
    p = data["observations"]["polymarket"]["book"]
    p["no_asks"] = []
    if empty:
        p["yes_asks"] = p["yes_bids"] = p["no_bids"] = []
    else:
        k = data["observations"]["kalshi"]["book"]
        k["no_asks"] = k["yes_bids"] = []
    [row] = scan(tmp_path, **query)["candidates"]
    assert row["review"] == "approve" and not row["equivalent"]
    assert not row["opposing_asks"]
    assert row["quotes"]["kalshi"]["yes"] is not None
    report = simulate(tmp_path, **data)
    assert report["matched"] == "0"
    assert report["unmatched"] == {"kalshi": "5", "polymarket": "0"}


def test_synthetic_market_label_matches_the_supplied_proposition(tmp_path):
    path = Path(__file__).resolve().parents[1] / "frontend/src/features/markets/pairExample.json"
    batch = json.loads(path.read_bytes())
    label = batch["kalshi"][0]["frame"]["market"]["yes_label"]
    assert "BTC" in label and "90,000" in label
    [row] = scan(tmp_path, **batch)["candidates"]
    assert row["opposing_asks"] and not row["equivalent"]
