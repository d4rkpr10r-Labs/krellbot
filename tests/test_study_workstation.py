"""Markets creates a frozen BTC study, inspects one made elsewhere, verifies it and reruns one decision.

The four routes call `study_transfer` as it is and answer with what it returns (ADR 1306). They turn a
caller away before reading a body, read bounded strict JSON in a worker thread, refuse in fixed words,
share one place that only the end of a study's thread gives back, and write nothing to the home. The study
panel's example answers are generated here from the same routes, so the page cannot drift from them.
When an answer changes on purpose, write the file again from the repository root:
``PYTHONPATH=src:. python -c "from tests.test_study_workstation import save; save()"``
"""

import asyncio
import contextlib
import json
import re
import sqlite3
import tempfile
import threading
import tracemalloc
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.responses import JSONResponse

from krellbot.api import predictions, studies
from krellbot.application import cross_market_study, study_transfer
from krellbot.predictions.replay import LEVELS
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import holdout_locks_path
from krellbot.storage.database import StoreError
from tests.test_cross_market_study import case
from tests.test_forecast_split import locked_registry
from tests.test_joint_paper_replay import files
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_large_recording import Client
from tests.test_prediction_run_recovery import fixture as recovery_fixture
from tests.test_study_transfer import PACK_ID, PRIVATE, blocked, claim, forge, inputs, lock, reseal, unverifiable

fixture = recovery_fixture
ROUTE = "/api/v1/prediction-study/"
MiB = 1024 * 1024
EXAMPLES = Path(__file__).parents[1] / "frontend/src/features/markets/studyExamples.json"
# What a refusal may say. Each is one of the workstation's public messages.
TOO_LARGE = "The submitted data is too large."
INVALID_REQUEST = "Send one JSON object with the study files as text."
INVALID_DRAFT = "Choose a study file of at most 24 MiB that Krellbot wrote."
INVALID_CASES = "Check the cases: a JSON list of 1 to 128 complete BTC study cases, one per contract."
BUSY = "Another study request is still running."
STOPPED = "The study upload stopped before it finished. Try again."
CLOSING = "The workstation is stopping. Start it again to run the study."
STORAGE = "Temporary storage for this study is unavailable."


@pytest.fixture
def workstation(tmp_path):
    app = _build_app(tmp_path)
    return app, session(app)


@pytest.fixture(scope="module")
def draft(tmp_path_factory):
    """The study file of `inputs()`, made in a home of its own."""
    return study_transfer.export(tmp_path_factory.mktemp("source"), inputs()).decode()


def post(app, headers, action, body):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    extra = [("Content-Type", "application/json"), ("Content-Length", str(len(raw)))]
    return call(app, ROUTE + action, [*headers, *extra], "POST", raw)


def answered(result):
    """The answer of a request that succeeded, which is never cached."""
    status, extra, body = result
    assert (status, extra["cache-control"]) == (200, "no-store"), body
    return body


def refused(result, status, code):
    """A refusal in the shared shape: fixed words under `error`, never cached and never echoing the request."""
    got, extra, body = result
    assert (got, set(body), set(body["error"]), body["error"]["code"]) == (status, {"error"}, {"code", "message"}, code)
    assert extra["cache-control"] == "no-store" and "CANARY" not in json.dumps(body)
    assert body["error"]["message"] in predictions._PUBLIC_MESSAGES
    return body["error"]["message"]


def cases_text(cases=None):
    return json.dumps(inputs() if cases is None else cases)


def test_a_study_made_here_holds_no_input_and_checks_out_in_a_fresh_home(tmp_path):
    sender, receiver = tmp_path / "sender", tmp_path / "receiver"
    app = _build_app(sender)
    headers = session(app)
    before = files(tmp_path)
    created = answered(post(app, headers, "export", {"cases": cases_text()}))
    raw = created["document"].encode()
    # The library's own study file, which any home on this release makes alike, and what it claims.
    assert raw == study_transfer.export(tmp_path / "elsewhere", inputs())
    assert created == {**study_transfer.inspect(raw), "document": created["document"]}
    assert (created["count"], created["blocked"]) == (3, [])
    shown = json.dumps(created)
    assert not any(text in shown for text in PRIVATE) and str(tmp_path) not in shown
    other = _build_app(receiver)
    theirs = session(other)
    assert answered(post(other, theirs, "inspect", {"draft": created["document"]})) == study_transfer.inspect(raw)
    body = {"draft": created["document"], "cases": cases_text()}
    verified = answered(post(other, theirs, "verify", body))
    assert verified == study_transfer.verify(tmp_path / "third", raw, inputs())
    assert (verified["status"], verified["decisions"], verified["fills"], verified["not_run"]) == ("verified", 3, 2, 1)
    disputed = answered(post(other, theirs, "rerun", {**body, "index": 0}))
    assert disputed == study_transfer.rerun(tmp_path / "fourth", raw, inputs(), 0)
    # Both sides of the decision, every alternative, and what a one-decision rerun cannot check.
    assert disputed["status"] == "decision_reproduced" and disputed["draft"] == disputed["local"]
    assert set(disputed["local"]["executions"]) == set(cross_market_study.ALTERNATIVES)
    assert disputed["unchecked"] == ["other_decisions", "effects", "coverage", "common", "study"]
    # Neither home holds a file it did not hold before: nothing is saved, armed or recorded.
    assert files(tmp_path) == before


