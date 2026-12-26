"""A replay decides and fills only from reads taken while the market traded.

A capture can end after the opening time while its market record or book was read before it. The replay
neither decides nor fills from such an observation and says `before_open_time`. A later observation that
moves the opening time past a book the replay could already use contradicts the recording, which is refused
whole. The close and every observation the engine already refuses keep their reasons (ADR 1163).
"""

import asyncio
import json
from copy import deepcopy

import pytest

from krellbot.pack.event_contract import pack_from_run
from krellbot.predictions.private_replay import PrivateReplay
from krellbot.predictions.replay import OPENING_MOVED, capture, recording_preview, replay
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import call
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_large_recording import Client
from tests.test_prediction_record_replay import NOW, PATH
from tests.test_prediction_replay_evidence import digest
from tests.test_prediction_replay_refusals import tree

workstation = events.workstation
FILLED = ["waiting", "filled", "holding"]


@pytest.fixture(params=["kalshi", "polymarket"])
def example(request, workstation, tmp_path):
    """Three captures of one market through the real adapters, and the saved pack that trades it."""
    _, _, venues = workstation
    run = events.config(request.param)
    data = capture(tmp_path, request.param, run["market_id"], venues)
    for _ in range(2):
        data["observations"] += capture(tmp_path, request.param, run["market_id"], venues)["observations"]
    pack = pack_from_run(run)
    return data, {"pack": pack, "pack_revision": digest(pack)}


def statuses(result):
    return [event["status"] for event in result["events"]]


def reasons(result):
    return [(event["status"], event["reason"]) for event in result["events"]]


def opens_at_first_capture(data):
    """The market opens as the first capture ends. Its market record and book are read at that instant."""
    first = data["observations"][0]
    opening = first["captured_at_ms"]
    for row in data["observations"]:
        row["market"]["open_ts_ms"] = opening
    first["market"]["observed_at_ms"] = first["book"]["observed_at_ms"] = opening
    return first, opening


def answer(app, headers, route, data, options):
    """Status and body from one route: the JSON replay, the streamed import, or the preview of the file alone.

    A streamed upload comes from a client that stays until the answer ends, as a browser does.
    """
    if route == "import":
        upload = json.dumps(options).encode() + b"\n" + json.dumps(data).encode()
        return asyncio.run(Client(upload).request(app, headers, PATH + "/import"))
    if route == "preview":
        return asyncio.run(Client(json.dumps(data).encode()).request(app, headers, PATH + "/preview"))
    status, _, body = call(app, PATH, headers, "POST", json.dumps({**options, "recording": data}).encode())
    return status, body


def refused_before_any_ledger(workstation, tmp_path, monkeypatch, data, strategy, route):
    """The answer of a route that must refuse the recording before a simulated ledger, a provider call or a write."""
    app, headers, venues = workstation
    options = {"strategy": strategy, "recording_sha256": digest(data)}
    if route == "rerun":
        options["comparison"] = {"scenario_sha256": "0" * 64, "rerun_index": 1}
    before, calls = tree(tmp_path), len(venues.calls)
    monkeypatch.setattr(PrivateReplay, "session", lambda *_: pytest.fail("a refused recording reached a ledger"))
    result = answer(app, headers, "direct" if route == "rerun" else route, data, options)
    assert tree(tmp_path) == before and len(venues.calls) == calls
    return result


@pytest.mark.parametrize("read", ["market", "book"])
def test_a_read_before_opening_never_decides_though_its_capture_ends_after_the_opening(example, read):
    data, strategy = example
    first, opening = opens_at_first_capture(data)
    assert statuses(replay(data, strategy)) == FILLED  # reads exactly at the opening count
    first[read]["observed_at_ms"] = opening - 1
    result = replay(data, strategy)
    assert statuses(result) == ["refused", "waiting", "filled"]
    assert result["events"][0]["reason"] == "before_open_time"
    second, third = data["observations"][1:]
    (order,) = result["account"]["orders"]
    # The second observation decided and the third filled. Nothing came from the first.
    assert order["provenance"]["decision_id"] == "observation-1"
    assert (order["created_ms"], order["book_observed_ms"]) == (
        second["captured_at_ms"],
        third["book"]["observed_at_ms"],
    )


