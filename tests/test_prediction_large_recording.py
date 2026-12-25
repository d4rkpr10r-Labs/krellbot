"""Large recording replay. Run this module directly for the 10,000 × 50 acceptance workload."""

import asyncio
import contextlib
import errno
import http.client
import io
import json
import socket
import tempfile
import threading
import time
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.api import predictions as api
from krellbot.api.serve import WorkstationServer
from krellbot.application import capture as capture_module
from krellbot.application import paired_simulation
from krellbot.application.prediction_runs import PredictionRuns
from krellbot.domain.event_contract import EventContractMarket
from krellbot.predictions import recording_stream
from krellbot.predictions import replay as replay_module
from krellbot.predictions.fees import FeeUnavailable
from krellbot.predictions.recording_stream import MAX_UPLOAD
from krellbot.predictions.replay import LEVELS, MAX_FRAMES, MAX_LEVELS, SIDES, capture, replay
from krellbot.research import experiment_manifest as manifest
from tests.test_experiment_manifest import row, sample
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_record_replay import NOW, PATH, TICKER, observation, recording
from tests.test_tailnet_session_read_only_scope import _dist, _loopback_session

IMPORT = PATH + "/import"
# Multi-byte UTF-8 throughout the file, so reads and chunks split characters.
TITLE = "42 °C — été 🌡 or higher"


def deep(frame, levels):
    """Give each side of the frame's book this many levels. Kalshi's two ladders still agree."""
    frame["market"]["price_grid"]["bands"][0]["step"] = "0.001"
    for leg, start in (("yes", 500), ("no", 510)):
        frame["book"][leg + "_asks"] = [
            {"price": str(Decimal(start + 5 * i) / 1000), "quantity": "10"} for i in range(levels)
        ]
        other = "no" if leg == "yes" else "yes"
        frame["book"][other + "_bids"] = [
            {"price": str(Decimal(1000 - start - 5 * i) / 1000), "quantity": "10"} for i in range(levels)
        ]
    return frame


def write_recording(stream, count):
    frame = observation(NOW)
    frame["market"]["title"] = frame["market"]["yes_label"] = TITLE
    deep(frame, 50)
    stream.write(json.dumps({"strategy": exact()}).encode() + b"\n")
    stream.write(json.dumps(recording()).encode().partition(b"[]")[0] + b"[")
    for index in range(count):
        frame["captured_at_ms"] = frame["book"]["observed_at_ms"] = frame["market"]["observed_at_ms"] = NOW + 5 * index
        if index:
            stream.write(b",")
        stream.write(json.dumps(frame, ensure_ascii=False).encode())
    stream.write(b"]}")


class Client:
    """Send a body in chunks, then keep the connection open until the response ends, as a browser does."""

    def __init__(self, body=b"", *, size=65521, cut=None, stall=False, leave=None):
        self.source = io.BytesIO(body) if isinstance(body, bytes) else body
        self.size = size
        self.next = self.source.read(size)
        self.sent = False
        self.cut = cut  # chunks sent before the connection drops in the middle of the upload
        self.stall = stall  # the client stops sending before the end of the body
        self.leave = leave  # a threading.Event: once the body is sent, the client leaves when it is set
        self.reads = 0
        self.status = None
        self.headers = {}
        self.output = bytearray()
        self.beat = threading.Event()  # set once whitespace arrives before the end of the response

    async def receive(self):
        self.reads += 1
        if self.cut is not None and self.reads > self.cut:
            return {"type": "http.disconnect"}
        if not self.sent:
            chunk, self.next = self.next, self.source.read(self.size)
            self.sent = not self.next
            return {"type": "http.request", "body": chunk, "more_body": bool(self.next) or self.stall}
        if self.stall:
            await asyncio.Event().wait()
        if self.leave is not None:
            await asyncio.to_thread(self.leave.wait, 30)
        else:
            await self.finished.wait()
        return {"type": "http.disconnect"}

    async def send(self, message):
        if message["type"] == "http.response.start":
            self.status = message["status"]
            self.headers = {key.decode(): value.decode() for key, value in message["headers"]}
        elif message["type"] == "http.response.body":
            body = message.get("body", b"")
            self.output.extend(body)
            if not message.get("more_body"):
                self.finished.set()
            elif body and not body.strip():
                self.beat.set()

    async def request(self, app, headers, path=IMPORT, method="POST"):
        self.finished = asyncio.Event()
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "client": ("127.0.0.1", 1234),
            "server": ("127.0.0.1", 8080),
            "headers": [(key.lower().encode(), val.encode()) for key, val in headers],
        }
        await app(scope, self.receive, self.send)
        return self.status, json.loads(self.output) if self.output else None


