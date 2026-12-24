"""Local, authenticated replay against a specific validated grid only."""

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.responses import JSONResponse

from krellbot.application.strategy import StrategyDraftService
from tests.test_grid_replay import pack, recording, simulate
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _post_json

MIB = 1024 * 1024


def _files(home):
    return {path.relative_to(home).as_posix(): path.read_bytes() for path in sorted(home.rglob("*")) if path.is_file()}


def _send(app, path, body, auth, content_type="application/json"):
    headers = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Content-Length", str(len(body)))]
    if content_type is not None:
        headers.append(("Content-Type", content_type))
    status, response_headers, raw, _ = asgi_call(app, method="POST", path=path, body=body, headers=headers + auth)
    return status, dict(response_headers), raw


def _validated(home, plan):
    drafts = StrategyDraftService(home)
    revision = drafts.create(plan)["revision_id"]
    drafts.validate(revision)
    return drafts, revision


def _session(home):
    app = _build_app(home)
    return app, _auth_headers(*_bootstrap_session(app))


def test_grid_replay_requires_authentication_validation_and_unchanged_bytes(home):
    drafts = StrategyDraftService(home)
    revision = drafts.create(pack())["revision_id"]
    app = _build_app(home)
    headers = _auth_headers(*_bootstrap_session(app))
    path = f"/api/v1/strategies/drafts/{revision}/grid-replay"

    def post(tape, auth=headers):
        status, response_headers, body, _ = _post_json(app, path, tape, headers=auth)
        return status, json.loads(body), dict(response_headers)

    assert post(recording(), auth=headers[1:])[0] == 403
    assert post(recording(), auth=headers[:1] + headers[2:])[0] == 403
    assert post(recording(), auth=headers[:2])[0] == 403
    assert post(recording())[0] == 409
    assert not drafts.validate(revision)["runnable"]
    before = _files(home)
    status, result, response_headers = post(recording())
    assert status == 200
    assert result == {"revision_id": revision, "result": simulate(pack(), recording())}
    assert response_headers["cache-control"] == "no-store"
    # Nothing is armed, saved or paid: the home holds the same files with the same bytes.
    assert _files(home) == before
    assert drafts.get(revision)["state"] == "validated"
    assert not (home / "run" / "paper-kraken.json").exists()
    forged = pack()
    forged["execution"]["grid"]["sell_limits"][0] = "15"
    drafts.revision_path(revision).write_text(json.dumps(forged))
    assert post(recording())[0] == 409


def test_a_foreign_host_or_origin_or_a_missing_session_or_csrf_is_refused_before_any_revision_is_read(
    home, monkeypatch
):
    _, revision = _validated(home, pack())
    app, (origin, csrf, cookie) = _session(home)
    reads = []
    monkeypatch.setattr(StrategyDraftService, "get", lambda self, revision_id: reads.append(revision_id))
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
            path=f"/api/v1/strategies/drafts/{revision}/grid-replay",
            body=json.dumps(recording()).encode(),
            headers=[*headers, ("Content-Type", "application/json")],
        )
        assert status == 403
    assert reads == []


def test_invalid_grid_recordings_do_not_echo_input(home):
    drafts = StrategyDraftService(home)
    revision = drafts.create(pack())["revision_id"]
    drafts.validate(revision)
    app = _build_app(home)
    headers = _auth_headers(*_bootstrap_session(app))
    path = f"/api/v1/strategies/drafts/{revision}/grid-replay"
    for item, expected in (({"path": "/private/file.csv"}, 400), ({"note": "x" * 1100000}, 413)):
        status, _, body, _ = _post_json(app, path, item, headers=headers)
        assert status == expected
        assert b"/private" not in body and len(body) < 500


def _unreadable(home, revision):
    meta = StrategyDraftService(home).revision_path(revision).with_name(f"{revision}.meta.json")
    meta.write_bytes(b'{"state": "validated", /private/CANARY')


def _not_a_grid(home):
    return _validated(home, json.loads((Path(__file__).parent / "fixtures/packs/valid.json").read_bytes()))[1]


