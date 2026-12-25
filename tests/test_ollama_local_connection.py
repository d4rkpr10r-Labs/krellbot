"""Ollama next to Krellbot: a keyless preset, detection on the loopback address, and the guide's picks.

Fakes only: ``FakeAiTransport`` or a URL-keyed fake ``HttpTransport``, the fake
keyring and an isolated home. Where a real reader runs (the route's
``OllamaReader``, or ``UrllibTransport``), a test handler answers in place of the
network (``krellbot.ai.http._TEST_HANDLERS``), so no socket is opened and no
Ollama is needed.

The fakes follow Ollama's API reference, read on 2026-12-20:
``GET /api/version`` answers ``{"version": "0.12.6"}``
(https://docs.ollama.com/api-reference/get-version); ``GET /api/tags`` answers
``{"models": [{"name", "model", "modified_at", "size", "digest", "details"}]}``
with the size on disk in bytes, and a model "available in Ollama Cloud" also
carries ``remote_model`` and ``remote_host`` (https://docs.ollama.com/api/tags);
``GET /api/ps`` lists loaded models, each with its ``context_length``
(https://docs.ollama.com/api/ps). The OpenAI-compatible list at ``GET /v1/models``
answers ``{"object": "list", "data": [{"id", ...}]}``
(https://docs.ollama.com/api/openai-models). Ollama announced streamed tool
calls on 2025-05-28 (https://ollama.com/blog/streaming-tool); the post names no
release, so the 0.8.0 threshold is the milestone's.
"""

from __future__ import annotations

import copy
import ctypes
import dataclasses
import email.message
import io
import json
import re
import urllib.request
import urllib.response
from importlib import resources

import keyring
import pytest

from krellbot.ai import brain_guide, local_ollama
from krellbot.ai import http as ai_http
from krellbot.ai.brain_guide import GuideError, load_guide, tier_for
from krellbot.ai.connections import REFUSAL_MESSAGES, ConnectionRefused, ConnectionStore
from krellbot.ai.http import TransportError, UrllibTransport
from krellbot.ai.local_ollama import OllamaReader, detect_ollama, recommended_tag, total_memory_bytes
from krellbot.ai.models import ModelInfo, filter_chat_models, list_for_connection
from krellbot.ai.probe import probe
from krellbot.ai.providers import PRESETS
from tests.fakes.fake_ai_transport import FakeAiTransport
from tests.test_ai_connections_api import Client, oa_ping_call
from tests.test_ns06_api import TEST_PORT, asgi_call

SECRET = "sk-test-SECRET-ollama-0042"
ROUTE = "/api/v1/ai/local/ollama"
OLLAMA = "http://127.0.0.1:11434"
VERSION_URL = OLLAMA + "/api/version"
TAGS_URL = OLLAMA + "/api/tags"
PS_URL = OLLAMA + "/api/ps"
RAW = json.loads(resources.files("krellbot.ai").joinpath("brain_guide.json").read_text(encoding="utf-8"))
GB = 10**9
GIB = 2**30
SMALL, LARGE = "qwen3.5:4b", "qwen3.5:9b"
MARKER = "OLLAMA-BODY-MUST-NOT-ECHO"


# ---- Ollama-shaped answers --------------------------------------------------------------------------


def tags(*models: tuple[str, object]) -> dict:
    return {
        "models": [
            {
                "name": name,
                "model": name,
                "modified_at": "2026-12-01T10:00:00Z",
                "size": size,
                "digest": "0" * 64,
                "details": {"format": "gguf", "family": "qwen35", "parameter_size": "4B"},
            }
            for name, size in models
        ]
    }


def ps(*contexts: object) -> dict:
    return {
        "models": [
            {"name": f"m{i}:latest", "model": f"m{i}:latest", "size": 1, "size_vram": 1, "context_length": c}
            for i, c in enumerate(contexts)
        ]
    }


def loaded(*models: tuple[str | None, object]) -> dict:
    """``/api/ps`` with the given (name, context_length) pairs; a ``None`` name leaves both name fields out."""

    entries = []
    for name, context in models:
        entry: dict[str, object] = {} if name is None else {"name": name, "model": name}
        entries.append({**entry, "size": 1, "size_vram": 1, "context_length": context})
    return {"models": entries}


class OllamaFake:
    """An ``HttpTransport`` that answers by URL and records every request. It never streams."""

    def __init__(self, answers: dict[str, object]) -> None:
        self.answers = answers
        self.get_requests: list[dict] = []
        self.requests: list[dict] = []

    def get_json(self, url: str, headers: dict[str, str], timeout: float) -> dict:
        self.get_requests.append({"url": url, "headers": dict(headers), "timeout": timeout})
        if url not in self.answers:
            raise TransportError(None, "ConnectionRefusedError")
        answer = self.answers[url]
        if isinstance(answer, Exception):
            raise answer
        return answer  # type: ignore[return-value]

    def post_stream(self, url, body, headers, timeout):  # pragma: no cover — detection never streams
        self.requests.append({"url": url})
        raise AssertionError("detection must not stream")


def running(version: object = "0.12.3", installed: dict | None = None, loaded: object = None) -> OllamaFake:
    answers: dict[str, object] = {VERSION_URL: {"version": version}}
    answers[TAGS_URL] = installed if installed is not None else tags((SMALL, 3_400_000_000))
    if loaded is not None:
        answers[PS_URL] = loaded
    return OllamaFake(answers)


def _store(home) -> ConnectionStore:
    return ConnectionStore(home, allow_injected_fake_backend=True)


def _memory(monkeypatch, value: int | None) -> None:
    monkeypatch.setattr(local_ollama, "total_memory_bytes", lambda: value)


# ---- the keyless preset -----------------------------------------------------------------------------


def test_the_ollama_preset_is_keyless_loopback_and_openai_compatible():
    preset = PRESETS["ollama"]
    assert (preset.label, preset.base_url) == ("Ollama (local)", "http://127.0.0.1:11434/v1")
    assert (preset.format, preset.signin, preset.lists_models) == ("openai_compatible", "none", True)
    assert preset.keyless is True
    assert preset.custom is False
    assert preset.token_limit_field == "max_tokens"
    assert [p.id for p in PRESETS.values() if p.keyless] == ["ollama"]


