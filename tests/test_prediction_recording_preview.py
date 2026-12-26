"""A recording preview makes every check a replay makes of the file, and runs nothing."""

import asyncio
import json
import tempfile
import threading

import pytest

from krellbot.predictions import recording_stream
from krellbot.predictions import replay as replay_module
from krellbot.predictions.private_replay import PrivateReplay
from krellbot.predictions.recording_stream import MAX_UPLOAD
from krellbot.predictions.replay import capture, replay
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_large_recording import IMPORT, STOPPING, Client, deep, post, small, tree, write_recording
from tests.test_prediction_record_replay import NOW, PATH, observation, recording
from tests.test_prediction_replay_evidence import digest

PREVIEW = PATH + "/preview"
BUSY = (409, {"error": {"code": "import_busy", "message": "Another recording import is still running."}})
INVALID = "Invalid recording. Check its JSON, observation times and books."
workstation = events.workstation


def preview(app, headers, body, **client):
    return asyncio.run(Client(body, **client).request(app, headers, PREVIEW))


def refusal(response):
    status, body = response
    return status, body["error"]["message"]


def test_a_large_preview_runs_nothing_and_its_digest_binds_the_replay_that_follows(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    with tempfile.TemporaryFile() as stream:
        write_recording(stream, 250)
        stream.seek(0)
        options = stream.readline()
        raw = stream.read()
    assert len(raw) > 2 * 1024**2
    before = tree(tmp_path)
    client = Client(raw)
    with pytest.MonkeyPatch.context() as scoped:
        scoped.setattr(PrivateReplay, "session", lambda *_: pytest.fail("a preview starts no replay"))
        status, result = asyncio.run(client.request(app, headers, PREVIEW))
    assert status == 200 and client.headers["cache-control"] == "no-store"
    # Fifty levels on each side, which replay reads and capture does not.
    assert result == {
        "provider": "kalshi",
        "market_id": tape()["market_id"],
        "source": "Fixture",
        "bytes": len(raw),
        "sha256": digest(json.loads(raw)),
        "observation_count": 250,
        "book_count": 250,
        "gaps_over_60s": 0,
        "first_ms": NOW,
        "last_ms": NOW + 1245,
    }
    assert tree(tmp_path) == before
    header = json.dumps({**json.loads(options), "recording_sha256": result["sha256"]}).encode() + b"\n"
    changed = raw.replace(b'"quantity": "10"', b'"quantity": "11"', 1)
    assert refusal(post(app, headers, header + changed)) == (
        400,
        "Recording SHA-256 does not match. Check the selected file.",
    )
    replayed = asyncio.run(Client(header + raw).request(app, headers, IMPORT))
    assert replayed == (200, replay(json.loads(raw), exact())) and replayed[1]["sha256"] == result["sha256"]
    assert tree(tmp_path) == before


def test_a_preview_reads_as_many_levels_as_a_replay_and_no_more(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    for levels, status in ((50, 200), (51, 400)):
        frames = [deep(observation(NOW + 1000 * n), levels) for n in range(2)]
        assert preview(app, headers, json.dumps(recording(*frames)).encode())[0] == status
    with pytest.raises(ValueError, match="depth"):
        replay(recording(*frames), exact())


def test_every_preview_refusal_comes_before_the_first_body_byte(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    host, origin, cookie, csrf = headers
    for refused, status in (
        ([host], 403),
        ([host, origin, cookie], 403),
        ([host, ("Origin", "http://attacker.example"), cookie, csrf], 403),
        ([("Host", "attacker.example"), origin, cookie, csrf], 403),
        ([*headers, ("Content-Length", str(MAX_UPLOAD + 1))], 413),
        ([*headers, ("Content-Length", "9" * 400)], 413),
    ):
        client = Client(json.dumps(tape()).encode())
        assert asyncio.run(client.request(app, refused, PREVIEW))[0] == status
        assert client.reads == 0


def test_a_preview_reports_the_bytes_received_and_refuses_what_a_replay_refuses(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    data = recording(observation(NOW), observation(NOW + 60000), observation(NOW + 120001))
    data["observations"][1]["book"] = None
    raw = json.dumps(data, indent=2).encode()
    before = tree(tmp_path)
    status, result = preview(app, headers, raw)
    assert status == 200 and result["bytes"] == len(raw)
    assert result["sha256"] == digest(data)
    assert result["gaps_over_60s"] == 1 and result["book_count"] == 2 and result["observation_count"] == 3
    # A byte order mark is received and counted, then ignored, as an import ignores it.
    assert preview(app, headers, b"\xef\xbb\xbf" + raw) == (200, {**result, "bytes": len(raw) + 3})
    for bad in (
        raw[:-2],
        raw + b"{}",
        raw.replace(b'"observations":', b'"observations":[], "observations":'),
        raw.replace(b'"price":', b'"price":"0.1","price":', 1),
        raw.replace(b"Fixture", b"Fi\xffture"),
        # A replay request is not a recording file.
        json.dumps({"recording": data, "strategy": exact()}).encode(),
    ):
        assert refusal(preview(app, headers, bad)) == (400, INVALID)
    client = Client(json.dumps(recording()).encode())
    assert refusal(asyncio.run(client.request(app, headers, PREVIEW))) == (400, "Supply 1 to 10000 observations.")
    assert client.headers["cache-control"] == "no-store"
    data["observations"].reverse()
    assert refusal(preview(app, headers, json.dumps(data).encode())) == (
        400,
        "Order observations by strictly increasing capture time.",
    )
    assert tree(tmp_path) == before


def test_a_single_book_can_be_previewed_and_a_foreign_polymarket_token_is_refused(tmp_path, workstation):
    app, headers, venues = workstation
    data = capture(tmp_path, "polymarket", "123", venues)
    status, result = preview(app, headers, json.dumps(data).encode())
    assert status == 200 and result["observation_count"] == result["book_count"] == 1
    assert result["first_ms"] == result["last_ms"] and result["gaps_over_60s"] == 0
    data["observations"] += capture(tmp_path, "polymarket", "123", venues)["observations"]
    data["observations"][-1]["book"]["instrument"]["yes_asset_id"] = "321"
    assert refusal(preview(app, headers, json.dumps(data).encode())) == (
        400,
        "Polymarket condition or outcome token mismatch.",
    )


def test_a_preview_obeys_the_upload_limit_before_any_check(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    raw = json.dumps(recording(observation(NOW))).encode()
    monkeypatch.setattr(recording_stream, "MAX_UPLOAD", len(raw))
    assert preview(app, headers, raw, size=100)[0] == 200
    assert refusal(preview(app, headers, raw + b" ", size=100)) == (413, "The submitted data is too large.")


def test_a_preview_holds_the_one_import_place_until_its_checks_end(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    started, release = threading.Event(), threading.Event()
    real = replay_module.recording_preview

    def held(data):
        started.set()
        assert release.wait(30)
        return real(data)

    monkeypatch.setattr(replay_module, "recording_preview", held)
    raw = json.dumps(tape()).encode()

    async def overlap():
        first = asyncio.ensure_future(Client(raw).request(app, headers, PREVIEW))
        try:
            assert await asyncio.to_thread(started.wait, 30)
            imported = await Client(small()).request(app, headers)
            again = await Client(raw).request(app, headers, PREVIEW)
            runs = await Client().request(app, headers, "/api/v1/prediction-paper/runs", "GET")
        finally:
            release.set()
        return await first, imported, again, runs

    first, imported, again, runs = asyncio.run(overlap())
    assert first[0] == 200 and first[1]["sha256"] == digest(tape())
    assert imported == again == BUSY and runs[0] == 200
    assert post(app, headers, small()) == (200, replay(tape(), exact()))


def test_a_running_import_refuses_a_preview_until_its_replay_ends(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    started, release = threading.Event(), threading.Event()
    real = replay_module.replay

    def held(*args, **kwargs):
        started.set()
        assert release.wait(30)
        return real(*args, **kwargs)

    monkeypatch.setattr(replay_module, "replay", held)
    raw = json.dumps(tape()).encode()

    async def overlap():
        first = asyncio.ensure_future(Client(small()).request(app, headers))
        try:
            assert await asyncio.to_thread(started.wait, 30)
            checked = await Client(raw).request(app, headers, PREVIEW)
        finally:
            release.set()
        return await first, checked

    first, checked = asyncio.run(overlap())
    assert first == (200, real(tape(), exact())) and checked == BUSY
    assert preview(app, headers, raw)[0] == 200


def watch(monkeypatch, during):
    """Record each upload's stop flag. `during(stops)` runs inside the first observation's check."""
    stops, checks = [], []
    read_import, check = recording_stream.read_import, replay_module._frame

    def read(upload, unique_keys, stop=None, announce=None, *, preview=False):
        stops.append(stop)
        return read_import(upload, unique_keys, stop, announce, preview=preview)

    def frame(*args):
        checks.append(len(stops))
        if len(checks) == 1:
            during(stops)
        return check(*args)

    monkeypatch.setattr(recording_stream, "read_import", read)
    monkeypatch.setattr(replay_module, "_frame", frame)
    return checks, lambda: monkeypatch.setattr(replay_module, "_frame", check)


def test_a_preview_stops_at_the_next_observation_once_its_client_leaves(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    raw = json.dumps(recording(*[observation(NOW + 1000 * n) for n in range(40)])).encode()
    leave, noticed = threading.Event(), []

    def first(stops):
        # The client leaves during the first check, and the server notices before the next.
        leave.set()
        noticed.append(stops[0] is not None and stops[0].wait(30))

    checks, restore = watch(monkeypatch, first)
    try:
        preview(app, headers, raw, leave=leave)
    finally:
        leave.set()
    assert noticed == [True] and checks == [1]
    restore()
    status, result = preview(app, headers, raw)
    assert status == 200 and result["observation_count"] == 40


def test_stopping_the_workstation_stops_a_preview_at_its_next_observation(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    closing = app.state.krellbot.closing
    raw = json.dumps(recording(*[observation(NOW + 1000 * n) for n in range(40)])).encode()
    noticed = []

    def first(stops):
        closing.set()
        noticed.append(stops[0] is not None and stops[0].wait(30))

    checks, restore = watch(monkeypatch, first)
    status, body = preview(app, headers, raw)
    assert noticed == [True] and checks == [1]
    assert (status, body["error"]["code"], body["error"]["message"]) == (503, "workstation_stopping", STOPPING)
    closing.clear()
    restore()
    assert preview(app, headers, raw)[0] == 200
