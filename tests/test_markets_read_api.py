"""Prediction public-data reads share the workstation gate and never place orders."""

import io
import json
import sys
import urllib.error
from decimal import Decimal
from email.message import Message
from types import SimpleNamespace

import pytest

from krellbot.application import markets
from krellbot.predictions import public_http
from krellbot.predictions.public_http import PredictionReadError, PublicPredictionTransport
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call

BASE = "/api/v1/markets/prediction"
PAPER = "/api/v1/prediction-paper/"
HOST = ("Host", f"127.0.0.1:{TEST_PORT}")
ORIGIN = ("Origin", f"http://{HOST[1]}")
URL = "https://external-api.kalshi.com/trade-api/v2/markets"


@pytest.fixture
def app(tmp_path):
    return _build_app(tmp_path)


def session(app):
    csrf = _bootstrap_and_get_csrf(app, "boot-test-token")
    sid = next(iter(app.state.krellbot.sessions))
    return [HOST, ORIGIN, ("Cookie", f"krellbot_session={sid}"), ("X-Krellbot-CSRF", csrf)]


def call(app, path, headers, method="GET", body=None):
    result = asgi_call(app, method=method, path=path, headers=headers, body=body)
    return result[0], dict(result[1]), json.loads(result[2])


class Client:
    def __init__(self, provider, transport):
        self.provider = provider
        self.transport = transport

    def list_markets(self, *, limit, cursor):
        return self.transport.get_json(URL)

    def get_market(self, market_id):
        return {"provider": self.provider, "market_id": market_id, "rules": "Public\u202erules"}

    def get_book(self, market_id):
        return {
            "provider": self.provider,
            "market_id": market_id,
            "yes_bids": [{"price": "0.4100", "quantity": "3.25"}],
        }


class Transport:
    def __init__(self):
        self.calls = []
        self.rows = {
            "markets": [{"provider": "kalshi", "market_id": "DEMO", "title": "Fixture\x00 question?"}],
            "next_cursor": "p2",
        }

    def get_json(self, url):
        self.calls.append(url)
        return self.rows


@pytest.mark.parametrize("path", [BASE, BASE + "/DEMO", BASE + "/DEMO/book", PAPER + "runs"])
def test_discovery_and_status_require_a_recognized_session_before_any_read(app, path):
    assert call(app, path, [HOST])[0] == 403
    assert call(app, path, [HOST, ("Cookie", "krellbot_session=unknown")])[0] == 403
    authorized = session(app)
    assert call(app, path, [*authorized[:1], ("Origin", "https://example.invalid"), *authorized[2:]])[0] == 403


def test_pagination_detail_and_book_use_provider_identity_and_exact_levels(app, monkeypatch):
    monkeypatch.setattr(markets, "_provider", Client)
    transport = Transport()
    app.state.krellbot.prediction_transport = transport
    hdr = session(app)
    status, response_headers, body = call(app, BASE + "?provider=kalshi&limit=1", hdr)
    assert status == 200 and body["origin"] == "Kalshi public data"
    assert body["age_ms"] >= 0 and not body["stale"]
    assert body["stale_after_ms"] == markets.STALE_AFTER_MS
    assert body["markets"][0]["title"] == "Fixture question?" and body["next_cursor"] == "p2"
    assert any(k.lower() == "cache-control" and v == "no-store" for k, v in response_headers.items())
    assert call(app, BASE + "/42?provider=polymarket", hdr)[2]["rules"] == "Publicrules"
    assert call(app, BASE + "/DEMO/book", hdr)[2]["yes_bids"] == [{"price": "0.4100", "quantity": "3.25"}]
    assert transport.calls == [URL]


@pytest.mark.parametrize(
    "query",
    ["?provider=unsupported", "?limit=101", "?cursor=", "?limit=10&limit=20", "?unknown=1", "/abc?provider=polymarket"],
)
def test_invalid_requests_stop_before_the_transport(app, query, monkeypatch):
    monkeypatch.setattr(markets, "_provider", lambda *_: pytest.fail("unexpected provider"))
    assert call(app, BASE + query, session(app))[0] == 400


def test_repeated_next_page_is_refused(app, monkeypatch):
    monkeypatch.setattr(markets, "_provider", Client)
    app.state.krellbot.prediction_transport = Transport()
    assert call(app, BASE + "?cursor=p2", session(app))[0] == 502


def test_fixture_mode_reads_only_the_home_recording_and_marks_it_stale(app, tmp_path, monkeypatch):
    monkeypatch.setattr(markets, "_provider", Client)
    transport = Transport()
    app.state.krellbot.prediction_transport = transport
    path = tmp_path / "markets" / "kalshi" / "fixture.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"observed_at_ms": 1000, "responses": {URL: transport.rows}}))
    hdr = session(app)
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    status, _, body = call(app, BASE, hdr)
    assert status == 200 and body["origin"] == "Fixture" and body["observed_at_ms"] == 1000 and body["stale"]
    assert transport.calls == []
    assert call(app, BASE + "?provider=polymarket", hdr)[0] == 503
    assert call(app, PAPER + "tick", hdr, "POST", b"{}")[0] == 403