def test_an_ollama_connection_is_stored_without_a_key_and_with_no_keychain_entry(home, fresh_keyring):
    models = {"object": "list", "data": [{"id": SMALL, "object": "model", "owned_by": "library"}]}
    transport = FakeAiTransport([oa_ping_call()], [models])
    client = Client(home, transport)

    added = client.json("POST", "/api/v1/ai/connections", {"preset": "ollama", "model": SMALL})
    conn = added["connection"]
    assert (conn["preset"], conn["label"], conn["auth"]) == ("ollama", "Ollama (local)", "none")
    assert conn["base_url"] == "http://127.0.0.1:11434/v1"
    assert conn["capability"] == "tools"
    assert added["probe"]["models"] == [SMALL]
    assert fresh_keyring._store == {}

    assert transport.get_requests[0]["url"] == "http://127.0.0.1:11434/v1/models"
    assert "authorization" not in transport.get_requests[0]["headers"]
    request = transport.requests[0]
    assert request["url"] == "http://127.0.0.1:11434/v1/chat/completions"
    assert "authorization" not in request["headers"]
    assert request["body"]["max_tokens"] == 512
    assert "max_completion_tokens" not in request["body"]

    record = json.loads((home / "ai" / "connections.json").read_text())
    assert [c["auth"] for c in record["connections"]] == ["none"]


def test_using_an_ollama_connection_never_touches_the_keychain(home, fresh_keyring, monkeypatch):
    conn = _store(home).add("ollama", model=SMALL, credential=None)
    assert conn.auth == "none"

    def no_keychain():
        raise AssertionError("a keyless connection must not reach the keychain")

    monkeypatch.setattr(keyring, "get_keyring", no_keychain)
    store = _store(home)
    assert store.credential_for(conn) is None
    transport = FakeAiTransport([oa_ping_call()])
    assert probe(conn, store.adapter(conn, transport)).capability == "tools"
    assert transport.requests[0]["body"]["max_tokens"] == 512


@pytest.mark.parametrize("credential", [SECRET, "x", f"{SECRET}\nX-Evil: 1"])
def test_a_key_sent_with_a_keyless_preset_is_refused_and_never_stored_or_echoed(home, fresh_keyring, credential):
    transport = FakeAiTransport([oa_ping_call()])
    client = Client(home, transport)
    status, raw = client.call(
        "POST", "/api/v1/ai/connections", {"preset": "ollama", "model": SMALL, "credential": credential}
    )
    assert status == 400, raw
    body = json.loads(raw)
    assert body["code"] == "ai_credential_not_needed"
    assert body["detail"] == REFUSAL_MESSAGES["ai_credential_not_needed"]
    assert credential.encode() not in raw
    assert fresh_keyring._store == {}
    assert not (home / "ai" / "connections.json").exists()
    assert transport.calls == 0 and transport.get_requests == []

    with pytest.raises(ConnectionRefused) as refused:
        _store(home).add("ollama", model=SMALL, credential=credential)
    assert refused.value.code == "ai_credential_not_needed"
    assert credential not in str(refused.value) and credential not in refused.value.message


def test_a_blank_key_with_a_keyless_preset_counts_as_no_key(home, fresh_keyring):
    for blank in ("", "   "):
        assert _store(home).add("ollama", model=SMALL, credential=blank).auth == "none"
    assert fresh_keyring._store == {}


def test_a_keyless_preset_has_no_sign_in_and_no_other_endpoint(home, fresh_keyring):
    store = _store(home)
    with pytest.raises(ConnectionRefused) as refused:
        store.add("ollama", model=SMALL, credential=None, auth="oauth")
    assert refused.value.code == "ai_auth_invalid"
    with pytest.raises(ConnectionRefused) as refused:
        store.add_record("ollama", model=SMALL, record='{"access_token": "t"}')
    assert refused.value.code == "ai_auth_invalid"
    for url in ("http://127.0.0.1:9999/v1", "http://localhost:11434/v1", "https://ollama.example/v1"):
        with pytest.raises(ConnectionRefused) as refused:
            store.add("ollama", model=SMALL, credential=None, base_url=url)
        assert refused.value.code == "ai_endpoint_fixed", url
    assert store.add("ollama", model=SMALL, credential=None, base_url="http://127.0.0.1:11434/v1/").auth == "none"
    assert fresh_keyring._store == {}


BUILT_IN_KEYED = [p.id for p in PRESETS.values() if not p.custom and not p.keyless]


@pytest.mark.parametrize("preset", BUILT_IN_KEYED)
def test_other_built_in_presets_still_require_a_credential(home, fresh_keyring, preset):
    store = _store(home)
    for auth in ("api_key", "none"):
        with pytest.raises(ConnectionRefused) as refused:
            store.add(preset, model="m", credential=None, auth=auth)
        assert refused.value.code == "ai_credential_required", (preset, auth)
    transport = FakeAiTransport()
    status, raw = Client(home, transport).call("POST", "/api/v1/ai/models", {"preset": preset})
    assert status == 400 and json.loads(raw)["code"] == "ai_credential_required", raw
    assert transport.get_requests == []
    assert fresh_keyring._store == {}


def test_changing_an_ollama_connections_model_probes_it_without_a_key(home, fresh_keyring):
    conn = _store(home).add("ollama", model=SMALL, credential=None)
    transport = FakeAiTransport([oa_ping_call()], [{"data": [{"id": SMALL}, {"id": LARGE}]}])
    changed = Client(home, transport).json("PATCH", f"/api/v1/ai/connections/{conn.id}", {"model": LARGE})
    assert (changed["connection"]["model"], changed["connection"]["auth"]) == (LARGE, "none")
    assert changed["probe"]["capability"] == "tools"
    assert transport.requests[0]["body"]["model"] == LARGE
    assert "authorization" not in transport.requests[0]["headers"]
    assert "authorization" not in transport.get_requests[0]["headers"]
    assert fresh_keyring._store == {}


