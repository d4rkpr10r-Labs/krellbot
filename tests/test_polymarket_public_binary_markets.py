"""Hand-authored Gamma and CLOB protocol fixtures. All reads use the fake transport."""

import copy
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import pytest

from krellbot.domain.event_contract import EventContractMarket, SettlementPayout, SettlementPending, settlement_payout
from krellbot.predictions.fees import FeeUnavailable
from krellbot.predictions.polymarket import CLOB, GAMMA, PolymarketPublic
from krellbot.predictions.polymarket_fees import PaperFeeRate

CONDITION = "0x" + "af" * 32
NOW = 1796256000000
MARKET = {
    "id": "123",
    "question": "Will the fixture close on time?",
    "conditionId": CONDITION,
    "outcomes": '["No","Yes"]',
    "clobTokenIds": '["456","789"]',
    "description": "Count the published time.",
    "resolutionSource": "https://example.invalid/fixture",
    "startDate": "2026-01-02T03:04:05.123Z",
    "endDate": "2027-01-02T05:04:05+02:00",
    "active": True,
    "closed": False,
    "enableOrderBook": True,
    "acceptingOrders": True,
    "negRisk": False,
    "events": [{"id": "44"}],
    "orderPriceMinTickSize": Decimal("0.01"),
    "orderMinSize": 5,
    "feesEnabled": True,
    "feeSchedule": {"rate": Decimal("0.05"), "exponent": 1, "takerOnly": True},
}


class Transport:
    def __init__(self):
        self.row = copy.deepcopy(MARKET)
        self.page = {"markets": [self.row], "next_cursor": "abc-_23"}
        self.yes = {
            "market": CONDITION,
            "asset_id": "789",
            "timestamp": str(NOW - 25),
            "bids": [{"price": "0.20", "size": "3.0"}, {"price": "0.55", "size": "2.25"}],
            "asks": [{"price": "0.75", "size": "3"}, {"price": "0.62", "size": "1.75"}],
        }
        self.no = {
            "market": CONDITION,
            "asset_id": "456",
            "timestamp": str(NOW - 300),
            "bids": [{"price": "0.31", "size": "1"}],
            "asks": [],
        }
        self.final = {
            "condition_id": CONDITION,
            "closed": True,
            "tokens": [
                {"outcome": "Yes", "token_id": "789", "winner": False},
                {"outcome": "No", "token_id": "456", "winner": True},
            ],
        }
        self.urls = []

    def get_json(self, url):
        self.urls.append(url)
        path = urlsplit(url)
        if url.startswith(GAMMA + "/markets/keyset?"):
            return self.page
        if url == GAMMA + "/markets/123":
            return self.row
        if url == CLOB + "/markets/" + CONDITION:
            return self.final
        if url.startswith(CLOB + "/book?"):
            return {"789": self.yes, "456": self.no}[parse_qs(path.query)["token_id"][0]]
        pytest.fail(f"Unexpected public read: {url}")


@pytest.fixture
def pair():
    transport = Transport()
    return PolymarketPublic(transport, now_ms=lambda: NOW), transport


def test_discovery_pages_bind_both_protocols_to_gamma_ids_and_skip_unsupported_outcomes(pair):
    client, t = pair
    t.page["markets"].insert(0, {**MARKET, "id": "77", "outcomes": '["A","B"]'})
    page = client.list_markets(limit=20, cursor="opaque_cursor")
    assert page["next_cursor"] == "abc-_23"
    assert [(m["provider"], m["market_id"], m["status"]) for m in page["markets"]] == [("polymarket", "123", "open")]
    assert page["markets"][0]["close_time"] == "2027-01-02T03:04:05Z"
    assert parse_qs(urlsplit(t.urls[0]).query) == {
        "closed": ["false"],
        "version": ["v1", "v2"],
        "after_cursor": ["opaque_cursor"],
        "limit": ["20"],
    }
    assert len(t.urls) == 1


