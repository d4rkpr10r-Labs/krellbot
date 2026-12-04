"""Funnel telemetry never blocks checkout (M46.B7).

Pins:

* Checkout answers first. Its opt-in funnel events (``checkout_start``, then
  ``checkout_success`` or ``checkout_fail``) are posted after the response
  has been sent, so a slow telemetry host never holds the person up.
* Every failure is swallowed and logged locally, with the event name and the
  error's type only. Checkout still answers 200 with its outcome and grants
  what it grants, and the second event is still tried after the first fails.
* The default transport gives a funnel post a short timeout, and a real
  network failure through it is logged too, not swallowed silently. The fill
  transport stays best-effort.
* A consent file that exists but cannot be read or parsed is logged and
  nothing is sent. A missing or disabled one is quiet. The shared funnel
  emitter never raises into its caller, so a catalogue view, a pack install
  or an arm is never broken by it either.
* Default stays off: without consent nothing is posted and no transport is
  built.

Fake payment and telemetry transports only. Nothing leaves this computer.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import logging
import threading
import urllib.error
from pathlib import Path

import pytest

from krellbot import license as kb_license
from krellbot import telemetry as kb_telemetry
from krellbot import tls as kb_tls
from krellbot.api import app as app_module
from krellbot.application import checkout as checkout_app
from tests.test_checkout_funnel_telemetry_opt_in import (
    SpyTransport,
    _FakeCatalogueTransport,
    _get,
    _post,
    _sample_catalogue,
    _session_headers,
    catalogue_signing,  # noqa: F401 - fixture
)
from tests.test_ns06_api import TEST_PORT, _ascii_headers, _build_app

SKU = "paid-launch-dca"


def _app(home: Path, *, outcome: str = "paid", telemetry_transport=None):
    kb_license.write_catalogue_cache(home, _sample_catalogue())
    app = _build_app(home)
    app.state.krellbot.checkout_transport = checkout_app.FakePaymentTransport(outcome=outcome)
    app.state.krellbot.telemetry_transport = telemetry_transport
    return app, _session_headers(app)


def _checkout(app, headers) -> tuple[int, dict]:
    status, _h, body, _c = _post(app, "/api/v1/checkout/start", {"sku": SKU}, headers)
    return status, json.loads(body)


def _checkout_recording(app, headers, log: list[str], on_body_sent=None) -> tuple[int, dict]:
    """POST checkout, appending ``response_sent`` to ``log`` when the last body part goes out."""
    body = json.dumps({"sku": SKU}).encode("utf-8")
    all_headers = [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Content-Type", "application/json"),
        ("Content-Length", str(len(body))),
        *headers,
    ]
    received = {"done": False}
    captured: dict = {"status": 500, "body": bytearray()}

    async def receive():
        if received["done"]:
            await asyncio.sleep(3600)
        received["done"] = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            captured["status"] = int(message["status"])
        elif message["type"] == "http.response.body":
            captured["body"] += message.get("body", b"")
            if not message.get("more_body", False):
                log.append("response_sent")
                if on_body_sent is not None:
                    on_body_sent()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/checkout/start",
        "raw_path": b"/api/v1/checkout/start",
        "query_string": b"",
        "server": ("127.0.0.1", 0),
        "client": ("127.0.0.1", 12345),
        "headers": _ascii_headers(all_headers),
        "root_path": "",
    }
    asyncio.run(app(scope, receive, send))
    return captured["status"], json.loads(bytes(captured["body"]))


class _OrderedSpy(SpyTransport):
    def __init__(self, log: list[str]) -> None:
        super().__init__()
        self.log = log

    def post(self, url: str, body: bytes, headers: dict) -> object:
        self.log.append(json.loads(body.decode("utf-8"))["event"])
        return super().post(url, body, headers)


class _Raising:
    def __init__(self, exc: BaseException) -> None:
        self.exc = exc
        self.events: list[str] = []

    def post(self, url: str, body: bytes, headers: dict) -> object:
        self.events.append(json.loads(body.decode("utf-8"))["event"])
        raise self.exc


# ------------------------------------------------------------ after the answer


@pytest.mark.parametrize(("outcome", "last"), [("paid", "checkout_success"), ("failed", "checkout_fail")])
def test_checkout_answers_before_any_funnel_post(outcome, last, home):
    kb_telemetry.set_enabled(home, True)
    log: list[str] = []
    app, headers = _app(home, outcome=outcome, telemetry_transport=_OrderedSpy(log))

    status, body = _checkout_recording(app, headers, log)

    assert status == 200
    assert body["status"] == outcome
    assert log == ["response_sent", "checkout_start", last]


def test_a_slow_telemetry_host_does_not_hold_the_response(home):
    kb_telemetry.set_enabled(home, True)
    release = threading.Event()
    answered = threading.Event()
    posted: list[str] = []

    class _Slow:
        def post(self, url, body, headers):
            posted.append(json.loads(body.decode("utf-8"))["event"])
            release.wait(10)
            return b"{}"

    app, headers = _app(home, telemetry_transport=_Slow())
    result: dict = {}

    def call():
        result["answer"] = _checkout_recording(app, headers, [], on_body_sent=answered.set)

    worker = threading.Thread(target=call, daemon=True)
    worker.start()
    try:
        # The person has the whole answer while the first post still hangs.
        assert answered.wait(10) is True
        assert release.is_set() is False
    finally:
        release.set()
        worker.join(10)
    assert worker.is_alive() is False
    status, body = result["answer"]
    assert status == 200
    assert body["status"] == "paid"
    assert posted == ["checkout_start", "checkout_success"]


# ------------------------------------------------------------ failures


FAILURES = {
    "url_error": urllib.error.URLError("unreachable"),
    "timeout": TimeoutError("timed out"),
    "socket_timeout": TimeoutError("timed out"),
    "reset": ConnectionResetError("reset"),
    "remote_disconnected": http.client.RemoteDisconnected("closed"),
    "value_error": ValueError("bad url"),
    "runtime_error": RuntimeError("anything else"),
}


@pytest.mark.parametrize("name", sorted(FAILURES))
def test_a_failing_funnel_post_never_breaks_checkout(name, home, caplog):
    kb_telemetry.set_enabled(home, True)
    install_id = json.loads((home / kb_telemetry.CONFIG_FILE).read_text(encoding="utf-8"))["install_id"]
    transport = _Raising(FAILURES[name])
    app, headers = _app(home, telemetry_transport=transport)

    with caplog.at_level(logging.WARNING, logger="krellbot.telemetry"):
        status, body = _checkout(app, headers)

    assert status == 200
    assert body["status"] == "paid"
    assert body["entitlements"] == [SKU]
    assert checkout_app.read_entitlements(home) == [SKU]
    # The second event is still tried after the first fails.
    assert transport.events == ["checkout_start", "checkout_success"]
    # Logged locally: the event and the error's type, nothing from the payload.
    messages = [r.getMessage() for r in caplog.records if r.name == "krellbot.telemetry"]
    assert len(messages) == 2
    assert "checkout_start" in messages[0] and type(FAILURES[name]).__name__ in messages[0]
    assert "checkout_success" in messages[1]
    for message in messages:
        assert SKU not in message
        assert install_id not in message


def _telemetry_warnings(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "krellbot.telemetry"]


def _write_unreadable(home: Path) -> None:
    # A directory where the file should be: it exists but cannot be read.
    (home / kb_telemetry.CONFIG_FILE).mkdir()


CORRUPT_CONSENT = {
    "not_utf8": (
        lambda home: (home / kb_telemetry.CONFIG_FILE).write_bytes(b"\xff\xfe not json"),
        ("UnicodeDecodeError",),
    ),
    "not_json": (
        lambda home: (home / kb_telemetry.CONFIG_FILE).write_text("{enabled: true", encoding="utf-8"),
        ("JSONDecodeError",),
    ),
    "not_an_object": (
        lambda home: (home / kb_telemetry.CONFIG_FILE).write_text("[true]", encoding="utf-8"),
        ("TypeError",),
    ),
    # Reading a directory raises IsADirectoryError on Linux and macOS, and
    # PermissionError on Windows.
    "unreadable": (_write_unreadable, ("IsADirectoryError", "PermissionError")),
}


@pytest.mark.parametrize("injected", [False, True], ids=["default_transport", "injected_transport"])
@pytest.mark.parametrize("name", sorted(CORRUPT_CONSENT))
def test_a_corrupt_consent_file_is_logged_and_nothing_is_sent(name, injected, home, monkeypatch, caplog):
    def refuse(*_args, **_kwargs):
        raise AssertionError("no post without readable consent")

    monkeypatch.setattr(kb_tls, "urlopen", refuse)
    write, error_types = CORRUPT_CONSENT[name]
    write(home)
    spy = SpyTransport() if injected else None
    app, headers = _app(home, telemetry_transport=spy)

    with caplog.at_level(logging.WARNING, logger="krellbot.telemetry"):
        status, body = _checkout(app, headers)

    assert status == 200
    assert body["status"] == "paid"
    assert checkout_app.read_entitlements(home) == [SKU]
    if spy is not None:
        assert spy.bodies == []
    # One warning per event: the event and the error's type, nothing else.
    messages = _telemetry_warnings(caplog)
    assert len(messages) == 2
    assert "checkout_start" in messages[0] and "checkout_success" in messages[1]
    for message in messages:
        assert any(error_type in message for error_type in error_types)
        assert SKU not in message


@pytest.mark.parametrize("name", sorted(CORRUPT_CONSENT))
def test_a_corrupt_consent_file_never_breaks_a_catalogue_view_or_pack_install(
    name,
    home,
    monkeypatch,
    caplog,
    catalogue_signing,  # noqa: F811 - fixture
):
    def refuse(*_args, **_kwargs):
        raise AssertionError("no post without readable consent")

    monkeypatch.setattr(kb_tls, "urlopen", refuse)
    write, error_types = CORRUPT_CONSENT[name]
    write(home)
    payload, sig = catalogue_signing(_sample_catalogue())
    app = _build_app(home)
    app.state.krellbot.catalogue_transport = _FakeCatalogueTransport({"payload": payload, "sig": sig})
    headers = _session_headers(app)

    with caplog.at_level(logging.WARNING, logger="krellbot.telemetry"):
        view_status, _h, view_body, _c = _get(app, "/api/v1/catalogue", headers)
        install_status, _h, install_body, _c = _post(app, "/api/v1/packs/install", {"pack_id": "free-dual-ma"}, headers)

    assert view_status == 200, view_body
    assert install_status == 200, install_body
    messages = _telemetry_warnings(caplog)
    assert len(messages) == 2
    assert "'view'" in messages[0] and "'install'" in messages[1]
    for message in messages:
        assert any(error_type in message for error_type in error_types)
        assert "free-dual-ma" not in message


@pytest.mark.parametrize("name", sorted(CORRUPT_CONSENT))
def test_the_shared_funnel_emitter_never_raises_into_an_arm(name, home, monkeypatch, caplog):
    # Both arm paths call the emitter directly, after the arm has succeeded.
    def refuse(*_args, **_kwargs):
        raise AssertionError("no post without readable consent")

    monkeypatch.setattr(kb_tls, "urlopen", refuse)
    write, error_types = CORRUPT_CONSENT[name]
    write(home)
    app = _build_app(home)

    with caplog.at_level(logging.WARNING, logger="krellbot.telemetry"):
        app_module._emit_funnel(app.state.krellbot, "arm", sku="free-dual-ma")

    messages = _telemetry_warnings(caplog)
    assert len(messages) == 1
    assert "'arm'" in messages[0]
    assert any(error_type in messages[0] for error_type in error_types)
    assert "free-dual-ma" not in messages[0]


CONSENT_OFF = {
    "missing": lambda home: None,
    "disabled": lambda home: kb_telemetry.set_enabled(home, False),
}


@pytest.mark.parametrize("injected", [False, True], ids=["default_transport", "injected_transport"])
@pytest.mark.parametrize("name", sorted(CONSENT_OFF))
def test_absent_or_disabled_consent_is_quiet(name, injected, home, monkeypatch, caplog):
    def refuse(*_args, **_kwargs):
        raise AssertionError("telemetry is off")

    monkeypatch.setattr(kb_tls, "urlopen", refuse)
    CONSENT_OFF[name](home)
    spy = SpyTransport() if injected else None
    app, headers = _app(home, telemetry_transport=spy)

    with caplog.at_level(logging.DEBUG, logger="krellbot.telemetry"):
        status, body = _checkout(app, headers)

    assert status == 200
    assert body["status"] == "paid"
    if spy is not None:
        assert spy.bodies == []
    assert _telemetry_warnings(caplog) == []
    assert kb_telemetry.resolve_funnel_transport(home, None) is None


# ------------------------------------------------------------ the default transport


def test_the_default_funnel_transport_has_a_short_timeout(home, monkeypatch):
    kb_telemetry.set_enabled(home, True)
    timeouts: list[float] = []

    def slow_host(req, timeout=None, **_kwargs):
        timeouts.append(timeout)
        raise TimeoutError("timed out")

    monkeypatch.setattr(kb_tls, "urlopen", slow_host)
    transport = kb_telemetry.resolve_funnel_transport(home, None)

    assert isinstance(transport, kb_telemetry.UrllibTransport)
    kb_telemetry.maybe_send_funnel(home, "checkout_start", sku=SKU, transport=transport)

    assert timeouts == [kb_telemetry.FUNNEL_TIMEOUT_S]
    assert 0 < kb_telemetry.FUNNEL_TIMEOUT_S <= 2


NETWORK_FAILURES = {
    "url_error": urllib.error.URLError("x"),
    "timeout": TimeoutError("x"),
    "reset": ConnectionResetError("x"),
    "remote_disconnected": http.client.RemoteDisconnected("x"),
    "value_error": ValueError("x"),
}


@pytest.mark.parametrize("name", sorted(NETWORK_FAILURES))
def test_checkout_through_the_default_transport_logs_a_network_failure(name, home, monkeypatch, caplog):
    kb_telemetry.set_enabled(home, True)
    install_id = json.loads((home / kb_telemetry.CONFIG_FILE).read_text(encoding="utf-8"))["install_id"]
    exc = NETWORK_FAILURES[name]
    timeouts: list[float] = []

    def failing_host(req, timeout=None, **_kwargs):
        timeouts.append(timeout)
        raise exc

    monkeypatch.setattr(kb_tls, "urlopen", failing_host)
    app, headers = _app(home)

    with caplog.at_level(logging.WARNING, logger="krellbot.telemetry"):
        status, body = _checkout(app, headers)

    assert status == 200
    assert body["status"] == "paid"
    assert checkout_app.read_entitlements(home) == [SKU]
    assert timeouts == [kb_telemetry.FUNNEL_TIMEOUT_S, kb_telemetry.FUNNEL_TIMEOUT_S]
    # Each event's failure is logged: the event and the error's type only.
    messages = _telemetry_warnings(caplog)
    assert len(messages) == 2
    assert "checkout_start" in messages[0] and "checkout_success" in messages[1]
    for message in messages:
        assert type(exc).__name__ in message
        assert SKU not in message
        assert install_id not in message


@pytest.mark.parametrize("name", sorted(NETWORK_FAILURES))
def test_the_fill_transport_stays_best_effort_on_network_failures(name, monkeypatch):
    exc = NETWORK_FAILURES[name]

    def failing(req, timeout=None, **_kwargs):
        raise exc

    monkeypatch.setattr(kb_tls, "urlopen", failing)

    assert kb_telemetry.UrllibTransport(timeout=1).post("https://example.invalid/t", b"{}", {}) is None


# ------------------------------------------------------------ default off


def test_default_off_posts_nothing_and_builds_no_transport(home, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("telemetry is off")

    monkeypatch.setattr(kb_tls, "urlopen", refuse)
    spy = SpyTransport()
    app, headers = _app(home, telemetry_transport=spy)

    status, body = _checkout(app, headers)

    assert status == 200
    assert body["status"] == "paid"
    assert spy.bodies == []
    assert kb_telemetry.is_enabled(home) is False
    assert kb_telemetry.resolve_funnel_transport(home, None) is None
