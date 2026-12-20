"""Changing a connection's model: ``PATCH /api/v1/ai/connections/{id}``.

The route sets ``model`` on a stored connection and runs the same capability
probe the add and probe routes run. The model change itself never reads,
writes or deletes the keychain, and no answer carries the credential. The
probe that follows uses the credential as the probe route always does: a
ChatGPT sign-in within 300 seconds of expiry is renewed first (a refresh
grant to auth.openai.com rotates its keychain record; api.openai.com is the
probe's host), and a sign-in OpenAI reports ended is cleared and answered
409 ``ai_chatgpt_signin_required``. The new model is kept even when its
probe fails, as an added connection is kept when its first probe fails: the
connection is then ``failed`` and the caller can move on to the next model.
Until a probe of the new model answers, the connection is ``unprobed``.

Fakes only: ``FakeKeyring`` (through the tests-only opt-in), scripted AI
transports and an isolated home. No socket is opened.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Iterator

import keyring
import keyring.errors
import pytest

from krellbot.ai.connections import ConnectionRefused
from krellbot.ai.http import TransportError
from tests.fakes.fake_ai_transport import FakeAiTransport
from tests.test_ai_chatgpt_signin import (
    ACCESS_2,
    CLIENT,
    MODELS_URL,
    NOW,
    REFRESH,
    REFRESH_2,
    RESOURCE,
    RESPONSES_URL,
    SUBJECT,
    TOKEN_URL,
    Env,
    keychain_entries,
    keychain_record,
    refresh_reply,
    text_stream,
)
from tests.test_ai_chatgpt_signin import SECRETS as CHATGPT_SECRETS
from tests.test_ai_chatgpt_signin import Client as ChatgptClient
from tests.test_ai_connections_api import (
    MODELS,
    PUBLIC_FIELDS,
    SECRET,
    Client,
    _connections_file,
    _store,
    oa_ping_call,
    oa_text_only,
)
from tests.test_ns06_api import TEST_PORT, asgi_call

LOOPBACK_HOST = f"127.0.0.1:{TEST_PORT}"
LOOPBACK_ORIGIN = f"http://127.0.0.1:{TEST_PORT}"
UNKNOWN_ID = "0123456789abcdef"


def _path(conn_id: str) -> str:
    return f"/api/v1/ai/connections/{conn_id}"


class PingAlways:
    """A thread-safe transport: every chat request answers with a ping tool call, every list with MODELS.

    ``before_answer`` runs inside the probe, after the model change and before
    the provider answers, to stand in for a request that lands meanwhile.
    """

    def __init__(self, before_answer: Callable[[], None] | None = None) -> None:
        self._lock = threading.Lock()
        self._before_answer = before_answer
        self.requests: list[dict] = []
        self.get_requests: list[dict] = []

    def post_stream(self, url: str, body: dict, headers: dict[str, str], timeout: float) -> Iterator[bytes]:
        with self._lock:
            self.requests.append({"url": url, "body": body, "headers": dict(headers)})
        if self._before_answer is not None:
            self._before_answer()
        return iter([line.encode("utf-8") for line in oa_ping_call()])

    def get_json(self, url: str, headers: dict[str, str], timeout: float) -> dict:
        with self._lock:
            self.get_requests.append({"url": url, "headers": dict(headers)})
        return MODELS


# ---- the model changes and the new model is probed ------------------------------------------------


def test_changing_the_model_stores_it_and_probes_the_new_model(home, fresh_keyring):
    conn = _store(home).add("openrouter", model="vendor/first:free", credential=SECRET)
    transport = FakeAiTransport([oa_ping_call()], [MODELS])
    client = Client(home, transport)

    status, raw = client.call("PATCH", _path(conn.id), {"model": "vendor/next:free"})
    assert status == 200, raw
    assert client.last_headers.get("cache-control") == "no-store"
    body = json.loads(raw)
    assert set(body) == {"schema_version", "ok", "effect", "connection", "probe"}
    assert (body["schema_version"], body["ok"], body["effect"]) == ("1", True, "changed")
    assert set(body["connection"]) == PUBLIC_FIELDS
    assert body["connection"]["id"] == conn.id
    assert body["connection"]["model"] == "vendor/next:free"
    assert body["connection"]["capability"] == "tools"
    assert body["probe"] == {
        "capability": "tools",
        "models": ["model-a", "model-b"],
        "message": body["probe"]["message"],
        "error": None,
    }

    # The probe asked the provider about the new model, with the stored key, and nothing else went out.
    [request] = transport.requests
    assert request["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert request["body"]["model"] == "vendor/next:free"
    assert request["headers"]["authorization"] == f"Bearer {SECRET}"
    assert [r["url"] for r in transport.get_requests] == ["https://openrouter.ai/api/v1/models"]

    stored = _store(home).get(conn.id)
    assert (stored.model, stored.capability) == ("vendor/next:free", "tools")
    unchanged = {f: getattr(conn, f) for f in ("preset", "label", "format", "base_url", "auth", "created_at")}
    assert {f: getattr(stored, f) for f in unchanged} == unchanged
    listed = client.json("GET", "/api/v1/ai/connections")
    assert [(c["id"], c["model"]) for c in listed["connections"]] == [(conn.id, "vendor/next:free")]


def test_the_model_id_is_trimmed_like_an_added_connections_and_may_be_256_characters(home, fresh_keyring):
    conn = _store(home).add("openai", model="gpt-x", credential=SECRET)
    client = Client(home, FakeAiTransport([oa_text_only(), oa_text_only()], [MODELS, MODELS]))

    trimmed = client.json("PATCH", _path(conn.id), {"model": "  gpt-y \t"})
    assert trimmed["connection"]["model"] == "gpt-y"
    assert trimmed["connection"]["capability"] == "chat_only"

    longest = "m" * 256
    assert client.json("PATCH", _path(conn.id), {"model": longest})["connection"]["model"] == longest
    assert _store(home).get(conn.id).model == longest


# ---- the model change itself leaves the key or sign-in alone ---------------------------------------


@pytest.mark.parametrize("auth", ["api_key", "oauth"])
def test_a_model_change_leaves_the_stored_key_byte_identical_and_never_returns_it(
    home, fresh_keyring, monkeypatch, caplog, capfd, auth
):
    # "oauth" is an OpenRouter sign-in: the key it received is stored the same way.
    conn = _store(home).add("openrouter", model="vendor/first:free", credential=SECRET, auth=auth)
    other = _store(home).add("anthropic", model="claude-x", credential=SECRET + "-other")
    before = dict(fresh_keyring._store)
    file_before = _connections_file(home).read_bytes()
    assert SECRET.encode() not in file_before
    transport = PingAlways()
    client = Client(home, transport)

    writes: list[tuple] = []
    for name in ("set_password", "delete_password"):
        original = getattr(fresh_keyring, name)

        def recording(*args, _original=original, _name=name):
            writes.append((_name, args[:2]))
            return _original(*args)

        monkeypatch.setattr(fresh_keyring, name, recording)

    caplog.set_level(logging.DEBUG)
    status, raw = client.call("PATCH", _path(conn.id), {"model": "vendor/next:free"})
    assert status == 200, raw
    assert json.loads(raw)["connection"]["auth"] == auth

    assert writes == []
    assert fresh_keyring._store == before
    assert SECRET.encode() not in raw
    assert SECRET not in caplog.text
    captured = capfd.readouterr()
    assert SECRET not in captured.out and SECRET not in captured.err
    file_after = _connections_file(home).read_bytes()
    assert SECRET.encode() not in file_after
    assert json.loads(file_after)["connections"] == [
        {**json.loads(file_before)["connections"][0], "model": "vendor/next:free", "capability": "tools"},
        json.loads(file_before)["connections"][1],
    ]
    # Only this connection's own provider was asked, and only by the probe.
    urls = [r["url"] for r in transport.requests + transport.get_requests]
    assert urls and all(u.startswith(conn.base_url + "/") for u in urls), urls
    assert _store(home).get(other.id) == other


def test_the_model_change_itself_never_reaches_the_keychain(home, fresh_keyring, monkeypatch):
    store = _store(home)
    conn = store.add("openrouter", model="vendor/first:free", credential=SECRET)
    store.set_capability(conn.id, "tools")
    touched: list[str] = []

    class NoTouchKeychain:
        def get_password(self, *args):
            touched.append("get")
            raise keyring.errors.KeyringError("must not be called")

        def set_password(self, *args):
            touched.append("set")
            raise keyring.errors.KeyringError("must not be called")

        def delete_password(self, *args):
            touched.append("delete")
            raise keyring.errors.KeyringError("must not be called")

    monkeypatch.setattr(keyring, "get_keyring", lambda: NoTouchKeychain())
    updated = store.set_model(conn.id, "vendor/next:free")
    assert touched == []
    assert (updated.model, updated.capability) == ("vendor/next:free", "unprobed")
    assert store.get(conn.id) == updated


def test_a_chatgpt_sign_in_keeps_its_token_record_when_its_model_changes(home, fresh_keyring):
    env = Env(home)
    client = ChatgptClient(env)
    conn_id = client.sign_in()
    before = keychain_entries(fresh_keyring, conn_id)
    assert before
    forms_before = list(env.openai.form_requests)

    env.openai.stream_replies.append(text_stream())
    status, raw = client.call("PATCH", _path(conn_id), {"model": "gpt-plan-b"})
    assert status == 200, raw
    body = json.loads(raw)
    assert body["connection"]["model"] == "gpt-plan-b"
    assert body["connection"]["capability"] == "chat_only"
    assert env.openai.requests[-1]["body"]["model"] == "gpt-plan-b"

    assert keychain_entries(fresh_keyring, conn_id) == before
    assert env.openai.form_requests == forms_before  # no refresh, no revocation
    for secret in CHATGPT_SECRETS:
        assert secret.encode() not in raw


# ---- the probe that follows: a ChatGPT sign-in near expiry, or ended ------------------------------


def test_the_probe_after_a_model_change_renews_a_chatgpt_sign_in_near_expiry(home, fresh_keyring):
    env = Env(home)
    client = ChatgptClient(env)
    conn_id = client.sign_in()
    forms_before = len(env.openai.form_requests)
    gets_before = len(env.openai.get_requests)

    env.clock.now = NOW + 3600 - 60  # the access token expires in 60 seconds
    env.openai.token_replies.append(refresh_reply())
    env.openai.stream_replies.append(text_stream())
    status, raw = client.call("PATCH", _path(conn_id), {"model": "gpt-plan-b"})
    assert status == 200, raw
    body = json.loads(raw)
    assert (body["connection"]["model"], body["connection"]["capability"]) == ("gpt-plan-b", "chat_only")
    assert body["connection"]["chatgpt"]["signed_in"] is True

    # First a single refresh grant to auth.openai.com, with the saved client id; its token set replaced the record.
    [refresh] = env.openai.form_requests[forms_before:]
    assert refresh["url"] == TOKEN_URL
    assert refresh["fields"] == {
        "grant_type": "refresh_token",
        "client_id": CLIENT,
        "refresh_token": REFRESH,
        "resource": RESOURCE,
    }
    record = keychain_record(fresh_keyring, conn_id)
    assert (record["access_token"], record["refresh_token"]) == (ACCESS_2, REFRESH_2)
    # Then the probe asked api.openai.com about the new model, with the renewed token.
    [turn] = env.openai.requests
    assert (turn["url"], turn["body"]["model"]) == (RESPONSES_URL, "gpt-plan-b")
    assert turn["headers"]["authorization"] == f"Bearer {ACCESS_2}"
    listing = env.openai.get_requests[gets_before:]
    assert [(r["url"], r["headers"]["authorization"]) for r in listing] == [(MODELS_URL, f"Bearer {ACCESS_2}")]
    for secret in CHATGPT_SECRETS:
        assert secret.encode() not in raw


def test_a_model_change_on_an_ended_chatgpt_sign_in_keeps_the_new_model_unprobed_and_asks_for_sign_in(
    home, fresh_keyring
):
    env = Env(home)
    client = ChatgptClient(env)
    conn_id = client.sign_in()
    forms_before = len(env.openai.form_requests)
    gets_before = len(env.openai.get_requests)

    env.clock.now = NOW + 3600  # the access token has expired, and OpenAI refuses the refresh token
    env.openai.token_replies.append(TransportError(400, json.dumps({"error": "invalid_grant"})))
    status, raw = client.call("PATCH", _path(conn_id), {"model": "gpt-plan-b"})
    assert status == 409, raw
    assert json.loads(raw)["code"] == "ai_chatgpt_signin_required"

    # The refresh grant was the only request: the probe never ran.
    assert [r["url"] for r in env.openai.form_requests[forms_before:]] == [TOKEN_URL]
    assert env.openai.requests == [] and env.openai.get_requests[gets_before:] == []
    # The tokens are cleared; the record keeps the saved client and account for the next sign-in.
    record = keychain_record(fresh_keyring, conn_id)
    assert (record["access_token"], record["refresh_token"]) == (None, None)
    assert (record["client_id"], record["subject"]) == (CLIENT, SUBJECT)
    # The new model is kept, untested, on a connection that now reads as signed out.
    [view] = client.json("GET", "/api/v1/ai/connections")["connections"]
    assert (view["id"], view["model"], view["capability"]) == (conn_id, "gpt-plan-b", "unprobed")
    assert view["chatgpt"]["signed_in"] is False
    for secret in CHATGPT_SECRETS:
        assert secret.encode() not in raw


# ---- refusals ----------------------------------------------------------------------------------


def test_an_unknown_connection_is_ai_connection_not_found(home, fresh_keyring):
    transport = FakeAiTransport()
    client = Client(home, transport)
    for conn_id in (UNKNOWN_ID, "not-an-id", "0123456789ABCDEF", "0123456789abcdef0", "..%2F..%2Fetc", "x" * 16):
        status, raw = client.call("PATCH", _path(conn_id), {"model": "m"})
        assert status == 404, (conn_id, raw)
        body = json.loads(raw)
        assert body == {
            "schema_version": "1",
            "ok": False,
            "effect": "refused",
            "code": "ai_connection_not_found",
            "detail": body["detail"],
        }
    assert transport.calls == 0 and transport.get_requests == []
    assert not _connections_file(home).exists()
    assert fresh_keyring._store == {}
    with pytest.raises(ConnectionRefused) as refused:
        _store(home).set_model(UNKNOWN_ID, "m")
    assert refused.value.code == "ai_connection_not_found"


@pytest.mark.parametrize(
    "model",
    [
        "",
        "   ",
        "\t\n",
        "gpt\nx",
        "gpt\x00x",
        "gpt\x1bx",
        "gpt\u2028x",
        "m" * 257,
        None,
        42,
        True,
        ["vendor/next:free"],
        {"id": "vendor/next:free"},
    ],
    ids=[
        "empty",
        "spaces",
        "whitespace",
        "newline",
        "nul",
        "escape",
        "line-separator",
        "overlong",
        "null",
        "number",
        "bool",
        "list",
        "object",
    ],
)
def test_an_invalid_model_id_is_ai_model_invalid_and_changes_nothing(home, fresh_keyring, model):
    conn = _store(home).add("openrouter", model="vendor/first:free", credential=SECRET)
    _store(home).set_capability(conn.id, "tools")
    file_before = _connections_file(home).read_bytes()
    keychain_before = dict(fresh_keyring._store)
    transport = FakeAiTransport()
    client = Client(home, transport)

    status, raw = client.call("PATCH", _path(conn.id), {"model": model})
    assert status == 400, raw
    body = json.loads(raw)
    assert (body["ok"], body["effect"], body["code"]) == (False, "refused", "ai_model_invalid")
    assert body["schema_version"] == "1"
    assert client.last_headers.get("cache-control") == "no-store"
    assert _connections_file(home).read_bytes() == file_before
    assert fresh_keyring._store == keychain_before
    assert transport.calls == 0 and transport.get_requests == []


def test_a_body_that_is_not_just_a_model_is_refused_and_never_echoed(home, fresh_keyring):
    conn = _store(home).add("openrouter", model="vendor/first:free", credential=SECRET)
    file_before = _connections_file(home).read_bytes()
    keychain_before = dict(fresh_keyring._store)
    transport = FakeAiTransport()
    client = Client(home, transport)
    smuggled = "sk-or-SMUGGLED-key-0001"

    for payload in (
        ["vendor/next:free"],
        "vendor/next:free",
        {},
        {"models": "vendor/next:free"},
        {"model": "vendor/next:free", "credential": smuggled},
        {"model": "vendor/next:free", "base_url": "https://attacker.example/v1"},
        {"model": "vendor/next:free", "label": "Renamed"},
    ):
        status, raw = client.call("PATCH", _path(conn.id), payload)
        assert status == 400, (payload, raw)
        assert json.loads(raw)["code"] == "ai_body_invalid", payload
        assert smuggled.encode() not in raw
    for raw_body in (b"", b"{not json", b"\xff\xfe"):
        headers = [
            ("Host", LOOPBACK_HOST),
            ("Origin", LOOPBACK_ORIGIN),
            ("Cookie", f"krellbot_session={client.session}"),
            ("X-Krellbot-CSRF", client.csrf),
            ("Content-Type", "application/json"),
        ]
        status, _h, raw, _c = asgi_call(client.app, method="PATCH", path=_path(conn.id), body=raw_body, headers=headers)
        assert status == 400, (raw_body, raw)
        assert json.loads(raw)["code"] == "ai_body_invalid"

    assert _connections_file(home).read_bytes() == file_before
    assert fresh_keyring._store == keychain_before
    assert transport.calls == 0 and transport.get_requests == []


# ---- a failed probe -------------------------------------------------------------------------------


def test_a_failed_probe_keeps_the_new_model_marked_failed_so_the_next_model_can_be_tried(home, fresh_keyring):
    conn = _store(home).add("openrouter", model="vendor/first:free", credential=SECRET)
    _store(home).set_capability(conn.id, "tools")
    client = Client(home, FakeAiTransport([TransportError(None, "down"), oa_ping_call()], [MODELS, MODELS]))

    failed = client.json("PATCH", _path(conn.id), {"model": "vendor/second:free"})
    assert failed["ok"] is True and failed["effect"] == "changed"
    assert failed["connection"]["model"] == "vendor/second:free"
    assert failed["connection"]["capability"] == "failed"
    assert failed["probe"]["capability"] == "failed"
    assert failed["probe"]["error"] == "provider_unavailable"
    assert failed["probe"]["message"]
    stored = _store(home).get(conn.id)
    assert (stored.model, stored.capability) == ("vendor/second:free", "failed")

    # The wizard's fallback: the next model, on the same connection and key.
    passed = client.json("PATCH", _path(conn.id), {"model": "vendor/third:free"})
    assert (passed["connection"]["model"], passed["connection"]["capability"]) == ("vendor/third:free", "tools")
    assert fresh_keyring._store == {(f"krellbot-ai:{conn.id}", "credential"): SECRET}


def test_a_probe_that_cannot_run_keeps_the_new_model_unprobed(home, fresh_keyring):
    conn = _store(home).add("openrouter", model="vendor/first:free", credential=SECRET)
    _store(home).set_capability(conn.id, "tools")
    fresh_keyring._store.clear()  # the key went missing from the keychain
    transport = FakeAiTransport()
    client = Client(home, transport)

    status, raw = client.call("PATCH", _path(conn.id), {"model": "vendor/second:free"})
    assert status == 400, raw
    assert json.loads(raw)["code"] == "ai_credential_missing"
    stored = _store(home).get(conn.id)
    # The old model's "tools" no longer describes this connection: Krell will not use it until a probe passes.
    assert (stored.model, stored.capability) == ("vendor/second:free", "unprobed")
    assert transport.calls == 0
    assert fresh_keyring._store == {}


def test_a_model_change_keeps_which_connection_is_active(home, fresh_keyring):
    store = _store(home)
    active = store.add("openrouter", model="vendor/first:free", credential=SECRET)
    inactive = store.add("mistral", model="m-small", credential=SECRET + "-2")
    store.activate(active.id)
    client = Client(home, FakeAiTransport([oa_ping_call(), TransportError(401, "no")], [MODELS, MODELS]))

    changed = client.json("PATCH", _path(active.id), {"model": "vendor/next:free"})
    assert changed["connection"]["active"] is True
    failed = client.json("PATCH", _path(inactive.id), {"model": "m-large"})
    assert failed["connection"]["active"] is False
    assert failed["connection"]["capability"] == "failed"

    listed = client.json("GET", "/api/v1/ai/connections")
    assert listed["active"] == active.id
    assert {c["id"]: c["active"] for c in listed["connections"]} == {active.id: True, inactive.id: False}
    assert store.active().id == active.id


# ---- gates ---------------------------------------------------------------------------------------


def _gated_call(client: Client, method: str, path: str, payload: object, **override: str | None) -> tuple[int, bytes]:
    fields = {
        "host": LOOPBACK_HOST,
        "origin": LOOPBACK_ORIGIN,
        "cookie": client.session,
        "csrf": client.csrf,
        **override,
    }
    headers = [("Host", fields["host"])] if fields["host"] is not None else []
    if fields["origin"] is not None:
        headers.append(("Origin", fields["origin"]))
    if fields["cookie"] is not None:
        headers.append(("Cookie", f"krellbot_session={fields['cookie']}"))
    if fields["csrf"] is not None:
        headers.append(("X-Krellbot-CSRF", fields["csrf"]))
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers += [("Content-Type", "application/json"), ("Content-Length", str(len(body)))]
    status, _h, raw, _c = asgi_call(client.app, method=method, path=path, body=body, headers=headers)
    return status, raw


GATE_CASES = {
    "no session": {"cookie": None},
    "invented session": {"cookie": "f" * 43},
    "no csrf": {"csrf": None},
    "wrong csrf": {"csrf": "not-the-csrf-token"},
    "foreign origin": {"origin": "https://evil.example"},
    "no origin": {"origin": None},
    "foreign host": {"host": "evil.example"},
    "loopback host on another port": {"host": "127.0.0.1:9999"},
    "no host": {"host": None},
}


@pytest.mark.parametrize("case", list(GATE_CASES))
def test_the_model_change_is_refused_exactly_like_its_sibling_routes(home, fresh_keyring, case):
    conn = _store(home).add("openrouter", model="vendor/first:free", credential=SECRET)
    _store(home).set_capability(conn.id, "tools")
    file_before = _connections_file(home).read_bytes()
    keychain_before = dict(fresh_keyring._store)
    transport = FakeAiTransport([oa_ping_call()] * 3, [MODELS] * 3)
    client = Client(home, transport)
    override = GATE_CASES[case]

    patched = _gated_call(client, "PATCH", _path(conn.id), {"model": "vendor/next:free"}, **override)
    assert patched[0] == 403, (case, patched)
    for method, path in (("DELETE", _path(conn.id)), ("POST", _path(conn.id) + "/probe")):
        assert _gated_call(client, method, path, None, **override) == patched, (case, method, path)

    assert _connections_file(home).read_bytes() == file_before
    assert fresh_keyring._store == keychain_before
    assert transport.calls == 0 and transport.get_requests == []


def _raw_patch(client: Client, path: str, body: bytes, **override: str | None) -> tuple[int, bytes]:
    """A PATCH whose body is these exact bytes, with the headers ``_gated_call`` sends for ``override``."""

    fields = {"host": LOOPBACK_HOST, "origin": LOOPBACK_ORIGIN, "cookie": client.session, "csrf": client.csrf}
    fields.update(override)
    named = {
        "Host": fields["host"],
        "Origin": fields["origin"],
        "Cookie": None if fields["cookie"] is None else f"krellbot_session={fields['cookie']}",
        "X-Krellbot-CSRF": fields["csrf"],
    }
    headers = [(name, value) for name, value in named.items() if value is not None]
    headers += [("Content-Type", "application/json"), ("Content-Length", str(len(body)))]
    status, _h, raw, _c = asgi_call(client.app, method="PATCH", path=path, body=body, headers=headers)
    return status, raw


SMUGGLED = "sk-or-SMUGGLED-key-0002"
# Each is refused by the route itself once the gate has passed; a route that read one first would answer 400.
REFUSED_BODIES = {
    "not json": b"{not json",
    "not utf-8": b"\xff\xfe",
    "empty": b"",
    "a list": b'["vendor/next:free"]',
    "an invalid model": json.dumps({"model": "gpt\nx"}).encode(),
    "a smuggled key": json.dumps({"model": "vendor/next:free", "credential": SMUGGLED}).encode(),
    "a smuggled endpoint": json.dumps(
        {"model": "vendor/next:free", "base_url": "https://attacker.example/v1"}
    ).encode(),
}


@pytest.mark.parametrize("case", list(GATE_CASES))
def test_the_gate_answers_before_the_body_or_the_connection_id_is_read(home, fresh_keyring, case):
    conn = _store(home).add("openrouter", model="vendor/first:free", credential=SECRET)
    _store(home).set_capability(conn.id, "tools")
    file_before = _connections_file(home).read_bytes()
    keychain_before = dict(fresh_keyring._store)
    transport = FakeAiTransport()
    client = Client(home, transport)
    override = GATE_CASES[case]
    good = json.dumps({"model": "vendor/next:free"}).encode()

    refused = _raw_patch(client, _path(conn.id), good, **override)
    assert refused[0] == 403, (case, refused)
    for name, body in REFUSED_BODIES.items():
        assert _raw_patch(client, _path(conn.id), body, **override) == refused, (case, name)
    for conn_id in ("not-an-id", UNKNOWN_ID):
        assert _raw_patch(client, _path(conn_id), good, **override) == refused, (case, conn_id)

    # With the gate passed, the same requests get the route's own refusals, so reading them first would show.
    for name, body in REFUSED_BODIES.items():
        status, raw = _raw_patch(client, _path(conn.id), body)
        assert status == 400 and json.loads(raw)["code"] in {"ai_body_invalid", "ai_model_invalid"}, (name, raw)
        assert SMUGGLED.encode() not in raw
    for conn_id in ("not-an-id", UNKNOWN_ID):
        status, raw = _raw_patch(client, _path(conn_id), good)
        assert status == 404 and json.loads(raw)["code"] == "ai_connection_not_found", (conn_id, raw)

    assert _connections_file(home).read_bytes() == file_before
    assert fresh_keyring._store == keychain_before
    assert transport.calls == 0 and transport.get_requests == []


# ---- concurrency ---------------------------------------------------------------------------------


def test_concurrent_model_changes_and_a_removal_never_corrupt_the_connections_file(home, fresh_keyring):
    # Each thread does to the file what one request does: its own store, in a worker thread. A PATCH
    # sets the model, then records its probe's result; a DELETE removes the connection and its key.
    setup = _store(home)
    doomed = setup.add("openrouter", model="vendor/a0:free", credential=SECRET)
    kept = setup.add("openai", model="gpt-0", credential=SECRET + "-kept")
    setup.activate(kept.id)

    kept_models = [f"gpt-{i}" for i in range(1, 9)]
    doomed_models = [f"vendor/a{i}:free" for i in range(1, 9)]
    jobs = [(kept.id, m) for m in kept_models] + [(doomed.id, m) for m in doomed_models] + [(doomed.id, None)]
    barrier = threading.Barrier(len(jobs))
    outcomes: dict[tuple[str, str | None], str] = {}

    def run(conn_id: str, model: str | None) -> None:
        store = _store(home)
        barrier.wait()
        try:
            if model is None:
                store.remove(conn_id)
                outcomes[(conn_id, model)] = "removed"
            else:
                changed = store.set_model(conn_id, model)
                store.set_capability(conn_id, "tools", probed_model=changed.model)
                outcomes[(conn_id, model)] = changed.model
        except ConnectionRefused as exc:
            outcomes[(conn_id, model)] = exc.code

    threads = [threading.Thread(target=run, args=job) for job in jobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not any(thread.is_alive() for thread in threads)

    assert outcomes[(doomed.id, None)] == "removed"
    assert [outcomes[(kept.id, m)] for m in kept_models] == kept_models
    # Before the removal a change succeeds; after it, it is not found and never brings the connection back.
    assert all(outcomes[(doomed.id, m)] in {m, "ai_connection_not_found"} for m in doomed_models), outcomes

    record = json.loads(_connections_file(home).read_text())
    assert record["active"] == kept.id
    assert [c["id"] for c in record["connections"]] == [kept.id]
    assert record["connections"][0]["model"] in kept_models
    # The last change is followed by a recorded result, so the connection does not end unprobed. Every result
    # here is "tools", so this cannot tell a stale result from the last change's own; that a stale result is
    # not recorded is pinned by test_a_probe_result_is_not_recorded_on_a_model_that_changed_while_it_ran.
    assert record["connections"][0]["capability"] == "tools"
    assert sorted(p.name for p in (home / "ai").iterdir()) == ["connections.json"]
    assert fresh_keyring._store == {(f"krellbot-ai:{kept.id}", "credential"): SECRET + "-kept"}
    assert [c.id for c in _store(home).list()] == [kept.id]


def test_a_connection_removed_while_its_new_model_is_probed_stays_removed(home, fresh_keyring):
    conn = _store(home).add("openrouter", model="vendor/first:free", credential=SECRET)
    client = Client(home, PingAlways(before_answer=lambda: _store(home).remove(conn.id)))

    status, raw = client.call("PATCH", _path(conn.id), {"model": "vendor/next:free"})
    assert status == 404, raw
    assert json.loads(raw)["code"] == "ai_connection_not_found"
    assert _store(home).list() == []
    assert json.loads(_connections_file(home).read_text())["connections"] == []
    assert fresh_keyring._store == {}

    # A model change that arrives after the removal is not found either, and writes nothing.
    file_after = _connections_file(home).read_bytes()
    status, raw = client.call("PATCH", _path(conn.id), {"model": "vendor/later:free"})
    assert status == 404 and json.loads(raw)["code"] == "ai_connection_not_found"
    assert _connections_file(home).read_bytes() == file_after


def test_a_probe_result_is_not_recorded_on_a_model_that_changed_while_it_ran(home, fresh_keyring):
    conn = _store(home).add("openrouter", model="vendor/first:free", credential=SECRET)
    transport = PingAlways(before_answer=lambda: _store(home).set_model(conn.id, "vendor/newer:free"))
    client = Client(home, transport)

    body = client.json("PATCH", _path(conn.id), {"model": "vendor/next:free"})
    assert transport.requests[0]["body"]["model"] == "vendor/next:free"
    assert body["probe"]["capability"] == "tools"
    # The "tools" answer was for vendor/next:free; the connection now uses vendor/newer:free, still untested.
    assert (body["connection"]["model"], body["connection"]["capability"]) == ("vendor/newer:free", "unprobed")
    stored = _store(home).get(conn.id)
    assert (stored.model, stored.capability) == ("vendor/newer:free", "unprobed")
