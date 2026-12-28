"""A watched contract's archived range exports only as checked, importable bytes, and never past a withheld outcome."""

import asyncio
import json
import sqlite3
import tempfile
import threading
import time
from contextlib import closing
from hashlib import sha256

import pytest

from krellbot.api import watch_recording as route
from krellbot.api.watch_recording import _REFUSALS
from krellbot.application import watch_recording
from krellbot.application.capture import CaptureService, _terms
from krellbot.application.forecast_split import FrozenSplit
from krellbot.application.observation_store import ObservationStore
from krellbot.application.watchlist import change_watchlist, watch_path
from krellbot.predictions import replay
from krellbot.predictions.recording_stream import MAX_UPLOAD
from krellbot.predictions.replay import LEVELS
from tests import test_prediction_market_workflow as events
from tests import test_prediction_run_recovery as recovery
from tests.test_forecast_lock_interrupted_archive import leave_hot_journal
from tests.test_forecast_split import locked_registry, save_family_limits
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact
from tests.test_prediction_large_recording import TITLE, Client, deep, post
from tests.test_prediction_record_replay import NOW, PATH, TICKER, observation, recording

URL = "/api/v1/prediction-watchlist"
KEY = {"provider": "kalshi", "market_id": TICKER}
workstation = events.workstation
fixture = recovery.fixture


class Browser:
    """One request as a browser sends it: the body, then the connection stays open until the answer ends.

    ``leave`` (a threading.Event) makes the client leave once it is set. ``reading`` is awaited for each block
    of the answer before the client takes it, as a slow or stalled reader would.
    """

    def __init__(self, raw, *, leave=None, reading=None):
        self.raw, self.leave, self.reading = raw, leave, reading
        self.sent = False
        self.status, self.headers, self.output = 500, [], bytearray()

    async def receive(self):
        if not self.sent:
            self.sent = True
            return {"type": "http.request", "body": self.raw, "more_body": False}
        while not (self.leave.is_set() if self.leave is not None else self.ended.is_set()):
            await asyncio.sleep(0.01)
        return {"type": "http.disconnect"}

    async def send(self, message):
        if message["type"] == "http.response.start":
            self.status = message["status"]
            self.headers = [(key.decode("latin-1"), value.decode("latin-1")) for key, value in message["headers"]]
        elif message["type"] == "http.response.body":
            if self.reading is not None:
                await self.reading(message)
            self.output += message.get("body", b"")
            if not message.get("more_body"):
                self.ended.set()

    def run(self, app, headers, query=""):
        async def call():
            self.ended = asyncio.Event()
            path = URL + "/recording"
            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "http",
                "path": path,
                "raw_path": path.encode(),
                "query_string": query.removeprefix("?").encode(),
                "server": ("127.0.0.1", 8080),
                "client": ("127.0.0.1", 12345),
                "headers": [(key.lower().encode("latin-1"), value.encode("latin-1")) for key, value in headers],
                "root_path": "",
            }
            await app(scope, self.receive, self.send)

        asyncio.run(call())
        return self.status, self.headers, bytes(self.output), []


def request(app, headers, payload, query="", **client):
    return Browser(json.dumps(payload).encode(), **client).run(app, headers, query)


def answer(app, headers, payload):
    status, head, raw, _ = request(app, headers, payload)
    assert dict(head)["cache-control"] == "no-store"
    return status, json.loads(raw)


def refusal(app, headers, payload, query=""):
    """The status and code of a refusal, which carries only its fixed message: no path, title or exception text."""
    status, head, raw, _ = request(app, headers, payload, query)
    assert dict(head)["cache-control"] == "no-store"
    error = json.loads(raw)["error"]
    assert _REFUSALS[error["code"]] == (status, error["message"])
    return status, error["code"]


def save(home, key=KEY):
    change_watchlist(home, {**key, "action": "save", "title": "private label"})


def add(home, at, *, gap=None, edit=None, market=TICKER, timeout=5.0):
    """Archive one capture of ``market`` as a capture pass stores it. With ``timeout=0`` it never waits for a lock."""
    data = recording(observation(at))
    data["market_id"] = data["observations"][0]["market"]["id"]["market_ticker"] = market
    if edit:
        edit(data)
    _, close, rules = _terms(data, ("kalshi", market))
    store = ObservationStore(home, timeout=timeout)
    store.append(
        "kalshi",
        market,
        observed_ms=at,
        sample=data,
        rules_digest=rules,
        expires_ms=close,
        next_due_ms=at + 15000,
        gap=gap,
    )
    return store.path


def in_event(event, **market):
    def edit(data):
        data["observations"][0]["market"].update(event_ticker=event, **market)

    return edit


def pin(meta):
    return {k: meta[k] for k in (*KEY, "first_sequence", "last_sequence", "sha256")}


