"""Share and check portable experiments through the loopback API (X-10).

Real ASGI requests into two unrelated homes: one makes a draft, the other reads and verifies it. The routes sit
behind the state-change gate, read one bounded JSON object of text fields, run one command at a time in a worker
thread and answer in fixed words that are never cached. Nothing is written to either home. Planted values are
named CANARY.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import threading
from types import SimpleNamespace

import pytest

from krellbot.api import experiments as api
from krellbot.application import experiment_transfer as transfer
from krellbot.application.experiment_verifier import record
from krellbot.research import experiment_manifest as manifest
from tests.test_experiment_manifest import options
from tests.test_experiment_verifier import candles, lock, nothing_runs, rehash
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact, tape
from tests.test_research_trace_fills import _pack

BASE = "/api/v1/experiments/"
JSON = ("Content-Type", "application/json")
REHEARSAL = {"source": "rehearsal"}
SPOT = {"starting_cash": "10000", "fee_bps": "40", "slippage_bps": "5", "slippage_mult": "1"}
CANARY = "CANARY-private-note"
BUSY = {
    "error": {
        "code": "experiment_busy",
        "message": "Another experiment command is still running. Try again when it ends.",
    }
}
STOPPING = {
    "error": {"code": "workstation_stopping", "message": "The workstation is stopping. Start it again, then try again."}
}
STOPPED = {"error": {"code": "upload_stopped", "message": "The upload stopped before it finished. Try again."}}
TOO_LARGE = {
    "error": {"code": "too_large", "message": "Each experiment file can hold at most 24 MiB, and a pack at most 1 MiB."}
}
INVALID_REQUEST = {
    "error": {"code": "invalid_request", "message": "Send one JSON object of text fields, without query parameters."}
}
INVALID_FILE = {"error": {"code": "invalid_file", "message": "The pack and the data must each be one JSON file."}}


def _files(home):
    return {path.relative_to(home).as_posix(): path.read_bytes() for path in sorted(home.rglob("*")) if path.is_file()}


def workstation(home):
    app = _build_app(home)
    return app, [*session(app), JSON]


def post(app, headers, command, body):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return call(app, BASE + command, headers, "POST", raw)


def rehearsal_draft(home):
    """The rehearsal's draft, made by the library alone."""
    pack, data = transfer.sample()
    return transfer.export(record(home, pack, data, starting_cash="10000", costs=options(False))).decode()


class Upload:
    """One request sent in chunks, as a browser sends it. It counts reads, and can stall or drop part way."""

    def __init__(self, body=b"", *, size=65536, stall=False, cut=None):
        self.chunks = [body[start : start + size] for start in range(0, len(body), size)] or [b""]
        self.stall = stall  # the client stops sending before the end of the body
        self.cut = cut  # reads answered before the connection drops
        self.reads = 0
        self.status = None
        self.headers = {}
        self.output = bytearray()

    async def receive(self):
        self.reads += 1
        if self.cut is not None and self.reads > self.cut:
            return {"type": "http.disconnect"}
        if self.reads <= len(self.chunks):
            more = self.reads < len(self.chunks) or self.stall
            return {"type": "http.request", "body": self.chunks[self.reads - 1], "more_body": more}
        if self.stall:
            await asyncio.Event().wait()
        await self.finished.wait()
        return {"type": "http.disconnect"}

    async def send(self, message):
        if message["type"] == "http.response.start":
            self.status = message["status"]
            self.headers = {key.decode(): value.decode() for key, value in message["headers"]}
        elif message["type"] == "http.response.body":
            self.output.extend(message.get("body", b""))
            if not message.get("more_body"):
                self.finished.set()

    async def request(self, app, headers, command, query=b""):
        self.finished = asyncio.Event()
        path = BASE + command
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": query,
            "client": ("127.0.0.1", 1234),
            "server": ("127.0.0.1", 8080),
            "headers": [(key.lower().encode(), value.encode()) for key, value in headers],
        }
        await app(scope, self.receive, self.send)
        return self.status, json.loads(self.output) if self.output else None


def raising(error):
    def fail(*_args, **_kwargs):
        raise error

    return fail