@pytest.mark.parametrize("input_id", ["../book", "0", "001", "https://example.invalid", "１", 123, "123\n"])
def test_invalid_ids_refused_before_io(pair, input_id):
    client, t = pair
    with pytest.raises(ValueError):
        client.get_book(input_id)
    assert not t.urls


@pytest.mark.parametrize("args", [{"limit": True}, {"limit": 101}, {"limit": 0}, {"cursor": "a&b"}, {"cursor": ""}])
def test_invalid_pagination_refused_before_io(pair, args):
    client, t = pair
    with pytest.raises(ValueError):
        client.list_markets(**args)
    assert not t.urls


def test_duplicate_and_repeating_pagination_refused(pair):
    client, t = pair
    with pytest.raises(ValueError, match="repeated cursor"):
        client.list_markets(cursor=t.page["next_cursor"])
    t.page["markets"] *= 2
    with pytest.raises(ValueError, match="duplicate market ID"):
        client.list_markets()


def test_market_identity_and_rules_use_labelled_outcome_ids_for_either_protocol(pair):
    client, t = pair
    m = client.get_market("123")
    assert (m["condition_id"], m["yes_asset_id"], m["no_asset_id"]) == (CONDITION, "789", "456")
    assert m["rules"] == MARKET["description"]
    assert m["resolution_source"] == MARKET["resolutionSource"]
    t.row.update(version="v2", positionIds=["111", "222"])
    assert client.get_market("123")["yes_asset_id"] == "222"
    assert t.urls == [GAMMA + "/markets/123"] * 2


@pytest.mark.parametrize(
    "change",
    [
        {"id": "124"},
        {"clobTokenIds": '["1","1"]'},
        {"clobTokenIds": ["1"]},
        {"clobTokenIds": [str(2**256), "2"]},
        {"conditionId": CONDITION + "g"},
        {"outcomes": ["Yes", "Over"]},
        {"version": "v2"},
        {"version": "v3"},
        {"endDate": "2026-12-03"},
    ],
)
def test_ambiguous_market_refused(pair, change):
    client, t = pair
    t.row.update(change)
    with pytest.raises(ValueError):
        client.get_market("123")


def test_books_read_actual_asset_ids_sort_depth_and_preserve_missing_no_asks(pair):
    client, t = pair
    t.yes["asks"].append({"price": "0.25", "size": "0"})
    b = client.get_book("123")
    assert b == {
        "provider": "polymarket",
        "market_id": "123",
        "observed_at_ms": NOW - 300,
        "yes_bids": [{"price": "0.55", "quantity": "2.25"}, {"price": "0.20", "quantity": "3.0"}],
        "yes_asks": [{"price": "0.62", "quantity": "1.75"}, {"price": "0.75", "quantity": "3"}],
        "no_bids": [{"price": "0.31", "quantity": "1"}],
        "no_asks": [],
    }
    assert t.urls == [GAMMA + "/markets/123", CLOB + "/book?token_id=789", CLOB + "/book?token_id=456"]


@pytest.mark.parametrize(
    "changes",
    [
        {"market": "wrong"},
        {"asset_id": "789"},
        {"timestamp": None},
        {"timestamp": str(NOW + 1)},
        {"asks": [{"price": "1.2", "size": "1"}]},
        {"asks": [{"price": "0.30", "size": "-1"}]},
        {"bids": [{"price": "0.10", "size": "2"}, {"price": "0.1", "size": "3"}]},
    ],
)
def test_wrong_leg_or_malformed_book_refused(pair, changes):
    client, t = pair
    t.no.update(changes)
    with pytest.raises(ValueError):
        client.get_book("123")


def test_paper_market_roundtrip_preserves_provider_identity_and_contract_limits(pair):
    client, t = pair
    market = client.get_paper_market("123")
    assert market.id.instrument_id == "event_contract:polymarket:production:123"
    assert (market.event_ticker, market.observed_at_ms, market.quantity_rule.minimum) == ("44", NOW, Decimal(5))
    assert (market.open_ts_ms, market.close_ts_ms) == (1767323045123, 1798859045000)
    assert market.price_grid.bands[0].step == Decimal("0.01")
    assert EventContractMarket.from_dict(market.to_dict()) == market
    t.row["negRisk"] = True
    assert client.get_paper_market("123").payoff.unsupported_reason == "negative_risk_market"