def forged_engine(document):
    changed = json.loads(document)
    changed["engine"]["version"] = "0.0.1"
    return reseal(changed).decode()


def claimed_first(document):
    """The study file with its first decision in the shape a block writes, as if its home had blocked it."""
    changed = json.loads(document)
    changed["decisions"][0] = claim(changed["decisions"][0])
    return reseal(changed).decode()


CHANGES = {
    "a fill": (lambda d: forge(json.loads(d), "fill").decode(), inputs, 0),
    "a skip": (lambda d: forge(json.loads(d), "skip").decode(), inputs, 1),
    "an outcome": (lambda d: forge(json.loads(d), "outcome").decode(), inputs, 1),
    "another release": (forged_engine, inputs, 0),
    "cases in another order": (lambda d: d, lambda: inputs()[::-1], 0),
    "a case left out": (lambda d: d, lambda: inputs()[:2], 0),
    "a decision the sender says it blocked": (claimed_first, inputs, 0),
}


@pytest.mark.parametrize(("change", "cases", "index"), CHANGES.values(), ids=CHANGES)
def test_every_difference_and_claim_is_the_librarys_own_answer(workstation, tmp_path, draft, change, cases, index):
    app, headers = workstation
    sent = change(draft)
    body = {"draft": sent, "cases": cases_text(cases())}
    expected = study_transfer.verify(tmp_path / "library", sent.encode(), cases())
    assert answered(post(app, headers, "verify", body)) == expected
    assert expected["status"] in ("mismatch", "unverifiable")
    rerun = study_transfer.rerun(tmp_path / "library", sent.encode(), cases(), index)
    assert answered(post(app, headers, "rerun", {**body, "index": index})) == rerun


def test_a_withheld_forecast_stays_withheld_when_a_study_is_made_checked_or_disputed(tmp_path, fixture):
    _, clock, client, _ = fixture
    locked_registry(tmp_path, client, clock)
    app = _build_app(tmp_path)
    headers = session(app)
    cases = [case(market="TRAIN"), case(market="TEST")]
    before = (tmp_path / "ops.sqlite").read_bytes()
    # Made here, the withheld decision is the closed shape a block writes: no forecast, replay or outcome.
    created = answered(post(app, headers, "export", {"cases": cases_text(cases)}))
    row = json.loads(created["document"])["decisions"][1]
    assert created["blocked"] == [1] and row == claim(row, "forecast_withheld")
    # Made elsewhere and checked here, the decision is blocked before anything is compared, with no result.
    elsewhere = study_transfer.export(tmp_path / "source", cases).decode()
    body = {"draft": elsewhere, "cases": cases_text(cases)}
    assert answered(post(app, headers, "verify", body)) == blocked(1, "forecast_withheld")
    assert answered(post(app, headers, "rerun", {**body, "index": 1})) == blocked(1, "forecast_withheld")
    assert answered(post(app, headers, "rerun", {**body, "index": 0}))["status"] == "decision_reproduced"
    # The study file made here gives no other home anything to check about the withheld decision.
    other = _build_app(tmp_path / "unlocked")
    theirs = session(other)
    body = {"draft": created["document"], "cases": cases_text(cases)}
    assert answered(post(other, theirs, "verify", body)) == unverifiable(1, "forecast_withheld")
    assert answered(post(other, theirs, "rerun", {**body, "index": 1})) == unverifiable(1, "forecast_withheld")
    assert (tmp_path / "ops.sqlite").read_bytes() == before


def test_a_holdout_lock_blocks_its_decision_where_it_is_kept_and_nowhere_shows_a_result(tmp_path, draft):
    locked = tmp_path / "locked"
    lock(locked, PACK_ID)
    app = _build_app(locked)
    headers = session(app)
    body = {"draft": draft, "cases": cases_text()}
    assert answered(post(app, headers, "verify", body)) == blocked(0, "holdout_overlap")
    assert answered(post(app, headers, "rerun", {**body, "index": 0})) == blocked(0, "holdout_overlap")
    created = answered(post(app, headers, "export", {"cases": cases_text()}))
    row = json.loads(created["document"])["decisions"][0]
    assert created["blocked"] == [0] and row == claim(row)