def held(monkeypatch):
    """Hold every draft read in its worker thread until released."""
    started, release = threading.Event(), threading.Event()
    real = transfer.inspect

    def inspect(raw):
        started.set()
        assert release.wait(30)
        return real(raw)

    monkeypatch.setattr(transfer, "inspect", inspect)
    return started, release


async def after_release(app, headers, body):
    """The first answer that is not busy, once a held command was released."""
    for _ in range(3000):
        answer = await Upload(body).request(app, headers, "inspect")
        if answer[0] != 409:
            return answer
        await asyncio.sleep(0.01)
    pytest.fail("the place was never given back")


def test_a_draft_made_on_one_home_is_read_then_verified_on_another_and_neither_home_changes(tmp_path, monkeypatch):
    producer, sender = workstation(tmp_path / "producer")
    receiver, headers = workstation(tmp_path / "receiver")
    before = {home: _files(home) for home in (tmp_path / "producer", tmp_path / "receiver")}

    status, answer_headers, made = post(producer, sender, "export", REHEARSAL)
    assert status == 200 and answer_headers["cache-control"] == "no-store"
    document = made["document"].encode()
    assert made["sha256"] == hashlib.sha256(document).hexdigest()
    # The rehearsal is recorded with research's own costs and carries its synthetic bars.
    body, _ = transfer.attach(document)
    assert body["costs"] == options(False)
    assert made["draft"] == {
        "status": "draft",
        "embedded": True,
        "kind": "spot",
        "count": 50,
        "input_sha256": transfer.SAMPLE_SHA256[1],
        "pack_sha256": transfer.SAMPLE_SHA256[0],
    }

    # Reading runs nothing, and the answer names the exact bytes it read.
    with monkeypatch.context() as patched:
        nothing_runs(patched)
        status, answer_headers, read = post(receiver, headers, "inspect", {"document": made["document"]})
    assert status == 200 and answer_headers["cache-control"] == "no-store"
    assert read == {"sha256": made["sha256"], "draft": made["draft"]}

    status, answer_headers, checked = post(receiver, headers, "verify", {"document": made["document"]})
    assert status == 200 and answer_headers["cache-control"] == "no-store"
    assert checked["sha256"] == made["sha256"]
    result = checked["result"]
    assert (result["status"], result["count"]) == ("verified", 50)
    assert (result["sequence_sha256"], result["ledger_sha256"]) == (body["sequence_sha256"], body["ledger_sha256"])
    assert {home: _files(home) for home in before} == before


def test_a_changed_step_reports_the_first_mismatch_by_its_zero_based_index_and_group(tmp_path):
    producer, sender = workstation(tmp_path / "producer")
    receiver, headers = workstation(tmp_path / "receiver")
    made = post(producer, sender, "export", REHEARSAL)[2]
    body, _ = transfer.attach(made["document"].encode())
    body["sequence"][7]["cash"] = "777"
    forged = transfer.export(rehash(body)).decode()

    status, _, checked = post(receiver, headers, "verify", {"document": forged})

    assert status == 200 and checked["sha256"] == hashlib.sha256(forged.encode()).hexdigest()
    result = checked["result"]
    assert (result["status"], result["group"], result["index"]) == ("mismatch", "cash", 7)
    assert result["expected"]["cash"] == "777" and result["actual"]["cash"] != "777"


@pytest.mark.parametrize("kind", ["spot", "event"])
def test_a_draft_of_local_files_verifies_only_with_files_of_the_same_digests(tmp_path, kind):
    producer, sender = workstation(tmp_path / "producer")
    receiver, headers = workstation(tmp_path / "receiver")
    pack, data = (_pack(), candles()) if kind == "spot" else (exact()["pack"], tape())
    files = {"pack": json.dumps(pack), "data": json.dumps(data)}
    settings = SPOT if kind == "spot" else {}

    status, _, made = post(producer, sender, "export", {"source": kind, **files, **settings})

    assert status == 200
    assert (made["draft"]["embedded"], made["draft"]["kind"]) == (False, "spot" if kind == "spot" else "event_contract")

    def check(**attached):
        status, _, answer = post(receiver, headers, "verify", {"document": made["document"], **attached})
        return status, answer

    assert check() == (400, {"error": {"code": "invalid_draft", "message": "Choose the original pack and input data."}})
    changed = {**files, "data": json.dumps({**data, "note": CANARY})}
    assert check(**changed) == (
        400,
        {"error": {"code": "invalid_draft", "message": "The original pack or data hash does not match."}},
    )
    status, answer = check(**files)
    assert status == 200 and answer["result"]["status"] == "verified"