def post(app, headers, body, **client):
    return asyncio.run(Client(body, **client).request(app, headers))


def small(data=None, **options):
    return json.dumps({"strategy": exact(), **options}).encode() + b"\n" + json.dumps(data or tape()).encode()


def message(response):
    status, body = response
    return status, body["error"]["message"]


STOPPING = "The workstation is stopping. Start it again to replay the recording."


def watch(monkeypatch, during=None):
    """Record each import's stop flag and every check. `during(n)` runs inside the nth check, before it ends."""
    stops, ticks = [], []
    read_import, command = recording_stream.read_import, PredictionRuns.command

    def read(upload, unique_keys, stop=None, announce=None):
        stops.append(stop)
        return read_import(upload, unique_keys, stop, announce)

    def tick(self, action, body):
        if action == "tick":
            ticks.append((len(stops), body["request_id"]))
            if during is not None:
                during(len(ticks))
        return command(self, action, body)

    monkeypatch.setattr(recording_stream, "read_import", read)
    monkeypatch.setattr(PredictionRuns, "command", tick)
    return stops, ticks


def tree(home):
    return {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()}


def workload(home, count, *, compare=True):
    app = _build_app(home)
    headers = session(app)
    with tempfile.TemporaryFile() as stream:
        write_recording(stream, count)
        size = stream.tell()
        assert size > 2 * 1024**2
        stream.seek(0)
        start = time.monotonic()
        status, result = asyncio.run(Client(stream).request(app, headers))
        elapsed = time.monotonic() - start
        assert status == 200, result
        if compare:
            # The same bytes through the ordinary reader give the same result, hashes included.
            stream.seek(0)
            stream.readline()
            assert result == replay(json.loads(stream.read()), exact())
    assert result["observation_count"] == len(result["events"]) == count
    assert result["events"][0]["status"] == "waiting" and result["events"][1]["order"]["filled"] == "2"
    assert result["events"][-1]["status"] == "holding" and result["last_ms"] == NOW + 5 * (count - 1)
    assert len(result["account"]["orders"]) == 1 and result["account"]["cash"] == "3.165"
    assert not (home / "ops.sqlite").exists()
    print(
        json.dumps(
            {
                "frames": count,
                "levels_per_side": 50,
                "bytes": size,
                "seconds": round(elapsed, 3),
                **{k: v for k, v in result["evidence"].items() if k.endswith("_sha256")},
            },
            sort_keys=True,
        )
    )


def test_chunked_upload_beyond_two_mib_replays_fifty_levels_like_the_small_reader(tmp_path):
    workload(tmp_path, 250)


