"""The forward paper route keeps the grid routes' checks, in their order, and answers only in fixed words."""

import asyncio
import json
from contextlib import contextmanager

import pytest
from fastapi.responses import JSONResponse

from krellbot.application import forward, live_gate
from krellbot.application.strategy import StrategyDraftService
from tests.test_forward_grid import H
from tests.test_grid_api import MIB, NESTED, _send, _session, _validated
from tests.test_grid_replay import pack, recording
from tests.test_ns06_api import TEST_PORT, asgi_call


def _path(revision):
    return f"/api/v1/strategies/drafts/{revision}/forward-paper"


def _start(revision):
    return {"action": "start", "observation": {**recording(), "frames": recording()["frames"][:3]}}


def _clock(monkeypatch, hours=3):
    monkeypatch.setattr("time.time_ns", lambda: hours * H * 1000000)


def _watch_reads(monkeypatch):
    reads = []
    for name in ("start", "read", "advance", "close", "_load"):
        monkeypatch.setattr(forward, name, lambda *args, name=name: reads.append(name))
    monkeypatch.setattr(StrategyDraftService, "get", lambda self, revision_id: reads.append(revision_id))
    return reads


def test_a_foreign_host_or_origin_or_a_missing_session_or_csrf_is_refused_before_anything_is_read(home, monkeypatch):
    _, revision = _validated(home, pack())
    app, (origin, csrf, cookie) = _session(home)
    reads = _watch_reads(monkeypatch)
    local = ("Host", f"127.0.0.1:{TEST_PORT}")
    for headers in (
        [("Host", "workstation.example"), origin, csrf, cookie],
        [local, ("Origin", "http://workstation.example"), csrf, cookie],
        [local, origin, cookie],
        [local, origin, csrf],
    ):
        status, _, _, _ = asgi_call(
            app,
            method="POST",
            path=_path(revision),
            body=json.dumps({"action": "read"}).encode(),
            headers=[*headers, ("Content-Type", "application/json")],
        )
        assert status == 403
    assert reads == []


@pytest.mark.parametrize(
    "revision",
    ["A" * 64, "a" * 63, "a" * 65, "a" * 64 + "\n", "..", "g" * 64],
    ids=["upper case", "63 digits", "65 digits", "trailing newline", "dot dot", "not hex"],
)
def test_a_malformed_revision_id_is_not_found_without_reading_anything(home, monkeypatch, revision):
    app, auth = _session(home)
    reads = _watch_reads(monkeypatch)
    status, _, raw = _send(app, _path(revision), json.dumps({"action": "read"}).encode(), auth)
    assert (status, json.loads(raw)["error"]["code"]) == (404, "draft_not_found")
    assert reads == []


@contextmanager
def _busy(home):
    yield False


