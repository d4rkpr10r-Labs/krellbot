from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.data.kalshi_public import PAGE_CAP, KalshiPublicClient, MalformedKalshiData
from krellbot.predictions.fees import FeeSchedule, FeeUnavailable
from krellbot.predictions.kalshi import KalshiPublic
from tests.fakes.fake_kalshi import FakeKalshi, binary_market

FIXTURES = Path(__file__).parent / "fixtures" / "kalshi"
MARKET = "KXTEST-26DEC-T42"
EVENT = {"event": {"event_ticker": "KXTEST-26DEC", "series_ticker": "KXHIGHNY", "title": "Daily temperature?"}}
SERIES = json.loads((FIXTURES / "series-public.json").read_text())
SERIES_CHANGES = {"series_fee_change_arr": []}


def test_discovery_is_bounded_cursor_paged_and_filters_combinations():
    market = binary_market()
    combo = json.loads((FIXTURES / "combination-public.json").read_text())["market"]
    fake = FakeKalshi({"markets": [market, combo], "cursor": "a+b/c=="}, {"markets": [], "cursor": ""})
    client = KalshiPublicClient(fake)
    pages = list(client.iter_market_pages(limit=2))
    assert [m.id.market_ticker for p in pages for m in p.value.markets] == [MARKET]
    assert fake.calls == [
        ("/markets", {"status": "open", "mve_filter": "exclude", "limit": "2"}),
        ("/markets", {"status": "open", "mve_filter": "exclude", "limit": "2", "cursor": "a+b/c=="}),
    ]


def test_pagination_refuses_a_cycle_and_exhaustion():
    def page(cursor):
        return {"cursor": cursor, "markets": []}

    for replies in ([page("b"), page("c"), page("b")], [page(str(i)) for i in range(PAGE_CAP)]):
        with pytest.raises(MalformedKalshiData):
            list(KalshiPublicClient(FakeKalshi(*replies)).iter_market_pages())


@pytest.mark.parametrize("ticker", ["../x", "evil?q", "", "/evil", "x%2f", "https://evil"])
def test_invalid_id_never_reaches_transport(ticker):
    fake = FakeKalshi()
    with pytest.raises(ValueError):
        KalshiPublic(fake).get_book(ticker)
    assert fake.calls == []


def test_detail_joins_event_and_series_checks_identity_and_keeps_source_times():
    date = "Tue, 01 Dec 2026 00:00:00 GMT"
    at = 1_796_083_200_225
    fake = FakeKalshi({"market": binary_market(title="deprecated title")}, EVENT, SERIES, date=date)
    detail = KalshiPublic(fake, clock_ms=lambda: at).get_market(MARKET)
    assert detail["provider"] == "kalshi" and detail["market_id"] == MARKET
    assert detail["title"] == "Daily temperature?"
    assert detail["yes_label"] == "42 degrees or higher"
    assert detail["category"] == "Climate and Weather"
    assert detail["eligible"] and detail["eligibility_reasons"] == []
    assert detail["status"] == "open" and detail["rules"] == "Use the reported daily temperature."
    assert detail["close_time"] == "2026-12-04T00:00:00.000Z"
    assert detail["received_at_ms"] == at and detail["observed_at_ms"] == 1_796_083_200_000
    assert detail["settlement_sources"] == [{"name": "The Weather Company", "url": "https://weather.com/kalshi"}]
    assert [path for path, _ in fake.calls] == ["/markets/" + MARKET, "/events/KXTEST-26DEC", "/series/KXHIGHNY"]
    with pytest.raises(MalformedKalshiData):
        KalshiPublic(FakeKalshi({"market": binary_market(ticker="DIFFERENT")})).get_paper_market(MARKET)


@pytest.mark.parametrize(
    "field,value",
    [
        ("close_time", "2026-12-04T00:00:00"),
        ("price_ranges", []),
        ("notional_value_dollars", 1.0),
        ("can_close_early", "true"),
    ],
)
def test_malformed_market_fails_closed(field, value):
    with pytest.raises(MalformedKalshiData):
        KalshiPublic(FakeKalshi({"market": binary_market(**{field: value})})).get_paper_market(MARKET)


def test_paper_market_preserves_authoritative_settlement():
    raw = binary_market(
        status="finalized", result="yes", settlement_value_dollars="1.0000", settlement_ts="2026-12-05T00:00:00.000001Z"
    )
    m = KalshiPublic(FakeKalshi({"market": raw})).get_paper_market(MARKET)
    assert m.id.instrument_id == "event_contract:kalshi:production:" + MARKET
    assert m.settlement_observation().settlement_value == Decimal("1.0000")
    assert m.settled_ts_ms == 1_796_428_800_000


def _change(kind, mult, ts):
    return {
        "event_ticker": "KXTEST-26DEC",
        "series_ticker": "KXHIGHNY",
        "fee_type_override": kind,
        "fee_multiplier_override": mult,
        "scheduled_ts": ts,
    }


def _fees(*responses):
    fake = FakeKalshi({"market": binary_market()}, EVENT, SERIES, SERIES_CHANGES, *responses)
    return KalshiPublic(fake, clock_ms=lambda: 1_796_083_200_000).get_paper_fees(MARKET)


def test_event_fee_history_includes_all_pages_and_applies_latest_due_override_or_clear():
    past = "2026-11-29T12:30:00Z"
    due = "2026-11-30T00:00:00Z"
    future = "2026-12-05T00:00:00Z"
    change = _change("quadratic_with_maker_fees", Decimal("1.5"), past)
    assert _fees({"event_fee_changes": [change, _change(None, None, future)], "cursor": ""}) == FeeSchedule(
        "quadratic_with_maker_fees", Decimal("1.5")
    )
    assert _fees(
        {"event_fee_changes": [_change(None, None, due)], "cursor": "next"},
        {"event_fee_changes": [change], "cursor": ""},
    ) == FeeSchedule("quadratic", Decimal(1))


@pytest.mark.parametrize(
    "changes",
    [
        [_change("flat", 1, "2026-11-30T00:00:00Z")],
        [_change(None, 1, "2026-11-30T00:00:00Z")],
        [{"scheduled_ts": "2026-11-30T00:00:00Z"}],
        [_change("quadratic", 1, "2026-11-30T00:00:00Z"), _change(None, None, "2026-11-30T00:00:00Z")],
    ],
)
def test_unknown_partial_or_conflicting_fee_history_refuses_paper(changes):
    assert isinstance(_fees({"event_fee_changes": changes, "cursor": ""}), FeeUnavailable)