def test_streamed_direct_and_rerun_replays_refuse_the_same_read_before_opening(workstation, example, tmp_path):
    app, headers, _ = workstation
    data, strategy = example
    first, opening = opens_at_first_capture(data)
    first["book"]["observed_at_ms"] = opening - 1
    direct = replay(deepcopy(data), strategy)
    assert reasons(direct)[0] == ("refused", "before_open_time")
    for route in ("direct", "import"):
        assert answer(app, headers, route, data, {"strategy": strategy}) == (200, direct)
    comparison = {"scenario_sha256": direct["evidence"]["scenario_sha256"], "rerun_index": 0}
    rerun = replay(data, strategy, recording_sha256=direct["sha256"], comparison=comparison, home=tmp_path)
    assert rerun["event"] == direct["events"][0]


def test_a_later_book_read_before_opening_says_so_and_the_decision_waits_for_the_next(example):
    data, strategy = example
    _, opening = opens_at_first_capture(data)
    stale = deepcopy(data["observations"][1])
    stale["captured_at_ms"] -= 1
    stale["book"]["observed_at_ms"] = opening - 1
    data["observations"].insert(1, stale)
    result = replay(data, strategy)
    assert reasons(result)[:2] == [("waiting", "awaiting_post_intent_book"), ("refused", "before_open_time")]
    # The first decision still waits, and fills at the next book, which was read after the opening.
    assert statuses(result)[2:] == ["filled", "holding"]
    (order,) = result["account"]["orders"]
    assert order["provenance"]["decision_id"] == "observation-0"
    assert order["book_observed_ms"] == data["observations"][2]["book"]["observed_at_ms"]


def test_a_capture_at_the_close_neither_decides_nor_fills(example):
    data, strategy = example
    close = data["observations"][1]["captured_at_ms"]
    for row in data["observations"]:
        row["market"]["close_ts_ms"] = close
    # The second capture ends at the close, after its reads. Neither it nor the third may fill the first decision.
    result = replay(data, strategy)
    assert reasons(result)[1:] == [("refused", "past_close_time")] * 2
    assert not result["account"]["orders"] and not result["pending_at_end"]
    for row in data["observations"]:
        row["market"]["close_ts_ms"] = close + 1
    assert statuses(replay(data, strategy)) == FILLED


@pytest.mark.parametrize(
    "terms",
    [
        "no open_ts_ms",
        "no close_ts_ms",
        {"open_ts_ms": None},
        {"open_ts_ms": str(NOW)},
        {"open_ts_ms": True},
        {"close_ts_ms": -1},
        {"close_ts_ms": NOW + 0.5},
        {"open_ts_ms": NOW + 1, "close_ts_ms": NOW},
    ],
)
def test_a_missing_or_unreadable_trading_window_refuses_the_recording_in_plain_words(workstation, terms):
    app, headers, _ = workstation
    data = tape()
    for row in data["observations"]:
        if isinstance(terms, str):
            del row["market"][terms.removeprefix("no ")]
        else:
            row["market"].update(terms)
    for check in (lambda: recording_preview(data), lambda: replay(data, exact())):
        with pytest.raises((KeyError, TypeError, ValueError)):
            check()
    status, _, body = call(app, PATH, headers, "POST", json.dumps({"strategy": exact(), "recording": data}).encode())
    assert (status, body) == (
        400,
        {"error": {"code": "invalid_replay", "message": "Check the market, strategy and request fields."}},
    )


