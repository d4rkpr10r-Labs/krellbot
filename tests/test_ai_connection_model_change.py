"""Changing a model keeps its credential and commits the probe to that model only."""

import json

import pytest

from krellbot.ai.connections import ConnectionRefused
from tests.fakes.fake_ai_transport import FakeAiTransport
from tests.test_ai_connections_api import MODELS, SECRET, Client, _store, oa_ping_call, oa_text_only


def route(conn):
    return f"/api/v1/ai/connections/{conn.id}"


@pytest.mark.parametrize("auth", ["api_key", "oauth"])
def test_change_probes_without_replacing_or_returning_the_credential(home, fresh_keyring, auth):
    store = _store(home)
    conn = store.add("openrouter", model="first", credential=SECRET, auth=auth)
    store.activate(conn.id)
    store.set_capability(conn.id, "tools")
    before = fresh_keyring._store.copy()
    transport = FakeAiTransport([oa_text_only()], [MODELS])
    status, raw = Client(home, transport).call("PATCH", route(conn), {"model": "new/model:free"})
    assert status == 200
    assert SECRET.encode() not in raw
    assert json.loads(raw)["probe"]["capability"] == "chat_only"
    assert transport.requests[0]["body"]["model"] == "new/model:free"
    assert transport.requests[0]["headers"]["authorization"] == f"Bearer {SECRET}"
    assert fresh_keyring._store == before
    active = store.active()
    assert active.id == conn.id
    assert active.model == "new/model:free" and active.capability == "chat_only"
    assert active.auth == auth


def test_change_requires_local_session_origin_and_csrf(home, fresh_keyring):
    conn = _store(home).add("openrouter", model="first", credential=SECRET)
    transport = FakeAiTransport([oa_ping_call()], [MODELS])
    client = Client(home, transport)
    for missing in ({"cookie": False}, {"csrf": False}, {"origin": "https://outside.example"}):
        status, _ = client.call("PATCH", route(conn), {"model": "second"}, **missing)
        assert status in (401, 403)
    assert not transport.requests
    assert _store(home).get(conn.id) == conn


def test_bad_model_and_unknown_connection_do_not_probe(home, fresh_keyring):
    conn = _store(home).add("openrouter", model="first", credential=SECRET)
    transport = FakeAiTransport([], [])
    client = Client(home, transport)
    for value in (None, 24, "", " ", "a\nb", "a" * 300):
        data = client.json("PATCH", route(conn), {"model": value}, expect=400)
        assert data["code"] == "ai_model_invalid"
    client.json("PATCH", route(conn), {"model": "ok", "credential": "new"}, expect=400)
    assert (
        client.json("PATCH", "/api/v1/ai/connections/bad", {"model": "ok"}, expect=404)["code"]
        == "ai_connection_not_found"
    )
    assert _store(home).get(conn.id) == conn and not transport.requests


def test_a_late_probe_cannot_overwrite_the_new_model(home, fresh_keyring):
    store = _store(home)
    conn = store.add("openrouter", model="first", credential=SECRET)
    client = Client(home, FakeAiTransport([oa_text_only()], [MODELS]))
    client.json("PATCH", route(conn), {"model": "second"})
    with pytest.raises(ConnectionRefused) as stale:
        store.set_capability(conn.id, "tools", expected_model=conn.model)
    assert stale.value.code == "ai_model_changed"
    assert store.get(conn.id).capability == "chat_only"
    assert store.active() is None