def test_a_hand_edited_ollama_record_that_claims_a_key_is_dropped(home, fresh_keyring):
    store = _store(home)
    conn = store.add("ollama", model=SMALL, credential=None)
    path = home / "ai" / "connections.json"
    record = json.loads(path.read_text())
    record["connections"][0]["auth"] = "api_key"
    path.write_text(json.dumps(record))
    assert store.list() == []

    record["connections"][0].update(auth="none", base_url="http://localhost:11434/v1")
    path.write_text(json.dumps(record))
    assert store.list() == []

    record["connections"][0]["base_url"] = conn.base_url
    path.write_text(json.dumps(record))
    assert [c.id for c in store.list()] == [conn.id]


def test_a_keyless_connection_that_claims_a_key_is_refused_before_the_keychain(home, fresh_keyring, monkeypatch):
    conn = dataclasses.replace(_store(home).add("ollama", model=SMALL, credential=None), auth="api_key")

    def no_keychain():
        raise AssertionError("must be refused before the keychain")

    monkeypatch.setattr(keyring, "get_keyring", no_keychain)
    transport = FakeAiTransport([oa_ping_call()], [{"data": []}])
    with pytest.raises(ConnectionRefused) as refused:
        _store(home).adapter(conn, transport)
    assert refused.value.code == "ai_auth_invalid"
    with pytest.raises(ConnectionRefused) as refused:
        list_for_connection(_store(home), conn, transport)
    assert refused.value.code == "ai_auth_invalid"
    assert transport.calls == 0 and transport.get_requests == []


def test_an_ollama_connection_is_removed_even_when_the_keychain_is_unavailable(home, fresh_keyring, monkeypatch):
    conn = _store(home).add("ollama", model=SMALL, credential=None)

    class Locked:
        def get_password(self, *args):
            raise RuntimeError("keychain locked")

        def delete_password(self, *args):
            raise RuntimeError("keychain locked")

    monkeypatch.setattr(keyring, "get_keyring", lambda: Locked())
    _store(home).remove(conn.id)
    assert _store(home).list() == []


def _no_keychain():
    raise AssertionError("a keyless connection must not reach the keychain")


def test_removing_an_ollama_connection_never_touches_the_keychain(home, fresh_keyring, monkeypatch):
    # A keyless preset's connection never had a key: add refuses one and loading drops a record that
    # claims one. A custom endpoint's no-key connection still clears a stray entry (its own test).
    conn = _store(home).add("ollama", model=SMALL, credential=None)
    monkeypatch.setattr(keyring, "get_keyring", _no_keychain)
    _store(home).remove(conn.id)
    assert _store(home).list() == []


def test_an_ollama_connection_whose_save_fails_never_touches_the_keychain(home, fresh_keyring, monkeypatch):
    store = _store(home)

    def full_disk(conns, active):
        raise OSError("no space left on device")

    monkeypatch.setattr(store, "_save", full_disk)
    monkeypatch.setattr(keyring, "get_keyring", _no_keychain)
    with pytest.raises(OSError, match="no space left"):
        store.add("ollama", model=SMALL, credential=None)
    assert _store(home).list() == []  # a fresh store: only ``store``'s save was replaced
    assert fresh_keyring._store == {}


def test_the_providers_route_says_ollama_needs_no_credential(home):
    providers = {p["id"]: p for p in Client(home).json("GET", "/api/v1/ai/providers")["providers"]}
    ollama = providers["ollama"]
    assert ollama["label"] == "Ollama (local)"
    assert ollama["base_url"] == "http://127.0.0.1:11434/v1"
    assert (ollama["custom"], ollama["signin"], ollama["lists_models"]) == (False, "none", True)
    assert ollama["credential"] == "not_needed"
    for pid, provider in providers.items():
        if pid != "ollama":
            assert provider["credential"] == ("optional" if provider["custom"] else "required"), pid


def test_the_model_listing_route_lists_ollama_models_without_a_key(home, fresh_keyring):
    listed = {
        "object": "list",
        "data": [{"id": LARGE}, {"id": SMALL}, {"id": "nomic-embed-text:latest"}],
    }
    transport = FakeAiTransport([], [listed])
    client = Client(home, transport)
    body = client.json("POST", "/api/v1/ai/models", {"preset": "ollama"})
    assert body["listed"] is True
    assert [m["id"] for m in body["models"]] == [SMALL, LARGE]  # embedding models dropped, sorted
    assert transport.get_requests[0]["url"] == "http://127.0.0.1:11434/v1/models"
    assert "authorization" not in transport.get_requests[0]["headers"]

    status, raw = client.call("POST", "/api/v1/ai/models", {"preset": "ollama", "api_key": SECRET})
    assert status == 400 and json.loads(raw)["code"] == "ai_credential_not_needed"
    assert SECRET.encode() not in raw
    assert len(transport.get_requests) == 1


def test_a_stored_ollama_connection_lists_its_models_without_a_key(home, fresh_keyring, monkeypatch):
    conn = _store(home).add("ollama", model=SMALL, credential=None)
    transport = FakeAiTransport([], [{"data": [{"id": SMALL}]}])
    client = Client(home, transport)

    def no_keychain():
        raise AssertionError("a keyless connection must not reach the keychain")

    monkeypatch.setattr(keyring, "get_keyring", no_keychain)
    body = client.json("POST", "/api/v1/ai/models", {"connection_id": conn.id})
    assert [m["id"] for m in body["models"]] == [SMALL]
    assert "authorization" not in transport.get_requests[0]["headers"]


# ---- detection --------------------------------------------------------------------------------------