def test_a_later_opening_time_past_an_earlier_book_refuses_the_recording(example, tmp_path):
    data, strategy = example
    first, second, third = data["observations"]
    earliest = min(first["market"]["observed_at_ms"], first["book"]["observed_at_ms"])
    for row in (second, third):
        row["market"]["open_ts_ms"] = earliest + 1
    # Alone, each observation was read at or after its own opening time.
    for row in data["observations"]:
        assert min(row["market"]["observed_at_ms"], row["book"]["observed_at_ms"]) >= row["market"]["open_ts_ms"]
    rerun = {"scenario_sha256": "0" * 64, "rerun_index": 0}
    for check in (
        lambda: recording_preview(data),
        lambda: replay(data, strategy),
        lambda: replay(data, strategy, recording_sha256=digest(data), comparison=rerun, home=tmp_path),
    ):
        with pytest.raises(ValueError) as refused:
            check()
        assert str(refused.value) == OPENING_MOVED
    # A read exactly at the moved opening time still counts.
    for row in (second, third):
        row["market"]["open_ts_ms"] = earliest
    assert statuses(replay(data, strategy)) == FILLED


@pytest.mark.parametrize("route", ["direct", "rerun", "import", "preview"])
def test_every_route_refuses_a_moved_opening_in_fixed_words_before_any_ledger(
    workstation, tmp_path, monkeypatch, example, route
):
    data, strategy = example
    first, _, third = data["observations"]
    third["market"]["open_ts_ms"] = first["book"]["observed_at_ms"] + 1
    code = "invalid_recording" if route == "preview" else "invalid_replay"
    assert refused_before_any_ledger(workstation, tmp_path, monkeypatch, data, strategy, route) == (
        400,
        {"error": {"code": code, "message": OPENING_MOVED}},
    )


@pytest.mark.parametrize("early", ["no book", "book before its opening", "book while not yet open"])
def test_an_opening_put_back_before_trading_or_moved_earlier_is_kept(example, early):
    data, strategy = example
    original = deepcopy(data)
    first, second, third = data["observations"]
    kalshi = data["provider"] == "kalshi"
    # The first observation could not trade: it has no book, or its reads come before its opening time, or the venue
    # had not opened the market yet. The venue then put the opening back to the second capture.
    first["market"].update(
        lifecycle="pre_open" if kalshi else "paused",
        provider_status="initialized" if kalshi else "not_accepting_orders",
        open_ts_ms=first["captured_at_ms"],
    )
    if early == "no book":
        first.update(book=None, fees=None)
    elif early == "book while not yet open":
        first["market"]["open_ts_ms"] = min(first["market"]["observed_at_ms"], first["book"]["observed_at_ms"])
    for row in (second, third):
        row["market"]["open_ts_ms"] = second["captured_at_ms"]
    second["market"]["observed_at_ms"] = second["book"]["observed_at_ms"] = second["captured_at_ms"]
    result = replay(data, strategy)
    assert reasons(result)[0] == ("refused", "not_open")
    assert statuses(result)[1:] == ["waiting", "filled"]
    assert recording_preview(data)["book_count"] == (2 if early == "no book" else 3)
    # An opening moved earlier leaves every earlier read after it.
    opens_at_first_capture(original)
    original["observations"][2]["market"]["open_ts_ms"] -= 1000
    assert statuses(replay(original, strategy)) == FILLED


def test_status_before_opening_and_a_final_after_close_still_settle():
    data = tape()
    first, _, final = data["observations"]
    early = deepcopy(first)
    early.update(book=None, fees=None, captured_at_ms=NOW - 1)
    early["market"].update(lifecycle="pre_open", provider_status="initialized", observed_at_ms=NOW - 1)
    data["observations"].insert(0, early)
    for row in data["observations"]:
        row["market"].update(open_ts_ms=NOW, close_ts_ms=NOW + 1500)
    assert final["market"]["observed_at_ms"] >= NOW + 1500
    result = replay(data, exact())
    assert reasons(result)[0] == ("refused", "not_open")
    assert statuses(result)[1:] == ["waiting", "filled", "settled"]
    assert recording_preview(data)["book_count"] == 2