def preview(app, headers, raw):
    """What main's recording preview reads from the file, sent as a browser sends it."""
    return asyncio.run(Client(raw).request(app, headers, PATH + "/preview"))


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_capture_preview_restart_export_and_exact_replay(tmp_path, workstation, provider):
    app, headers, venues = workstation
    key = {"provider": provider, "market_id": TICKER if provider == "kalshi" else "123"}
    save(tmp_path, key)
    for _ in range(2):
        status, _, outcome = call(app, URL + "/capture", headers, "POST", json.dumps({provider: 1}).encode())
        assert status == 200 and outcome["captured"] == 1
        venues.ms += 15001
    reads = len(venues.calls)
    status, meta = answer(app, headers, key)
    assert status == 200
    assert meta["observation_count"] == meta["book_count"] == meta["last_sequence"] == 2
    assert meta["first_sequence"] == 1 and meta["latest_sequence"] == 2 and meta["boundary"] == "archive_start"
    assert len(meta["rules_sha256"]) == 64
    assert bool(meta["native_sha256"]) == (provider == "polymarket")
    restarted = _build_app(tmp_path)
    token = session(restarted)
    status, head, raw, _ = request(restarted, token, pin(meta))
    head = dict(head)
    assert status == 200 and head["cache-control"] == "no-store"
    assert head["x-recording-sha256"] == meta["sha256"] and head["content-disposition"].startswith("attachment")
    assert len(raw) == meta["bytes"] == int(head["content-length"]) and sha256(raw).hexdigest() == meta["sha256"]
    assert b"private label" not in raw
    assert json.loads(raw) == CaptureService(tmp_path).recording(provider, key["market_id"])
    # Main's preview of the file reports the bytes, digest, counts and times this review reported.
    previewed = preview(restarted, token, raw)
    assert previewed == (200, {field: meta[field] for field in previewed[1]})
    saved = exact()
    saved["pack"]["market"] = key
    saved["pack_revision"] = sha256(
        json.dumps(saved["pack"], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    options = {"strategy": saved, "recording_sha256": meta["sha256"]}
    status, result = post(restarted, token, json.dumps(options).encode() + b"\n" + raw)
    assert status == 200
    assert result["evidence"]["kind"] == "exact" and result["pack_sha256"] == saved["pack_revision"]
    assert result["evidence"]["recording_sha256"] == meta["sha256"]
    # The 2 MiB JSON route parses the same file and computes the same recording digest.
    small = call(restarted, PATH, token, "POST", json.dumps({**options, "recording": json.loads(raw)}).encode())[2]
    assert small["evidence"] == result["evidence"]
    assert not (tmp_path / "ops.sqlite").exists() and len(venues.calls) == reads


def test_explicit_slice_does_not_follow_the_head_or_bridge_gaps(tmp_path):
    save(tmp_path)
    app = _build_app(tmp_path)
    headers = session(app)
    add(tmp_path, NOW)
    add(tmp_path, NOW + 15000)
    proof = pin(answer(app, headers, KEY)[1])
    add(tmp_path, NOW + 60000, gap="missed_interval")
    add(tmp_path, NOW + 75000)
    latest = answer(app, headers, KEY)[1]
    assert latest["first_sequence"] == 3 and latest["boundary"] == "capture_gap"
    assert refusal(app, headers, {**KEY, "first_sequence": 2, "last_sequence": 4}) == (409, "capture_gap")
    assert refusal(app, headers, {**KEY, "first_sequence": 3, "last_sequence": 5}) == (409, "capture_gap")
    assert sha256(request(app, headers, proof)[2]).hexdigest() == proof["sha256"]
    assert refusal(app, headers, {**proof, "sha256": "0" * 64}) == (409, "recording_changed")
    add(tmp_path, NOW + 90000, edit=lambda d: d["observations"][0]["market"].update(rules_primary="revised"))
    assert answer(app, headers, KEY)[1]["boundary"] == "terms_changed"
    assert refusal(app, headers, {**KEY, "first_sequence": 4, "last_sequence": 5}) == (409, "terms_changed")


def test_session_body_and_watch_are_checked_before_the_archive(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    # The session gate comes first, so a large body from outside the session is never read.
    assert request(app, [HOST], {"pad": "x" * 5000})[0] == request(app, headers[:-1], KEY)[0] == 403
    assert request(app, headers, {**KEY, "pad": "x" * 2000})[0] == 413
    assert refusal(app, headers, KEY) == (404, "watch_not_found") and not ObservationStore.exists(tmp_path)
    save(tmp_path)
    assert refusal(app, headers, KEY) == (404, "observations_not_found") and not ObservationStore.exists(tmp_path)
    add(tmp_path, NOW)
    for bad in (
        {"sha256": "0" * 64},
        {"first_sequence": True, "last_sequence": 1},
        {"first_sequence": 2, "last_sequence": 1},
        {"first_sequence": 1, "last_sequence": 10001},
        {"first_sequence": 1, "last_sequence": 1, "sha256": "A" * 64},
        {"path": "private"},
        {"provider": "spot-kraken"},
    ):
        assert refusal(app, headers, {**KEY, **bad}) == (400, "invalid_request")
    assert refusal(app, headers, KEY, "?market_id=other") == (400, "invalid_request")
    proof = pin(answer(app, headers, KEY)[1])
    change_watchlist(tmp_path, {**KEY, "action": "remove"})
    assert refusal(app, headers, proof) == refusal(app, headers, KEY) == (404, "watch_not_found")


def test_a_withheld_forecast_withholds_its_market_and_every_market_its_event_group_names(tmp_path, fixture):
    _, clock, client, _ = fixture
    _, _, locked = locked_registry(tmp_path, client, clock)
    app = _build_app(tmp_path)
    headers = session(app)
    # The test forecast's market, another market in its event, the training market and an unrelated market.
    for market, event in (("TEST", "TEST"), (TICKER, "TEST"), ("TRAIN", "TRAIN"), ("OTHER", "KXTEST-26DEC")):
        save(tmp_path, {"provider": "kalshi", "market_id": market})
        for at in (NOW, NOW + 15000):
            add(tmp_path, at, market=market, edit=in_event(event))

    def status(market, **fields):
        return answer(app, headers, {"provider": "kalshi", "market_id": market, **fields})[0]

    assert refusal(app, headers, {**KEY, "market_id": "TEST"}) == (409, "forecast_withheld")
    assert refusal(app, headers, KEY) == (409, "forecast_withheld")
    assert refusal(app, headers, {**KEY, "first_sequence": 1, "last_sequence": 2}) == (409, "forecast_withheld")
    assert status("TRAIN") == status("OTHER") == 200
    # A refusal that would describe the range answers withheld first.
    add(tmp_path, NOW + 30000, edit=in_event("TEST", rules_primary="revised"))
    assert refusal(app, headers, {**KEY, "first_sequence": 1, "last_sequence": 3}) == (409, "forecast_withheld")
    # A family link saved after the lock joins another event to the withheld group, as the split joins them.
    link = {"events": ["kalshi:TEST", "kalshi:KXTEST-26DEC"], "max_loss": {"USD": "1"}, "max_markets": 1}
    save_family_limits(tmp_path, 0, [link])
    assert refusal(app, headers, {**KEY, "market_id": "OTHER"}) == (409, "forecast_withheld")
    assert status("TRAIN") == 200
    FrozenSplit(tmp_path).reveal(locked["sha256"])
    assert status("TEST") == status(TICKER, first_sequence=1, last_sequence=2) == status("OTHER") == 200


def test_a_market_that_left_or_joined_a_withheld_event_stays_withheld_for_every_range(tmp_path, fixture):
    _, clock, client, _ = fixture
    _, _, locked = locked_registry(tmp_path, client, clock)
    app = _build_app(tmp_path)
    headers = session(app)
    left, joined = ({"provider": "kalshi", "market_id": market} for market in ("LEFT", "JOINED"))
    for key, path in ((left, ("TEST", "TEST", "KXOTHER", "KXOTHER")), (joined, ("KXOTHER", "KXOTHER", "TEST", "TEST"))):
        save(tmp_path, key)
        for index, event in enumerate(path):
            add(tmp_path, NOW + 15000 * index, market=key["market_id"], edit=in_event(event))
    for key in (left, joined):
        # Every archived row counts, whatever the range: the latest run, either side of the move, or past the latest.
        for fields in ({}, *({"first_sequence": a, "last_sequence": b} for a, b in ((1, 2), (3, 4), (3, 9)))):
            assert refusal(app, headers, {**key, **fields}) == (409, "forecast_withheld")
    FrozenSplit(tmp_path).reveal(locked["sha256"])
    for key in (left, joined):
        status, meta = answer(app, headers, key)
        assert status == 200 and (meta["first_sequence"], meta["boundary"]) == (3, "terms_changed")
        assert refusal(app, headers, {**key, "first_sequence": 3, "last_sequence": 9}) == (409, "capture_gap")


@pytest.mark.parametrize(
    ("removed", "events"),
    [("", ("TEST", "TEST", "TEST", "KXOTHER", "KXOTHER")), ("WHERE sequence >= 2", ("TEST",))],
    ids=["another history", "trimmed"],
)
def test_an_archive_replaced_during_the_check_is_read_again_in_full(tmp_path, fixture, monkeypatch, removed, events):
    _, clock, client, _ = fixture
    locked_registry(tmp_path, client, clock)
    save(tmp_path)
    for index in range(3):
        path = add(tmp_path, NOW + 15000 * index, edit=in_event("KXOTHER"))
    staged = watch_recording._stage

    def replaced(home, *args):
        # After the first holdout read, the market's rows change. Another history starts later; a trimmed one
        # keeps its first row. Either now names the withheld event in rows that a read of later rows would skip.
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DELETE FROM observation_v1 " + removed)
        start = NOW + 60000 if not removed else NOW + 15000
        for index, event in enumerate(events):
            add(tmp_path, start + 15000 * index, edit=in_event(event))
        return staged(home, *args)

    monkeypatch.setattr(watch_recording, "_stage", replaced)
    with tempfile.TemporaryFile() as stream, pytest.raises(watch_recording.Refused) as refused:
        watch_recording.prepare(tmp_path, dict(KEY), stream, threading.Event())
    assert refused.value.code == "forecast_withheld"


@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE observation_v1 SET rules_digest=printf('%064d', 0) WHERE sequence=1",
        "UPDATE observation_v1 SET rules_digest=NULL WHERE sequence=1",
        """UPDATE observation_v1 SET sample='{"source":"Fixture",' || substr(sample,2) WHERE sequence=1""",
        "UPDATE observation_v1 SET sample=CAST(x'ff' AS TEXT) WHERE sequence=1",
    ],
    ids=["terms digest", "no terms digest", "duplicate field", "not UTF-8"],
)
def test_an_archived_event_that_cannot_be_proven_withholds_the_market_while_sealed(tmp_path, fixture, damage):
    _, clock, client, _ = fixture
    _, _, locked = locked_registry(tmp_path, client, clock)
    save(tmp_path)
    for index in range(3):
        path = add(tmp_path, NOW + 15000 * index, edit=in_event("KXOTHER"))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(damage)
    app = _build_app(tmp_path)
    headers = session(app)
    # The first row might name a withheld event, so no range of the market leaves while the holdout is sealed.
    assert refusal(app, headers, {**KEY, "first_sequence": 2, "last_sequence": 3}) == (409, "forecast_withheld")
    FrozenSplit(tmp_path).reveal(locked["sha256"])
    assert answer(app, headers, {**KEY, "first_sequence": 2, "last_sequence": 3})[0] == 200
    assert refusal(app, headers, {**KEY, "first_sequence": 1, "last_sequence": 3}) == (409, "observation_unverifiable")


def test_a_capture_pass_commits_between_any_two_statements_of_the_holdout_scan(tmp_path, fixture, monkeypatch):
    _, clock, client, _ = fixture
    locked_registry(tmp_path, client, clock)
    save(tmp_path)
    for index in range(5):
        add(tmp_path, NOW + 15000 * index, edit=in_event("KXOTHER"))
    monkeypatch.setattr(watch_recording, "SCAN_ROWS", 1, raising=False)
    ranged, commits, before = watch_recording._range, [], []

    class Committing:
        def is_set(self):
            # Asked before each statement of the scan and each observation of the range. A capture pass that never
            # waits commits its next observation there, so no statement holds the archive across that point.
            add(tmp_path, NOW + 15000 * (10 + len(commits)), edit=in_event("KXOTHER"), timeout=0)
            commits.append(True)
            return False

    def counted(db, key, body):
        before.append(len(commits))
        return ranged(db, key, body)

    monkeypatch.setattr(watch_recording, "_range", counted)
    with tempfile.TemporaryFile() as stream:
        meta, _ = watch_recording.prepare(
            tmp_path, {**KEY, "first_sequence": 1, "last_sequence": 5}, stream, Committing()
        )
    assert meta["observation_count"] == 5
    # Every archived row was read, one statement each, before anything about the range, and each let a capture in.
    assert before == [5] and len(commits) > 10


def test_a_market_with_more_terms_than_the_scan_holds_is_withheld_while_sealed(tmp_path, fixture, monkeypatch):
    _, clock, client, _ = fixture
    _, _, locked = locked_registry(tmp_path, client, clock)
    save(tmp_path)
    add(tmp_path, NOW, edit=in_event("KXOTHER", rules_primary="Earlier terms."))
    add(tmp_path, NOW + 15000, edit=in_event("KXOTHER"))
    app = _build_app(tmp_path)
    headers = session(app)
    assert answer(app, headers, KEY)[0] == 200
    monkeypatch.setattr(watch_recording, "MAX_TERMS", 1, raising=False)
    assert refusal(app, headers, KEY) == (409, "forecast_withheld")
    FrozenSplit(tmp_path).reveal(locked["sha256"])
    assert answer(app, headers, KEY)[0] == 200


def test_the_terms_digest_a_capture_stores_is_its_own_and_changes_with_its_event(tmp_path, workstation):
    app, headers, venues = workstation
    save(tmp_path)
    for _ in range(2):
        assert call(app, URL + "/capture", headers, "POST", b'{"kalshi":1}')[2]["captured"] == 1
        venues.ms += 15001
    with closing(sqlite3.connect(ObservationStore(tmp_path).path)) as db:
        rows = db.execute("SELECT rules_digest, sample FROM observation_v1").fetchall()
    key = tuple(KEY.values())
    assert len(rows) == 2 and all(digest == _terms(json.loads(sample), key)[2] for digest, sample in rows)
    moved = json.loads(rows[0][1])
    moved["observations"][0]["market"]["event_ticker"] = "KXOTHER"
    assert _terms(moved, key)[2] != rows[0][0]


def test_unreadable_forecast_records_refuse_while_a_holdout_could_withhold(tmp_path, fixture):
    _, clock, client, _ = fixture
    locked_registry(tmp_path, client, clock)
    save(tmp_path)
    add(tmp_path, NOW)
    app = _build_app(tmp_path)
    headers = session(app)
    assert answer(app, headers, KEY)[0] == 200
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        db.execute("UPDATE forecast_holdout_v1 SET digest='0'")
    assert refusal(app, headers, KEY) == (503, "forecasts_unavailable")


@pytest.mark.parametrize(
    ("damage", "code"),
    [
        ("clock", "observation_unverifiable"),
        ("terms", "observation_unverifiable"),
        ("unknown", "observation_unverifiable"),
        ("duplicate", "observation_unverifiable"),
        ("not UTF-8", "observation_unverifiable"),
        ("credentials", "private_content"),
        ("path", "private_content"),
        ("missing", "capture_gap"),
    ],
)
def test_unverifiable_archive_cannot_become_portable(tmp_path, damage, code):
    app = _build_app(tmp_path)
    headers = session(app)
    save(tmp_path)

    def edit(data):
        if damage == "unknown":
            data["observations"][0]["market"]["notes"] = "private"
        elif damage == "credentials":
            data["observations"][0]["market"]["rules_primary"] = "Bearer secret_token"
        elif damage == "path":
            data["observations"][0]["market"]["title"] = "/home/operator/private"

    path = add(tmp_path, NOW, edit=edit)
    with closing(sqlite3.connect(path)) as db, db:
        if damage == "clock":
            db.execute("UPDATE observation_v1 SET observed_ms=observed_ms+1")
        elif damage == "terms":
            db.execute("UPDATE observation_v1 SET rules_digest='invalid'")
        elif damage == "duplicate":
            db.execute("""UPDATE observation_v1 SET sample='{"source":"Fixture",' || substr(sample,2)""")
        elif damage == "not UTF-8":
            db.execute("UPDATE observation_v1 SET sample=CAST(x'ff' AS TEXT)")
        elif damage == "missing":
            db.execute("UPDATE observation_v1 SET sample=NULL, gap='read_failed'")
    assert refusal(app, headers, KEY) == (409, code)


@pytest.mark.parametrize("retained", [True, False])
def test_latest_contiguous_capture_recovers_after_a_failed_read(tmp_path, retained):
    save(tmp_path)
    add(tmp_path, NOW)
    ObservationStore(tmp_path).append(
        "kalshi",
        TICKER,
        observed_ms=NOW + 15000,
        sample=None,
        gap="read_failed",
        rules_digest=_terms(recording(observation(NOW)), tuple(KEY.values()))[2] if retained else None,
        next_due_ms=NOW + 30000,
        expires_ms=None,
    )
    add(tmp_path, NOW + 30000)
    add(tmp_path, NOW + 45000)
    app = _build_app(tmp_path)
    status, result = answer(app, session(app), KEY)
    assert status == 200 and result["first_sequence"] == 3
    assert result["boundary"] == "capture_gap" and result["last_sequence"] == 4


def test_capture_pass_can_commit_at_every_step_of_an_export(tmp_path, monkeypatch):
    save(tmp_path)
    for index in range(3):
        add(tmp_path, NOW + 15000 * index)
    app = _build_app(tmp_path)
    commits = []

    def committing(value):
        # A capture pass that never waits commits its next observation while the export works.
        at = NOW + 15000 * (10 + len(commits))
        data = recording(observation(at))
        _, close, rules = _terms(data, tuple(KEY.values()))
        store = ObservationStore(tmp_path, timeout=0)
        commits.append(
            store.append(
                "kalshi", TICKER, sample=data, observed_ms=at, rules_digest=rules, next_due_ms=at, expires_ms=close
            )
        )
        return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()

    monkeypatch.setattr(watch_recording, "_canonical", committing)
    status, meta = answer(app, session(app), {**KEY, "first_sequence": 1, "last_sequence": 3})
    assert status == 200 and meta["observation_count"] == 3 and meta["latest_sequence"] == 3
    assert len(commits) >= 3 and all(commits)


def test_rows_pruned_during_an_export_are_answered_as_a_gap(tmp_path, monkeypatch):
    save(tmp_path)
    for index in range(3):
        path = add(tmp_path, NOW + 15000 * index)
    app = _build_app(tmp_path)
    headers = session(app)
    proof = pin(answer(app, headers, {**KEY, "first_sequence": 1, "last_sequence": 3})[1])

    def prune(sample, key):
        with closing(sqlite3.connect(path, timeout=0)) as db, db:
            db.execute("DELETE FROM observation_v1 WHERE sequence=3")
        return _terms(sample, key)

    monkeypatch.setattr(watch_recording, "_terms", prune)
    assert refusal(app, headers, proof) == (409, "capture_gap")


def test_a_held_or_interrupted_archive_answers_retry(tmp_path, monkeypatch):
    save(tmp_path)
    path = add(tmp_path, NOW)
    app = _build_app(tmp_path)
    headers = session(app)
    monkeypatch.setattr(watch_recording, "ARCHIVE_WAIT_S", 0.05)
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        try:
            status, head, raw, _ = request(app, headers, KEY)
        finally:
            other.execute("ROLLBACK")
    assert (status, dict(head)["retry-after"], json.loads(raw)["error"]["code"]) == (409, "1", "capture_busy")
    leave_hot_journal(ObservationStore(tmp_path))
    assert refusal(app, headers, KEY) == (409, "capture_interrupted")


def test_unreadable_watchlist_archive_or_temporary_storage_answer_fixed_codes(tmp_path, monkeypatch):
    save(tmp_path)
    path = add(tmp_path, NOW)
    app = _build_app(tmp_path)
    headers = session(app)
    archive = path.read_bytes()
    path.write_bytes(b"not an archive" * 100)
    assert refusal(app, headers, KEY) == (503, "capture_unavailable")
    path.write_bytes(archive)

    def full(*args, **kwargs):
        raise OSError("/private/tmp is full")

    with monkeypatch.context() as scoped:
        scoped.setattr("krellbot.api.watch_recording.tempfile.TemporaryFile", full)
        assert refusal(app, headers, KEY) == (503, "storage_error")
    assert answer(app, headers, KEY)[0] == 200
    watch_path(tmp_path).write_text("{")
    assert refusal(app, headers, KEY) == (409, "watchlist_unreadable")


def test_a_fault_in_the_export_is_a_server_error_and_frees_its_place(tmp_path, monkeypatch):
    save(tmp_path)
    add(tmp_path, NOW)
    app = _build_app(tmp_path)
    headers = session(app)

    def broken(self):
        raise TypeError("/private/path")

    with monkeypatch.context() as scoped:
        scoped.setattr(ObservationStore, "_connect", broken)
        with pytest.raises(TypeError):
            request(app, headers, KEY)
    assert answer(app, headers, KEY)[0] == 200


def test_one_export_runs_at_a_time_off_the_event_loop_until_the_workstation_stops(tmp_path, monkeypatch):
    save(tmp_path)
    add(tmp_path, NOW)
    app = _build_app(tmp_path)
    headers = session(app)
    entered, proceed = threading.Event(), threading.Event()
    checked = watch_recording.prepare
    loops = []

    def slow(*args):
        try:
            loops.append(asyncio.get_running_loop())
        except RuntimeError:
            pass
        entered.set()
        proceed.wait(30)
        return checked(*args)

    async def overlap():
        first = asyncio.get_running_loop().run_in_executor(None, request, app, headers, KEY)
        try:
            assert await asyncio.to_thread(entered.wait, 30)
            second = await asyncio.to_thread(request, app, headers, KEY)
        finally:
            proceed.set()
        return await first, second

    with monkeypatch.context() as scoped:
        scoped.setattr(watch_recording, "prepare", slow)
        first, second = asyncio.run(overlap())
    assert first[0] == 200 and json.loads(second[2])["error"]["code"] == "export_busy"
    # The check ran in a worker thread, with no event loop of its own.
    assert entered.is_set() and loops == []
    app.state.krellbot.closing.set()
    assert refusal(app, headers, KEY) == (503, "workstation_stopping")


def test_a_client_that_leaves_stops_the_check_at_its_next_observation_but_keeps_its_place_until_then(
    tmp_path, monkeypatch
):
    save(tmp_path)
    for index in range(3):
        add(tmp_path, NOW + 15000 * index)
    app = _build_app(tmp_path)
    headers = session(app)
    leave, stops, checked, meanwhile = threading.Event(), [], [], []
    prepare, verify = watch_recording.prepare, watch_recording._observation

    def recorded(home, body, stream, stop):
        stops.append(stop)
        return prepare(home, body, stream, stop)

    def leaving(found, key):
        checked.append(key)
        if len(checked) == 1:
            leave.set()
            deadline = time.monotonic() + 10
            while not stops[0].is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
            # The client has gone, but the check is still running, so its place is still taken.
            meanwhile.append(request(app, headers, KEY))
        return verify(found, key)

    monkeypatch.setattr(watch_recording, "prepare", recorded)
    monkeypatch.setattr(watch_recording, "_observation", leaving)
    status, _, raw, _ = request(app, headers, KEY, leave=leave)
    assert (status, json.loads(raw)["error"]["code"]) == (409, "export_stopped")
    assert len(checked) == 1 and json.loads(meanwhile[0][2])["error"]["code"] == "export_busy"
    assert answer(app, headers, KEY)[0] == 200


@pytest.mark.parametrize("cause", ["no progress", "workstation stopping"])
def test_a_download_that_stops_moving_or_outlives_the_workstation_ends_and_frees_its_place(
    tmp_path, monkeypatch, cause
):
    save(tmp_path)
    for index in range(2):
        add(tmp_path, NOW + 15000 * index)
    app = _build_app(tmp_path)
    headers = session(app)
    proof = pin(answer(app, headers, KEY)[1])
    staged, files = tempfile.TemporaryFile, []

    def recorded():
        files.append(staged())
        return files[-1]

    monkeypatch.setattr("krellbot.api.watch_recording.tempfile.TemporaryFile", recorded)
    monkeypatch.setattr(route, "_BLOCK", 1024)
    monkeypatch.setattr(route, "_DOWNLOAD_IDLE_SECONDS", 0.05 if cause == "no progress" else 30, raising=False)
    taken, released = [], []

    async def stalls(message):
        # The client takes one block, then reads nothing until the route gives back its place and file. It would
        # resume after 10 s, so a download that waits for it fails here instead of hanging.
        if len(taken) == 1:
            if cause == "workstation stopping":
                app.state.krellbot.closing.set()
            deadline = time.monotonic() + 10
            while not files[0].closed and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            released.append(files[0].closed)
        taken.append(len(message["body"]))

    status, head, raw, _ = request(app, headers, proof, reading=stalls)
    # Released while the client was still stalled, and the body stops short of its length.
    assert status == 200 and released == [True] and len(files) == 1
    assert len(raw) == sum(taken) < int(dict(head)["content-length"])
    # The place is free again: a new check runs, unless the workstation is stopping.
    if cause == "no progress":
        assert answer(app, headers, KEY)[0] == 200
    else:
        assert refusal(app, headers, KEY) == (503, "workstation_stopping")


def test_a_slow_download_that_keeps_moving_is_never_cut_off(tmp_path, monkeypatch):
    save(tmp_path)
    for index in range(2):
        add(tmp_path, NOW + 15000 * index)
    app = _build_app(tmp_path)
    headers = session(app)
    proof = pin(answer(app, headers, KEY)[1])
    idle, blocks = 0.3, []
    monkeypatch.setattr(route, "_BLOCK", 128)
    monkeypatch.setattr(route, "_DOWNLOAD_IDLE_SECONDS", idle, raising=False)

    async def slow(message):
        await asyncio.sleep(idle / 10)
        blocks.append(len(message["body"]))

    started = time.monotonic()
    status, _, raw, _ = request(app, headers, proof, reading=slow)
    # Each block moved well within the idle time, and the whole download took longer than it.
    assert time.monotonic() - started > idle and len(blocks) > 15 and max(blocks) <= 128
    assert status == 200 and sha256(raw).hexdigest() == proof["sha256"]


def test_an_observation_replay_refuses_ends_the_latest_range_and_refuses_a_range_that_holds_it(tmp_path, monkeypatch):
    save(tmp_path)

    def reported(data):
        # An open market that already reports a result, as a provider can publish one.
        data["observations"][0]["market"]["result"] = "yes"

    for index in range(6):
        add(tmp_path, NOW + 15000 * index, edit=reported if index == 3 else None)
    app = _build_app(tmp_path)
    headers = session(app)
    framed = replay._frame

    def stricter(row, identity, *args):
        # Replay refuses that observation on its own, as a check of settlement evidence does. A capture pass still
        # stores it, since a capture keeps what the provider published.
        if row["market"]["result"]:
            raise ValueError("Recorded settlement evidence contradicts the market state or observation time.")
        return framed(row, identity, *args)

    monkeypatch.setattr(replay, "_frame", stricter)
    status, meta = answer(app, headers, KEY)
    assert status == 200 and (meta["first_sequence"], meta["last_sequence"]) == (5, 6)
    assert meta["boundary"] == "observation_refused"
    assert refusal(app, headers, {**KEY, "first_sequence": 3, "last_sequence": 5}) == (409, "observation_refused")
    assert answer(app, headers, {**KEY, "first_sequence": 5, "last_sequence": 6})[0] == 200
    # When the latest observation is the refused one, no range ends at the latest.
    add(tmp_path, NOW + 90000, edit=reported)
    assert refusal(app, headers, KEY) == (409, "observation_refused")


def test_without_a_range_only_a_fault_after_the_latest_refused_observation_refuses_the_review(tmp_path, monkeypatch):
    save(tmp_path)

    def reported(data):
        data["observations"][0]["market"]["result"] = "yes"

    for index in range(6):
        add(tmp_path, NOW + 15000 * index, edit=reported if index == 3 else None)
    framed = replay._frame

    def stricter(row, identity, *args):
        if row["market"]["result"]:
            raise ValueError("Recorded settlement evidence contradicts the market state or observation time.")
        return framed(row, identity, *args)

    monkeypatch.setattr(replay, "_frame", stricter)
    app = _build_app(tmp_path)
    headers = session(app)
    path = ObservationStore(tmp_path).path

    def damage(sequence):
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE observation_v1 SET sample = sample || ' ' WHERE sequence = ?", (sequence,))

    # A damaged observation before the refused one lies outside the latest run that replay takes.
    damage(2)
    status, meta = answer(app, headers, KEY)
    assert status == 200 and (meta["first_sequence"], meta["last_sequence"], meta["boundary"]) == (
        5,
        6,
        "observation_refused",
    )
    # One after it lies in that run, so the review refuses.
    damage(5)
    assert refusal(app, headers, KEY) == (409, "observation_unverifiable")


def test_explicit_export_over_two_mib_imports_through_the_streaming_route(tmp_path, monkeypatch):
    save(tmp_path)
    frame = observation(NOW)
    frame["market"]["title"] = frame["market"]["yes_label"] = TITLE
    deep(frame, LEVELS)
    _, close, rules = _terms(recording(frame), tuple(KEY.values()))
    rows = []
    for index in range(600):
        frame["captured_at_ms"] = frame["book"]["observed_at_ms"] = frame["market"]["observed_at_ms"] = NOW + 5 * index
        rows.append(json.loads(json.dumps(frame)))
    store = ObservationStore(tmp_path)
    with closing(sqlite3.connect(store.path)) as db, db:
        db.executemany(
            "INSERT INTO observation_v1 VALUES('kalshi',?,?,?,?,?,?,NULL,?)",
            (
                (
                    TICKER,
                    i,
                    row["captured_at_ms"],
                    row["captured_at_ms"] + 15000,
                    close,
                    rules,
                    json.dumps(recording(row), sort_keys=True, separators=(",", ":")),
                )
                for i, row in enumerate(rows, 1)
            ),
        )
    app = _build_app(tmp_path)
    token = session(app)
    recent = answer(app, token, KEY)[1]
    assert recent["first_sequence"] == 501 and recent["boundary"] == "recent_limit"
    meta = answer(app, token, {**KEY, "first_sequence": 1, "last_sequence": 600})[1]
    assert meta["boundary"] == "selected" and meta["latest_sequence"] == 600
    status, _, raw, _ = request(app, token, pin(meta))
    assert status == 200 and len(raw) == meta["bytes"] > 2 * 1024**2
    assert json.loads(raw) == recording(*rows) and sha256(raw).hexdigest() == meta["sha256"]
    # Above 2 MiB a file needs the streaming import, which takes it with a full 64 KiB options line.
    assert watch_recording.MAX_EXPORT + 65536 == MAX_UPLOAD
    previewed = preview(app, token, raw)
    assert previewed == (200, {field: meta[field] for field in previewed[1]})
    with monkeypatch.context() as scoped:
        scoped.setattr(watch_recording, "MAX_EXPORT", meta["bytes"] - 1)
        assert refusal(app, token, pin(meta)) == (413, "recording_too_large")
    with monkeypatch.context() as scoped:
        # One observation larger than an import reads as a single field is never loaded.
        scoped.setattr(watch_recording, "MAX_TOKEN", 1024)
        assert refusal(app, token, KEY) == (413, "recording_too_large")


def test_new_condition_starts_its_own_range_under_same_market_id(tmp_path, workstation):
    app, headers, venues = workstation
    key = {"provider": "polymarket", "market_id": "123"}
    save(tmp_path, key)
    digests = set()
    for byte in ("03", "04"):
        condition = "0x" + byte * 32
        venues.poly.row["conditionId"] = venues.poly.yes["market"] = venues.poly.no["market"] = condition
        result = call(app, URL + "/capture", headers, "POST", b'{"polymarket":1}')[2]
        assert result["captured"] == 1
        meta = answer(app, headers, key)[1]
        assert meta["observation_count"] == 1
        digests.add(meta["native_sha256"])
        venues.ms += 15001
    assert meta["boundary"] == "terms_changed" and len(digests) == 2
    assert refusal(app, headers, {**key, "first_sequence": 1, "last_sequence": 2}) == (409, "terms_changed")


def test_deleted_prefix_is_not_reported_as_the_archive_start(tmp_path):
    save(tmp_path)
    add(tmp_path, NOW)
    path = add(tmp_path, NOW + 15000)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM observation_v1 WHERE sequence=1")
    app = _build_app(tmp_path)
    headers = session(app)
    status, result = answer(app, headers, KEY)
    assert status == 200 and result["boundary"] == "capture_gap"
    assert refusal(app, headers, {**KEY, "first_sequence": 1, "last_sequence": 2}) == (409, "capture_gap")


@pytest.mark.parametrize("relation", ["sibling", "earlier", "current", "bridge"])
def test_a_receipt_saved_before_a_holdout_cannot_export_a_related_market(tmp_path, fixture, relation):
    _, clock, client, _ = fixture
    save(tmp_path)
    event = "TEST" if relation == "sibling" else "QUESTION"
    for at in (NOW, NOW + 15000):
        add(tmp_path, at, edit=in_event(event))
    app = _build_app(tmp_path)
    headers = session(app)
    status, preview = answer(app, headers, KEY)
    assert status == 200
    proof = pin(preview)

    def limit(first, second):
        return {"events": [f"kalshi:{first}", f"kalshi:{second}"], "max_loss": {"USD": "1"}, "max_markets": 1}

    revision = 0
    if relation == "earlier":
        revision = save_family_limits(tmp_path, revision, [limit("TEST", "QUESTION")])
    if relation == "bridge":
        revision = save_family_limits(tmp_path, revision, [limit("TEST", "LINK")])

    _, _, locked = locked_registry(tmp_path, client, clock)
    if relation == "earlier":
        save_family_limits(tmp_path, revision, [])
    elif relation == "current":
        assert request(app, headers, proof)[0] == 200
        save_family_limits(tmp_path, revision, [limit("TEST", "QUESTION")])
    elif relation == "bridge":
        save_family_limits(tmp_path, revision, [limit("LINK", "QUESTION")])

    for body in (KEY, proof):
        status, response_headers, raw, _ = request(app, headers, body)
        assert status == 409
        assert dict(response_headers)["cache-control"] == "no-store"
        assert json.loads(raw) == {"error": {"code": "forecast_withheld", "message": _REFUSALS["forecast_withheld"][1]}}

    FrozenSplit(tmp_path).reveal(locked["sha256"])
    status, _headers, raw, _cookies = request(app, headers, proof)
    assert status == 200
    assert sha256(raw).hexdigest() == proof["sha256"]


def test_a_holdout_sealed_after_staging_refuses_the_download(tmp_path, fixture, monkeypatch):
    _, clock, client, _ = fixture
    save(tmp_path)
    for at in (NOW, NOW + 15000):
        add(tmp_path, at, edit=in_event("TEST"))
    app = _build_app(tmp_path)
    headers = session(app)
    status, preview = answer(app, headers, KEY)
    assert status == 200
    proof = pin(preview)
    stage = watch_recording._stage

    def seal_after_staging(*args):
        result = stage(*args)
        locked_registry(tmp_path, client, clock)
        return result

    monkeypatch.setattr(watch_recording, "_stage", seal_after_staging)
    assert refusal(app, headers, proof) == (409, "forecast_withheld")