def test_detection_reports_a_running_ollama_its_models_memory_and_recommendation(home, monkeypatch):
    _memory(monkeypatch, 32 * GIB)
    fake = running(
        "0.12.3",
        tags((SMALL, 3_400_000_000), ("llama3.2:latest", 2_019_393_189)),
        ps(8192, 4096),
    )
    client = Client(home, fake)
    body = client.json("GET", ROUTE)
    assert body == {
        "schema_version": body["schema_version"],
        "ok": True,
        "effect": "unchanged",
        "running": True,
        "version": "0.12.3",
        "too_old": False,
        "models": [{"name": SMALL, "size": 3_400_000_000}, {"name": "llama3.2:latest", "size": 2_019_393_189}],
        "total_memory_bytes": 32 * GIB,
        "recommended": LARGE,
        "context_length": 4096,
    }
    assert [r["url"] for r in fake.get_requests] == [VERSION_URL, TAGS_URL, PS_URL]
    for request in fake.get_requests:
        assert request["headers"] == {}
        assert 0 < request["timeout"] <= 5.0
    assert fake.requests == []


def test_detection_when_ollama_is_not_running_still_recommends_a_model(home, monkeypatch):
    _memory(monkeypatch, 8 * GIB)
    fake = OllamaFake({VERSION_URL: TransportError(None, "ConnectionRefusedError")})
    body = Client(home, fake).json("GET", ROUTE)
    assert body["running"] is False
    assert (body["version"], body["too_old"], body["models"], body["context_length"]) == (None, None, None, None)
    assert body["total_memory_bytes"] == 8 * GIB
    assert body["recommended"] == SMALL
    assert [r["url"] for r in fake.get_requests] == [VERSION_URL]


@pytest.mark.parametrize(
    ("version", "too_old"),
    [
        ("0.7.1", True),
        ("0.7.99", True),
        ("0.0.0", True),
        ("0.8.0", False),
        ("0.8.0-rc1", False),
        ("0.9.6", False),
        ("0.12.3", False),
        ("1.0.0", False),
        ("v0.13.2", False),
    ],
)
def test_versions_below_0_8_0_are_too_old_for_streamed_tool_calls(version, too_old, monkeypatch):
    found = detect_ollama(running(version), memory=lambda: None)
    assert found.running is True
    assert found.version == version
    assert found.too_old is too_old


@pytest.mark.parametrize(
    "version", ["0.12", "latest", "0.8.0 beta", "1.2.3.4", "9" * 80, "0.8.0\n", "\u0660.\u0668.\u0660"]
)
def test_an_unreadable_version_string_is_unknown_not_too_old(version):
    found = detect_ollama(running(version), memory=lambda: None)
    assert found.running is True
    assert (found.version, found.too_old) == (None, None)


@pytest.mark.parametrize(
    "answer",
    [
        TransportError(None, "JSONDecodeError"),  # garbage that is not JSON, as UrllibTransport reports it
        TransportError(None, "not an object"),
        TransportError(404, MARKER),
        TransportError(500, MARKER),
        {"version": 12},
        {"version": None},
        {"versions": "0.12.3"},
        {},
    ],
)
def test_anything_but_an_ollama_version_answer_means_not_running(answer):
    found = detect_ollama(OllamaFake({VERSION_URL: answer}), memory=lambda: None)
    assert found.running is False
    assert found.version is None
    assert MARKER not in json.dumps(found.as_dict())


def test_garbage_model_and_context_answers_are_unknown_and_never_echoed():
    installed = {
        "models": [
            "not-an-object",
            {"name": MARKER + "\u0000", "size": 1},
            {"name": "", "size": 1},
            {"model": "from-model-field:latest", "size": 10},
            {"name": "bool-size:latest", "size": True},
            {"name": "negative:latest", "size": -1},
            {"name": "float:latest", "size": 1.5},
            {"name": "string:latest", "size": "12"},
            {"name": "twice:latest", "size": 1},
            {"name": "twice:latest", "size": 2},
        ]
    }
    loaded = {"models": [{"context_length": "4096"}, {"context_length": True}, {"context_length": 0}, "x"]}
    found = detect_ollama(running(installed=installed, loaded=loaded), memory=lambda: None)
    assert [m.as_dict() for m in found.models or ()] == [
        {"name": "from-model-field:latest", "size": 10},
        {"name": "bool-size:latest", "size": None},
        {"name": "negative:latest", "size": None},
        {"name": "float:latest", "size": None},
        {"name": "string:latest", "size": None},
        {"name": "twice:latest", "size": 1},
    ]
    assert found.context_length is None
    assert MARKER not in json.dumps(found.as_dict())

    for bad in ({"models": "nope"}, {"model": []}, TransportError(None, "JSONDecodeError")):
        fake = running()
        fake.answers[TAGS_URL] = bad
        found = detect_ollama(fake, memory=lambda: None)
        assert found.running is True
        assert found.models is None


def test_an_empty_model_list_is_known_and_empty():
    found = detect_ollama(running(installed={"models": []}), memory=lambda: None)
    assert found.models == ()
    assert found.as_dict()["models"] == []


def test_cloud_models_are_not_installed_models():
    # /api/tags also lists models "available in Ollama Cloud" (remote_model, remote_host). They run on
    # Ollama's servers, so a conversation with one leaves the computer running Krellbot: not installed.
    cloud = [
        {
            "name": "gemma4:cloud",
            "model": "gemma4:cloud",
            "size": 384,
            "remote_model": "gemma4",
            "remote_host": "https://ollama.com:443",
        },
        {"name": "gpt-oss:120b-cloud", "model": "gpt-oss:120b-cloud", "size": 384, "remote_host": "https://ollama.com"},
        {"name": "model-only:cloud", "size": 1, "remote_model": "x"},
        {"name": "odd-remote:latest", "size": 1, "remote_host": True},  # unreadable, but it says remote: left out
    ]
    installed = tags((SMALL, 3_400_000_000))
    installed["models"] += cloud
    installed["models"].append({"name": "blank-remote:latest", "size": 2, "remote_host": "", "remote_model": None})
    found = detect_ollama(running(installed=installed), memory=lambda: None)
    assert [m.name for m in found.models or ()] == [SMALL, "blank-remote:latest"]

    found = detect_ollama(running(installed={"models": cloud}), memory=lambda: None)
    assert found.models == ()


