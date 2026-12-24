"""Large recording replay. Run this module directly for the 10,000 × 50 acceptance workload."""

import asyncio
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
from krellbot.application.prediction_runs import PredictionRuns
from krellbot.domain.event_contract import EventContractMarket
from krellbot.predictions import recording_stream
from krellbot.predictions import replay as replay_module
from krellbot.predictions.fees import FeeUnavailable
from krellbot.predictions.recording_stream import MAX_UPLOAD
from krellbot.predictions.replay import SIDES, capture, replay
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_record_replay import NOW, PATH, TICKER, observation, recording
from tests.test_tailnet_session_read_only_scope import _dist, _loopback_session

IMPORT = PATH + "/import"
# Multi-byte UTF-8 throughout the file, so reads and chunks split characters.
TITLE = "42 °C — été 🌡 or higher"


def write_recording(stream, count):
    frame = observation(NOW)
    frame["market"]["title"] = frame["market"]["yes_label"] = TITLE
    frame["market"]["price_grid"]["bands"][0]["step"] = "0.001"
    for leg, start in (("yes", 500), ("no", 510)):
        frame["book"][leg + "_asks"] = [
            {"price": str(Decimal(start + 5 * i) / 1000), "quantity": "10"} for i in range(50)
        ]
        other = "no" if leg == "yes" else "yes"
        frame["book"][other + "_bids"] = [
            {"price": str(Decimal(1000 - start - 5 * i) / 1000), "quantity": "10"} for i in range(50)
        ]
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
        self.output = bytearray()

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
        elif message["type"] == "http.response.body":
            self.output.extend(message.get("body", b""))
            if not message.get("more_body"):
                self.finished.set()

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
    stops, ticks = [], []
    leave = threading.Event()
    read_import, command = recording_stream.read_import, PredictionRuns.command

    def read(upload, unique_keys, stop=None):
        stops.append(stop)
        return read_import(upload, unique_keys, stop)

    def tick(self, action, body):
        if action == "tick":
            ticks.append(body["request_id"])
            if len(ticks) == 1:
                # The client leaves during the first check, and the server notices before the next.
                leave.set()
                assert stops[0].wait(30)
        return command(self, action, body)

    monkeypatch.setattr(recording_stream, "read_import", read)
    monkeypatch.setattr(PredictionRuns, "command", tick)
    try:
        post(app, headers, raw, leave=leave)
    finally:
        leave.set()
    assert ticks == ["observation-0"]
    monkeypatch.setattr(PredictionRuns, "command", command)
    status, result = post(app, headers, raw)
    assert status == 200 and len(result["events"]) == 40


def test_a_real_connection_replays_an_import_and_a_client_that_leaves_stops_it(tmp_path, monkeypatch):
    frames = [observation(NOW + 1000 * n) for n in range(40)]
    raw = small(recording(*frames))
    stops, ticks = [], []
    checked = threading.Event()
    read_import, command = recording_stream.read_import, PredictionRuns.command

    def read(upload, unique_keys, stop=None):
        stops.append(stop)
        return read_import(upload, unique_keys, stop)

    def tick(self, action, body):
        if action == "tick":
            ticks.append((len(stops), body["request_id"]))
            if ticks == [(1, "observation-0")]:
                checked.set()
                assert stops[0].wait(10)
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
        assert status == 200 and [tick for run, tick in ticks if run == 1] == ["observation-0"]
    finally:
        server.stop()


def test_a_stalled_or_dropped_upload_frees_its_place(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    monkeypatch.setattr(api, "_UPLOAD_IDLE_SECONDS", 0.05)
    stopped = "The recording upload stopped before it finished. Try again."
    assert message(post(app, headers, small(), size=100, stall=True)) == (408, stopped)
    assert message(post(app, headers, small(), size=100, cut=2)) == (400, stopped)
    assert post(app, headers, small()) == (200, replay(tape(), exact()))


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
