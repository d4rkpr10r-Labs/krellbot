"""Authenticated archive export never bridges an interrupted or changed contract."""

import json
import sqlite3
from hashlib import sha256

import pytest

from krellbot.application.capture import CaptureService, _terms
from krellbot.application.forecasts import ForecastRegistry
from krellbot.application.observation_store import ObservationStore
from krellbot.application.watchlist import change_watchlist
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app, asgi_call
from tests.test_prediction_exact_replay import exact
from tests.test_prediction_record_replay import NOW, PATH, TICKER, observation, recording

URL = "/api/v1/prediction-watchlist"
KEY = {"provider": "kalshi", "market_id": TICKER}
workstation = events.workstation


def request(app, headers, payload):
    # ASGI 2.4 uses send failures for disconnects, so the stream can complete
    # after the final request chunk in this in-process harness.
    async def serve(scope, receive, send):
        scope["asgi"]["spec_version"] = "2.4"
        await app(scope, receive, send)

    return asgi_call(serve, method="POST", path=URL + "/recording", headers=headers, body=json.dumps(payload).encode())


def save(home, key=KEY):
    change_watchlist(home, {**key, "action": "save", "title": "private label"})


def add(home, at, *, gap=None, edit=None):
    data = recording(observation(at))
    if edit:
        edit(data)
    _, close, rules = _terms(data, tuple(KEY.values()))
    store = ObservationStore(home)
    store.append(
        "kalshi",
        TICKER,
        observed_ms=at,
        sample=data,
        rules_digest=rules,
        expires_ms=close,
        next_due_ms=at + 15000,
        gap=gap,
    )
    return store.path


