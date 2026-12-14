"""A pasted address cannot redirect public reads or subscribe to real execution."""

import http.client
import json
from decimal import localcontext

import pytest

from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app

BASE = "/api/v1/prediction-wallets"
ADDRESS = "0x" + "a" * 40
NOW = 1765670000


def trade(**changes):
    return {
        "proxyWallet": ADDRESS,
        "asset": "789",
        "conditionId": "0x" + "b" * 64,
        "side": "BUY",
        "size": "5.0",
        "price": 0.62,
        "timestamp": NOW - 1,
        "transactionHash": "0x" + "e" * 64,
        "bio": "private",
        "name": "private",
        **changes,
    }


def post(app, headers, action, address=ADDRESS, **extra):
    body = json.dumps({"action": action, "address": address, **extra}).encode()
    return call(
        app, BASE, [*headers, ("Content-Type", "application/json"), ("Content-Length", str(len(body)))], "POST", body
    )


class Public:
    status = 200

    def __init__(self):
        self.requests = []
        self.raw = json.dumps([trade(), trade(), trade(size=7)]).encode()
        self.closed = 0

    def open(self, host, *, timeout, context):
        assert host == "data-api.polymarket.com" and 0 < timeout <= 10 and context is not None
        return self

    def request(self, method, path, **kwargs):
        assert not kwargs.get("body")
        assert not any(k.lower() in ("authorization", "cookie") for k in kwargs.get("headers", {}))
        self.requests.append((method, path))

    def getresponse(self):
        return self

    def read(self, limit):
        assert limit <= 1024 * 1024 + 1
        return self.raw[:limit]

    def close(self):
        self.closed += 1


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    app = _build_app(tmp_path)
    app.state.krellbot.clock = lambda: NOW
    public = Public()
    monkeypatch.setattr(http.client, "HTTPSConnection", public.open)
    return app, session(app), public


def test_authenticated_tracking_needs_explicit_public_refresh_and_can_be_removed(tmp_path, setup):
    app, headers, public = setup
    assert call(app, BASE, [HOST])[0] == 403
    assert call(app, BASE + "?url=private", headers)[0] == 400
    assert post(app, headers[:-1], "track")[0] == 403
    assert post(app, headers, "track", secret="private")[0] == 400
    assert post(app, headers, "track", "0x" + "a" * 64)[0] == 400
    assert post(app, headers, "track", ADDRESS + "/private")[0] == 400
    assert post(app, headers, "refresh")[0] == 409
    status, _, panel = post(app, headers, "track", "0x" + "A" * 40)
    assert status == 200 and panel["wallets"][0]["address"] == ADDRESS and public.requests == []
    assert post(app, headers, "refresh", url="private")[0] == 400
    with localcontext() as ctx:
        ctx.prec = 1
        status, response, panel = post(app, headers, "refresh")
    assert status == 200 and "no-store" in str(response)
    assert public.requests == [("GET", f"/trades?user={ADDRESS}&limit=100&takerOnly=false")]
    assert public.closed == 1 and "private" not in str(panel)
    [wallet] = panel["wallets"]
    assert wallet["last_read_ms"] == NOW * 1000 and wallet["received"] == 3
    assert {leg["size"] for leg in wallet["trades"]} == {"5", "7"}
    assert len({leg["sha256"] for leg in wallet["trades"]}) == 2
    assert all(leg["price"] == "0.62" and leg["first_seen_ms"] == NOW * 1000 for leg in wallet["trades"])
    assert "private" not in (tmp_path / "markets" / "polymarket-wallets-v1.json").read_text()
    other = _build_app(tmp_path)
    second_session = session(other)
    assert call(other, BASE, second_session)[2] == panel
    assert post(other, second_session, "remove")[2]["wallets"] == []
    assert not (tmp_path / "ops.sqlite").exists() and len(public.requests) == 1


@pytest.mark.parametrize(
    "failure",
    [
        {"proxyWallet": "0x" + "b" * 40},
        {"side": "REDEEM"},
        {"price": "Infinity"},
        {"price": "1e-300000"},
        {"asset": "private"},
        {"timestamp": NOW + 61},
        {"timestamp": True},
        {"size": 0},
        {"conditionId": "?"},
        "redirect",
        "malformed",
        "too_large",
        "duplicate_key",
        "too_many",
        "offline",
    ],
)
def test_malformed_or_failed_public_read_preserves_previous_observations(setup, monkeypatch, failure):
    app, headers, public = setup
    assert post(app, headers, "track")[0] == 200
    old = post(app, headers, "refresh")[2]
    app.state.krellbot.clock = lambda: NOW + 60
    if failure == "redirect":
        public.status = 302
    elif failure == "malformed":
        public.raw = b"private"
    elif failure == "too_large":
        public.raw = b"[]" + b" " * 1048576
    elif failure == "duplicate_key":
        public.raw = public.raw.replace(b'"price":', b'"price":0.1,"price":')
    elif failure == "too_many":
        public.raw = json.dumps([trade()] * 101).encode()
    elif failure == "offline":
        monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    else:
        public.raw = json.dumps([trade(), trade(**failure)]).encode()
    status, _, report = post(app, headers, "refresh")
    assert status in (403, 502, 503) and "private" not in str(report) and ADDRESS not in str(report)
    assert call(app, BASE, headers)[2] == old
    assert len(public.requests) == (1 if failure == "offline" else 2)


def test_history_is_capped_and_digest_pins_source_legs(tmp_path, setup):
    app, headers, public = setup
    assert post(app, headers, "track")[0] == 200
    for i in range(6):
        app.state.krellbot.clock = lambda i=i: NOW + i * 120
        public.raw = json.dumps([trade(timestamp=NOW + i * 100 - j) for j in range(100)]).encode()
        status, _, report = post(app, headers, "refresh")
        assert status == 200
    [wallet] = report["wallets"]
    assert len(wallet["trades"]) == 500 and wallet["trades"][0]["timestamp"] == NOW + 500
    assert wallet["trades"][-1]["timestamp"] == NOW + 1
    app.state.krellbot.clock = lambda: NOW + 720
    [again] = post(app, headers, "refresh")[2]["wallets"]
    assert wallet["history_sha256"] == again["history_sha256"] and wallet["trades"] == again["trades"]
    file = tmp_path / "markets" / "polymarket-wallets-v1.json"
    file.write_text(file.read_text().replace("0.62", "0.82"))
    assert call(app, BASE, headers)[0] == 503
    assert post(app, headers, "track")[0] == 503


def test_shared_lock_limits_and_empty_page_preserve_tracked_legs(tmp_path, setup):
    from krellbot.run.lock import TickLock

    app, headers, public = setup
    assert post(app, headers, "track")[0] == 200
    wallet = post(app, headers, "refresh")[2]["wallets"][0]
    assert post(app, headers, "refresh")[0] == 409
    app.state.krellbot.clock = lambda: NOW + 16
    with TickLock(tmp_path, "wallet-research") as locked:
        assert locked and post(app, headers, "refresh")[0] == 409
        assert post(app, headers, "remove")[0] == 409
    assert len(public.requests) == 1
    public.raw = b"[]"
    after = post(app, headers, "refresh")[2]["wallets"][0]
    assert after["received"] == 0 and after["trades"] == wallet["trades"]
    assert after["last_read_ms"] == (NOW + 16) * 1000
    for i in range(7):
        assert post(app, headers, "track", f"0x{i:040x}")[0] == 200
    assert post(app, headers, "track", "0x" + "f" * 40)[0] == 409
    assert len(call(app, BASE, headers)[2]["wallets"]) == 8
