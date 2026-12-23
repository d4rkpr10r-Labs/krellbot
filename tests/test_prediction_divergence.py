"""Compare local paper history to replay in observation order, preserving gaps."""

import json
import sqlite3
from contextlib import closing

import pytest

from krellbot.application.prediction_runs import PredictionRuns
from krellbot.domain.event_contract import PRODUCTION, EventContractId
from krellbot.predictions.replay import _frame, replay
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_record_replay import PATH, TICKER


def paper(home, *, length=3, paused=False):
    identity = EventContractId("kalshi", PRODUCTION, TICKER)
    observations = [_frame(row, identity) for row in tape()["observations"]]
    current = observations[0]
    clients = {"kalshi": current}
    service = PredictionRuns(home, clients, clock_ms=lambda: current.at_ms, wait=lambda _: None)
    service.command("arm", {"pack": exact()["pack"]})
    if paused:
        service.command("pause", {"run_id": "example"})
    for i, current in enumerate(observations[:length]):
        clients["kalshi"] = current
        service.command("tick", {"run_id": "example", "request_id": f"request-{9 - i}"})
    return service


def request(recording=None, strategy=None, **options):
    recording, strategy = recording or tape(), strategy or exact()
    evidence = replay(recording, strategy)["evidence"]
    return {
        "recording": recording,
        "strategy": strategy,
        "recording_sha256": evidence["recording_sha256"],
        "comparison": {"scenario_sha256": evidence["scenario_sha256"], **options},
    }


def post(home, body, expected=200):
    app = _build_app(home)
    payload = json.dumps(body).encode()
    assert call(app, PATH, [HOST], "POST", payload)[0] == 403
    status, _, result = call(app, PATH, session(app), "POST", payload)
    assert status == expected, result
    return result


def test_reordered_ticks_caught_at_first_index_despite_equal_cash(tmp_path, monkeypatch):
    service = paper(tmp_path)
    payload = request()
    before = service.detail("example")
    monkeypatch.setattr("urllib.request.build_opener", lambda *_: pytest.fail("network during comparison"))
    result = post(tmp_path, payload)
    assert result["same"] == result["total"] == 3 and result["first_difference"] is None
    assert not any(result["counts"].values())
    with closing(sqlite3.connect(service.path)) as db, db:
        (a, b) = db.execute("SELECT request_id, decision FROM prediction_ticks ORDER BY rowid LIMIT 2")
        db.execute("UPDATE prediction_ticks SET decision=? WHERE request_id=?", (b[1], a[0]))
        db.execute("UPDATE prediction_ticks SET decision=? WHERE request_id=?", (a[1], b[0]))
    result = post(tmp_path, payload)
    first = result["first_difference"]
    assert first["index"] == 0 and first["paper"]["status"] == "filled" and first["replay"]["status"] == "waiting"
    assert first["paper"]["pack_revision"] == exact()["pack_revision"]
    assert first["paper"]["market_id"] == TICKER
    assert result["same"] == 1 and result["counts"]["timing"] == result["counts"]["fill"] == 2
    assert result["counts"]["cost"] == 2
    assert "Published reading" not in json.dumps(result)
    assert service.detail("example") == before


def test_input_changes_and_settlement_are_separate_from_gate_differences(tmp_path):
    paper(tmp_path)
    changed = tape()
    changed["observations"][0]["book"]["yes_bids"][0]["quantity"] = "11"
    changed["observations"][0]["book"]["no_asks"][0]["quantity"] = "11"
    changed["observations"][2]["market"].update(result="no", settlement_value="0")
    comparison = post(tmp_path, request(changed))
    assert comparison["counts"]["data"] == 1
    assert comparison["counts"]["settlement"] == 1
    assert comparison["first_difference"]["categories"] == ["data"]
    paper(tmp_path / "other", paused=True)
    comparison = post(tmp_path / "other", request())
    assert "gate" in comparison["first_difference"]["categories"]


def test_absent_legacy_unmatched_and_variant_rows_never_count_as_equal(tmp_path):
    payload = request()
    unknown = post(tmp_path, payload)
    assert unknown["same"] == 0 and unknown["counts"]["unmatched"] == 3
    assert unknown["first_difference"]["paper"] is None
    service = paper(tmp_path, length=2)
    with closing(sqlite3.connect(service.path)) as db, db:
        db.execute(
            "UPDATE prediction_ticks SET decision=json_remove(decision,'$.comparison') WHERE request_id='request-9'"
        )
    result = post(tmp_path, payload)
    assert result["counts"]["unmatched"] == 2 and result["same"] == 1
    variant = post(tmp_path, request(strategy={**exact(), "changes": {"minimum_edge": "0.021"}}))
    assert variant["counts"]["unmatched"] == 3 and variant["same"] == 0