def test_export_refuses_a_spot_draft_whose_data_overlaps_a_holdout_locked_for_its_pack(tmp_path):
    home = tmp_path / "producer"
    lock(home, 0)
    app, headers = workstation(home)
    before = _files(home)

    status, answer_headers, answer = post(
        app, headers, "export", {"source": "spot", "pack": json.dumps(_pack()), "data": json.dumps(candles()), **SPOT}
    )

    message = "This data overlaps a holdout locked on this workstation, so no draft was made."
    assert (status, answer) == (409, {"error": {"code": "experiment_refused", "message": message}})
    assert answer_headers["cache-control"] == "no-store"
    assert _files(home) == before


def test_a_holdout_locked_on_the_receiving_home_refuses_the_rerun_in_fixed_words(tmp_path, monkeypatch):
    producer, sender = workstation(tmp_path / "producer")
    files = {"pack": json.dumps(_pack()), "data": json.dumps(candles())}
    made = post(producer, sender, "export", {"source": "spot", **files, **SPOT})[2]
    lock(tmp_path / "receiver", 0)
    receiver, headers = workstation(tmp_path / "receiver")
    nothing_runs(monkeypatch)

    status, _, checked = post(receiver, headers, "verify", {"document": made["document"], **files})

    # The library's own words name the pack's id, which is the sender's text, so they never leave.
    assert status == 200
    assert checked["result"] == {
        "status": "refused",
        "group": None,
        "index": None,
        "expected": None,
        "actual": None,
        "reason": "holdout_overlap",
        "message": "This data overlaps a holdout locked on this workstation, so it was not verified.",
    }


def test_every_refusal_has_a_fixed_code_and_words_and_never_echoes_what_was_sent(tmp_path):
    app, headers = workstation(tmp_path)
    draft = rehearsal_draft(tmp_path / "source")
    spot = {"source": "spot", "pack": json.dumps(_pack()), "data": json.dumps(candles()), **SPOT}
    cases = [
        ("export", b'{"source":"rehearsal","source":"rehearsal"}', 400, INVALID_REQUEST),
        ("export", {"source": "rehearsal", "note": CANARY}, 400, INVALID_REQUEST),
        ("export", {"source": CANARY}, 400, INVALID_REQUEST),
        ("export", {"source": "rehearsal", "pack": "{}", "data": "{}"}, 400, INVALID_REQUEST),
        ("export", {"source": "event", "pack": "{}", "data": "{}", **SPOT}, 400, INVALID_REQUEST),
        ("export", b'{"source":["rehearsal"]}', 400, INVALID_REQUEST),
        ("export", b'{"source":"rehearsal","n":1}', 400, INVALID_REQUEST),
        ("export", b'["' + CANARY.encode() + b'"]', 400, INVALID_REQUEST),
        ("export", b"not json " + CANARY.encode(), 400, INVALID_REQUEST),
        ("export", b'\xef\xbb\xbf{"source":"rehearsal"}', 400, INVALID_REQUEST),
        ("inspect", b'{"document":"\\ud800"}', 400, INVALID_REQUEST),
        (
            "export",
            {**spot, "fee_bps": "4.0"},
            400,
            {"error": {"code": "invalid_experiment", "message": "Invalid spot settings."}},
        ),
        (
            "export",
            {**spot, "slippage_mult": "1.0"},
            400,
            {"error": {"code": "invalid_experiment", "message": "Invalid spot settings."}},
        ),
        ("export", {**spot, "pack": "{" + CANARY}, 400, INVALID_FILE),
        ("export", {**spot, "data": '{"a":1,"a":2,"b":"' + CANARY + '"}'}, 400, INVALID_FILE),
        ("export", {**spot, "data": '{"price":NaN}'}, 400, INVALID_FILE),
        # The library reads a pack of the other kind as settings it cannot use.
        (
            "export",
            {"source": "event", "pack": json.dumps(_pack()), "data": json.dumps(candles())},
            400,
            {"error": {"code": "invalid_experiment", "message": "This is a spot pack, not a prediction pack."}},
        ),
        (
            "export",
            {**spot, "pack": json.dumps(exact()["pack"])},
            400,
            {"error": {"code": "invalid_experiment", "message": "This is a prediction pack, not a spot pack."}},
        ),
        (
            "export",
            {**spot, "data": json.dumps({**candles(), "venue": CANARY})},
            400,
            {"error": {"code": "invalid_experiment", "message": "Invalid experiment data."}},
        ),
        (
            "inspect",
            {"document": CANARY},
            400,
            {"error": {"code": "invalid_draft", "message": "Invalid experiment draft."}},
        ),
        (
            "inspect",
            {"document": draft.replace('"status":"', '"status":"' + CANARY, 1)},
            400,
            {"error": {"code": "invalid_draft", "message": "Experiment draft hash mismatch."}},
        ),
        (
            "verify",
            {"document": draft, "pack": json.dumps(_pack()), "data": json.dumps(candles())},
            400,
            {"error": {"code": "invalid_draft", "message": "Use the embedded example without extra attachments."}},
        ),
    ]
    for command, body, status, refusal in cases:
        got, answer_headers, answer = post(app, headers, command, body)
        assert (got, answer) == (status, refusal), (command, body)
        assert answer_headers["cache-control"] == "no-store"
        assert CANARY not in json.dumps(answer)


