"""Loopback webhook has exactly one state transition and cannot replay it."""

import hashlib
import hmac
import json

import pytest

from krellbot import cli
from krellbot.application import live_gate
from tests.test_ns06_api import asgi_call


def test_freeze_is_conditional_on_current_released_generation(tmp_path):
    with pytest.raises(live_gate.EntryFrozen):
        live_gate.freeze_paper_entries(tmp_path, generation=False, now=120)
    assert live_gate.freeze_paper_entries(tmp_path, generation=0, now=120).engaged
    switched = live_gate.freeze_state(tmp_path)
    assert switched.engaged and switched.generation == 1
    with pytest.raises(live_gate.EntryFrozen):
        live_gate.freeze_paper_entries(tmp_path, generation=1, now=130)
    assert live_gate.freeze_state(tmp_path) == switched
    live_gate.release_kill(tmp_path)
    with pytest.raises(live_gate.EntryFrozen):
        live_gate.freeze_paper_entries(tmp_path, generation=0, now=140)
    assert live_gate.freeze_state(tmp_path) == live_gate.FreezeState(2, False)


READ = bytes(range(32))
WRITE = READ[::-1]
STATUS = "/v1/paper/status"
FREEZE = "/v1/paper/freeze"
NOW = 1_789_000_000


def app_for(home, key=WRITE):
    from krellbot.api.operations_webhook import create_listener

    return create_listener(home, 9985, READ, key, clock=lambda: NOW)


def request(app, path=STATUS, *, state=None, timestamp=NOW, key=None, extra=(), body=b"", route=None, method="POST"):
    tag = "-" if state is None else f"{state['instance']}.{state['generation']}"
    line = f"krellbot-ops-1\nPOST\n{path}\n{timestamp}\n{tag}".encode("ascii")
    signature = hmac.new(key or (READ if path == STATUS else WRITE), line, hashlib.sha256).hexdigest()
    headers = [
        ("Host", "127.0.0.1:9985"),
        ("Content-Length", "0"),
        ("X-Krell-Time", str(timestamp)),
        ("X-Krell-State", tag),
        ("X-Krell-Signature", signature),
        *extra,
    ]
    code, response, raw, cookies = asgi_call(app, method=method, path=route or path, headers=headers, body=body)
    assert not cookies and ("cache-control", "no-store") in response
    assert all(term not in raw for term in [b"private", signature.encode(), READ.hex().encode()])
    return code, json.loads(raw)


def files(home):
    return {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()}


def test_status_reads_whitelist_and_writes_nothing(tmp_path):
    from krellbot.service import supervise

    live_gate.engage_kill(tmp_path, reason="private account details", now=NOW - 10)
    supervise.last_heartbeat_path(tmp_path).parent.mkdir(exist_ok=True)
    supervise.last_heartbeat_path(tmp_path).write_text(str(NOW - 5))
    supervise.last_error_path(tmp_path).write_text("private error")
    before = files(tmp_path)
    code, result = request(app_for(tmp_path))
    assert code == 200
    assert len(result.pop("instance")) == 32
    assert result == {
        "schema_version": 1,
        "frozen": True,
        "generation": 1,
        "at": NOW,
        "heartbeat_at": NOW - 5,
        "scheduler_error": True,
    }
    assert files(tmp_path) == before


def test_only_an_authenticated_current_freeze_can_write(tmp_path):
    app = app_for(tmp_path)
    status = request(app)[1]
    assert status["frozen"] is False and status["generation"] == 0 and status["heartbeat_at"] is None
    for params in [
        {"key": READ},
        {"timestamp": NOW - 31},
        {"timestamp": NOW + 31},
        {"body": b'{"arm":true}'},
        {"extra": [("X-Krell-Time", str(NOW))]},
        {"extra": [("Origin", "http://127.0.0.1:9985")]},
        {"extra": [("Host", "remote")]},
        {"extra": [("Transfer-Encoding", "chunked")]},
        {"method": "GET"},
        {"route": FREEZE + "?release=1"},
        {"route": STATUS},
        {"route": "/api/v1/commands"},
        {"route": "/v1/paper/release"},
        {"route": "/docs"},
        {"route": "/openapi.json"},
    ]:
        assert request(app, FREEZE, state=status, **params)[0] >= 400
    assert request(app, key=WRITE)[0] == 403
    assert request(app_for(tmp_path, key=None), FREEZE, state=status)[0] == 403
    assert request(app_for(tmp_path), FREEZE, state=status)[0] >= 400
    assert files(tmp_path) == {}
    code, result = request(app, FREEZE, state=status)
    assert code == 200 and result["frozen"] is True
    assert live_gate.freeze_state(tmp_path) == live_gate.FreezeState(1, True)
    assert request(app, FREEZE, state=status)[0] == 409
    assert request(app, FREEZE, state=request(app)[1])[0] == 409
    live_gate.release_kill(tmp_path)
    before = files(tmp_path)
    assert request(app, FREEZE, state=status)[0] == 409
    assert files(tmp_path) == before
    assert request(app, FREEZE, state=request(app)[1])[0] == 200