@pytest.mark.parametrize(
    "change,status",
    [
        ({"acceptingOrders": False}, "paused"),
        ({"acceptingOrders": None}, "unknown"),
        ({"active": False}, "unknown"),
        ({"closed": True}, "closed"),
        ({"archived": True}, "paused"),
        ({"umaResolutionStatus": "proposed"}, "determined"),
        ({"umaResolutionStatus": "disputed"}, "disputed"),
        ({"umaResolutionStatus": "resolved"}, "unknown"),
    ],
)
def test_lifecycle_refuses_new_exposure_when_provider_flags_do_not_agree_on_open(pair, change, status):
    client, t = pair
    t.row.update(change)
    assert client.get_paper_market("123").lifecycle == status


def test_prices_never_settle_closed_or_unconfirmed_markets(pair):
    client, t = pair
    t.row.update(closed=True, outcomePrices='["1","0"]')
    m = client.get_paper_market("123")
    assert isinstance(settlement_payout(m.payoff, m.settlement_observation()), SettlementPending)
    assert len(t.urls) == 1
    t.row["umaResolutionStatus"] = "resolved"
    t.final["tokens"][1]["winner"] = False
    m = client.get_paper_market("123")
    assert m.lifecycle == "closed" and m.result == ""
    t.final["tokens"][0]["winner"] = t.final["tokens"][1]["winner"] = True
    assert client.get_paper_market("123").lifecycle == "closed"


def test_finalized_single_winner_requires_matching_condition_and_both_outcome_ids(pair):
    client, t = pair
    t.row.update(closed=True, umaResolutionStatus="resolved", outcomePrices='["0.5","0.5"]')
    m = client.get_paper_market("123")
    assert (m.lifecycle, m.result) == ("finalized", "no")
    assert settlement_payout(m.payoff, m.settlement_observation()) == SettlementPayout(yes=Decimal(0), no=Decimal(1))
    t.final["tokens"][1]["token_id"] = "999"
    with pytest.raises(ValueError, match="result token mismatch"):
        client.get_paper_market("123")


def test_fees_require_explicit_free_or_a_supported_per_market_rate(pair):
    client, t = pair
    assert client.get_paper_fees("123") == PaperFeeRate(rate=Decimal("0.05"))
    for changes in [
        {"feesEnabled": None},
        {"feesEnabled": True, "feeSchedule": None},
        {"feeSchedule": {"rate": "0.05", "exponent": 2, "takerOnly": True}},
        {"feeSchedule": {"rate": "-0.05", "exponent": 1, "takerOnly": True}},
        {"feeSchedule": {"rate": 0.05, "exponent": 1, "takerOnly": True}},
    ]:
        t.row.update(feesEnabled=True, feeSchedule=MARKET["feeSchedule"])
        t.row.update(changes)
        assert isinstance(client.get_paper_fees("123"), FeeUnavailable)
    t.row["feesEnabled"] = False
    assert client.get_paper_fees("123") == PaperFeeRate(rate=Decimal(0))


def test_public_book_keeps_native_identity_when_a_market_id_retains_new_outcome_tokens(pair, tmp_path, monkeypatch):
    from krellbot.application.markets import read_market

    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    _, transport = pair
    detail = read_market(tmp_path, provider="polymarket", market_id="123", transport=transport)
    transport.row["clobTokenIds"] = '["789","456"]'

    # The browse comparison receives the exact token checked by the CLOB read.
    book = read_market(tmp_path, provider="polymarket", market_id="123", book=True, transport=transport)
    assert book["market_id"] == detail["market_id"] == "123"
    assert book["condition_id"] == detail["condition_id"] == CONDITION
    assert book["no_asset_id"] == "789"
    assert detail["no_asset_id"] == "456"
    assert book["yes_asset_id"] == "456"
    assert detail["yes_asset_id"] == "789"
