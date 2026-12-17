"""Offline validation is gated, side-effect free and safe to display."""

import json

from krellbot.pack.event_contract import pack_from_run
from tests.test_markets_read_api import PAPER, call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_market_workflow import config


def test_validate_research_pack_without_provider_or_funding(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    pack = pack_from_run(config("polymarket", as_of_ms=1, expires_at_ms=1234))
    pack["entry"] = {"kind": "threshold", "leg": "no", "max_price": "0.4"}
    pack["risk"].update(sizing={"kind": "kelly", "fraction": "0.25"}, max_loss="7")
    path = PAPER + "validate"
    body = json.dumps({"pack": pack}).encode()
    assert call(app, path, headers[:-1], "POST", body)[0] == 403
    status, meta, data = call(app, path, headers, "POST", body)
    assert status == 200 and data == {"valid": True, "capital": "7"}
    assert meta["cache-control"] == "no-store"
    assert call(app, PAPER + "arm", headers, "POST", body)[0] == 403
    assert call(app, PAPER + "runs", headers)[2] == {"runs": []}
    assert not (tmp_path / "run" / "prediction-runs.enabled").exists()


def test_validate_rejects_malformed_or_oversized_input_without_echo(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    pack = pack_from_run(config("kalshi"))
    pack["risk"]["daily_loss"] = "<private>"
    path = PAPER + "validate"
    for raw in [json.dumps({"pack": pack}).encode(), b'{"pack":{},"pack":{}}', b'{"pack":{},"arm":true}']:
        status, _, data = call(app, path, headers, "POST", raw)
        assert status == 400 and "<private>" not in data["error"]["message"]
    assert call(app, path, headers, "POST", b" " * 16385)[0] == 413