def test_listener_requires_separate_keys_and_binds_only_loopback(monkeypatch, tmp_path, capsys):
    import uvicorn

    monkeypatch.setenv("KRELLBOT_HOME", str(tmp_path))
    monkeypatch.delenv("KRELLBOT_STATUS_WEBHOOK_KEY", raising=False)
    monkeypatch.delenv("KRELLBOT_FREEZE_WEBHOOK_KEY", raising=False)
    monkeypatch.setattr(cli.kb_secrets, "migrate_legacy", lambda: pytest.fail("unexpected migration"))
    starts = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: starts.append((app, kw)))
    argv = ["krellbot", "operations-webhook", "--port", "9985"]
    assert cli.main(argv) == 2
    monkeypatch.setenv("KRELLBOT_STATUS_WEBHOOK_KEY", READ.hex())
    monkeypatch.setenv("KRELLBOT_FREEZE_WEBHOOK_KEY", READ.hex())
    assert cli.main(argv) == 2
    monkeypatch.setenv("KRELLBOT_FREEZE_WEBHOOK_KEY", WRITE.hex())
    assert cli.main(argv + ["--host", "0.0.0.0"]) == 2
    assert cli.main(argv) == 0
    assert len(starts) == 1
    args = starts[0][1]
    assert args["host"] == "127.0.0.1" and args["port"] == 9985
    assert not args["proxy_headers"] and not args["access_log"]
    output = str(capsys.readouterr())
    assert READ.hex() not in output and WRITE.hex() not in output
    assert files(tmp_path) == {}


def test_foreign_state_or_later_release_never_grants_remote_writes(tmp_path, monkeypatch):
    from krellbot import release_policy
    from krellbot.storage.live_marker import marker_path

    app = app_for(tmp_path)
    status = request(app)[1]
    marker_path(tmp_path).write_text("opaque")
    before = files(tmp_path)
    assert request(app, FREEZE, state=status)[0] == 403
    assert files(tmp_path) == before
    marker_path(tmp_path).unlink()
    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", False)
    assert request(app, FREEZE, state=status)[0] == 403
    assert not files(tmp_path)


def test_bound_requests_before_reading_local_evidence(tmp_path):
    app = app_for(tmp_path)
    assert all(request(app)[0] == 200 for _ in range(30))
    assert request(app)[0] == 429
    assert not files(tmp_path)


def test_loopback_transports_status_freeze_and_replay(tmp_path):
    import socket
    import threading
    import time
    from http.client import HTTPConnection

    import uvicorn

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        from krellbot.api.operations_webhook import create_listener

        app = create_listener(tmp_path, port, READ, WRITE, clock=lambda: NOW)
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", ws="none", log_config=None))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and worker.is_alive() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert server.started

            def post(path, key, tag):
                message = f"krellbot-ops-1\nPOST\n{path}\n{NOW}\n{tag}".encode("ascii")
                headers = {
                    "X-Krell-Time": str(NOW),
                    "X-Krell-State": tag,
                    "X-Krell-Signature": hmac.new(key, message, "sha256").hexdigest(),
                }
                connection = HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    connection.request("POST", path, headers=headers)
                    response = connection.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    connection.close()

            code, result = post(STATUS, READ, "-")
            assert code == 200 and not files(tmp_path)
            tag = f"{result['instance']}.{result['generation']}"
            assert post(FREEZE, WRITE, tag)[0] == 200
            assert live_gate.freeze_state(tmp_path).engaged
            live_gate.release_kill(tmp_path)
            assert post(FREEZE, WRITE, tag)[0] == 409
            assert not live_gate.freeze_state(tmp_path).engaged
        finally:
            server.should_exit = True
            worker.join(5)
            assert not worker.is_alive()
