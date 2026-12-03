"""Run a versioned pack through the workstation using public transport fixtures."""

import hashlib
import json
import sqlite3
from contextlib import closing
from copy import deepcopy

import pytest

from krellbot.pack.event_contract import pack_from_run
from tests.test_markets_read_api import HOST, PAPER, call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_market_workflow import command, config

pytest_plugins = ["tests.test_prediction_market_workflow"]


def revision(pack):
    canonical = json.dumps(pack, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def post(app, headers, payload):
    return call(app, PAPER + "arm", headers, method="POST", body=json.dumps(payload).encode())


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_import_fill_export_restart_and_expired_retry(workstation, tmp_path, monkeypatch, provider):
    app, headers, venues = workstation
    pack = pack_from_run(
        config(provider, capital="17.000", probability_yes="0.9000" if provider == "kalshi" else "0.10")
    )
    pack["forecast"].update(input_version="station-été-2", source="Synthetic observation v2")
    pack["risk"].update(per_market_capital="10.005", max_loss="5.00")
    digest = revision(pack)
    rid = pack["id"]

    assert post(app, headers[:-1], {"pack": pack})[0] == 403
    armed = command(app, headers, "arm", pack=pack)
    assert (armed["pack"], armed["pack_revision"], armed["capital"]) == (pack, digest, "5")
    assert armed["account"]["funding"] == "5"
    filled = command(app, headers, "tick", run_id=rid, request_id="v2-test")
    assert filled["last_decision"]["status"] == "filled"
    assert filled["last_decision"]["forecast"]["input_version"] == "station-été-2"
    assert filled["last_decision"]["pack_revision"] == digest
    assert filled["account"]["orders"][0]["provenance"]["pack_revision"] == digest
    stopped = command(app, headers, "stop", run_id=rid)

    restarted = _build_app(tmp_path)
    restarted.state.krellbot.prediction_transport = venues
    headers = session(restarted)
    before = len(venues.calls)
    read = PAPER + "runs/" + rid
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    assert call(restarted, read, [HOST])[0] == 403
    status, _, exported = call(restarted, read, headers)
    assert status == 200 and exported == stopped
    assert exported["pack"] == pack and exported["pack_revision"] == digest
    assert call(restarted, PAPER + "runs/absent", headers)[0] == 404
    assert len(venues.calls) == before
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE")
    venues.ms = pack["forecast"]["expires_at_ms"] + 1
    assert command(restarted, headers, "arm", pack=exported["pack"]) == stopped
    assert len(venues.calls) == before

    # Identical effective rules and allocation cannot claim a different revision.
    for field, container, value in [
        ("input_version", "forecast", "station-été-3"),
        ("per_run_capital", "risk", "17.00"),
        ("per_market_capital", "risk", "8"),
    ]:
        altered = deepcopy(pack)
        altered[container][field] = value
        assert post(restarted, headers, {"pack": altered})[0] == 400
    assert post(restarted, headers, {"pack": pack, "run_id": rid})[0] == 400
    assert post(restarted, headers, {"pack": {**pack, "id": "new-expired-run"}})[0] == 400
    assert call(restarted, read, headers)[2] == stopped


def test_restore_older_form_run_and_preserve_its_state(workstation, tmp_path):
    app, headers, _ = workstation
    fields = config("kalshi", capital="10.00", quantity="1.00")
    rid = fields["run_id"]
    armed = command(app, headers, "arm", **fields)
    assert armed["pack"] == pack_from_run({**fields, "capital": "10", "quantity": "1"})
    assert command(app, headers, "arm", **{**fields, "capital": "10.00000"}) == armed
    assert command(app, headers, "arm", pack=armed["pack"]) == armed
    paused = command(app, headers, "pause", run_id=rid)
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        old = json.loads(db.execute("SELECT payload FROM prediction_runs WHERE id=?", (rid,)).fetchone()[0])
        del old["pack"]
        del old["pack_revision"]
        db.execute("UPDATE prediction_runs SET payload=? WHERE id=?", (json.dumps(old), rid))
        db.commit()

    restarted = _build_app(tmp_path)
    headers = session(restarted)
    assert call(restarted, PAPER + "runs/" + rid, headers)[2] == paused
    assert command(restarted, headers, "arm", **fields) == paused
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        saved = json.loads(db.execute("SELECT payload FROM prediction_runs WHERE id=?", (rid,)).fetchone()[0])
    assert saved["pack"] == armed["pack"] and saved["pack_revision"] == revision(saved["pack"])


def test_http_rejects_ambiguous_duplicate_properties(workstation):
    app, headers, _ = workstation
    raw = json.dumps({"pack": pack_from_run(config("kalshi"))}).replace(
        '"best_edge"', '"both", "leg_policy": "best_edge"'
    )
    assert call(app, PAPER + "arm", headers, method="POST", body=raw.encode())[0] == 400
    assert call(app, PAPER + "runs", headers)[2] == {"runs": []}