def test_unreadable_forecast_records_or_holdout_locks_refuse_with_fixed_words_and_no_result(
    workstation, tmp_path, draft
):
    app, headers = workstation
    body = {"draft": draft, "cases": cases_text()}
    path = holdout_locks_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{")
    message = refused(post(app, headers, "export", {"cases": cases_text()}), 503, "holdout_locks_unreadable")
    assert message == "The local holdout locks could not be read, so no study ran."
    for action, extra in (("verify", {}), ("rerun", {"index": 1})):
        result = answered(post(app, headers, action, {**body, **extra}))
        assert (result["status"], result["reason"], result["index"]) == ("refused", "holdout_locks_unreadable", None)
        assert "draft" not in result and str(tmp_path) not in json.dumps(result)
    path.unlink()
    (tmp_path / "ops.sqlite").write_bytes(b"CANARY: not a database")
    message = refused(post(app, headers, "export", {"cases": cases_text()}), 503, "forecasts_unavailable")
    assert message == "The local forecast records could not be read, so no study ran."
    result = answered(post(app, headers, "verify", body))
    assert (result["status"], result["reason"]) == ("refused", "forecasts_unavailable")


@pytest.mark.parametrize("failure", [OSError(28, "CANARY"), sqlite3.OperationalError("CANARY"), StoreError("CANARY")])
def test_a_temporary_ledger_that_cannot_be_made_refuses_with_fixed_words(workstation, draft, monkeypatch, failure):
    app, headers = workstation

    def fails(*args, **kwargs):
        raise failure

    monkeypatch.setattr(cross_market_study, "record", fails)
    for action, body in (
        ("export", {"cases": cases_text()}),
        ("verify", {"draft": draft, "cases": cases_text()}),
        ("rerun", {"draft": draft, "cases": cases_text(), "index": 0}),
    ):
        assert refused(post(app, headers, action, body), 503, "study_storage_unavailable") == STORAGE


def test_malformed_requests_files_and_cases_are_refused_with_fixed_words(workstation, tmp_path, draft):
    app, headers = workstation
    cases = cases_text()
    goods = {
        "export": {"cases": cases},
        "inspect": {"draft": draft},
        "verify": {"draft": draft, "cases": cases},
        "rerun": {"draft": draft, "cases": cases, "index": 0},
    }
    before = files(tmp_path)
    for action, good in goods.items():
        raw = json.dumps(good).encode()
        first = next(iter(good))
        for name, body in {
            "a repeated field": b'{"CANARY": 1, "CANARY": 2, ' + raw[1:],
            "a field of the request given twice": b'{"' + first.encode() + b'": "", ' + raw[1:],
            "a byte that is not UTF-8": raw.replace(b'": "', b'": "\xffCANARY', 1),
            "NaN": raw.replace(b": ", b': NaN, "CANARY": ', 1),
            "deep nesting": b"[" * 60_000,
            "not an object": b'["CANARY"]',
            "nothing": b"",
            "an extra field": json.dumps({**good, "CANARY": True}).encode(),
            "a missing field": json.dumps({k: v for k, v in good.items() if k != first}).encode(),
            "a file as a JSON value": json.dumps({**good, first: json.loads(good[first])}).encode(),
        }.items():
            assert refused(post(app, headers, action, body), 400, "invalid_study_request") == INVALID_REQUEST, (
                action,
                name,
            )
    rerun = goods["rerun"]
    for index in (True, 0.0, "0", None):
        refused(post(app, headers, "rerun", {**rerun, "index": index}), 400, "invalid_study_request")
    for index in (-1, 3):
        message = refused(post(app, headers, "rerun", {**rerun, "index": index}), 400, "invalid_study_request")
        assert message == "Choose a decision in the study file."
    # A study file that is not one, or that Krellbot did not write as it is, is refused before anything runs.
    genuine = json.loads(draft)
    changed = {**genuine, "decisions": [{**genuine["decisions"][0], "decision_ms": 1}, *genuine["decisions"][1:]]}
    for action in ("inspect", "verify", "rerun"):
        sent = {key: value for key, value in goods[action].items()}
        for bad in ("{", '{"format": "CANARY"}', draft.replace('"format"', '"format":1,"format"', 1), "\ud800", ""):
            message = refused(post(app, headers, action, {**sent, "draft": bad}), 400, "invalid_study_draft")
            assert message == INVALID_DRAFT
        message = refused(
            post(app, headers, action, {**sent, "draft": json.dumps(changed)}), 400, "study_draft_changed"
        )
        assert message == "The study file does not match its own digest."
    # Cases that are not JSON, hold a repeated key or NaN, or that the library refuses. Checked against a study,
    # a list of another length is no refusal: the library names the difference in the number of cases.
    malformed = ("{", '[{"CANARY": 1, "CANARY": 2}]', "[NaN]", "[" * 60_000, "\ud800", "{}")
    for action in ("export", "verify", "rerun"):
        for bad in malformed + (("[]", "[1]") if action == "export" else ()):
            sent = {**goods[action], "cases": bad}
            assert refused(post(app, headers, action, sent), 400, "invalid_study_cases") == INVALID_CASES, (action, bad)
    assert files(tmp_path) == before


def test_each_route_reads_at_most_its_limit_and_each_file_at_most_its_own(workstation, monkeypatch):
    app, headers = workstation
    # A study file can hold the library's own 24 MiB, and so can a cases file. JSON escaping at most doubles them.
    assert studies.DRAFT_BYTES == study_transfer.MAX_BYTES == studies.CASES_BYTES == 24 * MiB
    assert {action: studies._limit(action) for action in studies._FIELDS} == {
        "export": 48 * MiB + 256,
        "inspect": 48 * MiB + 256,
        "verify": 96 * MiB + 256,
        "rerun": 96 * MiB + 256,
        "compare": 48 * MiB + 256,
    }
    monkeypatch.setattr(studies, "DRAFT_BYTES", 1000)
    monkeypatch.setattr(studies, "CASES_BYTES", 2000)
    for action, limit in (("export", 4256), ("inspect", 2256), ("verify", 6256), ("rerun", 6256)):
        # The largest body each route reads is read. One byte more is refused unread.
        assert refused(post(app, headers, action, b" " * limit), 400, "invalid_study_request") == INVALID_REQUEST
        assert refused(post(app, headers, action, b" " * (limit + 1)), 413, "payload_too_large") == TOO_LARGE
    # A file's limit counts its own UTF-8 bytes, inside a body the route reads: "é" is two.
    for field, action, limit, code in (
        ("draft", "inspect", 1000, "invalid_study_draft"),
        ("cases", "export", 2000, "invalid_study_cases"),
    ):
        for text in (" " * limit, "é" * (limit // 2)):
            body = json.dumps({field: text}, ensure_ascii=False).encode()
            refused(post(app, headers, action, body), 400, code)
        for text in (" " * (limit + 1), "é" * (limit // 2 + 1)):
            body = json.dumps({field: text}, ensure_ascii=False).encode()
            assert refused(post(app, headers, action, body), 413, "payload_too_large") == TOO_LARGE


def test_a_body_without_a_length_is_refused_once_it_passes_the_limit(workstation, monkeypatch):
    app, headers = workstation
    monkeypatch.setattr(studies, "CASES_BYTES", 450)
    client = Client(b" " * 10_000, size=100)
    status, body = asyncio.run(client.request(app, headers, ROUTE + "export"))
    assert (status, body["error"]["code"]) == (413, "payload_too_large")
    # Refused at the chunk that passes 1,156 bytes, long before the end of the body.
    assert client.reads == 12


def test_a_declared_length_over_the_limit_is_refused_before_any_body_is_read(workstation, monkeypatch):
    app, headers = workstation
    monkeypatch.setattr(studies, "DRAFT_BYTES", 1000)
    limit = studies._limit("inspect")

    def sent(declared):
        client = Client(b" " * 10)
        status, body = asyncio.run(client.request(app, [*headers, ("Content-Length", declared)], ROUTE + "inspect"))
        return status, body["error"]["code"], client.reads

    # One byte over the limit is refused unread, and so is a length of thousands of digits, never a crash.
    for declared in (str(limit + 1), "9" * 5000, "0" * 5000 + str(limit + 1)):
        assert sent(declared) == (413, "payload_too_large", 0), declared[:12]
    # A length within the limit, with leading zeros or without, is read and meets the body's own checks.
    for declared in (str(limit), "0" * 5000 + "10"):
        status, code, reads = sent(declared)
        assert (status, code) == (400, "invalid_study_request") and reads > 0, declared[:12]


def test_a_body_that_is_not_one_object_of_strings_and_numbers_is_refused_before_any_of_it_is_built(workstation):
    app, headers = workstation
    for raw in (
        b"[" + b",".join([b"{}"] * 10) + b"]",
        b'{"cases": [{}]}',
        b'{"cases": "[]", "more": {"a": 1}}',
        b'{"cases": "[]"} []',
        b'{"cases": "[]", "cases": "[]"}',
        b'{"cases": "[]",}',
    ):
        assert refused(post(app, headers, "export", raw), 400, "invalid_study_request") == INVALID_REQUEST, raw
    # Built, a million empty objects would take tens of megabytes. Refused where the list starts, they take none.
    hostile = bytearray(b'{"cases": "[]", "more": [' + b",".join([b"{}"] * 1_000_000) + b"]}")
    size = len(hostile)
    tracemalloc.start()
    try:
        with pytest.raises(studies._Refusal):
            studies._request(hostile, ("cases",))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 2 * size


def test_a_key_that_is_not_a_field_of_the_request_is_refused_before_its_value_is_read(monkeypatch, tmp_path):
    # The reader calls this when it reads the value -Infinity, which it then refuses.
    read = []

    def constant(name):
        read.append(name)
        raise ValueError(name)

    monkeypatch.setattr(studies, "_constant", constant)
    for raw, fields in (
        (b'{"cases": "[]", "more": -Infinity}', ("cases",)),
        (b'{"more": -Infinity, "cases": "[]"}', ("cases",)),
        # A field of another route is no field of this one.
        (b'{"draft": "d", "index": -Infinity}', ("draft",)),
        # A field given twice is refused when it comes again, as before, and now before its value too.
        (b'{"cases": "[]", "cases": -Infinity}', ("cases",)),
        (b'{"cases": "[]", "cases": "[]"}', ("cases",)),
    ):
        with pytest.raises(studies._Refusal) as refusal:
            studies._request(bytearray(raw), fields)
        assert (refusal.value.status, refusal.value.code, refusal.value.message) == (
            400,
            "invalid_study_request",
            INVALID_REQUEST,
        )
    assert read == []
    # The value of a field of the request is read, and refused when it is -Infinity.
    with pytest.raises(studies._Refusal):
        studies._request(bytearray(b'{"draft": "d", "cases": "[]", "index": -Infinity}'), studies._FIELDS["rerun"])
    assert read == ["-Infinity"]
    # The request's fields are checked before its files, so a file over its limit does not change the refusal.
    monkeypatch.setattr(studies, "DRAFT_BYTES", 4)
    for raw in (b'{"draft": "too large", "more": 1}', b'{"more": 1, "draft": "too large"}'):
        result = studies._work("inspect", tmp_path, bytearray(raw))
        assert (result.status_code, json.loads(result.body)["error"]["code"]) == (400, "invalid_study_request")
    result = studies._work("inspect", tmp_path, bytearray(b'{"draft": "too large"}'))
    assert (result.status_code, json.loads(result.body)["error"]["code"]) == (413, "payload_too_large")


def test_a_body_holds_only_json_whitespace_and_no_raw_control_character_or_byte_order_mark():
    def outcome(raw):
        try:
            return studies._request(bytearray(raw.encode()), ("cases",))
        except studies._Refusal as refusal:
            return refusal.status, refusal.code

    refused = (400, "invalid_study_request")
    # Space, tab, line feed and carriage return may come between any two parts of the object.
    assert outcome(' \t\n\r{ \t\n\r"cases" \t\n\r: \t\n\r"[]" \t\n\r} \t\n\r') == {"cases": "[]"}
    # No other space does, wherever it is, and neither does a byte order mark, at the start or anywhere else.
    parts = ["{", '"cases"', ":", '"[]"', "}"]
    for space in ("\x0b", "\x0c", "\x1c", "\x85", "\xa0", "\u2028", "\u3000", "\ufeff"):
        for at in range(len(parts) + 1):
            assert outcome("".join([*parts[:at], space, *parts[at:]])) == refused, (repr(space), at)
    # A string holds no raw control character: it must be escaped, and escaped it is read.
    for raw in ("\x00", "\x01", "\t", "\n", "\r", "\x1f"):
        assert outcome('{"cases": "[' + raw + ']"}') == refused, repr(raw)
    assert outcome('{"cases": "[\\t\\n\\u0001]"}') == {"cases": "[\t\n\x01]"}


def test_cases_with_more_objects_and_lists_than_the_bound_are_refused_before_they_are_parsed(workstation, monkeypatch):
    app, headers = workstation
    # One for each 16 bytes of the limit.
    assert studies.CASES_CONTAINERS == studies.CASES_BYTES // 16 == 1_572_864
    parsed = []
    real = studies._json
    monkeypatch.setattr(studies, "_json", lambda text: parsed.append(text) or real(text))
    cases = cases_text()
    held = cases.count("{") + cases.count("[")
    monkeypatch.setattr(studies, "CASES_CONTAINERS", held)
    assert answered(post(app, headers, "export", {"cases": cases}))["count"] == 3
    monkeypatch.setattr(studies, "CASES_CONTAINERS", held - 1)
    assert refused(post(app, headers, "export", {"cases": cases}), 400, "invalid_study_cases") == INVALID_CASES
    # Brackets in a string count too, so the count is never smaller than the objects and lists the file holds.
    marked = cases.replace("Private source note", "Private [source] note")
    monkeypatch.setattr(studies, "CASES_CONTAINERS", held)
    assert refused(post(app, headers, "export", {"cases": marked}), 400, "invalid_study_cases") == INVALID_CASES
    assert parsed == [cases]


def test_a_real_cases_file_at_its_densest_holds_far_fewer_objects_and_lists_than_the_bound(workstation, monkeypatch):
    app, headers = workstation
    # The deepest books a recording may hold, written without spaces: the densest a real case gets.
    item = case()

    def level(cents):
        return {"price": str(Decimal(cents) / 100), "quantity": "1"}

    for raw in item["recording"]["observations"]:
        if raw["book"] is not None:
            raw["book"].update(
                yes_bids=[level(50 - n) for n in range(1, LEVELS + 1)],
                yes_asks=[level(50 + n) for n in range(1, LEVELS + 1)],
                no_bids=[level(50 - n) for n in range(1, LEVELS + 1)],
                no_asks=[level(50 + n) for n in range(1, LEVELS + 1)],
            )
    text = json.dumps([item], separators=(",", ":"))
    held = text.count("{") + text.count("[")
    assert len(text.encode()) > 40 * held
    # Scaled to its size, one object or list for each 16 bytes lets it through with room to spare.
    monkeypatch.setattr(studies, "CASES_CONTAINERS", len(text.encode()) // 16)
    assert answered(post(app, headers, "export", {"cases": text}))["count"] == 1


@pytest.mark.parametrize("action", ["export", "inspect", "verify", "rerun"])
def test_a_refused_caller_is_turned_away_before_any_body_is_read(workstation, monkeypatch, action):
    served, headers = workstation
    monkeypatch.setattr(studies, "DRAFT_BYTES", 1000)
    monkeypatch.setattr(studies, "CASES_BYTES", 1000)
    taken = []

    async def app(scope, receive, send):
        async def counted():
            message = await receive()
            taken.append(message["type"])
            return message

        await served(scope, counted, send)

    host, origin, cookie, csrf = headers
    callers = {
        "no CSRF token": [host, origin, cookie],
        "no session": [host, origin, csrf],
        "no origin": [host, cookie, csrf],
        "another origin": [host, ("Origin", "http://evil.example"), cookie, csrf],
        "another host": [("Host", "evil.example"), origin, cookie, csrf],
    }
    bodies = {"too large": b" " * (studies._limit(action) + 1), "not JSON": b"{", "a repeated key": b'{"a": 1, "a": 2}'}
    for caller, sent in callers.items():
        for kind, raw in bodies.items():
            status, _, body = post(app, sent, action, raw)
            assert (status, set(body)) == (403, {"detail"}), (caller, kind)
            assert "http.request" not in taken, (caller, kind)
    # Let in, the same bodies meet their own checks.
    assert [post(app, headers, action, raw)[0] for raw in bodies.values()] == [413, 400, 400]
    assert "http.request" in taken


def test_reading_the_body_the_study_and_each_answer_stay_off_the_event_loop(workstation, draft, monkeypatch):
    app, headers = workstation
    seen = []

    def where():
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return "worker thread"
        return "event loop"

    def watched(name, function):
        def run(*args, **kwargs):
            seen.append((name, where()))
            return function(*args, **kwargs)

        return run

    render = JSONResponse.render

    def rendered(self, content):
        if isinstance(content, dict) and ("status" in content or "error" in content):
            seen.append(("answer", where()))
        return render(self, content)

    monkeypatch.setattr(studies, "_request", watched("body", studies._request))
    for name in ("export", "inspect", "verify", "rerun"):
        monkeypatch.setattr(study_transfer, name, watched(name, getattr(study_transfer, name)))
    monkeypatch.setattr(JSONResponse, "render", rendered)
    body = {"draft": draft, "cases": cases_text()}
    for action, sent in (
        ("export", {"cases": body["cases"]}),
        ("inspect", {"draft": draft}),
        ("verify", body),
        ("rerun", {**body, "index": 0}),
        ("verify", {**body, "cases": "{"}),
    ):
        assert post(app, headers, action, sent)[0] in (200, 400)
    assert {name for name, _ in seen} == {"body", "export", "inspect", "verify", "rerun", "answer"}
    assert {place for _, place in seen} == {"worker thread"}


def held(monkeypatch, name="verify"):
    """Hold the library's ``name`` until released. Returns (started, release, finished)."""
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    real = getattr(study_transfer, name)

    def hold(*args):
        started.set()
        try:
            assert release.wait(30)
            return real(*args)
        finally:
            finished.set()

    monkeypatch.setattr(study_transfer, name, hold)
    return started, release, finished


async def until_free(app, headers, body):
    """Ask again until the place is free, within a generous bound, and return that answer."""
    for _ in range(3000):
        after = await Client(body).request(app, headers, ROUTE + "inspect")
        if after[0] != 409:
            return after
        await asyncio.sleep(0.01)
    return after


def test_one_study_request_runs_at_a_time_and_keeps_its_place_until_its_study_ends(workstation, draft, monkeypatch):
    app, headers = workstation
    started, release, finished = held(monkeypatch)
    verify = json.dumps({"draft": draft, "cases": cases_text()}).encode()
    inspect = json.dumps({"draft": draft}).encode()
    others = {
        "export": json.dumps({"cases": cases_text()}).encode(),
        "inspect": inspect,
        "verify": verify,
        "rerun": json.dumps({"draft": draft, "cases": cases_text(), "index": 0}).encode(),
    }

    async def overlap():
        first = asyncio.ensure_future(Client(verify).request(app, headers, ROUTE + "verify"))
        try:
            assert await asyncio.to_thread(started.wait, 30)
            busy = [await Client(body).request(app, headers, ROUTE + action) for action, body in others.items()]
            runs = await Client().request(app, headers, "/api/v1/prediction-paper/runs", "GET")
            # A request that ends early, as when the server drops it, does not give back the place.
            first.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await first
            still = await Client(inspect).request(app, headers, ROUTE + "inspect")
        finally:
            release.set()
        assert await asyncio.to_thread(finished.wait, 30)
        return busy, runs, still, await until_free(app, headers, inspect)

    busy, runs, still, after = asyncio.run(overlap())
    refusal = (409, {"error": {"code": "study_busy", "message": BUSY}})
    assert busy == [refusal] * 4 and still == refusal and runs[0] == 200
    assert after == (200, study_transfer.inspect(draft.encode()))


def test_stopping_the_workstation_answers_at_once_and_the_study_keeps_its_place_until_it_ends(
    workstation, draft, monkeypatch
):
    app, headers = workstation
    closing = app.state.krellbot.closing
    started, release, finished = held(monkeypatch)
    verify = json.dumps({"draft": draft, "cases": cases_text()}).encode()
    inspect = json.dumps({"draft": draft}).encode()

    async def stop_during_study():
        request = asyncio.ensure_future(Client(verify).request(app, headers, ROUTE + "verify"))
        try:
            assert await asyncio.to_thread(started.wait, 30)
            closing.set()
            # A generous bound, not a timing claim: the request ends at the next wake, not when the study ends.
            done, _ = await asyncio.wait({request}, timeout=30)
            assert done and not finished.is_set()
            closing.clear()
            # The study cannot be interrupted, so it keeps the place until its thread ends.
            busy = await Client(inspect).request(app, headers, ROUTE + "inspect")
        finally:
            release.set()
        assert await asyncio.to_thread(finished.wait, 30)
        return request.result(), busy, await until_free(app, headers, inspect)

    stopped, busy, after = asyncio.run(stop_during_study())
    assert stopped == (503, {"error": {"code": "workstation_stopping", "message": CLOSING}})
    assert busy[0] == 409 and after == (200, study_transfer.inspect(draft.encode()))


def test_a_stalled_dropped_or_stopped_upload_gives_back_its_place(workstation, draft, monkeypatch):
    app, headers = workstation
    body = json.dumps({"draft": draft}).encode()
    idle = predictions._UPLOAD_IDLE_SECONDS
    monkeypatch.setattr(predictions, "_UPLOAD_IDLE_SECONDS", 0.05)

    def upload(**client):
        # Bounded, so an upload that is never given up fails the test instead of hanging it.
        return asyncio.run(asyncio.wait_for(Client(body, **client).request(app, headers, ROUTE + "inspect"), 30))

    assert upload(size=100, stall=True) == (408, {"error": {"code": "upload_stopped", "message": STOPPED}})
    assert upload(size=100, cut=2) == (400, {"error": {"code": "upload_stopped", "message": STOPPED}})
    # Only the workstation stopping can end this stalled upload during the test.
    monkeypatch.setattr(predictions, "_UPLOAD_IDLE_SECONDS", 600)
    closing = app.state.krellbot.closing

    async def stop_during_upload():
        client = Client(body, size=100, stall=True)
        request = asyncio.ensure_future(client.request(app, headers, ROUTE + "inspect"))
        while not client.sent and not request.done():
            await asyncio.sleep(0)
        closing.set()
        done, _ = await asyncio.wait({request}, timeout=30)
        assert done
        return request.result()

    assert asyncio.run(stop_during_upload()) == (503, {"error": {"code": "workstation_stopping", "message": CLOSING}})
    closing.clear()
    monkeypatch.setattr(predictions, "_UPLOAD_IDLE_SECONDS", idle)
    assert upload() == (200, study_transfer.inspect(draft.encode()))


# The parts of an answer that name the engine release, so they change with every release. A difference in the
# release names both releases.
RELEASE = ("study_sha256", "document")


def answer(result):
    status, _, body = result
    return body if status == 200 else {"status": status, "body": body}


def answers(root):
    """The study panel's examples: the documented three cases made, inspected, verified and disputed."""
    found = {}
    sender = _build_app(root / "sender")
    receiver = _build_app(root / "receiver")
    mine, theirs = session(sender), session(receiver)
    cases = cases_text()
    found["created"] = answer(post(sender, mine, "export", {"cases": cases}))
    sent = found["created"]["document"]
    body = {"draft": sent, "cases": cases}
    found["inspected"] = answer(post(receiver, theirs, "inspect", {"draft": sent}))
    found["verified"] = answer(post(receiver, theirs, "verify", body))
    found["reproduced"] = answer(post(receiver, theirs, "rerun", {**body, "index": 0}))
    found["skipped"] = answer(post(receiver, theirs, "rerun", {**body, "index": 1}))
    fill = forge(json.loads(sent), "fill").decode()
    found["fill_mismatch"] = answer(post(receiver, theirs, "verify", {**body, "draft": fill}))
    found["fill_mismatch_rerun"] = answer(post(receiver, theirs, "rerun", {**body, "draft": fill, "index": 0}))
    clock = forge(json.loads(sent), "clock").decode()
    found["clock_mismatch"] = answer(post(receiver, theirs, "verify", {**body, "draft": clock}))
    found["engine_mismatch"] = answer(post(receiver, theirs, "verify", {**body, "draft": forged_engine(sent)}))
    found["input_mismatch"] = answer(post(receiver, theirs, "verify", {**body, "cases": cases_text(inputs()[::-1])}))
    found["cases_mismatch"] = answer(post(receiver, theirs, "verify", {**body, "cases": cases_text(inputs()[:2])}))
    genuine = json.loads(sent)
    changed = {**genuine, "decisions": [{**genuine["decisions"][0], "decision_ms": 1}, *genuine["decisions"][1:]]}
    found["draft_changed"] = answer(post(receiver, theirs, "inspect", {"draft": json.dumps(changed)}))
    found["invalid_draft"] = answer(post(receiver, theirs, "inspect", {"draft": "{}"}))
    found["invalid_cases"] = answer(post(receiver, theirs, "verify", {**body, "cases": "{}"}))
    # The sending home keeps a holdout lock on the first case's spot window: no other home can check it.
    lock(root / "locked", PACK_ID)
    locked = _build_app(root / "locked")
    own = session(locked)
    found["created_blocked"] = answer(post(locked, own, "export", {"cases": cases}))
    claimed = {**body, "draft": found["created_blocked"]["document"]}
    found["unverifiable"] = answer(post(receiver, theirs, "verify", claimed))
    found["unverifiable_rerun"] = answer(post(receiver, theirs, "rerun", {**claimed, "index": 0}))
    # With the third case, or every case, in the locked pack, the sending home blocks two decisions or all three.
    # Another home compares only the decision left, or none.
    for key, chosen in (("two_blocked", (2,)), ("all_blocked", (1, 2))):
        held = inputs()
        for index in chosen:
            held[index]["pack"]["id"] = PACK_ID
        given = cases_text(held)
        made = answer(post(locked, own, "export", {"cases": given}))["document"]
        found[f"inspected_{key}"] = answer(post(receiver, theirs, "inspect", {"draft": made}))
        found[f"unverifiable_{key}"] = answer(post(receiver, theirs, "verify", {"draft": made, "cases": given}))
    # The receiving home keeps that lock: it blocks the decision before anything is compared.
    lock(root / "receiver", PACK_ID)
    found["blocked"] = answer(post(receiver, theirs, "verify", body))
    found["blocked_rerun"] = answer(post(receiver, theirs, "rerun", {**body, "index": 0}))
    holdout_locks_path(root / "receiver").write_text("{", encoding="utf-8")
    found["refused"] = answer(post(receiver, theirs, "verify", body))
    found["refused_export"] = answer(post(receiver, theirs, "export", {"cases": cases}))
    return found


def _without_release(found):
    def kept(value):
        release = RELEASE + (("expected", "actual") if value.get("group") == "engine" else ())
        return {k: v for k, v in value.items() if k not in release}

    return {key: kept(value) for key, value in found.items()}


def save():
    with tempfile.TemporaryDirectory() as root:
        found = answers(Path(root))
    EXAMPLES.write_text(json.dumps(found, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def test_panel_examples_are_the_workstations_own_answers(tmp_path):
    found = answers(tmp_path)
    assert [found[key]["status"] for key in ("verified", "reproduced", "skipped", "unverifiable", "blocked")] == [
        "verified",
        "decision_reproduced",
        "decision_reproduced",
        "unverifiable",
        "blocked",
    ]
    named = ("status", "group", "index", "alternative", "step")
    assert [tuple(found[key][name] for name in named) for key in ("fill_mismatch", "clock_mismatch")] == [
        ("mismatch", "fill", 0, "spot", 1),
        ("mismatch", "clock", 1, None, None),
    ]
    assert [found[key]["group"] for key in ("engine_mismatch", "input_mismatch", "cases_mismatch")] == [
        "engine",
        "input",
        "cases",
    ]
    assert found["refused"]["reason"] == "holdout_locks_unreadable"
    # The answer names only the first decision the file marks blocked. The file's own list names every one.
    many = ("unverifiable", "unverifiable_two_blocked", "unverifiable_all_blocked")
    assert [(found[key]["status"], found[key]["index"], found[key]["reason"]) for key in many] == [
        ("unverifiable", 0, "holdout_overlap")
    ] * 3
    assert [found[key]["blocked"] for key in ("inspected", "inspected_two_blocked", "inspected_all_blocked")] == [
        [],
        [0, 2],
        [0, 1, 2],
    ]
    refusals = ("draft_changed", "invalid_draft", "invalid_cases", "refused_export")
    assert [(found[key]["status"], found[key]["body"]["error"]["code"]) for key in refusals] == [
        (400, "study_draft_changed"),
        (400, "invalid_study_draft"),
        (400, "invalid_study_cases"),
        (503, "holdout_locks_unreadable"),
    ]
    kept = json.loads(EXAMPLES.read_text(encoding="utf-8"))
    assert _without_release(kept) == _without_release(found)
    # The parts that name the release keep their form, and the file agrees with itself.
    assert all(re.fullmatch("[0-9a-f]{64}", kept[key]["study_sha256"]) for key in ("created", "inspected", "verified"))
    assert kept["created"]["study_sha256"] == kept["inspected"]["study_sha256"] == kept["verified"]["study_sha256"]
    for key in ("created", "created_blocked"):
        document = kept[key]["document"].encode()
        assert {**study_transfer.inspect(document), "document": kept[key]["document"]} == kept[key]
        assert manifest.canonical(json.loads(document)) == document
    assert study_transfer.inspect(kept["created"]["document"].encode()) == kept["inspected"]
    engine = kept["engine_mismatch"]
    assert engine["expected"]["version"] == "0.0.1" and engine["expected"] != engine["actual"]
    assert all(set(side) == {"version", "uv_lock_sha256"} for side in (engine["expected"], engine["actual"]))