@pytest.mark.parametrize(
    ("case", "status", "code"),
    [
        ("unknown revision", 404, "draft_not_found"),
        ("query parameter", 400, "invalid_request"),
        ("text content type", 400, "invalid_request"),
        ("not JSON", 400, "invalid_forward_command"),
        ("nested too deeply", 400, "invalid_forward_command"),
        ("repeated field", 400, "invalid_forward_command"),
        ("unknown action", 400, "invalid_forward_command"),
        ("extra field", 400, "invalid_forward_command"),
        ("not validated", 409, "grid_not_validated"),
        ("wrong market", 400, "invalid_forward_observation"),
        ("no account", 404, "forward_account_not_found"),
        ("unknown receipt", 409, "forward_receipt_stale"),
        ("freeze lock busy", 409, "forward_busy"),
        ("cannot write", 500, "forward_account_unwritable"),
        ("over 1 MiB", 413, "recording_too_large"),
    ],
)
def test_every_forward_refusal_has_a_fixed_code_and_message_and_echoes_nothing(home, monkeypatch, case, status, code):
    _clock(monkeypatch)
    drafts, revision = _validated(home, pack())
    app, auth = _session(home)
    command = _start(revision)
    query, content_type = "", "application/json"
    body = None
    if case in ("unknown receipt", "freeze lock busy", "cannot write"):
        assert _send(app, _path(revision), json.dumps(command).encode(), auth)[0] == 200
        _clock(monkeypatch, 4)
        tape = recording()
        step = {**{key: tape[key] for key in ("venue", "pair", "timeframe")}, "frames": tape["frames"][3:4]}
        receipt = json.loads(_send(app, _path(revision), b'{"action":"read"}', auth)[2])["receipt"]
        command = {"action": "advance", "receipt": receipt, "observation": step}
    if case == "unknown revision":
        revision = "0" * 64
    elif case == "query parameter":
        query = "?path=/private/CANARY"
    elif case == "text content type":
        content_type = "text/plain"
    elif case == "not JSON":
        body = b"/private/CANARY"
    elif case == "nested too deeply":
        body = NESTED
    elif case == "repeated field":
        body = b'{"action":"read","action":"read"}'
    elif case == "unknown action":
        command = {"action": "/private/CANARY"}
    elif case == "extra field":
        command = {"action": "read", "note": "/private/CANARY"}
    elif case == "not validated":
        revision = drafts.create({**pack(), "label": "Unvalidated grid"})["revision_id"]
    elif case == "wrong market":
        command["observation"]["pair"] = "/private/CANARY"
    elif case == "no account":
        command = {"action": "read"}
    elif case == "unknown receipt":
        command["receipt"] = "/private/CANARY"
    elif case == "freeze lock busy":
        monkeypatch.setattr(live_gate, "entry_lock", _busy)
    elif case == "cannot write":
        monkeypatch.setattr(forward.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("/private/CANARY")))
    elif case == "over 1 MiB":
        body = json.dumps(command).encode()[:-1] + b',"note":"/private/CANARY' + b"x" * MIB + b'"}'
    before = sorted(path.name for path in (home / "run").rglob("*"))
    answer, headers, raw = _send(
        app, _path(revision) + query, json.dumps(command).encode() if body is None else body, auth, content_type
    )
    assert (answer, json.loads(raw)["error"]["code"]) == (status, code)
    assert isinstance(json.loads(raw)["error"]["message"], str)
    assert headers["cache-control"] == "no-store"
    assert headers.get("retry-after") == ("1" if code == "forward_busy" else None)
    assert b"CANARY" not in raw and b"private" not in raw and len(raw) < 500
    assert sorted(path.name for path in (home / "run").rglob("*")) == before


def test_a_step_is_read_replayed_committed_and_serialized_off_the_event_loop(home, monkeypatch):
    _clock(monkeypatch)
    _, revision = _validated(home, pack())
    app, auth = _session(home)
    assert _send(app, _path(revision), json.dumps(_start(revision)).encode(), auth)[0] == 200
    receipt = json.loads(_send(app, _path(revision), b'{"action":"read"}', auth)[2])["receipt"]
    seen = []

    def where():
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return "worker thread"
        return "event loop"

    def watched(name, function):
        def call(*args, **kwargs):
            seen.append((name, where()))
            return function(*args, **kwargs)

        return call

    render = JSONResponse.render

    def rendered(self, content):
        if isinstance(content, dict) and "result" in content:
            seen.append(("serialize", where()))
        return render(self, content)

    monkeypatch.setattr(forward, "_load", watched("read", forward._load))
    monkeypatch.setattr(forward, "_run", watched("replay", forward._run))
    monkeypatch.setattr(live_gate, "entry_lock", watched("lock", live_gate.entry_lock))
    monkeypatch.setattr(JSONResponse, "render", rendered)
    _clock(monkeypatch, 4)
    tape = recording()
    step = {**{key: tape[key] for key in ("venue", "pair", "timeframe")}, "frames": tape["frames"][3:4]}
    status, _, _ = _send(
        app, _path(revision), json.dumps({"action": "advance", "receipt": receipt, "observation": step}).encode(), auth
    )
    assert status == 200
    assert set(seen) == {
        ("read", "worker thread"),
        ("replay", "worker thread"),
        ("lock", "worker thread"),
        ("serialize", "worker thread"),
    }