def test_detection_leaves_out_the_models_the_model_listing_route_drops():
    # Krell cannot chat with an embedding model, so the wizard must not offer one as Krell's model: its
    # check would fail. Detection drops what the model-listing route drops, and keeps Ollama's order.
    names = [LARGE, "nomic-embed-text:latest", SMALL, "mxbai-embed-large:335m", "llama3.2:latest"]
    found = detect_ollama(running(installed=tags(*((name, 1) for name in names))), memory=lambda: None)
    detected = [m.name for m in found.models or ()]
    assert detected == [LARGE, SMALL, "llama3.2:latest"]
    assert sorted(detected) == [m.id for m in filter_chat_models([ModelInfo(name) for name in names])]

    only_embedding = tags(("nomic-embed-text:latest", 274_302_450))
    found = detect_ollama(running(installed=only_embedding), memory=lambda: None)
    assert found.models == ()  # known: nothing installed that Krell can chat with


def test_a_huge_answer_is_bounded():
    many = tags(*((f"model-{i}:latest", i) for i in range(20_000)))
    many["models"].insert(0, {"name": "x" * 1_000_000, "size": 1})
    found = detect_ollama(running(installed=many, loaded=ps(*range(1, 20_000))), memory=lambda: None)
    assert found.models is not None
    assert len(found.models) == local_ollama.MAX_MODELS
    assert found.models[0].name == "model-0:latest"
    assert all(len(m.name) <= 256 for m in found.models)
    assert found.context_length == 1
    assert len(json.dumps(found.as_dict())) < 50_000


@pytest.mark.parametrize("where", [VERSION_URL, TAGS_URL, PS_URL])
def test_a_timeout_is_unknown_and_never_raises(where):
    fake = running(loaded=ps(4096))
    fake.answers[where] = TransportError(None, "TimeoutError")
    found = detect_ollama(fake, memory=lambda: None)
    if where == VERSION_URL:
        assert found.running is False
        assert [r["url"] for r in fake.get_requests] == [VERSION_URL]
    else:
        assert found.running is True
        assert (found.models is None) is (where == TAGS_URL)
        assert (found.context_length is None) is (where == PS_URL)


def test_a_redirect_answer_from_the_fake_means_not_running():
    found = detect_ollama(OllamaFake({VERSION_URL: TransportError(302, "")}), memory=lambda: None)
    assert found.running is False


def test_ollama_without_a_running_model_exposes_no_context_length():
    found = detect_ollama(running(loaded={"models": []}), memory=lambda: None)
    assert found.context_length is None
    found = detect_ollama(running(), memory=lambda: None)  # /api/ps refused
    assert found.context_length is None


def test_a_loaded_embedding_models_window_is_not_the_window_krells_turns_get():
    # An embedding model runs with its own small window (nomic-embed-text's is capped at its trained size).
    # Taken as Krell's window, it would have the wizard ask the person to raise a window that is large enough.
    embedding = ("nomic-embed-text:latest", 2048)
    found = detect_ollama(running(loaded=loaded(embedding, (LARGE, 32768))), memory=lambda: None)
    assert found.context_length == 32768

    found = detect_ollama(running(loaded=loaded((LARGE, 32768), embedding, (SMALL, 8192))), memory=lambda: None)
    assert found.context_length == 8192  # the smallest loaded chat model's window still decides

    found = detect_ollama(running(loaded=loaded(embedding)), memory=lambda: None)
    assert found.context_length is None  # no chat model loaded: unknown, as with nothing loaded

    # An entry with no readable name cannot be told to be a chat model, so its window does not count either.
    found = detect_ollama(running(loaded=loaded((None, 1024), ("\u0000", 1024), (LARGE, 32768))), memory=lambda: None)
    assert found.context_length == 32768


def test_the_route_answers_only_chat_models_and_a_loaded_chat_models_window(home, monkeypatch):
    # Ollama with an embedding model installed and loaded beside a chat model running a 32k window.
    _memory(monkeypatch, 32 * GIB)
    embedding = "nomic-embed-text:latest"
    fake = running(
        "0.12.3",
        tags((LARGE, 6_600_000_000), (embedding, 274_302_450)),
        loaded((LARGE, 32768), (embedding, 2048)),
    )
    body = Client(home, fake).json("GET", ROUTE)
    assert body["models"] == [{"name": LARGE, "size": 6_600_000_000}]
    assert body["context_length"] == 32768
    assert body["recommended"] == LARGE


def test_the_route_reads_only_the_fixed_loopback_address(home, monkeypatch):
    _memory(monkeypatch, None)
    fake = running(loaded=ps(4096))
    client = Client(home, fake)
    for path in (
        ROUTE + "?host=evil.example&port=80",
        ROUTE + "?base_url=http%3A%2F%2Fevil.example%2F",
        ROUTE + "?url=http://169.254.169.254/",
    ):
        status, raw = client.call("GET", path)
        assert status == 200, raw
    assert fake.get_requests
    assert all(r["url"] in {VERSION_URL, TAGS_URL, PS_URL} for r in fake.get_requests)
    assert local_ollama.OLLAMA_ROOT == OLLAMA


def test_the_detection_route_is_session_and_origin_gated(home):
    fake = running()
    client = Client(home, fake)
    assert client.call("GET", ROUTE, cookie=False)[0] == 403
    assert client.call("GET", ROUTE, origin="https://evil.example")[0] == 403
    assert fake.get_requests == []
    # A same-origin GET without Origin passes, as on every sibling read route.
    assert client.call("GET", ROUTE, origin=None, csrf=False)[0] == 200


def test_the_detection_route_refuses_a_foreign_host(home):
    fake = running()
    client = Client(home, fake)
    for host in ("evil.example", f"evil.example:{TEST_PORT}", "127.0.0.1:1"):
        status, _headers, raw, _cookies = asgi_call(
            client.app,
            method="GET",
            path=ROUTE,
            headers=[("Host", host), ("Cookie", f"krellbot_session={client.session}")],
        )
        assert status == 403 and json.loads(raw)["detail"] == "loopback only", (host, raw)
    assert fake.get_requests == []


