"""An explicit paper registry version leaves the original allow-list untouched."""

import json

import pytest

from krellbot import secrets
from krellbot.pack import check
from krellbot.run import arm_pack
from tests.test_expanded_spot_rules import MARKETS
from tests.test_pack_markets_venue_allowlist_contract import _MINIMAL_PACK, DOCUMENTED_PACK_MARKET_VENUES


def pack(venue):
    return {
        **_MINIMAL_PACK,
        "venue_registry_version": 2,
        "markets": [{"venue": venue, "pair": MARKETS[venue]}],
    }


@pytest.mark.parametrize("venue", MARKETS)
def test_registry_requires_version_and_exact_paper_market(tmp_path, venue):
    doc = pack(venue)
    assert not check(doc)
    first = dict(doc)
    del first["venue_registry_version"]
    assert check(first)
    for value in (1, 2.0, True, "2", 3, None):
        assert check({**doc, "venue_registry_version": value})
    for wrong in ("BTC", "BTC/USD", "ETH-USDC", "UBTC", "SOL-USD"):
        assert check({**doc, "markets": [{"venue": venue, "pair": wrong}]})
    assert check({**doc, "markets": doc["markets"] * 2})
    assert check({**doc, "markets": [{"venue": "unknown", "pair": "BTC-USD"}]})
    assert check({**doc, "entry": ["unset", ">", "close"]})
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(doc))
    assert arm_pack(path, home=tmp_path, venue=venue, mode="live", skip_confirm=True) != 0
    assert not (tmp_path / "config.json").exists()


def test_distinct_admission_does_not_enroll_keys_or_live_venues():
    from krellbot.pack.venue_registry import PUBLIC_MARKETS, paper_venues

    assert len(secrets.VENUES) == 24
    assert paper_venues(1) == secrets.VENUES == DOCUMENTED_PACK_MARKET_VENUES
    assert paper_venues(2) == secrets.VENUES | MARKETS.keys()
    assert len(paper_venues(2)) == 26
    assert not secrets.VENUES.intersection(MARKETS)
    assert dict(PUBLIC_MARKETS) == MARKETS
    for invalid in (None, False, 2.0, 3):
        with pytest.raises(ValueError):
            paper_venues(invalid)


@pytest.mark.parametrize("venue", MARKETS)
def test_plan_execution_cannot_assume_single_entry_fee_or_stop_rules(venue):
    from krellbot.pack import check_document

    doc = {
        **pack(venue),
        "schema_version": 1.1,
        "execution": {"entries": [{"weight_bps": 10000, "order_type": "market", "time_in_force": "ioc"}]},
    }
    assert any(issue["field"] == "venue_registry_version" for issue in check_document(doc))
