"""The subscription checkout starts a browser session, never a local purchase."""

import json
import re

import pytest

from krellbot.application import checkout
from tests.test_live_checkout_fake_processor import _session_headers
from tests.test_ns06_api import _build_app, _post_json

SESSION = "cs_test_abc123"
URL = f"https://checkout.stripe.com/c/pay/{SESSION}#opaque"
REPLY = {"url": URL, "session_id": SESSION}


class Store:
    def __init__(self, reply=REPLY):
        self.reply = reply
        self.calls = []

    def post(self, path, payload):
        self.calls.append((path, payload))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def _start(home, store, payload=None, *, authorized=True):
    app = _build_app(home)
    app.state.krellbot.checkout_transport = store
    status, _, body, _ = _post_json(
        app,
        "/api/v1/checkout/start",
        {"subscription": True} if payload is None else payload,
        headers=_session_headers(app) if authorized else [],
    )
    return status, json.loads(body)


def test_pending_only_and_install_binding_survives_restart(home):
    store = Store({**REPLY, "status": "paid", "entitlements": ["forged"], "key": "secret"})
    for _ in range(2):
        status, body = _start(home, store)
        assert status == 200
        assert body["status"] == "pending"
        assert body["url"] == URL and body["session_id"] == SESSION
        assert set(body) == {"schema_version", "status", "url", "session_id"}
        assert checkout.read_entitlements(home) == []
        assert not checkout.catalog_json_path(home).exists()
    nonce = store.calls[0][1]["install_nonce"]
    assert re.fullmatch(r"[0-9a-f]{64}", nonce)
    assert store.calls == [("/api/checkout", {"install_nonce": nonce})] * 2
    assert nonce not in json.dumps(body)
    other = home / "other"
    other.mkdir()
    _start(other, store)
    assert store.calls[-1][1]["install_nonce"] != nonce


@pytest.mark.parametrize(
    "reply",
    [
        None,
        [],
        {},
        OSError("secret"),
        {"status": "paid"},
        dict(REPLY, session_id=None),
        dict(REPLY, session_id="cs_test_different"),
        dict(REPLY, url="http://checkout.stripe.com/c/pay/" + SESSION),
        dict(REPLY, url=URL.replace(".com/", ".com.evil.invalid/")),
        dict(REPLY, url=URL.replace(".com/", ".com@evil.invalid/")),
        dict(REPLY, url="javascript:alert(1)"),
        dict(REPLY, url=URL + "\n"),
        {"url": URL.replace("cs_test_", "cs_live_"), "session_id": "cs_live_abc123"},
    ],
)
def test_bad_store_reply_cannot_grant_or_redirect(home, reply):
    checkout.grant_entitlement(home, "already-owned")
    before = checkout.entitlements_path(home).read_bytes()
    status, body = _start(home, Store(reply))
    assert status == 502
    assert "url" not in body and "secret" not in json.dumps(body)
    assert checkout.entitlements_path(home).read_bytes() == before


def test_no_user_selected_destination_or_nonce_and_no_unauthorized_call(home):
    store = Store()
    assert _start(home, store, authorized=False)[0] in (401, 403)
    for field in ("url", "sku", "install_nonce"):
        assert _start(home, store, {"subscription": True, field: "injected"})[0] == 400
    assert store.calls == []


def test_no_default_checkout_or_sku_fallback(home):
    assert _start(home, None)[0] == 503
    assert _start(home, None, {"sku": "paid-launch-dca"})[0] == 403
    assert not (home / "checkout-nonce").exists()


def test_corrupt_binding_does_not_start_another_checkout(home):
    store = Store()
    (home / "checkout-nonce").write_text("bad")
    assert _start(home, store)[0] == 502
    assert not store.calls


def test_only_test_store_available_and_no_success_event(home):
    from krellbot import telemetry
    from tests.test_checkout_funnel_telemetry_opt_in import SpyTransport, _get

    app = _build_app(home)
    headers = _session_headers(app)
    spy = SpyTransport()
    app.state.krellbot.telemetry_transport = spy
    telemetry.set_enabled(home, True)
    for enabled in (False, True):
        if enabled:
            app.state.krellbot.checkout_transport = checkout.FakePaymentTransport()
        status, _, body, _ = _get(app, "/api/v1/checkout/availability", headers)
        assert status == 200
        assert json.loads(body)["subscription"] is enabled
    status, _, body, _ = _post_json(app, "/api/v1/checkout/start", {"subscription": True}, headers=headers)
    assert status == 200 and json.loads(body)["status"] == "pending"
    assert checkout.read_entitlements(home) == []
    assert [event["event"] for event in spy.bodies] == ["checkout_start"]
    assert json.loads(body)["session_id"] not in json.dumps(spy.bodies)