def test_single_decision_rerun_uses_only_its_prefix_and_leaves_saved_history_intact(tmp_path, monkeypatch):
    service = paper(tmp_path)
    body = request(rerun_index=1)
    before = service.detail("example")
    seen = []
    original = PredictionRuns.command

    def track(self, action, payload):
        assert self.home != tmp_path
        if action == "tick":
            seen.append(payload["request_id"])
        return original(self, action, payload)

    monkeypatch.setattr(PredictionRuns, "command", track)
    rerun = post(tmp_path, body)
    assert seen == ["observation-0", "observation-1"]
    assert rerun["index"] == 1 and rerun["event"]["order"]["filled"] == "2"
    assert rerun["balance"] == {"cash": "3.165", "fees": "0.035", "realized_pnl": "0"}
    assert rerun["scenario_sha256"] == body["comparison"]["scenario_sha256"]
    assert "events" not in rerun and service.detail("example") == before
    seen.clear()
    for invalid in (-1, 3, True, None, 1.0):
        body["comparison"]["rerun_index"] = invalid
        post(tmp_path, body, 400)
    body["comparison"] = {"scenario_sha256": "0" * 64}
    post(tmp_path, body, 400)
    del body["recording_sha256"]
    post(tmp_path, body, 400)
    assert seen == []


def test_polymarket_same_numeric_id_different_token_pair_is_unmatched(tmp_path, monkeypatch):
    from krellbot.pack.event_contract import pack_from_run
    from krellbot.predictions.replay import capture
    from tests import test_prediction_market_workflow as events
    from tests.test_prediction_replay_evidence import digest

    venues = events.VenueFixtures()
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("time.time_ns", lambda: venues.ms * 1000000)
    data = capture(tmp_path, "polymarket", "123", venues)
    data["observations"] += capture(tmp_path, "polymarket", "123", venues)["observations"]
    pack = pack_from_run(events.config("polymarket"))
    saved = {"pack": pack, "pack_revision": digest(pack)}
    identity = EventContractId("polymarket", PRODUCTION, "123")
    observations = [_frame(row, identity) for row in data["observations"]]
    current = observations[0]
    clients = {"polymarket": current}
    service = PredictionRuns(tmp_path, clients, clock_ms=lambda: current.at_ms, wait=lambda _: None)
    service.command("arm", {"pack": pack})
    for i, current in enumerate(observations):
        clients["polymarket"] = current
        service.command("tick", {"run_id": pack["id"], "request_id": f"poly-{i}"})
    assert post(tmp_path, request(data, saved))["same"] == 2
    for frame in data["observations"]:
        frame["instrument"]["yes_asset_id"] = frame["book"]["instrument"]["yes_asset_id"] = "321"
    changed = post(tmp_path, request(data, saved))
    assert changed["same"] == 0 and changed["counts"]["unmatched"] == 2
    assert changed["first_difference"]["index"] == 0


def test_provider_prose_cleaned_in_the_recording_is_not_a_data_difference(tmp_path, monkeypatch):
    from krellbot.application.markets import _provider
    from krellbot.pack.event_contract import pack_from_run
    from krellbot.predictions.replay import capture
    from tests import test_prediction_market_workflow as events
    from tests.test_prediction_replay_evidence import digest

    venues = events.VenueFixtures()
    venues.poly.row["description"] = "Count the published time.\n\nThe venue publishes the result."
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("time.time_ns", lambda: venues.ms * 1000000)
    data = capture(tmp_path, "polymarket", "123", venues)
    data["observations"] += capture(tmp_path, "polymarket", "123", venues)["observations"]
    assert "\n" not in data["observations"][0]["market"]["rules_primary"]
    pack = pack_from_run(events.config("polymarket"))
    clients = {"polymarket": _provider("polymarket", venues)}
    service = PredictionRuns(tmp_path, clients, clock_ms=lambda: venues.ms, wait=lambda _: None)
    service.command("arm", {"pack": pack})
    service.command("tick", {"run_id": pack["id"], "request_id": "poly-0"})
    result = post(tmp_path, request(data, {"pack": pack, "pack_revision": digest(pack)}))
    first = result["first_difference"]
    assert first["index"] == 0 and "unmatched" not in first["categories"]
    assert result["counts"]["data"] == 0


def test_invalid_observation_clock_cannot_appear_as_complete_evidence(tmp_path):
    service = paper(tmp_path)
    with closing(sqlite3.connect(service.path)) as db, db:
        db.execute("UPDATE prediction_ticks SET decision=json_replace(decision,'$.comparison.checked_ms','bad')")
    result = post(tmp_path, request())
    assert result["same"] == 0 and result["counts"]["unmatched"] == 3
    assert result["first_difference"]["paper"] is None


@pytest.mark.parametrize(("key", "value"), [("version", "true"), ("version", "1.0"), ("native_sha256", '"secret"')])
def test_unknown_receipt_identity_is_unmatched_and_never_echoed(tmp_path, key, value):
    service = paper(tmp_path)
    with closing(sqlite3.connect(service.path)) as db, db:
        db.execute(
            "UPDATE prediction_ticks SET decision=json_replace(decision,?,json(?))",
            ("$.comparison." + key, value),
        )
    result = post(tmp_path, request())
    assert result["same"] == 0 and result["counts"]["unmatched"] == 3
    assert result["first_difference"]["paper"] is None and "secret" not in json.dumps(result)
