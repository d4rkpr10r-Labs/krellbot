"""Exact workstation windows are a versioned download, outside the runner's digest domain."""

import hashlib
import json
from pathlib import Path

import pytest

from krellbot.api.jobs import canonical_receipt_bytes
from tests.test_ns06_api import _post_json, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app
from tests.test_research_trace_fills import _get, _read_headers, _wait_terminal

HEADER = "X-Krellbot-Research-Export"
WINDOW = "window-v1"
SCHEMA = "krellbot.research-window.v1"


def run(home, app, profile=WINDOW, *, start=3600000, end=14400000):
    auth = _bootstrap_session(app)
    fixtures = Path(__file__).resolve().parent / "fixtures"
    payload = {
        "kind": "research.backtest",
        "correlation_id": "research-ui",
        "pack_path": str(fixtures / "packs/sma_cross.json"),
        "dataset_csv": str(fixtures / "candles/kraken_SUIUSD_1h_sample.csv"),
        "venue": "kraken",
        "pair": "SUIUSD",
        "fee_bps": 12,
        "slippage_bps": 5,
        "from_ms": start,
        "to_ms": end,
    }
    headers = _auth_headers(*auth)
    if profile is not None:
        headers.append((HEADER, profile))
    status, _, raw, _ = _post_json(app, "/api/v1/research/jobs", payload, headers=headers)
    assert status == 200
    job = json.loads(raw)["id"]
    assert _wait_terminal(app, *auth, job)["state"] == "succeeded"
    return job, _read_headers(auth[1])


def fetch(app, path, headers, profile=None):
    if profile is not None:
        headers = [*headers, (HEADER, profile)]
    status, _, raw, _ = asgi_call(app, method="GET", path=path + "/download", headers=headers)
    return status, raw


@pytest.mark.parametrize("version", [None, WINDOW])
def test_windowed_download_is_explicit_persistent_and_preserves_both_legacy_digests(home, version):
    app = _build_app(home)
    job, headers = run(home, app, version)
    path = f"/api/v1/jobs/{job}/result"
    inline = _get(app, path, headers)[2]
    receipt = inline["legacy_receipt"]
    original = canonical_receipt_bytes(receipt)
    assert "from_ms" not in receipt and receipt["from"] == receipt["to"] == "1970-01-01"
    window = canonical_receipt_bytes({**receipt, "export_schema": SCHEMA, "from_ms": 3600000, "to_ms": 14400000})
    persisted = (home / "research-jobs" / f"{job}.json").read_bytes()
    body = json.loads(persisted)
    assert body["result"] == inline
    assert body["run"]["receipt_canonical_sha256"] == hashlib.sha256(original).hexdigest()
    for _ in range(2):
        assert fetch(app, path, headers[:1], WINDOW)[0] == 403
        assert fetch(app, path, headers, "unknown")[0] == 400
        assert fetch(app, path, headers) == (200, window if version else original)
        assert fetch(app, path, headers, WINDOW) == (200, window)
        assert fetch(app, path, headers, "canonical") == (200, original)
        assert app.state.krellbot.jobs.result_for(job) == inline
        assert (home / "research-jobs" / f"{job}.json").read_bytes() == persisted
        app = _build_app(home)
        headers = _read_headers(_bootstrap_session(app)[1])


def test_export_uses_first_and_last_scored_bars_and_rejects_missing_or_reversed_evidence(home):
    app = _build_app(home)
    job, headers = run(home, app, start=0, end=86400000)
    path = f"/api/v1/jobs/{job}/result"
    result = json.loads(fetch(app, path, headers)[1])
    assert result["from_ms"] == 0 and result["to_ms"] == 25200000
    file = home / "research-jobs" / f"{job}.json"
    state = json.loads(file.read_bytes())
    original = canonical_receipt_bytes(state["result"]["legacy_receipt"])
    for trace in ([], [{"bar_ts": False}], [{"bar_ts": 86400000}], [{"bar_ts": 3600000}, {"bar_ts": 0}]):
        state["result"]["trace"] = trace
        file.write_text(json.dumps(state))
        app = _build_app(home)
        headers = _read_headers(_bootstrap_session(app)[1])
        assert fetch(app, path, headers)[0] == 409
        assert fetch(app, path, headers, "canonical") == (200, original)
