"""Real authenticated ASGI round trips through two unrelated workstations."""

import json

import pytest

from krellbot.research import experiment_manifest as manifest
from tests.test_experiment_manifest import options
from tests.test_experiment_verifier import data
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact, tape
from tests.test_research_trace_fills import _pack

BASE = "/api/v1/experiments/"


def send(app, headers, action, **payload):
    return call(app, BASE + action, headers, "POST", json.dumps(payload).encode())


def test_no_session_or_csrf_no_processing_and_no_duplicate_fields(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    for action in ("export", "inspect", "verify", "diagnose"):
        assert send(app, [HOST], action)[0] == 403
        assert send(app, headers[:-1], action)[0] == 403
    for raw in (b'{"sample":true,"sample":false}', b'{"path":"secret"}', b'{"sample":true,"script":"secret"}'):
        status, _, body = call(app, BASE + "export", headers, "POST", raw)
        assert status == 400 and "secret" not in str(body)


def test_embedded_transfer_between_clean_homes_and_explicit_spot_checks(tmp_path):
    producer = _build_app(tmp_path / "p")
    receiver = _build_app(tmp_path / "r")
    headers = session(receiver)
    status, cache, body = send(producer, session(producer), "export", sample=True)
    assert status == 200 and cache["cache-control"] == "no-store"
    doc = body["document"]
    draft = send(receiver, headers, "inspect", document=doc)[2]
    assert draft["status"] == "draft" and draft["embedded"]
    assert draft["count"] == 50 and "sequence" not in draft
    assert send(receiver, headers, "verify", document=doc)[2]["status"] == "verified"
    result = send(receiver, headers, "diagnose", document=doc)[2]
    assert result["causality"] == "no_violation_observed" and result["synthetic_correction"]
    assert not (tmp_path / "r/ops.sqlite").exists()


@pytest.mark.parametrize("event", [True, False])
def test_custom_file_attachments_bound_by_digest_and_first_mismatch(tmp_path, event):
    app = _build_app(tmp_path)
    headers = session(app)
    pair = {"pack": json.dumps(exact()["pack"] if event else _pack()), "data": json.dumps(tape() if event else data())}
    settings = {"execution": None} if event else {"starting_cash": "10000", "costs": options(False)}
    status, _, body = send(app, headers, "export", **pair, **settings)
    assert status == 200
    doc = body["document"]
    assert send(app, headers, "verify", document=doc)[0] == 400
    assert send(app, headers, "verify", document=doc, **pair)[2]["status"] == "verified"
    forged = json.loads(doc)
    draft = forged["draft"]
    draft["sequence"][1]["cash"] = "777"
    draft["sequence_sha256"] = manifest.digest(draft["sequence"])
    del draft["manifest_sha256"]
    draft["manifest_sha256"] = manifest.digest(
        {
            **draft,
            "pack": json.loads(pair["pack"]),
            "input": {
                **draft["input"],
                "provider": "kalshi" if event else "kraken",
                "market_id": tape()["market_id"] if event else "SUIUSD",
            },
        }
    )
    del forged["transfer_sha256"]
    forged["transfer_sha256"] = manifest.digest(forged)
    result = send(app, headers, "verify", document=json.dumps(forged), **pair)[2]
    assert (result["status"], result["reason"], result["index"]) == ("mismatch", "cash", 1)
    pair["pack"] = pair["pack"].replace('"schema_version":', '"schema_version":1,"schema_version":')
    assert send(app, headers, "verify", document=doc, **pair)[0] == 400