def test_paper_routes_gate_and_dispatch_the_original_request(app, monkeypatch):
    calls = []

    class Runs:
        def __init__(self, home, providers):
            self.home, self.providers = home, providers

        def status(self):
            assert self.providers == {}
            return {"runs": []}

        def command(self, action, body):
            calls.append((self.home, set(self.providers), action, body))
            if action == "tick":
                raise ValueError("No armed run.")
            return {"status": "armed"}

    monkeypatch.setitem(sys.modules, "krellbot.application.prediction_runs", SimpleNamespace(PredictionRuns=Runs))
    monkeypatch.setattr(markets, "_provider", Client)
    hdr = session(app)
    assert call(app, PAPER + "runs", hdr)[2] == {"runs": []}
    assert call(app, PAPER + "arm", hdr[:-1], "POST", b"{}")[0] == 403
    assert call(app, PAPER + "purchase", hdr, "POST", b"{}")[0] == 404
    assert call(app, PAPER + "arm", hdr, "POST", b"[]")[0] == 400
    assert call(app, PAPER + "arm", hdr, "POST", b" " * 16385)[0] == 413
    assert calls == []
    assert call(app, PAPER + "arm", hdr, "POST", b'{"market_id":"TEST"}')[2] == {"status": "armed"}
    assert calls == [(app.state.krellbot.home, {"kalshi", "polymarket"}, "arm", {"market_id": "TEST"})]
    assert call(app, PAPER + "tick", hdr, "POST", b"{}")[2]["error"]["code"] == "prediction_paper_refused"


class Reply(io.BytesIO):
    def __init__(self, raw, cache_control="no-store"):
        super().__init__(raw)
        self.headers = Message()
        self.headers["Cache-Control"] = cache_control


def test_credential_free_get_uses_only_configured_https_host_and_exact_json(tmp_path, monkeypatch):
    calls = []

    def open_(request, timeout):
        assert request.get_method() == "GET" and request.data is None and not request.has_header("Authorization")
        calls.append((request.full_url, timeout))
        return Reply(b'{"fee":0.1234567890123456789}', "max-age=20")

    def opener(*handlers):
        assert handlers[0].redirect_request(None, None, 302, "", {}, "https://example.invalid") is None
        return SimpleNamespace(open=open_)

    monkeypatch.setattr(public_http.urllib.request, "build_opener", opener)
    monkeypatch.setattr(public_http.time, "time", lambda: 1000)
    contract = URL + "/KXTEST-26DEC-T42"
    transport = PublicPredictionTransport("kalshi", cache_dir=tmp_path)
    expected = {"fee": Decimal("0.1234567890123456789")}
    assert transport.get_json(contract) == expected
    monkeypatch.setattr(public_http.time, "time", lambda: 1010)
    again = PublicPredictionTransport("kalshi", cache_dir=tmp_path)
    assert again.get_json(contract) == expected and again.oldest_receipt_ms == 1000000
    assert calls == [(contract, 5)]
    monkeypatch.setattr(public_http.time, "time", lambda: 1021)
    assert again.get_json(contract) == expected and len(calls) == 2
    with pytest.raises(ValueError, match="endpoint"):
        transport.get_json("https://example.org/markets")
    assert len(calls) == 2


@pytest.mark.parametrize(("code", "expected"), [(404, 404), (429, 429), (302, 502), (503, 502)])
def test_provider_http_errors_have_safe_statuses_and_bounded_retry(code, expected, monkeypatch):
    def open_(*args, **kw):
        h = Message()
        h["Retry-After"] = "8000"
        raise urllib.error.HTTPError(URL, code, "private upstream text", h, io.BytesIO(b"nonpublic diagnostic"))

    monkeypatch.setattr(public_http.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=open_))
    with pytest.raises(PredictionReadError) as caught:
        PublicPredictionTransport("kalshi").get_json(URL)
    assert caught.value.status == expected and "private" not in str(caught.value)
    assert caught.value.retry_after == (60 if code == 429 else None)


def test_response_size_and_finite_json_only(monkeypatch):
    replies = iter([Reply(b"x" * (public_http.MAX_BODY + 1)), Reply(b'{"price":NaN}')])
    monkeypatch.setattr(
        public_http.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=lambda *a, **k: next(replies))
    )
    for _ in range(2):
        with pytest.raises(PredictionReadError) as caught:
            PublicPredictionTransport("kalshi").get_json(URL)
        assert caught.value.status == 502


def test_api_does_not_include_internal_exception_text_in_errors():
    from krellbot.api.predictions import _error
    from krellbot.predictions.public_http import PredictionReadError

    response = _error(PredictionReadError(502, "prediction_bad_response", "database details and raw provider payload"))
    assert response.status_code == 502
    assert json.loads(response.body)["error"] == {
        "code": "prediction_bad_response",
        "message": "The provider returned unusable market data.",
    }
