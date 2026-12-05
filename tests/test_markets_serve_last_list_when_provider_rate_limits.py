"""Markets keeps the last good contract list while Kalshi or Polymarket rate limits.

The real routes, market adapters and public transport run. The provider answers
through a fake opener and the clock is a fake one: nothing reaches the network.
"""

import io
import json
import time
import urllib.error
from email.message import Message
from email.utils import formatdate
from types import SimpleNamespace

import pytest

from krellbot.predictions import public_http
from krellbot.predictions.public_http import PredictionReadError, PublicPredictionTransport
from tests.fakes.fake_kalshi import binary_market
from tests.test_markets_read_api import BASE, call, session
from tests.test_ns06_api import _build_app
from tests.test_polymarket_public_binary_markets import MARKET as POLYMARKET_ROW

NOW = 1_796_256_000
BUSY = {"code": "prediction_rate_limited", "message": "The provider is busy. Try again shortly."}
MARKETS = {"kalshi": ("KXTEST-26DEC-T42", "KXTEST-26DEC-T43"), "polymarket": ("123", "124")}
ORIGIN = {"kalshi": "Kalshi public data", "polymarket": "Polymarket public data"}


class Reply(io.BytesIO):
    def __init__(self, raw: bytes, date: str):
        super().__init__(raw)
        self.headers = Message()
        self.headers["Cache-Control"] = "no-store"
        self.headers["Date"] = date


class Provider:
    """The public provider behind a fake opener: it lists one contract, or answers 429."""

    def __init__(self, name: str, clock):
        self.name = name
        self.clock = clock
        self.calls: list[str] = []
        self.market = MARKETS[name][0]
        self.busy = False
        self.retry_after: str | None = None
        self.body: bytes | None = None

    def page(self) -> bytes:
        if self.name == "kalshi":
            return json.dumps({"markets": [binary_market(ticker=self.market)], "cursor": ""}).encode()
        row = {**POLYMARKET_ROW, "id": self.market}
        return json.dumps({"markets": [row], "next_cursor": None}, default=str).encode()

    def open(self, request, timeout):
        self.calls.append(request.full_url)
        if self.busy:
            headers = Message()
            if self.retry_after is not None:
                headers["Retry-After"] = self.retry_after
            raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", headers, io.BytesIO(b"slow"))
        return Reply(self.page() if self.body is None else self.body, formatdate(self.clock.now, usegmt=True))


@pytest.fixture(params=["kalshi", "polymarket"])
def markets(request, tmp_path, monkeypatch):
    clock = SimpleNamespace(now=NOW)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr(time, "time", lambda: clock.now)
    monkeypatch.setattr(time, "time_ns", lambda: int(clock.now * 1_000_000_000))
    provider = Provider(request.param, clock)
    monkeypatch.setattr(public_http.urllib.request, "build_opener", lambda *handlers: provider)
    app = _build_app(tmp_path)
    headers = session(app)

    def read(path: str = "", cursor: str | None = None):
        query = "?provider=" + provider.name + ("&cursor=" + cursor if cursor else "")
        status, response_headers, body = call(app, BASE + path + query, headers)
        retry = {k.lower(): v for k, v in response_headers.items()}.get("retry-after")
        return status, body, retry

    return SimpleNamespace(provider=provider, clock=clock, read=read)


def listed(body) -> list[str]:
    return [row["market_id"] for row in body["markets"]]


def test_a_rate_limited_provider_serves_the_last_list_marked_with_its_age(markets):
    provider, clock = markets.provider, markets.clock
    first = MARKETS[provider.name][0]
    status, fresh, _ = markets.read()
    assert status == 200 and listed(fresh) == [first]
    assert fresh["age_ms"] == 0 and not fresh["stale"]

    clock.now += 300
    provider.busy, provider.retry_after = True, "30"
    status, last, retry = markets.read()

    assert status == 200 and retry is None
    assert listed(last) == [first]
    assert last["origin"] == ORIGIN[provider.name]
    assert last["observed_at_ms"] == NOW * 1000
    assert last["age_ms"] == 300_000 and last["stale"]
    assert len(provider.calls) == 2


def test_a_last_list_read_within_the_fresh_window_is_not_marked_stale(markets):
    provider, clock = markets.provider, markets.clock
    markets.read()
    clock.now += 20
    provider.busy, provider.retry_after = True, "5"
    status, last, _ = markets.read()
    assert status == 200 and listed(last) == [MARKETS[provider.name][0]]
    assert last["age_ms"] == 20_000 and not last["stale"]