def test_nothing_asks_ollama_until_the_detection_route_is_called(home, monkeypatch):
    calls: list[str] = []
    real = local_ollama.detect_ollama

    def counting(transport, **kwargs):
        calls.append("detect")
        return real(transport, **kwargs)

    monkeypatch.setattr(local_ollama, "detect_ollama", counting)
    _memory(monkeypatch, None)
    fake = running()
    client = Client(home, fake)
    for path in ("/api/v1/status", "/api/v1/ai/providers", "/api/v1/ai/brain-guide", "/api/v1/ai/connections"):
        client.call("GET", path)
    assert calls == [] and fake.get_requests == []
    client.json("GET", ROUTE)
    assert calls == ["detect"]


# ---- the route's reader, answered by a test handler (no socket) -------------------------------------


class _Loopback(urllib.request.HTTPHandler):
    """Answers plain-http requests in place of the network and records what was asked.

    ``answer(req)`` gives ``(status, location, body)``; ``body`` is bytes or a file-like object.
    """

    def __init__(self, answer) -> None:
        super().__init__()
        self.answer = answer
        self.seen: list[tuple[str, str, dict[str, str]]] = []

    def http_open(self, req):
        self.seen.append((req.full_url, req.host, {k.lower(): v for k, v in req.header_items()}))
        status, location, body = self.answer(req)
        headers = email.message.Message()
        headers["Content-Type"] = "application/json"
        if location:
            headers["Location"] = location
        fp = io.BytesIO(body) if isinstance(body, bytes) else body
        resp = urllib.response.addinfourl(fp, headers, req.full_url, status)
        resp.msg = "OK" if status == 200 else "Found"
        return resp


class _Endless:
    """A body that never ends. Every read hands out ``piece`` and moves ``clock`` on by ``step`` seconds."""

    def __init__(self, piece: bytes, clock: list[float] | None = None, step: float = 0.0) -> None:
        self.piece, self.clock, self.step = piece, clock, step
        self.served = 0
        self.closed = False

    def read1(self, size: int = -1) -> bytes:
        if self.clock is not None:
            self.clock[0] += self.step
        out = self.piece if size < 0 else self.piece[:size]
        self.served += len(out)
        return out

    read = read1

    def close(self) -> None:
        self.closed = True


def _with_handler(monkeypatch, handler) -> None:
    monkeypatch.setattr(ai_http, "_TEST_HANDLERS", (handler,))


def _wait_longer(monkeypatch) -> None:
    # The reader's 5 s runs on the real clock, which a slow runner can outlast even against the fake.
    monkeypatch.setattr(local_ollama, "_TIMEOUT", 60.0)


def _ollama_answers(req):
    path = req.full_url.removeprefix(OLLAMA)
    body = {"/api/version": {"version": "0.12.6"}, "/api/tags": tags((SMALL, 1)), "/api/ps": ps(4096)}[path]
    return 200, None, json.dumps(body).encode()


def test_the_route_reads_ollama_through_its_own_bounded_reader(home, monkeypatch):
    # No transport injected: the route's own reader runs, as it does in the product.
    _memory(monkeypatch, 16 * GIB)
    _wait_longer(monkeypatch)
    handler = _Loopback(_ollama_answers)
    _with_handler(monkeypatch, handler)
    body = Client(home).json("GET", ROUTE)
    assert (body["running"], body["version"], body["too_old"], body["context_length"]) == (True, "0.12.6", False, 4096)
    assert body["models"] == [{"name": SMALL, "size": 1}]
    assert body["recommended"] == LARGE
    assert [url for url, _host, _h in handler.seen] == [VERSION_URL, TAGS_URL, PS_URL]
    assert all("authorization" not in headers for _url, _host, headers in handler.seen)


@pytest.mark.parametrize(
    "url",
    [
        OLLAMA + "/api/pull",
        OLLAMA + "/v1/models",
        VERSION_URL + "?x=1",
        "http://localhost:11434/api/version",
        "http://evil.example/api/version",
    ],
)
def test_the_routes_reader_refuses_every_url_but_the_three(monkeypatch, url):
    handler = _Loopback(_ollama_answers)
    _with_handler(monkeypatch, handler)
    with pytest.raises(TransportError):
        OllamaReader().get_json(url, {}, 5.0)
    assert handler.seen == []


def test_a_redirect_is_never_followed_to_another_host(monkeypatch):
    handler = _Loopback(lambda req: (302, "http://evil.example/api/version", b""))
    _with_handler(monkeypatch, handler)
    found = detect_ollama(OllamaReader(), memory=lambda: None)
    assert found.running is False
    assert [url for url, _host, _h in handler.seen] == [VERSION_URL]


def test_an_error_answers_body_is_never_read(monkeypatch):
    error_body = _Endless(MARKER.encode())
    _with_handler(monkeypatch, _Loopback(lambda req: (500, None, error_body)))
    with pytest.raises(TransportError) as failed:
        OllamaReader().get_json(VERSION_URL, {}, 5.0)
    assert failed.value.status == 500
    assert MARKER not in failed.value.body
    assert error_body.served == 0


def test_detection_never_goes_through_a_proxy(monkeypatch):
    _wait_longer(monkeypatch)
    for var in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.setenv(var, "http://proxy.evil.example:3128")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    handler = _Loopback(_ollama_answers)
    _with_handler(monkeypatch, handler)
    found = detect_ollama(OllamaReader(), memory=lambda: None)
    assert (found.running, found.version, found.context_length) == (True, "0.12.6", 4096)
    assert [m.name for m in found.models or ()] == [SMALL]
    assert [host for _url, host, _h in handler.seen] == ["127.0.0.1:11434"] * 3
    assert all("authorization" not in headers for _url, _host, headers in handler.seen)


