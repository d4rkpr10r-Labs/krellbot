"""A ready capture cannot turn an earlier market update into executable evidence."""

import json
from copy import deepcopy

import pytest

from krellbot.pack.event_contract import pack_from_run
from krellbot.predictions.private_replay import PrivateReplay
from krellbot.predictions.replay import capture, recording_preview, replay
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import call
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_record_replay import NOW, PATH
from tests.test_prediction_replay_evidence import digest
from tests.test_prediction_replay_refusals import tree

workstation = events.workstation


@pytest.fixture(params=["kalshi", "polymarket"])
def example(request, workstation, tmp_path):
    _, _, venue = workstation
    provider = request.param
    run = events.config(provider)
    pack = pack_from_run(run)
    data = capture(tmp_path, provider, run["market_id"], venue)
    data["observations"] += capture(tmp_path, provider, run["market_id"], venue)["observations"]
    for row in data["observations"]:
        row["market"]["open_ts_ms"] = NOW
    return data, {"pack": pack, "pack_revision": digest(pack)}


@pytest.mark.parametrize("when", ["decision", "later"])
@pytest.mark.parametrize("evidence", ["market", "book"])
def test_preopening_update_or_depth_never_enters_an_eligible_capture(example, when, evidence):
    data, strategy = example
    first, second = data["observations"]
    row = first if when == "decision" else second
    opened = NOW if when == "decision" else first["captured_at_ms"] + 2
    # The later book is still after the intent when the venue postpones opening.
    row["market"]["open_ts_ms"] = opened
    row[evidence]["observed_at_ms"] = opened - 1
    assert opened <= row["captured_at_ms"] < row["market"]["close_ts_ms"]
    with pytest.raises(ValueError, match="trading window"):
        recording_preview(data)
    with pytest.raises(ValueError, match="trading window"):
        replay(data, strategy, recording_sha256=digest(data))


@pytest.mark.parametrize(
    "fault", ["wrong_unit", "closed_capture", "combination", "unsupported_bounds", "unsupported_payoff"]
)
def test_invalid_execution_evidence_is_refused_even_with_matching_digests(example, fault):
    data, strategy = example
    for row in data["observations"]:
        market = row["market"]
        if fault == "wrong_unit":
            market["payoff"]["currency"] = "USD" if data["provider"] == "polymarket" else "pUSD"
        elif fault == "closed_capture":
            market["close_ts_ms"] = data["observations"][-1]["captured_at_ms"]
        elif fault == "combination":
            market["is_combination"] = True
        elif fault == "unsupported_bounds":
            market["settlement_bounds"] = "unsupported"
        else:
            market["payoff"].update(model="unsupported", unsupported_reason="unsupported_contract")
    with pytest.raises(ValueError):
        replay(data, strategy, recording_sha256=digest(data))
    with pytest.raises(ValueError):
        recording_preview(data)


@pytest.mark.parametrize("route", ["", "/preview", "/import"])
def test_no_private_ledger_opens_on_bad_last_frame(workstation, tmp_path, monkeypatch, example, route):
    app, headers, venue = workstation
    data, strategy = example
    later = data["observations"][-1]
    later["book"]["observed_at_ms"] = NOW - 1
    options = {"strategy": strategy, "recording_sha256": digest(data)}
    raw = json.dumps(data).encode()
    if route == "/import":
        raw = json.dumps(options).encode() + b"\n" + raw
    elif not route:
        raw = json.dumps({**options, "recording": data}).encode()
    before, calls = tree(tmp_path), len(venue.calls)
    monkeypatch.setattr(PrivateReplay, "session", lambda *_: pytest.fail("invalid recording reached the ledger"))
    status, _, body = call(app, PATH + route, headers, "POST", raw)
    assert status == 400 and "trading window" in body["error"]["message"]
    assert tree(tmp_path) == before and len(venue.calls) == calls


def test_venue_bound_opening_and_missing_depth_stay_distinct(example):
    data, strategy = example
    first, second = data["observations"]
    first["market"]["observed_at_ms"] = first["book"]["observed_at_ms"] = NOW
    assert recording_preview(data)["book_count"] == 2
    assert [e["status"] for e in replay(data, strategy)["events"]] == ["waiting", "filled"]
    second["book"] = None
    assert recording_preview(data)["book_count"] == 1
    assert not replay(data, strategy)["account"]["orders"]


def test_status_before_open_and_final_after_close_are_not_entry_evidence():
    data = tape()
    first, _, final = data["observations"]
    inactive = deepcopy(first)
    inactive.update(book=None, fees=None, captured_at_ms=NOW - 1)
    inactive["market"].update(lifecycle="pre_open", provider_status="initialized", observed_at_ms=NOW - 1)
    data["observations"].insert(0, inactive)
    for row in data["observations"]:
        row["market"].update(open_ts_ms=NOW, close_ts_ms=NOW + 1500)
    assert recording_preview(data)["book_count"] == 2
    assert [e["status"] for e in replay(data, exact())["events"]][-3:] == ["waiting", "filled", "settled"]
    final["market"]["payoff"]["currency"] = "pUSD"
    with pytest.raises(ValueError, match="settlement unit"):
        recording_preview(data)
    with pytest.raises(ValueError, match="settlement unit"):
        replay(data, exact())


def test_a_closed_market_can_report_status_but_cannot_offer_executable_depth():
    data = tape()
    second = data["observations"][1]
    second["market"].update(lifecycle="closed", provider_status="closed")
    with pytest.raises(ValueError, match="trading window"):
        recording_preview(data)
    with pytest.raises(ValueError, match="trading window"):
        replay(data, exact())
    second.update(book=None, fees=None)
    assert recording_preview(data)["book_count"] == 1
    assert not replay(data, exact())["account"]["orders"]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"is_combination": True}, "combination_market"),
        ({}, "unsupported_payoff"),
        ({"settlement_bounds": "floor"}, "settlement_bounds_unsupported"),
        ({"lifecycle": "closed", "provider_status": "closed"}, "not_open"),
    ],
)
def test_status_only_observations_keep_the_original_execution_refusal(example, change, reason):
    data, strategy = example
    for frame in data["observations"]:
        frame.update(book=None, fees=None)
        frame["market"].update(change)
        if reason == "unsupported_payoff":
            frame["market"]["payoff"].update(model="unsupported", unsupported_reason="unsupported_contract")
    assert recording_preview(data)["book_count"] == 0
    result = replay(data, strategy)
    assert not result["account"]["orders"]
    assert [event["reason"] for event in result["events"]] == [reason, reason]


@pytest.mark.parametrize("route", ["", "/preview", "/import"])
def test_public_refusal_names_only_the_verified_unit_check(workstation, example, route):
    app, headers, _ = workstation
    data, strategy = example
    for row in data["observations"]:
        row["market"]["payoff"]["currency"] = "untrusted local note"
    raw = json.dumps(data).encode()
    if route == "/import":
        raw = json.dumps({"strategy": strategy}).encode() + b"\n" + raw
    elif not route:
        raw = json.dumps({"recording": data, "strategy": strategy}).encode()
    status, _, result = call(app, PATH + route, headers, "POST", raw)
    assert status == 400
    assert result["error"] == {
        "code": "invalid_replay",
        "message": "Recorded settlement unit does not match the provider.",
    }
