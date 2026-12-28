"""Markets compares your own BTC study cases on one common sample through the study routes' machinery (ADR 1308).

The `compare` route answers with `study_comparison.compare` as it is. Like the other study routes, it turns a caller
away before reading a body, reads bounded strict JSON in a worker thread, refuses in fixed words, shares their one
place and writes nothing to the home. It takes cases only, so no study file can supply a score. The study panel's
comparison examples are generated here from the route, so the page cannot drift from it. When an answer changes on
purpose, write the file again from the repository root:
``PYTHONPATH=src:. python -c "from tests.test_study_comparison_workstation import save; save()"``
"""

import asyncio
import contextlib
import json
import re
import sqlite3
import tempfile
import threading
from pathlib import Path

import pytest
from fastapi.responses import JSONResponse

from krellbot.api import predictions, studies
from krellbot.application import cross_market_study, study_comparison, study_transfer
from krellbot.research.holdout_locks import holdout_locks_path
from krellbot.storage.database import StoreError
from tests.test_btc_events import DECISION, NOW, candle, frame, stream
from tests.test_cross_market_study import case, deciding, final, pending, tape
from tests.test_forecast_split import locked_registry
from tests.test_joint_paper_replay import files
from tests.test_markets_read_api import session
from tests.test_ns06_api import _build_app
from tests.test_prediction_large_recording import Client
from tests.test_prediction_run_recovery import Clock, PublicData
from tests.test_study_compares_cases_on_one_common_sample import CASES, GROUPS, sample
from tests.test_study_transfer import PACK_ID, PRIVATE, inputs, lock
from tests.test_study_withholds_event_families import named
from tests.test_study_workstation import (
    BUSY,
    CLOSING,
    INVALID_CASES,
    INVALID_REQUEST,
    ROUTE,
    STOPPED,
    STORAGE,
    TOO_LARGE,
    MiB,
    answer,
    answered,
    cases_text,
    held,
    post,
    refused,
)
from tests.test_study_workstation import workstation as study_workstation

EXAMPLES = Path(__file__).parents[1] / "frontend/src/features/markets/studyComparisonExamples.json"
COMPARE = ROUTE + "compare"
# The comparisons among the examples. Their study digest names the engine release, so it changes with every release.
COMPARED = ("counts", "paths", "withheld", "none", "scores")

workstation = study_workstation


def compared(app, headers, cases=None):
    return answered(post(app, headers, "compare", {"cases": cases_text(cases)}))


def test_the_route_answers_the_librarys_own_comparison_and_keeps_nothing(tmp_path):
    app = _build_app(tmp_path / "home")
    headers = session(app)
    before = files(tmp_path)
    shown = compared(app, headers)
    assert shown == study_comparison.compare(tmp_path / "elsewhere", inputs())
    text = json.dumps(shown)
    assert not any(words in text for words in PRIVATE) and str(tmp_path) not in text
    # Nothing is saved, armed or recorded, in this home or any other.
    assert files(tmp_path) == before


def test_no_study_file_can_supply_a_score(workstation, tmp_path):
    app, headers = workstation
    draft = study_transfer.export(tmp_path / "source", inputs()).decode()
    # A study file is no field of a comparison: refused before its value is read, with or without cases.
    for body in ({"cases": cases_text(), "draft": draft}, {"draft": draft, "cases": cases_text()}, {"draft": draft}):
        assert refused(post(app, headers, "compare", body), 400, "invalid_study_request") == INVALID_REQUEST


