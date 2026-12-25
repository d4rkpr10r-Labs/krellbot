"""A replay uses the complete saved event strategy, including its independent caps."""

import json
from hashlib import sha256

import pytest

from krellbot.pack.event_contract import pack_from_run
from krellbot.predictions.replay import replay
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_record_replay import NOW, PATH, TICKER, observation, recording, strategy


def exact():
    pack = pack_from_run(dict(strategy(), run_id="example", provider="kalshi", market_id=TICKER))
    pack["forecast"].update(input_version="station-été-2", source="  Published reading  ", probability_yes="0.9000")
    pack["risk"].update(per_market_capital="10.04", per_run_capital="19.000", max_loss="4.20")
    encoded = json.dumps(pack, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"pack": pack, "pack_revision": sha256(encoded).hexdigest()}


def tape():
    return recording(observation(NOW), observation(NOW + 1000), observation(NOW + 2000, finalized=True))


def test_exact_pack_revision_survives_projection_and_settlement(tmp_path):
    request = exact()
    app = _build_app(tmp_path)
    payload = json.dumps({"recording": tape(), "strategy": request}).encode()
    status, _, body = call(app, PATH, session(app), "POST", payload)
    assert status == 200, body
    assert body["pack_sha256"] == request["pack_revision"]
    account = body["account"]
    assert account["funding"] == "4.2" and account["cash"] == "5.165"
    assert account["orders"][0]["provenance"]["pack_revision"] == request["pack_revision"]
    assert [e["status"] for e in body["events"]] == ["waiting", "filled", "settled"]
    assert all(event["pack_revision"] == request["pack_revision"] for event in body["events"])
    assert request == exact()


@pytest.mark.parametrize("key", ["pack_revision", "pack"])
def test_exact_replay_never_silently_substitutes_a_manual_forecast(key):
    incomplete = exact()
    del incomplete[key]
    with pytest.raises(ValueError):
        replay(tape(), incomplete)
