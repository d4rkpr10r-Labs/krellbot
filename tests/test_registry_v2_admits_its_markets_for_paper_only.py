"""HollaEx and Hyperliquid are admitted as registry v2 paper markets, never as live venues.

A v2 pack names a registered public market. Its arm terms admit that venue
for paper only, and a live arm on it is refused as an unknown venue, whatever
the pack says. The paper reads that name a venue in their query (position age
and portfolio exposure) answer for a registered public market as for any
paper venue, and still refuse a name no registry lists, before anything is
read. Portfolio exposure lists what an armed HollaEx run holds.

The tick, wallets and journal are the real ones, read through the
authenticated loopback workstation. Candles come from a fake fetch and
public terms from a fake transport; the home is isolated and the clock fixed.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from krellbot import run
from krellbot.application.paper import project_paper_pnl_ledger
from krellbot.pack.venue_registry import PUBLIC_MARKETS
from tests.test_expanded_registry import pack
from tests.test_paper_venue_acceptance import workstation  # noqa: F401
from tests.test_public_paper_market_failure_never_stops_other_venues import T1, _arm, _at, _tick, mocked


@pytest.mark.parametrize("venue", sorted(PUBLIC_MARKETS))
def test_a_registry_v2_pack_arms_its_public_market_for_paper_and_never_for_live(venue, capsys):
    doc = pack(venue)

    assert isinstance(run.arm_terms_from_pack(doc, venue=venue, mode="paper"), run.ArmTerms)
    assert run.arm_terms_from_pack(doc, venue=venue, mode="live") == 2
    assert capsys.readouterr().out == f"unknown venue: {venue}\n"


def test_position_age_and_exposure_read_a_registered_public_market_and_refuse_unknown_names(
    home,
    fresh_keyring,
    monkeypatch,
    workstation,  # noqa: F811
):
    mocked(monkeypatch)
    _at(monkeypatch, T1)
    _arm(home, "hollaex")
    assert _tick("--venue", "hollaex") == 0

    status, age = workstation("/api/v1/paper/position-age?venue=hollaex&pair=BTC-USDT")
    assert (status, age["state"]) == (200, "held")
    status, exposure = workstation("/api/v1/portfolio/exposure?venue=hollaex")
    assert status == 200
    [held] = exposure["assets"]
    [owner] = project_paper_pnl_ledger(home, venue="hollaex", pair="BTC-USDT")["runs"]
    assert (held["venue"], held["asset"], held["quote"]) == ("hollaex", "BTC", "USDT")
    assert held["owned_qty"] == owner["owned_qty"] and Decimal(held["owned_qty"]) > 0
    for path in (
        "/api/v1/paper/position-age?venue=hollaex2&pair=BTC-USDT",
        "/api/v1/portfolio/exposure?venue=hollaex2",
    ):
        status, refused = workstation(path)
        assert (status, refused["code"]) == (400, "invalid_venue"), path