def test_the_comparison_refuses_as_a_study_does_in_fixed_words(workstation, tmp_path):
    app, headers = workstation
    before = files(tmp_path)
    for bad in ("{", '[{"CANARY": 1, "CANARY": 2}]', "[NaN]", "[" * 60_000, "\ud800", "{}", "[]", "[1]"):
        assert refused(post(app, headers, "compare", {"cases": bad}), 400, "invalid_study_cases") == INVALID_CASES
    # A contract given twice is no study.
    twice = cases_text([inputs()[0], inputs()[0]])
    assert refused(post(app, headers, "compare", {"cases": twice}), 400, "invalid_study_cases") == INVALID_CASES
    for raw in (b"", b'["CANARY"]', b'{"cases": "[]", "CANARY": 1}', b'{"cases": "[]", "cases": "[]"}'):
        assert refused(post(app, headers, "compare", raw), 400, "invalid_study_request") == INVALID_REQUEST
    assert files(tmp_path) == before
    path = holdout_locks_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{")
    message = refused(post(app, headers, "compare", {"cases": cases_text()}), 503, "holdout_locks_unreadable")
    assert message == "The local holdout locks could not be read, so no study ran."
    path.unlink()
    (tmp_path / "ops.sqlite").write_bytes(b"CANARY: not a database")
    message = refused(post(app, headers, "compare", {"cases": cases_text()}), 503, "forecasts_unavailable")
    assert message == "The local forecast records could not be read, so no study ran."


@pytest.mark.parametrize("failure", [OSError(28, "CANARY"), sqlite3.OperationalError("CANARY"), StoreError("CANARY")])
def test_a_temporary_ledger_that_cannot_be_made_refuses_the_comparison(workstation, monkeypatch, failure):
    app, headers = workstation

    def fails(*args, **kwargs):
        raise failure

    monkeypatch.setattr(cross_market_study, "record", fails)
    assert refused(post(app, headers, "compare", {"cases": cases_text()}), 503, "study_storage_unavailable") == STORAGE


def test_the_comparison_reads_at_most_its_limit_and_its_cases_at_most_their_own(workstation, monkeypatch):
    app, headers = workstation
    # A cases file can hold 24 MiB, and JSON escaping at most doubles it, as for a new study file.
    assert studies._limit("compare") == studies._limit("export") == 48 * MiB + 256
    monkeypatch.setattr(studies, "CASES_BYTES", 2000)
    assert refused(post(app, headers, "compare", b" " * 4256), 400, "invalid_study_request") == INVALID_REQUEST
    assert refused(post(app, headers, "compare", b" " * 4257), 413, "payload_too_large") == TOO_LARGE
    for text in (" " * 2000, "é" * 1000):
        body = json.dumps({"cases": text}, ensure_ascii=False).encode()
        assert refused(post(app, headers, "compare", body), 400, "invalid_study_cases") == INVALID_CASES
    for text in (" " * 2001, "é" * 1001):
        body = json.dumps({"cases": text}, ensure_ascii=False).encode()
        assert refused(post(app, headers, "compare", body), 413, "payload_too_large") == TOO_LARGE

    def sent(declared):
        client = Client(b" " * 10)
        status, body = asyncio.run(client.request(app, [*headers, ("Content-Length", declared)], COMPARE))
        return status, body["error"]["code"], client.reads

    # A declared length over the limit is refused before any body is read, however many digits it has.
    for declared in ("4257", "9" * 5000):
        assert sent(declared) == (413, "payload_too_large", 0)


def test_a_refused_caller_is_turned_away_before_the_comparison_reads_any_body(workstation, monkeypatch):
    served, headers = workstation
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
    bodies = {"too large": b" " * (studies._limit("compare") + 1), "not JSON": b"{", "no case": b'{"cases": "[]"}'}
    for caller, sent in callers.items():
        for kind, raw in bodies.items():
            status, _, body = post(app, sent, "compare", raw)
            assert (status, set(body)) == (403, {"detail"}), (caller, kind)
            assert "http.request" not in taken, (caller, kind)
    assert [post(app, headers, "compare", raw)[0] for raw in bodies.values()] == [413, 400, 400]
    assert "http.request" in taken


def test_reading_the_body_the_comparison_and_its_answer_stay_off_the_event_loop(workstation, monkeypatch):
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
        if isinstance(content, dict) and ("format" in content or "error" in content):
            seen.append(("answer", where()))
        return render(self, content)

    monkeypatch.setattr(studies, "_request", watched("body", studies._request))
    monkeypatch.setattr(study_comparison, "compare", watched("compare", study_comparison.compare))
    monkeypatch.setattr(JSONResponse, "render", rendered)
    assert post(app, headers, "compare", {"cases": cases_text()})[0] == 200
    assert post(app, headers, "compare", {"cases": "{"})[0] == 400
    assert {name for name, _ in seen} == {"body", "compare", "answer"}
    assert {place for _, place in seen} == {"worker thread"}


def holding(monkeypatch):
    """Hold the comparison until released. Returns (started, release, finished)."""
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    real = study_comparison.compare

    def hold(*args):
        started.set()
        try:
            assert release.wait(30)
            return real(*args)
        finally:
            finished.set()

    monkeypatch.setattr(study_comparison, "compare", hold)
    return started, release, finished


async def until_free(app, headers):
    """Compare again until the place is free, within a generous bound, and return that answer."""
    body = json.dumps({"cases": cases_text()}).encode()
    for _ in range(3000):
        after = await Client(body).request(app, headers, COMPARE)
        if after[0] != 409:
            return after
        await asyncio.sleep(0.01)
    return after


def test_one_study_request_runs_at_a_time_and_a_comparison_keeps_the_place_until_it_ends(
    workstation, tmp_path, monkeypatch
):
    app, headers = workstation
    draft = study_transfer.export(tmp_path / "source", inputs()).decode()
    expected = study_comparison.compare(tmp_path / "elsewhere", inputs())
    started, release, finished = holding(monkeypatch)
    comparison = json.dumps({"cases": cases_text()}).encode()
    others = {
        "export": comparison,
        "inspect": json.dumps({"draft": draft}).encode(),
        "verify": json.dumps({"draft": draft, "cases": cases_text()}).encode(),
        "rerun": json.dumps({"draft": draft, "cases": cases_text(), "index": 0}).encode(),
        "compare": comparison,
    }

    async def overlap():
        first = asyncio.ensure_future(Client(comparison).request(app, headers, COMPARE))
        try:
            assert await asyncio.to_thread(started.wait, 30)
            busy = [await Client(body).request(app, headers, ROUTE + action) for action, body in others.items()]
            # A request that ends early, as when the server drops it, does not give back the place.
            first.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await first
            still = await Client(comparison).request(app, headers, COMPARE)
        finally:
            release.set()
        assert await asyncio.to_thread(finished.wait, 30)
        return busy, still, await until_free(app, headers)

    busy, still, after = asyncio.run(overlap())
    refusal = (409, {"error": {"code": "study_busy", "message": BUSY}})
    assert busy == [refusal] * 5 and still == refusal
    assert after == (200, expected)


def test_a_comparison_waits_for_another_study_request_to_end(workstation, tmp_path, monkeypatch):
    app, headers = workstation
    draft = study_transfer.export(tmp_path / "source", inputs()).decode()
    started, release, finished = held(monkeypatch, "verify")
    verify = json.dumps({"draft": draft, "cases": cases_text()}).encode()

    async def overlap():
        first = asyncio.ensure_future(Client(verify).request(app, headers, ROUTE + "verify"))
        try:
            assert await asyncio.to_thread(started.wait, 30)
            busy = await Client(json.dumps({"cases": cases_text()}).encode()).request(app, headers, COMPARE)
        finally:
            release.set()
        assert await asyncio.to_thread(finished.wait, 30)
        await first
        return busy, await until_free(app, headers)

    busy, after = asyncio.run(overlap())
    assert busy == (409, {"error": {"code": "study_busy", "message": BUSY}}) and after[0] == 200


def test_stopping_the_workstation_answers_at_once_and_the_comparison_keeps_its_place_until_it_ends(
    workstation, monkeypatch
):
    app, headers = workstation
    closing = app.state.krellbot.closing
    started, release, finished = holding(monkeypatch)
    comparison = json.dumps({"cases": cases_text()}).encode()

    async def stop_during_comparison():
        request = asyncio.ensure_future(Client(comparison).request(app, headers, COMPARE))
        try:
            assert await asyncio.to_thread(started.wait, 30)
            closing.set()
            # A generous bound, not a timing claim: the request ends at the next wake, not when the comparison ends.
            done, _ = await asyncio.wait({request}, timeout=30)
            assert done and not finished.is_set()
            closing.clear()
            busy = await Client(comparison).request(app, headers, COMPARE)
        finally:
            release.set()
        assert await asyncio.to_thread(finished.wait, 30)
        return request.result(), busy, await until_free(app, headers)

    stopped, busy, after = asyncio.run(stop_during_comparison())
    assert stopped == (503, {"error": {"code": "workstation_stopping", "message": CLOSING}})
    assert busy[0] == 409 and after[0] == 200


def test_a_stalled_or_dropped_comparison_upload_gives_back_its_place(workstation, monkeypatch):
    app, headers = workstation
    body = json.dumps({"cases": cases_text()}).encode()
    monkeypatch.setattr(predictions, "_UPLOAD_IDLE_SECONDS", 0.05)

    def upload(**client):
        # Bounded, so an upload that is never given up fails the test instead of hanging it.
        return asyncio.run(asyncio.wait_for(Client(body, **client).request(app, headers, COMPARE), 30))

    assert upload(size=100, stall=True) == (408, {"error": {"code": "upload_stopped", "message": STOPPED}})
    assert upload(size=100, cut=2) == (400, {"error": {"code": "upload_stopped", "message": STOPPED}})
    monkeypatch.setattr(predictions, "_UPLOAD_IDLE_SECONDS", 60)
    assert upload()[0] == 200


def paths():
    """One case for each way the study shows a decision, each its own contract, in one study."""
    known = [frame(NOW), frame(DECISION), frame(NOW + 1000), final(frame(NOW + 2000))]
    known[1]["market"]["result"] = "yes"
    unpriced = case(market="KXBTC-FIXTURE")
    unpriced["recording"]["source"] = "Fixture"
    locked = case(market="KXBTC-LOCKED")
    locked["pack"]["id"] = PACK_ID
    return [
        case(market="KXBTC-HELPED"),
        case("no", market="KXBTC-FAILED"),
        # The prior equals the probe, so the spot blend changes nothing.
        case(prior="0.60", market="KXBTC-UNCHANGED"),
        case("no", spot=stream(), market="KXBTC-NO-CLOSE"),
        case(market="KXBTC-UNBOUND", reference="unknown"),
        deciding(case(market="KXBTC-PAST-CUTOFF", cutoff_ms=NOW + 900), NOW + 950),
        case(recording=tape(*known), market="KXBTC-KNOWN"),
        case(spot=stream(candle("90", at=DECISION + 1)), market="KXBTC-PUBLISHED-LATE"),
        case(recording=pending()["recording"], market="KXBTC-PENDING"),
        # A fixture recording gives no midpoint, so this case is judged but stays outside the common sample.
        unpriced,
        locked,
    ]


def answers(root):
    """The study panel's comparison examples, each from the route in a home of its own."""
    found = {}
    plain = _build_app(root / "plain")
    mine = session(plain)
    found["counts"] = answer(post(plain, mine, "compare", {"cases": cases_text()}))
    found["scores"] = answer(post(plain, mine, "compare", {"cases": cases_text(sample(CASES, GROUPS))}))
    found["none"] = answer(post(plain, mine, "compare", {"cases": cases_text(paths()[9:10])}))
    found["invalid_cases"] = answer(post(plain, mine, "compare", {"cases": "{}"}))
    lock(root / "locked", PACK_ID)
    locked = _build_app(root / "locked")
    found["paths"] = answer(post(locked, session(locked), "compare", {"cases": cases_text(paths())}))
    # The frozen forecast split withholds TEST: its contract and a sibling in its event family are blocked alike.
    clock = Clock()
    (root / "withheld").mkdir()
    locked_registry(root / "withheld", PublicData(clock), clock)
    withheld = _build_app(root / "withheld")
    cases = [case(market="TEST"), named("TEST"), case(market="TRAIN")]
    found["withheld"] = answer(post(withheld, session(withheld), "compare", {"cases": cases_text(cases)}))
    unreadable = holdout_locks_path(root / "plain")
    unreadable.parent.mkdir(parents=True, exist_ok=True)
    unreadable.write_text("{", encoding="utf-8")
    found["refused"] = answer(post(plain, mine, "compare", {"cases": cases_text()}))
    return found


def without_release(found):
    return {key: {k: v for k, v in value.items() if k != "study_sha256"} for key, value in found.items()}


def save():
    with tempfile.TemporaryDirectory() as root:
        found = answers(Path(root))
    EXAMPLES.write_text(json.dumps(found, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def test_panel_comparison_examples_are_the_workstations_own_answers(tmp_path):
    found = answers(tmp_path)
    assert [found[key]["common"]["spot"]["coverage_only"] for key in COMPARED] == [True, True, True, True, False]
    assert [(row["effect"], row["reason"]) for row in found["paths"]["decisions"]] == [
        ("helped", None),
        ("failed", None),
        ("unchanged", None),
        ("skipped", "no_available_close"),
        ("skipped", "unknown_reference"),
        ("too_late", "past_cutoff"),
        ("too_late", "outcome_known"),
        ("too_late", "late_publication"),
        ("unknown", "no_final"),
        ("helped", None),
        ("blocked", "holdout_overlap"),
    ]
    assert found["paths"]["decisions"][9]["alternatives"]["market"] == {"probability_yes": None, "skip": "no_midpoint"}
    assert [(row["effect"], row["reason"]) for row in found["withheld"]["decisions"]] == [
        ("blocked", "forecast_withheld"),
        ("blocked", "forecast_withheld"),
        ("helped", None),
    ]
    assert [found[key]["common"]["spot"]["n"] for key in COMPARED] == [1, 3, 1, 0, CASES]
    assert [(found[key]["status"], found[key]["body"]["error"]["code"]) for key in ("invalid_cases", "refused")] == [
        (400, "invalid_study_cases"),
        (503, "holdout_locks_unreadable"),
    ]
    kept = json.loads(EXAMPLES.read_text(encoding="utf-8"))
    assert without_release(kept) == without_release(found)
    # The part that names the release keeps its form.
    assert all(re.fullmatch("[0-9a-f]{64}", kept[key]["study_sha256"]) for key in COMPARED)