@pytest.mark.parametrize(
    ("case", "status", "code"),
    [
        ("unknown revision", 404, "draft_not_found"),
        ("malformed revision", 404, "draft_not_found"),
        ("not validated", 409, "grid_not_validated"),
        ("validated pack that is not a grid", 409, "grid_not_validated"),
        ("bytes changed on disk", 409, "grid_not_validated"),
        ("unreadable saved revision", 500, "grid_revision_unreadable"),
        ("query parameter", 400, "invalid_request"),
        ("text content type", 400, "invalid_request"),
        ("no content type", 400, "invalid_request"),
        ("repeated field", 400, "invalid_grid_recording"),
        ("not JSON", 400, "invalid_grid_recording"),
        ("wrong market", 400, "invalid_grid_recording"),
        ("more than 100,000 fills", 400, "invalid_grid_recording"),
        ("over 1 MiB", 413, "recording_too_large"),
    ],
)
def test_every_refusal_has_a_fixed_code_and_message_and_echoes_nothing(home, monkeypatch, case, status, code):
    drafts, revision = _validated(home, pack())
    tape = recording()
    body = json.dumps(tape).encode()
    content_type = "application/json"
    query = ""
    if case == "unknown revision":
        revision = "0" * 64
    elif case == "malformed revision":
        revision = "CANARY"
    elif case == "not validated":
        revision = drafts.create({**pack(), "label": "Unvalidated grid"})["revision_id"]
    elif case == "validated pack that is not a grid":
        revision = _not_a_grid(home)
    elif case == "bytes changed on disk":
        forged = pack()
        forged["execution"]["grid"]["sell_limits"][0] = "15"
        drafts.revision_path(revision).write_text(json.dumps(forged))
    elif case == "unreadable saved revision":
        _unreadable(home, revision)
    elif case == "query parameter":
        query = "?path=/private/CANARY"
    elif case == "text content type":
        content_type = "text/plain"
    elif case == "no content type":
        content_type = None
    elif case == "repeated field":
        # The same valid value twice: only the repeat itself can refuse it.
        body = body[:-1] + b',"pair":' + json.dumps(tape["pair"]).encode() + b"}"
    elif case == "not JSON":
        body = b"/private/CANARY"
    elif case == "wrong market":
        tape["pair"] = "/private/CANARY"
        body = json.dumps(tape).encode()
    elif case == "more than 100,000 fills":
        from krellbot.execution import grid

        monkeypatch.setattr(grid, "MAX_FILLS", 4)  # The known crossings make five fills.
    elif case == "over 1 MiB":
        body = body[:-1] + b',"note":"/private/CANARY' + b"x" * MIB + b'"}'
    app, auth = _session(home)
    path = f"/api/v1/strategies/drafts/{revision}/grid-replay{query}"
    answer, headers, raw = _send(app, path, body, auth, content_type)
    assert (answer, json.loads(raw)["error"]["code"]) == (status, code)
    assert isinstance(json.loads(raw)["error"]["message"], str)
    assert headers["cache-control"] == "no-store"
    assert b"CANARY" not in raw and b"private" not in raw and len(raw) < 500


def test_each_refusal_code_always_carries_the_same_message(home):
    drafts, revision = _validated(home, pack())
    other = drafts.create({**pack(), "label": "Unvalidated grid"})["revision_id"]
    app, auth = _session(home)
    seen = {}
    for target, body in (
        (revision, b"[]"),
        (revision, b"{}"),
        (revision, b'{"frames":1,"frames":2}'),
        (other, json.dumps(recording()).encode()),
        (_not_a_grid(home), json.dumps(recording()).encode()),
    ):
        _, _, raw = _send(app, f"/api/v1/strategies/drafts/{target}/grid-replay", body, auth)
        error = json.loads(raw)["error"]
        seen.setdefault(error["code"], set()).add(error["message"])
    assert sorted(seen) == ["grid_not_validated", "invalid_grid_recording"]
    assert all(len(messages) == 1 for messages in seen.values())


def test_a_recording_of_exactly_one_mebibyte_replays_and_one_byte_more_is_refused(home):
    _, revision = _validated(home, pack())
    app, auth = _session(home)
    path = f"/api/v1/strategies/drafts/{revision}/grid-replay"
    tape = json.dumps(recording()).encode()
    exact = b" " * (MIB - len(tape)) + tape
    status, _, raw = _send(app, path, exact, auth)
    assert status == 200
    assert json.loads(raw)["result"] == simulate(pack(), recording())
    status, _, raw = _send(app, path, b" " + exact, auth)
    assert (status, json.loads(raw)["error"]["code"]) == (413, "recording_too_large")


def fifty_levels():
    plan = pack()
    plan["execution"]["entries"] = [
        {"order_type": "limit", "limit_price": str(100 - i), "time_in_force": "gtc", "weight_bps": 200}
        for i in range(50)
    ]
    plan["execution"]["grid"]["sell_limits"] = [str(101 - i) for i in range(50)]
    return plan


def test_fifty_levels_over_a_thousand_bars_replay_within_the_engine_limits(home):
    # 1,001 bars by 50 levels: about 100 KB, well inside every bound the engine applies.
    tape = recording()
    tape["frames"] = [
        {"ts_ms": i * 3600000, "open": "101", "high": "101.5", "low": "100.5", "close": "101", "volume": "30"}
        for i in range(1001)
    ]
    _, revision = _validated(home, fifty_levels())
    app, auth = _session(home)
    status, _, raw = _send(app, f"/api/v1/strategies/drafts/{revision}/grid-replay", json.dumps(tape).encode(), auth)
    assert status == 200
    assert json.loads(raw) == {"revision_id": revision, "result": simulate(fifty_levels(), tape)}


def test_the_revision_is_read_replayed_and_serialized_off_the_event_loop(home, monkeypatch):
    from krellbot.api import grid as grid_api

    _, revision = _validated(home, pack())
    app, auth = _session(home)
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

    monkeypatch.setattr(StrategyDraftService, "get", watched("read", StrategyDraftService.get))
    monkeypatch.setattr(grid_api, "replay_grid", watched("replay", grid_api.replay_grid))
    monkeypatch.setattr(JSONResponse, "render", rendered)
    status, _, _ = _send(
        app, f"/api/v1/strategies/drafts/{revision}/grid-replay", json.dumps(recording()).encode(), auth
    )
    assert status == 200
    assert seen == [("read", "worker thread"), ("replay", "worker thread"), ("serialize", "worker thread")]