def test_a_long_model_list_is_read_and_an_oversized_body_is_cut_off(monkeypatch):
    _wait_longer(monkeypatch)
    many = json.dumps(tags(*((f"m-{i}:latest", i) for i in range(3_000)))).encode()
    assert len(many) < local_ollama.MAX_BODY

    def answer(req):
        if req.full_url == VERSION_URL:
            return 200, None, b'{"version": "0.12.6"}'
        if req.full_url == TAGS_URL:
            return 200, None, many
        return 200, None, b"\x00not json" + MARKER.encode()

    _with_handler(monkeypatch, _Loopback(answer))
    found = detect_ollama(OllamaReader(), memory=lambda: None)
    assert found.running is True
    assert found.models is not None and len(found.models) == local_ollama.MAX_MODELS
    assert found.context_length is None
    assert MARKER not in json.dumps(found.as_dict())

    _with_handler(monkeypatch, _Loopback(lambda req: (200, None, b"<html>" + MARKER.encode())))
    assert detect_ollama(OllamaReader(), memory=lambda: None).running is False

    endless = _Endless(b" " * 65536)  # whitespace forever: it never stops being valid JSON padding
    _with_handler(monkeypatch, _Loopback(lambda req: (200, None, endless)))
    assert detect_ollama(OllamaReader(), memory=lambda: None).running is False
    assert local_ollama.MAX_BODY < endless.served <= local_ollama.MAX_BODY + 65536


def test_a_body_still_arriving_after_the_timeout_is_cut_off(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(local_ollama, "_monotonic", lambda: clock[0])
    slow = _Endless(b" ", clock, step=1.0)  # a byte a second: never too large, never finished
    _with_handler(monkeypatch, _Loopback(lambda req: (200, None, slow)))
    assert detect_ollama(OllamaReader(), memory=lambda: None).running is False
    assert slow.served <= 6


@pytest.mark.parametrize("reader", [OllamaReader, UrllibTransport])
def test_a_deeply_nested_body_is_unknown_and_never_raises(monkeypatch, reader):
    _wait_longer(monkeypatch)
    nested = b"[" * 200_000 + b"]" * 200_000  # json.loads raises RecursionError on this, not ValueError
    _with_handler(monkeypatch, _Loopback(lambda req: (200, None, nested)))
    assert detect_ollama(reader(), memory=lambda: None).running is False

    def answer(req):
        return 200, None, (b'{"version": "0.12.6"}' if req.full_url == VERSION_URL else nested)

    _with_handler(monkeypatch, _Loopback(answer))
    found = detect_ollama(reader(), memory=lambda: None)
    assert (found.running, found.models, found.context_length) == (True, None, None)


def test_a_timeout_through_the_reader_means_not_running(monkeypatch):
    class Slow(_Loopback):
        def http_open(self, req):
            self.seen.append((req.full_url, req.host, {}))
            raise TimeoutError("timed out")

    handler = Slow(lambda req: (200, None, b""))
    _with_handler(monkeypatch, handler)
    assert detect_ollama(OllamaReader(), memory=lambda: None).running is False
    assert len(handler.seen) == 1


# ---- total memory, per operating system -------------------------------------------------------------


def test_total_memory_on_linux_reads_the_physical_page_count(monkeypatch):
    values = {"SC_PHYS_PAGES": 4_000_000, "SC_PAGE_SIZE": 4096}
    # os.sysconf does not exist on Windows; the code under test calls it only on POSIX.
    monkeypatch.setattr(local_ollama.os, "sysconf", lambda name: values[name], raising=False)
    assert total_memory_bytes("linux") == 4_000_000 * 4096

    values["SC_PHYS_PAGES"] = -1
    assert total_memory_bytes("linux") is None

    def unsupported(name):
        raise ValueError("unrecognized configuration name")

    monkeypatch.setattr(local_ollama.os, "sysconf", unsupported)
    assert total_memory_bytes("linux") is None


def test_total_memory_on_macos_reads_hw_memsize(monkeypatch):
    seen: list[bytes] = []

    class Libc:
        rc = 0

        def sysctlbyname(self, name, oldp, oldlenp, newp, newlen):
            seen.append(name)
            assert oldlenp._obj.value == 8 and newp is None
            oldp._obj.value = 16 * GIB
            return self.rc

    libc = Libc()
    monkeypatch.setattr(local_ollama, "_macos_libc", lambda: libc)
    assert total_memory_bytes("darwin") == 16 * GIB
    assert seen == [b"hw.memsize"]

    libc.rc = -1
    assert total_memory_bytes("darwin") is None

    def missing():
        raise OSError("libc not found")

    monkeypatch.setattr(local_ollama, "_macos_libc", missing)
    assert total_memory_bytes("darwin") is None


def test_total_memory_on_windows_reads_global_memory_status(monkeypatch):
    class Kernel32:
        ok = 1

        def GlobalMemoryStatusEx(self, pointer):  # the Windows API's own name
            status = pointer._obj
            assert status.dwLength == ctypes.sizeof(status) == 64
            status.ullTotalPhys = 15 * GIB
            return self.ok

    kernel32 = Kernel32()
    monkeypatch.setattr(local_ollama, "_windows_kernel32", lambda: kernel32)
    assert total_memory_bytes("win32") == 15 * GIB

    kernel32.ok = 0
    assert total_memory_bytes("win32") is None

    def missing():
        raise OSError("no kernel32")

    monkeypatch.setattr(local_ollama, "_windows_kernel32", missing)
    assert total_memory_bytes("win32") is None


def test_total_memory_on_this_computer_is_a_positive_number_or_unknown():
    value = total_memory_bytes()
    assert value is None or (isinstance(value, int) and value > 0)


def test_unknown_memory_in_detection_recommends_the_smaller_model(home, monkeypatch):
    _memory(monkeypatch, None)
    body = Client(home, running()).json("GET", ROUTE)
    assert body["total_memory_bytes"] is None
    assert body["recommended"] == SMALL


# ---- the recommendation -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("memory", "expected"),
    [
        (None, SMALL),
        (2 * GIB, SMALL),  # below the small model's need: recommended anyway (M42.5 says it may be slow)
        (8 * GB - 1, SMALL),
        (8 * GB, SMALL),
        (16 * GB - 1, SMALL),
        (16 * GB, LARGE),
        (int(15.6 * GIB), LARGE),  # a 16 GB computer reports a little less than 16 GiB
        (16 * GIB, LARGE),
        (128 * GIB, LARGE),
    ],
)
def test_the_recommended_tag_follows_the_memory_thresholds(memory, expected):
    assert recommended_tag(memory, load_guide().local_models) == expected