def test_each_command_is_refused_before_its_body_is_read_unless_every_gate_passes(tmp_path):
    app, headers = workstation(tmp_path)
    host, origin, cookie, csrf, content = headers
    cases = [
        ([("Host", "example.com"), origin, cookie, csrf, content], 403),
        ([host, cookie, csrf, content], 403),
        ([host, ("Origin", "http://example.com"), cookie, csrf, content], 403),
        ([host, origin, csrf, content], 403),
        ([host, origin, cookie, content], 403),
        ([host, origin, cookie, ("X-Krellbot-CSRF", "CANARY"), content], 403),
        ([host, origin, cookie, csrf], 400),
        ([host, origin, cookie, csrf, ("Content-Type", "text/plain")], 400),
        # A declared length is counted before it is converted, so thousands of digits are refused, not a crash.
        ([*headers, ("Content-Length", "9" * 4000)], 413),
    ]
    for command in ("export", "inspect", "verify"):
        for sent, status in cases:
            upload = Upload(json.dumps(REHEARSAL).encode())
            assert asyncio.run(upload.request(app, sent, command))[0] == status, (command, sent)
            assert upload.reads == 0
        upload = Upload(json.dumps(REHEARSAL).encode())
        assert asyncio.run(upload.request(app, headers, command, b"x=1")) == (400, INVALID_REQUEST)
        assert upload.reads == 0


def test_size_limits_hold_while_the_body_arrives_and_before_any_field_is_parsed(tmp_path, monkeypatch):
    app, headers = workstation(tmp_path)
    for field, limit in (("document", 1000), ("pack", 100), ("data", 1000), ("source", 64)):
        monkeypatch.setitem(api._LIMITS, field, limit)
    monkeypatch.setattr(transfer, "inspect", lambda *_args: pytest.fail("a draft was read"))
    monkeypatch.setattr(transfer, "attach", lambda *_args, **_kwargs: pytest.fail("a draft was read"))
    monkeypatch.setattr(api, "_parsed", lambda *_args: pytest.fail("a file was parsed"))

    # Twice the largest fields, as JSON escapes can double them, and a little more for the object itself.
    upload = Upload(json.dumps({"document": "x" * 20_000}).encode(), size=1000)
    assert asyncio.run(upload.request(app, headers, "inspect")) == (413, TOO_LARGE)
    assert upload.reads < 10
    for command, body in [
        ("inspect", {"document": "x" * 1001}),
        ("verify", {"document": "x" * 10, "pack": "x" * 101, "data": "{}"}),
        ("export", {"source": "spot", "pack": "{}", "data": "x" * 1001, **SPOT}),
        ("export", {"source": "spot", "pack": "{}", "data": "{}", **SPOT, "starting_cash": "1" * 65}),
        # Size counts UTF-8 bytes, not characters.
        ("inspect", {"document": "\u00e9" * 501}),
    ]:
        status, answer_headers, answer = post(app, headers, command, body)
        assert (status, answer) == (413, TOO_LARGE), (command, len(json.dumps(body)))
        assert answer_headers["cache-control"] == "no-store"


