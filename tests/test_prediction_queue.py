"""Opt-in queue and wire-latency sensitivity use observed post-intent depth only."""

import json

import pytest

from krellbot.predictions.replay import capture, replay
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_record_replay import NOW, PATH, observation, recording, strategy

workstation = events.workstation


def assumptions(queue="0", latency=0):
    return {"queue_ahead": queue, "latency_ms": latency}


def test_default_hashes_unchanged_and_opt_in_changes_only_execution_evidence():
    before = replay(tape(), exact())
    evidence = before["evidence"]
    assert evidence["scenario_sha256"] == "e751d211e2eacfe347cede84d05c9d414573bd6f14526637eac29fda789c0a45"
    assert evidence["ordered_decisions_sha256"] == "a784746ae2c283a0393ce3ea88a112c534e3f96f12e5d1371d1cbe396e35edcc"
    assert evidence["cash_sha256"] == "a29388559716f88271cf483c915c4e421b485702b62377f724707308e8dc1e2e"
    data = tape()
    options = assumptions("9", 1000)
    changed = replay(data, exact(), execution=options)
    assert data == tape() and replay(data, exact(), execution=options) == changed
    assert changed["events"][1]["order"]["requested"] == "2"
    assert changed["events"][1]["order"]["filled"] == "1"
    assert changed["events"][1]["status"] == "partial"
    assert changed["evidence"]["scenario"]["execution"] == options
    assert changed["fill_model"] == "prediction-paper-queue-v1"
    for key in ("pack_sha256", "effective_pack_sha256", "recording_sha256", "metadata_sha256"):
        assert changed["evidence"][key] == evidence[key]
    for key in ("scenario_sha256", "ordered_decisions_sha256", "cash_sha256"):
        assert changed["evidence"][key] != evidence[key]
    assert replay(data, exact()) == before


def test_latency_uses_book_time_and_never_lends_future_depth():
    data = recording(*(observation(NOW + i) for i in (0, 1000, 2000)))
    data["observations"][1]["book"]["observed_at_ms"] = NOW + 999
    delayed = replay(data, exact(), execution=assumptions(latency=1000))
    assert [event["status"] for event in delayed["events"]] == ["waiting", "waiting", "filled"]
    assert delayed["events"][1]["reason"] == "awaiting_simulated_latency"
    assert delayed["events"][2]["order"]["filled"] == "2"
    data["observations"].pop()
    pending = replay(data, exact(), execution=assumptions(latency=1000))
    assert pending["pending_at_end"] and pending["account"]["orders"] == []


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_queue_uses_native_no_depth_and_never_expands_the_limit(workstation, tmp_path, provider):
    _, _, venues = workstation
    market = events.config(provider)["market_id"]
    data = capture(tmp_path, provider, market, venues)
    data["observations"] += capture(tmp_path, provider, market, venues)["observations"]
    config = strategy(quantity="5", probability_yes="0.10")
    assert replay(data, config)["events"][1]["order"]["filled"] == "5"
    one = replay(data, config, execution=assumptions("19"))
    assert one["events"][1]["order"]["intent"] == "buy_no"
    assert one["events"][1]["order"]["filled"] == "1"
    gone = replay(data, config, execution=assumptions("20"))
    assert gone["events"][1]["order"]["filled"] == "0"
    assert gone["account"]["cash"] == "100" and gone["account"]["fees"] == "0"


def test_crossed_post_intent_book_never_becomes_tradable_when_queue_removes_a_level():
    data = tape()
    book = data["observations"][1]["book"]
    book["yes_bids"][0]["price"] = book["no_asks"][0]["price"] = "0.50"
    result = replay(data, exact(), execution=assumptions("10"))
    assert result["events"][1]["reason"] == "invalid_book"
    assert result["account"]["orders"] == []


def test_authenticated_comparison_rebinds_queue_scenario_and_refuses_unknown_fields(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    body = {"recording": tape(), "strategy": exact()}

    def post(value):
        return call(app, PATH, headers, "POST", json.dumps({**body, "execution": value}).encode())

    for invalid in (
        None,
        {},
        assumptions(9),
        assumptions("1.001"),
        assumptions("-1"),
        assumptions("1e3"),
        assumptions("1000001"),
        assumptions(latency=True),
        assumptions(latency=60001),
        assumptions(latency=-1),
        {**assumptions(), "secret": "x"},
    ):
        assert post(invalid)[0] == 400
    status, _, result = post(assumptions("9"))
    assert status == 200
    evidence = result["evidence"]
    body.update(
        recording_sha256=evidence["recording_sha256"],
        comparison={"scenario_sha256": evidence["scenario_sha256"], "rerun_index": 1},
    )
    assert post(assumptions("9"))[2]["event"] == result["events"][1]
    assert post(assumptions("8"))[0] == 400


def test_competition_cannot_hide_invalid_prices_on_the_execution_book():
    data = tape()
    book = data["observations"][1]["book"]
    book["yes_asks"].insert(0, {"price": "0.495", "quantity": "1"})
    book["no_bids"].insert(0, {"price": "0.505", "quantity": "1"})
    for options in ({}, {"execution": assumptions("1")}):
        result = replay(data, exact(), **options)
        assert result["events"][1]["reason"] == "off_grid_depth"
        assert result["account"]["orders"] == []