def test_the_provider_is_asked_again_only_after_its_retry_after(markets):
    provider, clock = markets.provider, markets.clock
    first, second = MARKETS[provider.name]
    markets.read()
    clock.now += 300
    provider.busy, provider.retry_after = True, "30"
    markets.read()
    assert len(provider.calls) == 2
    # The provider would now answer with a new list, but its retry_after has not passed.
    provider.busy, provider.market = False, second

    clock.now += 29
    status, held, _ = markets.read()
    assert status == 200 and listed(held) == [first] and held["age_ms"] == 329_000
    assert len(provider.calls) == 2

    clock.now += 1
    status, fresh, _ = markets.read()
    assert status == 200 and listed(fresh) == [second]
    assert fresh["age_ms"] == 0 and not fresh["stale"]
    assert len(provider.calls) == 3


REJECTED_PAGES = {
    "kalshi": (b"{}", b'{"markets": [7], "cursor": ""}'),
    "polymarket": (b"{}", b'{"markets": [7], "next_cursor": null}'),
}


@pytest.mark.parametrize("rejected", [0, 1], ids=["not-a-page", "a-row-that-is-not-a-market"])
def test_a_page_the_provider_adapter_rejects_never_replaces_the_last_list(markets, rejected):
    provider, clock = markets.provider, markets.clock
    first = MARKETS[provider.name][0]
    markets.read()

    clock.now += 10
    provider.body = REJECTED_PAGES[provider.name][rejected]
    status, body, _ = markets.read()
    assert status == 502 and body["error"]["code"] == "prediction_bad_response"

    clock.now += 290
    provider.body, provider.busy, provider.retry_after = None, True, "30"
    status, last, _ = markets.read()
    assert status == 200 and listed(last) == [first]
    assert last["observed_at_ms"] == NOW * 1000 and last["age_ms"] == 300_000 and last["stale"]
    assert len(provider.calls) == 3


def test_without_a_retry_after_the_next_read_asks_the_provider_again(markets):
    provider, clock = markets.provider, markets.clock
    first, second = MARKETS[provider.name]
    markets.read()
    clock.now += 90
    provider.busy = True
    status, last, _ = markets.read()
    assert status == 200 and listed(last) == [first] and last["age_ms"] == 90_000

    provider.busy, provider.market = False, second
    clock.now += 1
    status, fresh, _ = markets.read()
    assert status == 200 and listed(fresh) == [second]
    assert len(provider.calls) == 3


def test_without_an_earlier_list_a_rate_limit_shows_the_plain_busy_message(markets):
    provider, clock = markets.provider, markets.clock
    provider.busy, provider.retry_after = True, "20"
    status, body, retry = markets.read()
    assert status == 429 and body == {"error": BUSY} and retry == "20"

    provider.busy = False
    clock.now += 5
    status, body, retry = markets.read()
    assert status == 429 and body == {"error": BUSY} and retry == "15"
    assert len(provider.calls) == 1

    clock.now += 15
    status, fresh, _ = markets.read()
    assert status == 200 and listed(fresh) == [MARKETS[provider.name][0]]
    assert len(provider.calls) == 2


def test_a_rate_limited_page_never_shows_another_pages_list(markets):
    provider, clock = markets.provider, markets.clock
    first = MARKETS[provider.name][0]
    markets.read()
    clock.now += 60
    provider.busy, provider.retry_after = True, "30"
    status, body, retry = markets.read(cursor="p2")
    assert status == 429 and body == {"error": BUSY} and retry == "30"

    # While the provider's retry_after runs, the first page still shows its own last list.
    clock.now += 10
    status, last, _ = markets.read()
    assert status == 200 and listed(last) == [first] and last["age_ms"] == 70_000
    assert len(provider.calls) == 2


def test_contract_details_books_and_paper_reads_are_never_served_from_the_last_list(markets):
    provider, clock = markets.provider, markets.clock
    first = MARKETS[provider.name][0]
    markets.read()
    list_url = provider.calls[0]
    clock.now += 60
    provider.busy, provider.retry_after = True, "30"

    assert markets.read("/" + first)[:2] == (429, {"error": BUSY})
    assert markets.read("/" + first + "/book")[:2] == (429, {"error": BUSY})
    # Paper decisions read through an uncached transport, as `prediction_providers` builds it.
    with pytest.raises(PredictionReadError) as refused:
        PublicPredictionTransport(provider.name).get_json(list_url)
    assert refused.value.status == 429