def pin(meta):
    return {k: meta[k] for k in (*KEY, "first_sequence", "last_sequence", "sha256")}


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
    status, _, raw, _ = request(app, headers, key)
    assert status == 200
    meta = json.loads(raw)
    assert meta["observation_count"] == meta["book_count"] == meta["last_sequence"] == 2
    assert meta["first_sequence"] == 1 and meta["latest_sequence"] == 2
    assert len(meta["rules_sha256"]) == 64
    assert bool(meta["native_sha256"]) == (provider == "polymarket")
    restarted = _build_app(tmp_path)
    token = session(restarted)
    status, head, raw, _ = request(restarted, token, pin(meta))
    assert status == 200 and "no-store" in str(head)
    assert len(raw) == meta["bytes"] and sha256(raw).hexdigest() == meta["sha256"]
    assert b"private label" not in raw
    assert json.loads(raw) == CaptureService(tmp_path).recording(provider, key["market_id"])
    assert call(restarted, PATH + "/preview", token, "POST", raw)[2]["sha256"] == meta["sha256"]
    saved = exact()
    saved["pack"]["market"] = key
    saved["pack_revision"] = sha256(
        json.dumps(saved["pack"], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    options = {"strategy": saved, "recording_sha256": meta["sha256"]}
    result = call(restarted, PATH + "/import", token, "POST", json.dumps(options).encode() + b"\n" + raw)[2]
    assert result["evidence"]["kind"] == "exact" and result["pack_sha256"] == saved["pack_revision"]
    assert result["evidence"]["recording_sha256"] == meta["sha256"]
    assert not (tmp_path / "ops.sqlite").exists() and len(venues.calls) == reads


def test_explicit_slice_does_not_follow_the_head_or_bridge_gaps(tmp_path):
    save(tmp_path)
    app = _build_app(tmp_path)
    headers = session(app)
    add(tmp_path, NOW)
    add(tmp_path, NOW + 15000)
    proof = pin(json.loads(request(app, headers, KEY)[2]))
    add(tmp_path, NOW + 60000, gap="missed_interval")
    add(tmp_path, NOW + 75000)
    latest = json.loads(request(app, headers, KEY)[2])
    assert latest["first_sequence"] == 3 and latest["boundary"] == "capture_gap"
    assert request(app, headers, {**KEY, "first_sequence": 2, "last_sequence": 4})[0] == 409
    assert sha256(request(app, headers, proof)[2]).hexdigest() == proof["sha256"]
    assert request(app, headers, {**proof, "sha256": "0" * 64})[0] == 409
    add(tmp_path, NOW + 90000, edit=lambda d: d["observations"][0]["market"].update(rules_primary="revised"))
    assert json.loads(request(app, headers, KEY)[2])["boundary"] == "terms_changed"
    assert request(app, headers, {**KEY, "first_sequence": 4, "last_sequence": 5})[0] == 409


def test_local_permission_and_hidden_outcomes_are_rechecked(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    assert request(app, [HOST], KEY)[0] == request(app, headers[:-1], KEY)[0] == 403
    assert request(app, headers, KEY)[0] == 409 and not ObservationStore.exists(tmp_path)
    save(tmp_path)
    add(tmp_path, NOW)
    for bad in (
        {"sha256": "0" * 64},
        {"first_sequence": True, "last_sequence": 1},
        {"first_sequence": 1, "last_sequence": 10001},
        {"path": "private"},
    ):
        assert request(app, headers, {**KEY, **bad})[0] == 400
    proof = pin(json.loads(request(app, headers, KEY)[2]))
    with monkeypatch.context() as scoped:
        scoped.setattr(ForecastRegistry, "rows", lambda _: [{**KEY, "outcome": "withheld"}])
        assert request(app, headers, proof)[0] == request(app, headers, KEY)[0] == 409
    change_watchlist(tmp_path, {**KEY, "action": "remove"})
    assert request(app, headers, proof)[0] == 409


@pytest.mark.parametrize("damage", ["clock", "terms", "unknown", "credentials", "path", "duplicate", "missing"])
def test_unverifiable_archive_cannot_become_portable(tmp_path, damage):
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
    with sqlite3.connect(path) as db:
        if damage == "clock":
            db.execute("UPDATE observation_v1 SET observed_ms=observed_ms+1")
        elif damage == "terms":
            db.execute("UPDATE observation_v1 SET rules_digest='invalid'")
        elif damage == "duplicate":
            db.execute("""UPDATE observation_v1 SET sample='{"source":"Fixture",' || substr(sample,2)""")
        elif damage == "missing":
            db.execute("UPDATE observation_v1 SET sample=NULL, gap='read_failed'")
    assert request(app, headers, KEY)[0] == 409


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
    status, _, raw, _ = request(app, session(app), KEY)
    result = json.loads(raw)
    assert status == 200 and result["first_sequence"] == 3
    assert result["boundary"] == "capture_gap" and result["last_sequence"] == 4


def test_checked_snapshot_does_not_hold_the_archive_lock_during_frame_validation(tmp_path, monkeypatch):
    from krellbot.application import watch_recording

    save(tmp_path)
    path = add(tmp_path, NOW)
    app = _build_app(tmp_path)

    def check(sample, key):
        with sqlite3.connect(path, timeout=0) as db:
            db.execute("BEGIN EXCLUSIVE")
        return _terms(sample, key)

    monkeypatch.setattr(watch_recording, "_terms", check)
    assert request(app, session(app), KEY)[0] == 200


def test_explicit_export_over_two_mib_preserves_all_levels(tmp_path):
    from io import BytesIO

    from tests.test_prediction_large_recording import write_recording

    save(tmp_path)
    data = BytesIO()
    write_recording(data, 320)
    original = json.loads(data.getvalue().split(b"\n", 1)[1])
    store = ObservationStore(tmp_path)
    first = original["observations"][0]
    _, close, rules = _terms(recording(first), tuple(KEY.values()))
    with sqlite3.connect(store.path) as db:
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
                for i, row in enumerate(original["observations"], 1)
            ),
        )
    app = _build_app(tmp_path)
    token = session(app)
    recent = json.loads(request(app, token, KEY)[2])
    assert recent["first_sequence"] == 221 and recent["boundary"] == "recent_limit"
    meta = json.loads(request(app, token, {**KEY, "first_sequence": 1, "last_sequence": 320})[2])
    status, _, raw, _ = request(app, token, pin(meta))
    assert status == 200 and len(raw) == meta["bytes"] > 2 * 1024**2
    assert json.loads(raw) == original and sha256(raw).hexdigest() == meta["sha256"]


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
        meta = json.loads(request(app, headers, key)[2])
        assert meta["observation_count"] == 1
        digests.add(meta["native_sha256"])
        venues.ms += 15001
    assert meta["boundary"] == "terms_changed" and len(digests) == 2
    assert request(app, headers, {**key, "first_sequence": 1, "last_sequence": 2})[0] == 409


def test_deleted_prefix_is_not_reported_as_the_archive_start(tmp_path):
    save(tmp_path)
    add(tmp_path, NOW)
    path = add(tmp_path, NOW + 15000)
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM observation_v1 WHERE sequence=1")
    app = _build_app(tmp_path)
    status, _, raw, _ = request(app, session(app), KEY)
    assert status == 200 and json.loads(raw)["boundary"] == "capture_gap"
