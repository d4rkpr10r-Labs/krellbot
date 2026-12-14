"""Uploaded preview shares replay validation without funding an account."""

import json
import tempfile

import pytest

from krellbot.predictions.private_replay import PrivateReplay
from krellbot.predictions.replay import capture, replay
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_large_recording import write_recording
from tests.test_prediction_record_replay import NOW, PATH, observation, recording
from tests.test_prediction_replay_evidence import digest
from tests.test_prediction_replay_refusals import tree

PREVIEW = PATH + "/preview"
workstation = events.workstation


def test_large_preview_never_starts_execution_and_binds_the_actual_replay(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    with tempfile.TemporaryFile() as stream:
        write_recording(stream, 250)
        stream.seek(0)
        options = stream.readline()
        raw = stream.read()
    assert len(raw) > 2 * 1024**2
    original = tree(tmp_path)
    with monkeypatch.context() as scoped:
        scoped.setattr(PrivateReplay, "session", lambda *_: pytest.fail("preview must be inert"))
        status, meta, result = call(app, PREVIEW, headers, "POST", raw)
    assert status == 200 and "no-store" in str(meta)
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
    header = json.dumps({**json.loads(options), "recording_sha256": result["sha256"]}).encode() + b"\n"
    imported = PATH + "/import"
    assert (
        call(app, imported, headers, "POST", header + raw.replace(b'"quantity": "10"', b'"quantity": "11"', 1))[0]
        == 400
    )
    assert call(app, imported, headers, "POST", header + raw)[2] == replay(json.loads(raw), exact())
    assert tree(tmp_path) == original


def test_small_preview_reports_only_size_books_gaps_and_identity(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    data = recording(observation(NOW), observation(NOW + 60000), observation(NOW + 120001))
    data["observations"][1]["book"] = None
    raw = json.dumps(data, indent=2).encode()
    for missing in ([HOST], headers[:-1]):
        assert call(app, PREVIEW, missing, "POST", raw)[0] == 403
    status, _, result = call(app, PREVIEW, headers, "POST", raw)
    assert status == 200 and result["bytes"] == len(raw)
    assert result["sha256"] == digest(data)
    assert result["gaps_over_60s"] == 1 and result["book_count"] == 2
    for bad in (
        raw[:-2],
        raw + b"{}",
        raw.replace(b'"observations":', b'"observations":[], "observations":'),
        raw.replace(b'"price":', b'"price":"0.1","price":', 1),
        raw.replace(b"Fixture", b"Fi\xffture"),
        json.dumps({"recording": data, "strategy": exact()}).encode(),
    ):
        assert call(app, PREVIEW, headers, "POST", bad)[0] == 400
    data["observations"].reverse()
    assert call(app, PREVIEW, headers, "POST", json.dumps(data).encode())[0] == 400


def test_single_book_preview_and_foreign_polymarket_identity(tmp_path, workstation):
    app, headers, venues = workstation
    data = capture(tmp_path, "polymarket", "123", venues)
    status, _, preview = call(app, PREVIEW, headers, "POST", json.dumps(data).encode())
    assert status == 200 and preview["observation_count"] == preview["book_count"] == 1
    data["observations"] += capture(tmp_path, "polymarket", "123", venues)["observations"]
    data["observations"][-1]["book"]["instrument"]["yes_asset_id"] = "321"
    assert call(app, PREVIEW, headers, "POST", json.dumps(data).encode())[0] == 400


def test_preview_bounds_bytes_before_validation(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    raw = json.dumps(recording(observation(NOW))).encode()
    monkeypatch.setattr("krellbot.predictions.recording_stream.MAX_UPLOAD", len(raw))
    assert call(app, PREVIEW, headers, "POST", raw)[0] == 200
    assert call(app, PREVIEW, headers, "POST", raw + b" ")[0] == 413