def test_an_honest_body_that_json_escapes_to_twice_its_size_is_not_too_large(tmp_path, monkeypatch):
    app, headers = workstation(tmp_path)
    monkeypatch.setitem(api._LIMITS, "document", 10_000)

    # Each quote is sent as two bytes, so this body is twice its field, and the field is at its limit.
    status, _, answer = post(app, headers, "inspect", {"document": '"' * 10_000})

    assert (status, answer["error"]["code"]) == (400, "invalid_draft")


def test_a_body_that_is_not_one_flat_object_of_text_is_refused_before_it_is_parsed(tmp_path, monkeypatch):
    app, headers = workstation(tmp_path)
    parsed = []
    monkeypatch.setattr(api, "json", SimpleNamespace(loads=lambda *args, **_kwargs: parsed.append(args)))

    for body in [
        b'{"document":["x"]}',
        b'[{"document":"x"}]',
        b'{"document":"x"}{"document":"x"}',
        # An escaped backslash ends no text, so the brackets after it are outside.
        b'{"document":"\\\\"}[{"a":"b"}]',
        # More quotes than the largest body has.
        json.dumps({"document": "x", **{f"k{n}": "x" for n in range(8)}}).encode(),
    ]:
        assert post(app, headers, "inspect", body)[::2] == (400, INVALID_REQUEST), body
    assert parsed == []


def test_a_file_holding_more_objects_and_arrays_than_a_draft_may_is_refused_as_a_file(tmp_path, monkeypatch):
    app, headers = workstation(tmp_path)
    monkeypatch.setattr(manifest, "_MAX_CONTAINERS", 3)

    body = {"source": "spot", "pack": json.dumps(_pack()), "data": json.dumps(candles()), **SPOT}

    assert post(app, headers, "export", body)[::2] == (400, INVALID_FILE)


def test_only_listed_fixed_words_leave_whatever_the_libraries_or_a_failing_thread_say(tmp_path, monkeypatch, caplog):
    app, headers = workstation(tmp_path)
    draft = rehearsal_draft(tmp_path / "source")
    for command, body, name, code, words in [
        (
            "export",
            REHEARSAL,
            "export",
            "invalid_experiment",
            "Krellbot could not record this experiment. Check the files and the settings.",
        ),
        ("inspect", {"document": draft}, "inspect", "invalid_draft", "Invalid experiment draft."),
        (
            "verify",
            {"document": draft},
            "attach",
            "invalid_draft",
            "Krellbot could not check this draft with these files.",
        ),
    ]:
        with monkeypatch.context() as patched:
            patched.setattr(transfer, name, raising(ValueError(CANARY)))
            assert post(app, headers, command, body)[::2] == (400, {"error": {"code": code, "message": words}})
    # Listed words leave as they are.
    with monkeypatch.context() as patched:
        patched.setattr(manifest, "MAX_BYTES", 5000)
        too_large = {"error": {"code": "invalid_experiment", "message": "Experiment too large."}}
        assert post(app, headers, "export", REHEARSAL)[::2] == (400, too_large)

    # A refusal for a reason this route does not know names none.
    refused = {"status": "refused", "group": None, "index": None, "expected": None, "actual": None}
    with monkeypatch.context() as patched:
        patched.setattr(api, "verify", lambda *_args: {**refused, "reason": CANARY, "message": CANARY})
        status, _, checked = post(app, headers, "verify", {"document": draft})
    message = "This workstation refused the run, so it was not verified."
    assert (status, checked["result"]) == (200, {**refused, "reason": "refused", "message": message})

    # A failure no library promised answers in fixed words, logs only its type, and gives back the place.
    with monkeypatch.context() as patched:
        patched.setattr(transfer, "inspect", raising(RuntimeError(CANARY)))
        status, _, answer = post(app, headers, "inspect", {"document": draft})
    failed = {"error": {"code": "experiment_failed", "message": "The experiment command could not finish. Try again."}}
    assert (status, answer) == (500, failed)
    assert "RuntimeError" in caplog.text and CANARY not in caplog.text
    assert post(app, headers, "inspect", {"document": draft})[0] == 200