def test_the_recommendation_picks_the_largest_model_whose_need_is_met():
    raw = copy.deepcopy(RAW)
    raw["local_models"]["models"].append({**raw["local_models"]["models"][-1], "tag": "big:32b", "memory_gb": 64})
    guide = brain_guide._validate(raw).local_models
    assert recommended_tag(63 * GB, guide) == LARGE
    assert recommended_tag(64 * GB, guide) == "big:32b"
    assert recommended_tag(None, guide) == SMALL


# ---- the guide --------------------------------------------------------------------------------------


def test_the_guide_holds_a_small_and_a_larger_local_model():
    local = load_guide().local_models
    assert [(m.label, m.tag, m.memory_gb) for m in local.models] == [
        ("Qwen3.5 4B", SMALL, 8),
        ("Qwen3.5 9B", LARGE, 16),
    ]
    for entry in RAW["local_models"]["models"]:
        assert set(entry) == {"label", "tag", "memory_gb", "as_of", "source_url"}
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["as_of"])
        # Both tags are listed there (checked 2026-12-20: 4b 3.3GB - 4.0GB, 9b 6.6GB - 7.6GB, "tools").
        assert entry["source_url"] == "https://ollama.com/library/qwen3.5"


def test_the_guide_records_ollamas_default_context_and_how_to_raise_it():
    context = load_guide().local_models.context
    assert set(RAW["local_models"]["context"]) == {
        "default_context",
        "default_text",
        "min_context",
        "env_var",
        "how_to_raise",
        "as_of",
        "source_url",
    }
    # Ollama's docs: "< 24 GiB VRAM: 4k context", larger defaults with more VRAM; raise it with the app's
    # settings slider, or set the variable for the server and restart Ollama (FAQ).
    assert context.default_context == 4096
    assert "24 GiB" in context.default_text
    assert context.min_context == RAW["free_models"]["min_context"]
    assert context.env_var == "OLLAMA_CONTEXT_LENGTH"
    assert "OLLAMA_CONTEXT_LENGTH=32768 ollama serve" in context.how_to_raise
    for step in ("slider", "settings", "restart", "memory"):
        assert step in context.how_to_raise.lower(), step
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", context.as_of)
    assert context.source_url == "https://docs.ollama.com/context-length"


def test_ollama_is_in_the_depends_tier_with_the_owner_wording():
    assert tier_for("ollama") == "depends"
    assert RAW["providers"]["ollama"] == {
        "tier": "depends",
        "one_liner": "Models running next to Krellbot, through Ollama. Krell's conversations stay there.",
        "source_url": RAW["providers"]["ollama"]["source_url"],
    }
    assert RAW["providers"]["ollama"]["source_url"].startswith("https://")


def _local_copy() -> list[str]:
    local = RAW["local_models"]
    texts = [RAW["providers"]["ollama"]["one_liner"], REFUSAL_MESSAGES["ai_credential_not_needed"]]
    texts += [m["label"] for m in local["models"]]
    texts += [local["context"]["default_text"], local["context"]["how_to_raise"]]
    return texts


def test_the_local_words_are_honest_and_read_right_with_remote_access():
    for text in _local_copy():
        lowered = text.lower()
        # Decision 7: no "100% local", no "secure", no "everything stays on your machine"; and with
        # remote access the computer running Krellbot is not "this computer", so the shared words avoid it.
        for banned in ("100% local", "secure", "everything stays", "your machine", "this computer"):
            assert banned not in lowered, (banned, text)


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r.pop("local_models"),
        lambda r: r["local_models"].update(models=[]),
        lambda r: r["local_models"].update(models="qwen3.5:4b"),
        lambda r: r["local_models"]["models"][0].pop("tag"),
        lambda r: r["local_models"]["models"][0].update(tag="Qwen 3.5"),
        lambda r: r["local_models"]["models"][0].update(tag="qwen3.5:4b; rm -rf ~"),
        lambda r: r["local_models"]["models"][0].update(tag="qwen3.5"),
        lambda r: r["local_models"]["models"][1].update(tag="qwen3.5:4b"),
        lambda r: r["local_models"]["models"][0].update(memory_gb=0),
        lambda r: r["local_models"]["models"][0].update(memory_gb=True),
        lambda r: r["local_models"]["models"][0].update(memory_gb=8.0),
        lambda r: r["local_models"]["models"][1].update(memory_gb=8),
        lambda r: r["local_models"]["models"][0].pop("label"),
        lambda r: r["local_models"]["models"][0].update(as_of="December"),
        lambda r: r["local_models"]["models"][0].update(source_url="http://ollama.com/library/qwen3.5"),
        lambda r: r["local_models"]["models"][0].update(as_of="\u0662\u0660\u0662\u0666-12-20"),
        lambda r: r["local_models"].pop("context"),
        lambda r: r["local_models"]["context"].update(default_context=0),
        lambda r: r["local_models"]["context"].update(min_context="32768"),
        lambda r: r["local_models"]["context"].update(env_var="ollama context"),
        lambda r: r["local_models"]["context"].update(how_to_raise="Raise it in the settings."),
        lambda r: r["local_models"]["context"].pop("default_text"),
        lambda r: r["local_models"]["context"].update(as_of=""),
        lambda r: r["local_models"]["context"].update(source_url="ftp://docs.ollama.com/context-length"),
    ],
)
def test_guide_loading_fails_loudly_on_a_malformed_local_models_section(change):
    raw = copy.deepcopy(RAW)
    change(raw)
    with pytest.raises(GuideError, match="local_models"):
        brain_guide._validate(raw)
