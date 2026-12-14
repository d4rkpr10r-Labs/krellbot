"""Large recording replay. Run this module directly for the 10,000 × 50 acceptance workload."""

import asyncio
import json
import tempfile
import time
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.predictions.replay import replay
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_record_replay import NOW, PATH, observation, recording

IMPORT = PATH + "/import"


def write_recording(stream, count):
    frame = observation(NOW)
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
        stream.write(json.dumps(frame).encode())
    stream.write(b"]}")


async def stream_replay(app, headers, stream):
    stream.seek(0)
    output = bytearray()
    status = None
    done = False

    async def receive():
        nonlocal done
        if done:
            return {"type": "http.disconnect"}
        chunk = stream.read(65521)
        done = not chunk
        return {"type": "http.request", "body": chunk, "more_body": not done}

    async def send(msg):
        nonlocal status
        if msg["type"] == "http.response.start":
            status = msg["status"]
        else:
            output.extend(msg.get("body", b""))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": IMPORT,
        "query_string": b"",
        "client": ("127.0.0.1", 1234),
        "server": ("127.0.0.1", 8080),
        "headers": [(key.lower().encode(), val.encode()) for key, val in headers],
    }
    await app(scope, receive, send)
    return status, output


def workload(home, count):
    app = _build_app(home)
    headers = session(app)
    with tempfile.TemporaryFile() as stream:
        write_recording(stream, count)
        size = stream.tell()
        assert size > 2 * 1024**2
        start = time.monotonic()
        status, output = asyncio.run(stream_replay(app, headers, stream))
        elapsed = time.monotonic() - start
    assert status == 200, output[:300]
    result = json.loads(output)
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


def test_chunked_upload_beyond_two_mib_replays_fifty_levels(tmp_path):
    workload(tmp_path, 250)


def test_streaming_framing_has_the_same_hashes_and_security_as_small_replay(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    data = tape()
    strategy = exact()
    expected = replay(data, strategy)
    options = {"strategy": strategy, "recording_sha256": expected["sha256"]}
    contents = json.dumps(dict(reversed(list(data.items()))), indent=2, ensure_ascii=False).encode()
    raw = json.dumps(options, ensure_ascii=False).encode() + b"\n" + contents
    assert call(app, IMPORT, [HOST], "POST", raw)[0] == 403
    assert call(app, IMPORT, headers[:-1], "POST", raw)[0] == 403
    assert call(app, IMPORT, headers, "POST", raw)[2] == expected
    for bad in (
        raw + b"{}",
        raw[:-1],
        raw.replace(b'"observations":', b'"observations":[], "observations":'),
        raw.replace(b'"price":', b'"price":"0.50","price":'),
        raw.replace(b'"strategy":', b'"home":"local","strategy":'),
        raw.replace(expected["sha256"].encode(), b"0" * 64),
        b" " * 65537 + raw,
    ):
        assert call(app, IMPORT, headers, "POST", bad)[0] == 400


def test_refuses_more_than_fifty_levels_or_ten_thousand_observations():
    data = tape()
    data["observations"][0]["book"]["yes_asks"] *= 51
    with pytest.raises(ValueError, match="depth"):
        replay(data, exact())
    with pytest.raises(ValueError, match="10000"):
        replay(recording(*([observation(NOW)] * 10001)), exact())


def test_interrupted_or_duplicate_stream_never_applies_a_partial_tape(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    data = deepcopy(tape())
    data["observations"][-1]["captured_at_ms"] = NOW
    raw = json.dumps({"strategy": exact()}).encode() + b"\n" + json.dumps(data).encode()
    assert call(app, IMPORT, headers, "POST", raw)[0] == 400
    assert not (tmp_path / "ops.sqlite").exists()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as home:
        workload(Path(home), 10000)
