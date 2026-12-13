"""Exact replay refuses mismatched evidence before touching a paper run."""

import copy
import json

import pytest

from krellbot.application import live_gate
from krellbot.pack.event_contract import pack_from_run
from krellbot.predictions.replay import capture, replay
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import PAPER, call
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_record_replay import NOW, PATH, observation, recording
from tests.test_prediction_replay_evidence import digest

workstation = events.workstation


def post(app, headers, data, saved, **extra):
    body = json.dumps({"strategy": saved, "recording": data, **extra}).encode()
    return call(app, PATH, headers, "POST", body)


def tree(home):
    return {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()}


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_saved_pack_and_recording_round_trip_under_freeze(workstation, tmp_path, provider, monkeypatch):
    app, headers, venues = workstation
    pack = pack_from_run(events.config(provider))
    pack["risk"].update(max_loss="9.000", per_market_capital="12.5", per_run_capital="20")
    pack["forecast"]["input_version"] = "dated-observation-7"
    events.command(app, headers, "arm", pack=pack)
    status, _, run = call(app, PAPER + "runs/" + pack["id"], headers)
    assert status == 200
    saved = {k: run[k] for k in ("pack", "pack_revision")}
    assert saved == {"pack": pack, "pack_revision": digest(pack)}
    data = capture(tmp_path, provider, run["market_id"], venues)
    data["observations"] += capture(tmp_path, provider, run["market_id"], venues)["observations"]
    live_gate.engage_kill(tmp_path, reason="isolated replay", now=NOW // 1000)
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    before, calls = tree(tmp_path), len(venues.calls)
    try:
        status, _, result = post(app, headers, data, saved, recording_sha256=digest(data))
        assert status == 200, result
        assert result["evidence"]["pack_sha256"] == digest(pack)
        assert [e["status"] for e in result["events"]] == ["waiting", "filled"]
        assert result["account"]["funding"] == "9"
        assert result["account"]["orders"][0]["provenance"]["pack_revision"] == digest(pack)
        altered = copy.deepcopy(data)
        altered["observations"][1]["captured_at_ms"] += 1
        assert post(app, headers, altered, saved, recording_sha256=digest(data))[0] == 400
        assert post(app, headers, data, dict(saved, pack_revision="b" * 64))[0] == 400
        other = copy.deepcopy(pack)
        other["market"]["market_id"] = "456"
        assert post(app, headers, data, {"pack": other, "pack_revision": digest(other)})[0] == 400
        data["observations"].reverse()
        assert post(app, headers, data, saved)[0] == 400
    finally:
        assert len(venues.calls) == calls and tree(tmp_path) == before


def test_native_tokens_must_agree_with_each_book_and_every_observation(workstation, tmp_path):
    app, headers, venues = workstation
    data = capture(tmp_path, "polymarket", "123", venues)
    data["observations"] += capture(tmp_path, "polymarket", "123", venues)["observations"]
    second = data["observations"][1]
    assert second["instrument"]["yes_asset_id"] == "789"
    assert second["instrument"]["no_asset_id"] == "456"
    pack = pack_from_run(events.config("polymarket"))
    saved = {"pack": pack, "pack_revision": digest(pack)}
    second["book"]["instrument"]["yes_asset_id"] = "321"
    for include_market in (False, True):
        if include_market:
            second["instrument"]["yes_asset_id"] = "321"
        status, _, error = post(app, headers, data, saved)
        assert status == 400 and "token" in error["error"]["message"]
    del second["instrument"]
    assert post(app, headers, data, saved)[0] == 400


def test_expired_retained_signal_never_fills_or_stays_pending():
    saved = exact()
    saved["pack"]["forecast"]["expires_at_ms"] = NOW + 1000
    saved["pack_revision"] = digest(saved["pack"])
    result = replay(recording(observation(NOW), observation(NOW + 1000)), saved)
    assert result["events"][1]["reason"] == "forecast_expired"
    assert not result["pending_at_end"] and not result["account"]["orders"]
    with pytest.raises(ValueError, match="forecast"):
        replay(recording(observation(NOW + 1000), observation(NOW + 2000)), saved)


def test_no_later_book_or_empty_depth_never_invents_a_fill():
    for missing in ("repeat", "empty", "absent"):
        data = tape()
        second = data["observations"][1]
        if missing == "repeat":
            second["book"]["observed_at_ms"] = NOW
        elif missing == "empty":
            for side in ("yes_bids", "yes_asks", "no_bids", "no_asks"):
                second["book"][side] = []
        else:
            second["book"] = None
        result = replay(data, exact())
        assert not any(order["fills"] for order in result["account"]["orders"])
        assert result["account"]["cash"] == "4.2"
        assert not result["pending_at_end"]


def test_missing_native_identity_is_unknown_and_a_malformed_book_is_refused(workstation, tmp_path):
    app, headers, venues = workstation
    data = capture(tmp_path, "polymarket", "123", venues)
    data["observations"] += capture(tmp_path, "polymarket", "123", venues)["observations"]
    pack = pack_from_run(events.config("polymarket"))
    saved = {"pack": pack, "pack_revision": digest(pack)}
    data["observations"][1]["book"] = "invalid"
    assert post(app, headers, data, saved)[0] == 400
    del data["observations"][0]["instrument"]
    status, _, error = post(app, headers, data, saved)
    assert status == 400 and "identity unavailable" in error["error"]["message"]