def test_streaming_framing_has_the_same_hashes_comparison_and_rerun_as_small_replay(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    data = tape()
    strategy = exact()
    expected = replay(data, strategy)
    options = {"strategy": strategy, "recording_sha256": expected["sha256"]}
    contents = json.dumps(dict(reversed(list(data.items()))), indent=2, ensure_ascii=False).encode()
    raw = json.dumps(options, ensure_ascii=False).encode() + b"\n" + contents
    before = tree(tmp_path)
    assert post(app, headers, raw) == (200, expected)
    comparison = {"scenario_sha256": expected["evidence"]["scenario_sha256"]}
    for extra in ({"comparison": comparison}, {"comparison": {**comparison, "rerun_index": 1}}):
        status, _, reference = call(
            app, PATH, headers, "POST", json.dumps({"recording": data, **options, **extra}).encode()
        )
        assert status == 200, reference
        assert post(app, headers, json.dumps({**options, **extra}).encode() + b"\n" + contents) == (200, reference)
    assert tree(tmp_path) == before
    for bad in (
        raw + b"{}",
        raw[:-1],
        raw.replace(b'"observations":', b'"observations":[], "observations":'),
        raw.replace(b'"price":', b'"price":"0.50","price":'),
        raw.replace(b'"strategy":', b'"home":"local","strategy":'),
        raw.replace(expected["sha256"].encode(), b"0" * 64),
        b" " * 65537 + raw,
        raw.replace(b"\n", b"\r", 1),
    ):
        assert post(app, headers, bad)[0] == 400


def test_every_refusal_comes_before_the_first_body_byte(tmp_path):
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
        client = Client(small())
        assert asyncio.run(client.request(app, refused))[0] == status
        assert client.reads == 0


def test_one_import_runs_at_a_time_while_other_requests_stay_responsive(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    started, release = threading.Event(), threading.Event()
    real = replay_module.replay

    def held(*args, **kwargs):
        started.set()
        assert release.wait(30)
        return real(*args, **kwargs)

    monkeypatch.setattr(replay_module, "replay", held)

    async def overlap():
        first = asyncio.ensure_future(Client(small()).request(app, headers))
        try:
            assert await asyncio.to_thread(started.wait, 30)
            second = await Client(small()).request(app, headers)
            runs = await Client().request(app, headers, "/api/v1/prediction-paper/runs", "GET")
        finally:
            release.set()
        return await first, second, runs

    first, second, runs = asyncio.run(overlap())
    assert first == (200, real(tape(), exact()))
    assert second == (409, {"error": {"code": "import_busy", "message": "Another recording import is still running."}})
    assert runs[0] == 200
    assert post(app, headers, small())[0] == 200


def test_a_replay_stops_at_the_next_observation_once_its_client_leaves(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    frames = [observation(NOW + 1000 * n) for n in range(40)]
    raw = small(recording(*frames))
    stops, ticks, noticed = [], [], []
    leave = threading.Event()
    read_import, command = recording_stream.read_import, PredictionRuns.command

    def read(upload, unique_keys, stop=None, announce=None):
        stops.append(stop)
        return read_import(upload, unique_keys, stop, announce)

    def tick(self, action, body):
        if action == "tick":
            ticks.append(body["request_id"])
            if len(ticks) == 1:
                # The client leaves during the first check, and the server notices before the next.
                # Recorded, not asserted: a failure here would end the replay just as a stop does.
                leave.set()
                noticed.append(stops[0].wait(30))
        return command(self, action, body)

    monkeypatch.setattr(recording_stream, "read_import", read)
    monkeypatch.setattr(PredictionRuns, "command", tick)
    # No answer starts during the test, so only the request's own watch can notice that the client left.
    monkeypatch.setattr(api, "_HEARTBEAT_SECONDS", 600)
    try:
        post(app, headers, raw, leave=leave)
    finally:
        leave.set()
    assert noticed == [True] and ticks == ["observation-0"]
    monkeypatch.setattr(PredictionRuns, "command", command)
    status, result = post(app, headers, raw)
    assert status == 200 and len(result["events"]) == 40


def test_checks_that_read_no_book_still_stop_at_the_next_observation(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    frames = [observation(NOW + 1000 * n) for n in range(40)]
    for frame in frames:
        # Without recorded fees, every check refuses before it reads a book.
        frame["fees"] = None
    raw = small(recording(*frames))
    leave, noticed = threading.Event(), []

    def first(count):
        if count == 1:
            leave.set()
            noticed.append(stops[0].wait(30))

    stops, ticks = watch(monkeypatch, first)
    monkeypatch.setattr(api, "_HEARTBEAT_SECONDS", 600)
    try:
        post(app, headers, raw, leave=leave)
    finally:
        leave.set()
    assert noticed == [True] and ticks == [(1, "observation-0")]
    status, result = post(app, headers, raw)
    assert status == 200 and len(result["events"]) == 40
    assert {(e["status"], e["reason"]) for e in result["events"]} == {("refused", "fee_schedule_unavailable")}


@pytest.mark.parametrize("streaming", [False, True])
def test_cancelling_an_import_request_keeps_its_place_until_its_replay_stops(tmp_path, monkeypatch, streaming):
    app = _build_app(tmp_path)
    headers = session(app)
    client = Client(small(recording(*[observation(NOW + 1000 * n) for n in range(40)])))
    checking, release = threading.Event(), threading.Event()

    def first(count):
        if count == 1:
            checking.set()
            release.wait(30)

    if streaming:
        monkeypatch.setattr(api, "_HEARTBEAT_SECONDS", 0.01)
    stops, ticks = watch(monkeypatch, first)

    async def cancel():
        request = asyncio.ensure_future(client.request(app, headers))
        assert await asyncio.to_thread(checking.wait, 30)
        if streaming:
            assert await asyncio.to_thread(client.beat.wait, 30)
        request.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await request
        # The replay is still inside its first check, so it still holds the place.
        busy = await Client(small()).request(app, headers)
        release.set()
        for _ in range(3000):
            after = await Client(small()).request(app, headers)
            if after[0] != 409:
                break
            await asyncio.sleep(0.01)
        return busy, after

    busy, after = asyncio.run(cancel())
    assert busy == (409, {"error": {"code": "import_busy", "message": "Another recording import is still running."}})
    # The cancelled request stopped its replay at the next observation, which then gave the place back.
    assert stops[0].is_set() and [tick for run, tick in ticks if run == 1] == ["observation-0"]
    assert after == (200, replay(tape(), exact()))


def test_a_real_connection_replays_an_import_and_a_client_that_leaves_stops_it(tmp_path, monkeypatch):
    frames = [observation(NOW + 1000 * n) for n in range(40)]
    raw = small(recording(*frames))
    stops, ticks, noticed = [], [], []
    checked = threading.Event()
    read_import, command = recording_stream.read_import, PredictionRuns.command

    def read(upload, unique_keys, stop=None, announce=None):
        stops.append(stop)
        return read_import(upload, unique_keys, stop, announce)

    def tick(self, action, body):
        if action == "tick":
            ticks.append((len(stops), body["request_id"]))
            if ticks == [(1, "observation-0")]:
                checked.set()
                noticed.append(stops[0].wait(10))
        return command(self, action, body)

    server = WorkstationServer(home=tmp_path / "home", dist_dir=_dist(tmp_path))
    server.start()
    try:
        headers = _loopback_session(server).headers

        def connect(body):
            conn = http.client.HTTPConnection("127.0.0.1", server.bound_port, timeout=60)
            conn.request("POST", IMPORT, body=body, headers=headers)
            return conn

        def answer(body):
            conn = connect(body)
            try:
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()

        # A server sends nothing after the body while the client waits, so nothing stops this replay.
        assert answer(small()) == (200, replay(tape(), exact()))
        monkeypatch.setattr(recording_stream, "read_import", read)
        monkeypatch.setattr(PredictionRuns, "command", tick)
        conn = connect(raw)
        assert checked.wait(30)
        conn.sock.shutdown(socket.SHUT_RDWR)
        conn.close()
        status = 409
        for _ in range(100):
            status, _ = answer(small())
            if status != 409:
                break
            time.sleep(0.1)
        assert status == 200 and noticed == [True] and [tick for run, tick in ticks if run == 1] == ["observation-0"]
    finally:
        server.stop()


def ask(server, headers, body):
    conn = http.client.HTTPConnection("127.0.0.1", server.bound_port, timeout=60)
    try:
        conn.request("POST", IMPORT, body=body, headers=headers)
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


def test_a_client_that_leaves_a_streamed_answer_stops_its_replay(tmp_path, monkeypatch):
    raw = small(recording(*[observation(NOW + 1000 * n) for n in range(40)]))
    checking, noticed = threading.Event(), []

    def first(count):
        if count == 1:
            checking.set()
            noticed.append(stops[0].wait(10))

    monkeypatch.setattr(api, "_HEARTBEAT_SECONDS", 0.01)
    stops, ticks = watch(monkeypatch, first)
    server = WorkstationServer(home=tmp_path / "home", dist_dir=_dist(tmp_path))
    server.start()
    try:
        headers = _loopback_session(server).headers
        conn = http.client.HTTPConnection("127.0.0.1", server.bound_port, timeout=60)
        conn.request("POST", IMPORT, body=raw, headers=headers)
        response = conn.getresponse()
        # The answer began while the replay is still inside its first check.
        assert checking.wait(30) and response.status == 200 and response.read(1) == b" "
        conn.sock.shutdown(socket.SHUT_RDWR)
        conn.close()
        status = 409
        for _ in range(300):
            status, _ = ask(server, headers, small())
            if status != 409:
                break
            time.sleep(0.1)
        assert status == 200 and noticed == [True] and [tick for run, tick in ticks if run == 1] == ["observation-0"]
    finally:
        server.stop()


@pytest.mark.parametrize("streaming", [False, True])
def test_stopping_the_workstation_stops_an_import_at_its_next_observation(tmp_path, monkeypatch, streaming):
    raw = small(recording(*[observation(NOW + 1000 * n) for n in range(40)]))
    checking, noticed = threading.Event(), []

    def first(count):
        if count == 1:
            checking.set()
            # Nothing but the workstation stopping ends this wait early.
            noticed.append(stops[0].wait(10))

    if streaming:
        monkeypatch.setattr(api, "_HEARTBEAT_SECONDS", 0.01)
    stops, ticks = watch(monkeypatch, first)
    before = set(threading.enumerate())
    server = WorkstationServer(home=tmp_path / "home", dist_dir=_dist(tmp_path))
    server.start()
    response = None
    try:
        (serving,) = [t for t in threading.enumerate() if t not in before and t.name == "krellbot-workstation"]
        headers = _loopback_session(server).headers
        conn = http.client.HTTPConnection("127.0.0.1", server.bound_port, timeout=60)
        conn.request("POST", IMPORT, body=raw, headers=headers)
        assert checking.wait(30)
        if streaming:
            response = conn.getresponse()
            assert response.status == 200 and response.read(1) == b" "
    finally:
        server.stop()
    # The server thread ends, so the process can exit. No fixed time: a slow runner only takes longer.
    serving.join(30)
    try:
        response = response or conn.getresponse()
        body = json.loads(response.read())
        assert not serving.is_alive() and noticed == [True] and [tick for _, tick in ticks] == ["observation-0"]
        if streaming:
            # A streamed answer already said 200, so its body names the stop and the status it would have had.
            assert (response.status, body) == (
                200,
                {"error": {"code": "workstation_stopping", "message": STOPPING, "status": 503}},
            )
        else:
            assert (response.status, body["error"]["message"]) == (503, STOPPING)
    finally:
        conn.close()


def test_stopping_the_workstation_ends_an_upload_and_frees_its_place(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    closing = app.state.krellbot.closing
    # Only the workstation stopping can end this stalled upload during the test.
    monkeypatch.setattr(api, "_UPLOAD_IDLE_SECONDS", 600)

    async def stop_during_upload():
        client = Client(small(), size=100, stall=True)
        upload = asyncio.ensure_future(client.request(app, headers))
        while not client.sent and not upload.done():
            await asyncio.sleep(0)
        closing.set()
        # A generous bound, not a timing claim: the upload ends at the next wake, not when it next goes idle.
        done, _ = await asyncio.wait({upload}, timeout=30)
        assert done
        return upload.result()

    assert message(asyncio.run(stop_during_upload())) == (503, STOPPING)
    closing.clear()
    assert post(app, headers, small()) == (200, replay(tape(), exact()))


def test_a_recording_that_fails_its_checks_keeps_its_own_status_however_long_they_take(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    data = recording(observation(NOW), observation(NOW + 1000), observation(NOW + 500))
    client = Client(small(data))
    real, early = replay_module.replay, []

    def slow(*args, **kwargs):
        # The checks outlast many heartbeat intervals. Whitespace must not start before they pass.
        early.append(client.beat.wait(1))
        return real(*args, **kwargs)

    monkeypatch.setattr(api, "_HEARTBEAT_SECONDS", 0.01)
    monkeypatch.setattr(replay_module, "replay", slow)
    assert message(asyncio.run(client.request(app, headers))) == (
        400,
        "Order observations by strictly increasing capture time.",
    )
    assert early == [False] and client.output[:1] == b"{"


def test_a_long_replay_keeps_its_response_alive_and_ends_with_the_small_route_result(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    client, beats = Client(small()), []

    def first(count):
        if count == 1:
            # The first check ends only once the response has started and whitespace has arrived.
            beats.append(client.beat.wait(30))

    monkeypatch.setattr(api, "_HEARTBEAT_SECONDS", 0.01)
    watch(monkeypatch, first)
    status, result = asyncio.run(client.request(app, headers))
    assert beats == [True] and status == 200 and client.output[:1].isspace()
    assert (client.headers["content-type"], client.headers["cache-control"]) == ("application/json", "no-store")
    reference = call(app, PATH, headers, "POST", json.dumps({"recording": tape(), "strategy": exact()}).encode())
    assert (status, result) == (reference[0], reference[2])


@pytest.mark.parametrize("failure", ["workstation_stopping", "replay_failed"])
def test_a_replay_that_fails_after_its_response_began_ends_with_a_refusal(tmp_path, monkeypatch, failure):
    app = _build_app(tmp_path)
    headers = session(app)
    client, seen = Client(small()), []

    def first(count):
        if count == 1:
            seen.append(client.beat.wait(30))
            if failure == "replay_failed":
                raise RuntimeError("an unexpected failure")
            app.state.krellbot.closing.set()
            seen.append(stops[0].wait(30))

    monkeypatch.setattr(api, "_HEARTBEAT_SECONDS", 0.01)
    stops, ticks = watch(monkeypatch, first)
    status, body = asyncio.run(client.request(app, headers))
    assert seen == [True] * (1 if failure == "replay_failed" else 2)
    expected = {
        "workstation_stopping": (STOPPING, 503),
        "replay_failed": ("The prediction request could not be completed.", 500),
    }[failure]
    # The status line already said 200, so the body says what failed and the status it would have had.
    assert status == 200 and client.output[:1].isspace() and [tick for _, tick in ticks] == ["observation-0"]
    assert body == {"error": {"code": failure, "message": expected[0], "status": expected[1]}}
    app.state.krellbot.closing.clear()
    assert post(app, headers, small()) == (200, replay(tape(), exact()))


def test_a_stalled_or_dropped_upload_frees_its_place(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    idle = api._UPLOAD_IDLE_SECONDS
    monkeypatch.setattr(api, "_UPLOAD_IDLE_SECONDS", 0.05)
    stopped = "The recording upload stopped before it finished. Try again."
    assert message(post(app, headers, small(), size=100, stall=True)) == (408, stopped)
    # A slow runner can pause longer than the short wait between two chunks, so only the stalled upload uses it.
    monkeypatch.setattr(api, "_UPLOAD_IDLE_SECONDS", idle)
    assert message(post(app, headers, small(), size=100, cut=2)) == (400, stopped)
    assert post(app, headers, small()) == (200, replay(tape(), exact()))


def test_a_body_without_a_length_is_refused_once_it_passes_the_limit(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    body = small()
    # No Content-Length, so only the bytes received so far can refuse the body.
    monkeypatch.setattr(recording_stream, "MAX_UPLOAD", 1000)
    client = Client(body, size=100)
    assert message(asyncio.run(client.request(app, headers))) == (413, "The submitted data is too large.")
    assert client.reads == 11 < len(body) / 100
    monkeypatch.setattr(recording_stream, "MAX_UPLOAD", len(body) - 1)
    assert message(post(app, headers, body, size=100)) == (413, "The submitted data is too large.")
    monkeypatch.setattr(recording_stream, "MAX_UPLOAD", len(body))
    assert post(app, headers, body, size=100) == (200, replay(tape(), exact()))


def test_an_observation_over_the_token_limit_refuses_the_recording(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    # small() writes each observation exactly as json.dumps does on its own.
    longest = max(len(json.dumps(frame)) for frame in tape()["observations"])
    monkeypatch.setattr(recording_stream, "MAX_TOKEN", longest - 1)
    assert message(post(app, headers, small())) == (400, "Invalid recording or replay strategy.")
    monkeypatch.setattr(recording_stream, "MAX_TOKEN", longest)
    assert post(app, headers, small()) == (200, replay(tape(), exact()))


def test_an_unfinished_observation_stops_the_reader_at_the_token_limit(monkeypatch):
    monkeypatch.setattr(recording_stream, "MAX_TOKEN", 100_000)
    head = json.dumps({"strategy": exact()}).encode() + b"\n"
    # The observation never ends. The reader gives up at the limit instead of buffering to the end of the file.
    body = head + b'{"observations":[{"title":"' + b"x" * 1_000_000
    with (
        pytest.raises(ValueError, match="Recording field too large"),
        recording_stream.read_import(io.BytesIO(body), api._unique_keys),
    ):
        pass


def test_full_temporary_storage_is_reported_as_storage(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)

    class Full(io.BytesIO):
        def write(self, data):
            raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(api.tempfile, "TemporaryFile", Full)
    assert message(post(app, headers, small())) == (503, "Temporary storage for this recording is unavailable.")


def test_a_byte_order_mark_and_tiny_chunks_replay_identically(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    data = tape()
    for frame in data["observations"]:
        frame["market"]["title"] = frame["market"]["yes_label"] = TITLE
    raw = json.dumps({"strategy": exact()}).encode() + b"\n\xef\xbb\xbf" + json.dumps(data, ensure_ascii=False).encode()
    assert post(app, headers, raw, size=5) == (200, replay(data, exact()))


def test_the_observation_count_is_named_and_deep_nesting_is_refused(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    head = json.dumps({"strategy": exact()}).encode() + b"\n"
    many = head + b'{"observations":[' + b"{}," * 10000 + b"{}]}"
    assert message(post(app, headers, many)) == (400, "Supply 2 to 10000 observations.")
    empty = json.dumps(recording(), indent=1).encode()
    assert message(post(app, headers, head + empty)) == (400, "Supply 2 to 10000 observations.")
    for bad in (b"[,]", b"[{},]", b"[{}{}]"):
        trailing = head + json.dumps(recording()).encode().replace(b"[]", bad)
        assert message(post(app, headers, trailing)) == (400, "Invalid recording or replay strategy.")
    deep = head + b'{"observations":[{"book":' + b"[" * 100000 + b"]" * 100000 + b"}]}"
    assert message(post(app, headers, deep)) == (400, "Invalid recording or replay strategy.")


def test_refuses_more_than_fifty_levels_or_ten_thousand_observations():
    data = tape()
    data["observations"][0]["book"]["yes_asks"] *= 51
    with pytest.raises(ValueError, match="depth"):
        replay(data, exact())
    with pytest.raises(ValueError, match="10000"):
        replay(recording(*([observation(NOW)] * 10001)), exact())


def test_capture_still_keeps_twenty_levels_per_side(tmp_path, monkeypatch):
    market = EventContractMarket.from_dict(observation(NOW)["market"])
    deep = [{"price": f"0.{n:02}", "quantity": "1"} for n in range(1, 61)]

    class Deep:
        def get_paper_market(self, market_id):
            return market

        def get_paper_fees(self, market_id):
            return FeeUnavailable("not_recorded")

        def get_book(self, market_id):
            return {"provider": "kalshi", "market_id": market_id, "observed_at_ms": NOW, **dict.fromkeys(SIDES, deep)}

    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr(replay_module, "_provider", lambda provider, transport: Deep())
    monkeypatch.setattr(time, "time_ns", lambda: NOW * 1_000_000)
    book = capture(tmp_path, "kalshi", TICKER, transport=object())["observations"][0]["book"]
    assert [len(book[side]) for side in SIDES] == [20] * 4


def test_paired_simulation_and_capture_still_read_twenty_levels_per_side():
    market = observation(NOW)["market"]
    terms = {
        "market_id": TICKER,
        "rules": "\n\n".join(filter(None, (market["rules_primary"], market["rules_secondary"]))),
        "cutoff_ms": market["close_ts_ms"],
    }

    def reads(levels):
        yield lambda: paired_simulation.recorded_leg("kalshi", terms, deep(observation(NOW), levels), NOW)
        yield lambda: capture_module._terms(recording(deep(observation(NOW), levels)), ("kalshi", TICKER))

    for read in reads(20):
        read()
    for read in reads(21):
        with pytest.raises(ValueError, match="Invalid recorded depth"):
            read()


def test_an_event_experiment_records_as_many_observations_as_a_replay_reads():
    # Most observations of a long replay wait or hold, with no fill.
    document = sample(True, sequence=[row(NOW + 5 * i) for i in range(MAX_FRAMES)])
    assert document["input"]["count"] == MAX_FRAMES
    assert manifest.decode(manifest.canonical(document)) == document


def walk(levels):
    """An exact replay whose one order takes a contract from each of this many levels."""
    request = exact()
    pack = request["pack"]
    pack["risk"].update(
        per_order_contracts=str(levels), per_market_capital="100", per_run_capital="100", max_loss="100"
    )
    request["pack_revision"] = manifest.digest(pack)
    first, later = observation(NOW), observation(NOW + 1000)
    # The first book's best ask sets the order's limit and caps its size.
    # The next book has one contract at each of 50 levels up to that limit.
    first["book"]["yes_asks"][0]["quantity"] = first["book"]["no_bids"][0]["quantity"] = str(MAX_LEVELS)
    later["market"]["price_grid"]["bands"][0]["step"] = "0.001"
    asks = sorted(Decimal("0.5") - Decimal("0.001") * i for i in range(MAX_LEVELS))
    later["book"]["yes_asks"] = [{"price": str(p), "quantity": "1"} for p in asks]
    later["book"]["no_bids"] = [{"price": str(1 - p), "quantity": "1"} for p in reversed(asks)]
    return replay(recording(first, later, observation(NOW + 2000, finalized=True)), request), pack


def experiment(report, pack):
    """Record a replay as a v1 experiment, with one fill for each level its order took."""
    sequence = []
    for event in report["events"]:
        order = event.get("order")
        fills = [
            {
                "side": order["intent"],
                "is_stop": False,
                **{k: manifest.amount(Decimal(f[k])) for k in ("quantity", "price", "fee")},
            }
            for f in (report["account"]["orders"][0]["fills"] if order else [])
        ]
        sequence.append(
            dict(
                row(event["at_ms"]),
                status=event["status"],
                reason=event["reason"],
                intent=order and order["intent"],
                requested=order and manifest.amount(Decimal(order["requested"])),
                fills=fills,
            )
        )
    return manifest.build(
        pack=pack,
        provider=report["provider"],
        market_id=report["market_id"],
        input_sha256=report["sha256"],
        starting_cash=manifest.amount(Decimal(report["account"]["funding"])),
        costs={"fill_model": report["fill_model"], "fee_model": report["fee_model"], "execution": None},
        sequence=sequence,
        ledger_sha256=report["evidence"]["cash_sha256"],
    )


def test_an_experiment_refuses_an_order_that_took_more_levels_than_a_step_holds():
    # Replay reads up to 50 levels from an imported file. A v1 step holds one fill for each of at most 20.
    report, pack = walk(LEVELS)
    assert [len(step["fills"]) for step in experiment(report, pack)["sequence"]] == [0, LEVELS, 0]
    for levels in (LEVELS + 1, MAX_LEVELS):
        report, pack = walk(levels)
        assert len(report["account"]["orders"][0]["fills"]) == levels
        with pytest.raises(ValueError):
            experiment(report, pack)


def test_a_late_out_of_order_observation_refuses_the_tape_and_writes_nothing(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    data = deepcopy(tape())
    data["observations"][-1]["captured_at_ms"] = NOW
    assert post(app, headers, small(data))[0] == 400
    assert not (tmp_path / "ops.sqlite").exists()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as home:
        workload(Path(home), 10000, compare=False)