def test_one_command_runs_at_a_time_and_keeps_its_place_until_its_thread_ends(tmp_path, monkeypatch):
    app, headers = workstation(tmp_path)
    body = json.dumps({"document": rehearsal_draft(tmp_path / "source")}).encode()
    started, release = held(monkeypatch)

    async def overlap():
        first = asyncio.ensure_future(Upload(body).request(app, headers, "inspect"))
        try:
            assert await asyncio.to_thread(started.wait, 30)
            busy = await Upload(body).request(app, headers, "export")
            first.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await first
            # The cancelled request's thread is still reading, so it still holds the place.
            still = await Upload(body).request(app, headers, "verify")
        finally:
            release.set()
        return busy, still, await after_release(app, headers, body)

    busy, still, after = asyncio.run(overlap())

    assert busy == (409, BUSY) and still == (409, BUSY)
    assert after[0] == 200 and after[1]["draft"]["count"] == 50


def test_stopping_the_workstation_answers_at_once_and_the_place_returns_when_the_work_ends(tmp_path, monkeypatch):
    app, headers = workstation(tmp_path)
    closing = app.state.krellbot.closing
    body = json.dumps({"document": rehearsal_draft(tmp_path / "source")}).encode()
    # Only the workstation stopping can end this stalled upload during the test.
    monkeypatch.setattr(api, "_UPLOAD_IDLE_SECONDS", 600)

    async def stop_during_upload():
        upload = Upload(body, size=100, stall=True)
        request = asyncio.ensure_future(upload.request(app, headers, "inspect"))
        while not upload.reads and not request.done():
            await asyncio.sleep(0)
        closing.set()
        # A generous bound, not a timing claim: the upload ends at the next wake.
        done, _ = await asyncio.wait({request}, timeout=30)
        assert done
        return request.result()

    assert asyncio.run(stop_during_upload()) == (503, STOPPING)
    closing.clear()
    started, release = held(monkeypatch)

    async def stop_during_work():
        request = asyncio.ensure_future(Upload(body).request(app, headers, "inspect"))
        try:
            assert await asyncio.to_thread(started.wait, 30)
            closing.set()
            done, _ = await asyncio.wait({request}, timeout=30)
            assert done
            closing.clear()
            busy = await Upload(body).request(app, headers, "inspect")
        finally:
            closing.clear()
            release.set()
        return request.result(), busy, await after_release(app, headers, body)

    stopped, busy, after = asyncio.run(stop_during_work())

    assert stopped == (503, STOPPING) and busy == (409, BUSY)
    assert after[0] == 200


def test_an_upload_that_stops_part_way_answers_in_fixed_words_and_gives_back_its_place(tmp_path, monkeypatch):
    app, headers = workstation(tmp_path)
    body = json.dumps({"document": rehearsal_draft(tmp_path / "source")}).encode()

    assert asyncio.run(Upload(body, size=100, cut=2).request(app, headers, "inspect")) == (400, STOPPED)
    monkeypatch.setattr(api, "_UPLOAD_IDLE_SECONDS", 0.05)
    assert asyncio.run(Upload(body, size=100, stall=True).request(app, headers, "inspect")) == (408, STOPPED)

    status, answer = asyncio.run(Upload(body).request(app, headers, "inspect"))
    assert status == 200 and answer["draft"]["count"] == 50
