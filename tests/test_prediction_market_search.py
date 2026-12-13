"""Cross-page discovery through the guarded market endpoint, without external reads."""

from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from krellbot.predictions.public_http import PredictionReadError
from tests.fakes.fake_kalshi import binary_market
from tests.test_markets_read_api import BASE, HOST, call, session
from tests.test_polymarket_public_binary_markets import MARKET, NOW

pytest_plugins = ["tests.test_markets_read_api"]


class Pages:
    def __init__(self, provider, pages):
        self.provider = provider
        self.pages = pages
        self.requests = []

    def get_json(self, url):
        q = parse_qs(urlsplit(url).query)
        self.requests.append(q)
        key = "cursor" if self.provider == "kalshi" else "after_cursor"
        cursor = q.get(key, [""])[0]
        page = self.pages[cursor]
        if isinstance(page, Exception):
            raise page
        rows, following = page
        if self.provider == "kalshi":
            return {
                "markets": [
                    binary_market(ticker=f"KX-{n}", yes_sub_title=title, event_ticker=group, close_time=end)
                    for n, title, group, end in rows
                ],
                "cursor": following or "",
            }
        return {
            "markets": [
                {**MARKET, "id": str(n), "question": title, "category": group, "endDate": end}
                for n, title, group, end in rows
            ],
            "next_cursor": following,
        }


CLOSE = "2026-12-03T12:00:00Z"
LATE = "2026-12-04T12:00:00Z"
A = (123, "Rain?", "CLIMATE", CLOSE)
B = (234, "Will the wind exceed 40?", "CLIMATE", CLOSE)
C = (345, "Windy at 8?", "CLIMATE", LATE)
D = (456, "Wind alert?", "SPORT", CLOSE)


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_read_search_checks_pages_filters_and_limits_provider_requests(provider, app, monkeypatch):
    monkeypatch.setattr("time.time", lambda: NOW / 1000)
    pages = Pages(provider, {"": ([A], "second"), "second": ([B, C, D], None)})
    app.state.krellbot.prediction_transport = pages
    headers = session(app)
    path = BASE + "?" + urlencode({"provider": provider, "q": "WINd", "group": "climate", "closes": "24h"})
    assert call(app, path, [HOST])[0] == 403 and not pages.requests
    status, _, body = call(app, path, headers)
    assert status == 200, body
    assert [row["title"] for row in body["markets"]] == [B[1]]
    assert body["next_cursor"] is None
    assert body["search"]["pages_checked"] == 2
    assert body["search"]["contracts_checked"] == 4
    assert body["search"]["complete"] is True
    assert len(pages.requests) == 2
    assert all(not ({"q", "group", "closes"} & query.keys()) for query in pages.requests)


def test_search_is_bounded_can_continue_and_refuses_cursor_cycles(app):
    hdr = session(app)
    pages = Pages("kalshi", {"" if not i else str(i): ([A], str(i + 1)) for i in range(8)})
    pages.pages["8"] = ([B], None)
    app.state.krellbot.prediction_transport = pages
    path = BASE + "?q=wind"
    status, _, body = call(app, path, hdr)
    assert status == 200 and len(pages.requests) == 8
    assert body["next_cursor"] == "8" and not body["search"]["complete"]
    assert body["markets"] == []
    assert call(app, path + "&cursor=8", hdr)[2]["markets"][0]["market_id"] == "KX-234"
    pages.pages["2"] = ([A], "1")
    assert call(app, path, hdr)[0] == 502


def test_search_deduplicates_and_respects_result_limit(app):
    pages = Pages("polymarket", {"": ([A, B], "second"), "second": ([B], "third"), "third": ([C], "fourth")})
    app.state.krellbot.prediction_transport = pages
    status, _, body = call(app, BASE + "?provider=polymarket&q=wind&limit=2", session(app))
    assert status == 200 and [row["market_id"] for row in body["markets"]] == ["234", "345"]
    assert body["next_cursor"] == "fourth" and not body["search"]["complete"]
    assert [query["limit"] for query in pages.requests] == [["2"], ["1"], ["1"]]


def test_rate_limit_is_not_reported_as_no_matches(app):
    pages = Pages("kalshi", {"": ([A], "retry"), "retry": PredictionReadError(429, "busy", "busy", retry_after=30)})
    app.state.krellbot.prediction_transport = pages
    status, headers, _ = call(app, BASE + "?q=wind", session(app))
    assert status == 429 and {k.lower(): v for k, v in headers.items()}["retry-after"] == "30"


@pytest.mark.parametrize(
    "path", ["?q=one&q=two", "?q=%00", "?group=" + ("a" * 129), "?q=" + ("a" * 129), "?closes=500d", "/KX?q=wind"]
)
def test_invalid_search_stops_before_transport(app, path):
    app.state.krellbot.prediction_transport = Pages("kalshi", {})
    assert call(app, BASE + path, session(app))[0] == 400
    assert not app.state.krellbot.prediction_transport.requests


def test_close_window_excludes_unknown_times_and_includes_the_exact_end(app, monkeypatch):
    monkeypatch.setattr("time.time", lambda: NOW / 1000)
    rows = [
        (1, "Unknown?", "CLIMATE", None),
        (2, "Already closed?", "CLIMATE", "2026-12-03T00:00:00Z"),
        (3, "Soon?", "CLIMATE", "2026-12-03T01:00:00Z"),
    ]
    app.state.krellbot.prediction_transport = Pages("polymarket", {"": (rows, None)})
    status, _, body = call(app, BASE + "?provider=polymarket&closes=1h", session(app))
    assert status == 200 and [m["market_id"] for m in body["markets"]] == ["3"]
    assert body["search"]["missing_close"] == 1


def test_busy_provider_returns_a_partial_stale_list_and_stops_fetching(app):
    pages = Pages("kalshi", {"": ([B], "next")})
    pages.provider_busy = True
    pages.oldest_receipt_ms = 1000
    app.state.krellbot.prediction_transport = pages
    status, _, body = call(app, BASE + "?q=wind", session(app))
    assert status == 200 and len(body["markets"]) == 1 and len(pages.requests) == 1
    assert body["provider_busy"] and body["stale"] and not body["search"]["complete"]
    assert body["observed_at_ms"] == 1000 and body["next_cursor"] == "next"


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_continuation_cannot_return_to_an_earlier_search_page(app, provider):
    pages = Pages(provider, {"A": ([B], "B"), "B": ([C], "A")})
    app.state.krellbot.prediction_transport = pages
    headers = session(app)
    path = BASE + "?" + urlencode({"provider": provider, "limit": 1, "q": "wind"})
    first = call(app, path + "&cursor=A", headers)[2]
    assert first["next_cursor"] == "B"
    second = call(app, path + "&cursor=B&prior=" + first["search"]["prior"], headers)[2]
    assert second["next_cursor"] is None and second["search"]["cycle"]
    assert not second["search"]["complete"] and second["markets"][0]["title"] == C[1]
    assert len(pages.requests) == 2 and all("prior" not in req for req in pages.requests)
