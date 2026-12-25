"""Opt-in queue and wire-latency sensitivity use observed post-intent depth only."""

import json
from decimal import ROUND_DOWN, ROUND_UP, Context, Decimal, localcontext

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


def ladder(frame, *, bids=(("0.40", "10"),), asks=(("0.50", "10"),)):
    """Set a Kalshi book, best levels first. Its NO depth mirrors YES depth, as a recording requires."""

    def rows(levels, mirror=False):
        return [{"price": str(1 - Decimal(p)) if mirror else p, "quantity": q} for p, q in levels]

    frame["book"].update(yes_bids=rows(bids), yes_asks=rows(asks), no_bids=rows(asks, True), no_asks=rows(bids, True))
    return frame


def outcomes(result):
    return [(event["status"], event["reason"], event.get("order")) for event in result["events"]]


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


def test_a_delayed_order_never_takes_more_or_better_depth_than_the_first_later_book():
    # The default replay fills one contract at the first later book. The arrival book shows more, and cheaper.
    first = ladder(observation(NOW + 1000), asks=(("0.50", "1"),))
    arrival = ladder(observation(NOW + 2000), asks=(("0.48", "5"), ("0.50", "10")))
    data = recording(observation(NOW), first, arrival)
    plain = replay(data, exact())["events"][1]["order"]
    assert plain["filled"] == "1"
    delayed = replay(data, exact(), execution=assumptions(latency=1500))
    assert [event["status"] for event in delayed["events"]] == ["waiting", "waiting", "partial"]
    assert delayed["events"][2]["order"] == plain


@pytest.mark.parametrize(
    ("bids", "asks", "reason"),
    [
        ((("0.50", "10"),), (("0.50", "10"),), "invalid_book"),
        ((("0.40", "10"),), (("0.495", "1"), ("0.50", "10")), "off_grid_depth"),
    ],
)
def test_a_delay_never_skips_a_book_the_default_replay_refuses(bids, asks, reason):
    data = recording(observation(NOW), ladder(observation(NOW + 1000), bids=bids, asks=asks), observation(NOW + 2000))
    assert outcomes(replay(data, exact()))[1] == ("refused", reason, None)
    delayed = replay(data, exact(), execution=assumptions(latency=1500))
    assert outcomes(delayed)[1:] == [("waiting", "awaiting_simulated_latency", None), ("refused", reason, None)]
    assert delayed["account"]["orders"] == []


def coarser_grid(frames):
    frames[1]["market"]["price_grid"]["bands"][0]["step"] = "0.0400"


def larger_minimum(frames):
    frames[1]["market"]["quantity_rule"] = {"step": "5", "minimum": "5"}


def older_observation_after_a_pause(frames):
    paused = observation(NOW + 500)
    paused["market"].update(lifecycle="paused", provider_status="inactive")
    frames[1]["market"]["observed_at_ms"] = NOW + 400
    frames.insert(1, paused)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (coarser_grid, "off_grid_limit"),
        (larger_minimum, "invalid_quantity"),
        (older_observation_after_a_pause, "market_observation_superseded"),
    ],
)
def test_a_delay_never_passes_a_ledger_check_the_default_replay_fails(change, reason):
    # The first later book's market refuses the order. The arrival book's market alone would accept it.
    frames = [observation(NOW), observation(NOW + 1000), observation(NOW + 2000)]
    change(frames)
    data = recording(*frames)
    assert ("refused", reason, None) in outcomes(replay(data, strategy()))
    delayed = replay(data, strategy(), execution=assumptions(latency=1500))
    assert outcomes(delayed)[-2:] == [("waiting", "awaiting_simulated_latency", None), ("refused", reason, None)]
    assert delayed["account"]["orders"] == []


def off_grid_ask_within_the_limit(frames):
    ladder(frames[1], asks=(("0.495", "1"), ("0.50", "10")))


def two_asks_within_the_limit(frames):
    ladder(frames[1], asks=(("0.49", "1"), ("0.50", "10")))


@pytest.mark.parametrize(("change", "reason"), [(coarser_grid, "off_grid_limit"), (larger_minimum, "invalid_quantity")])
@pytest.mark.parametrize(
    ("book", "config", "options"),
    [
        (None, strategy(), assumptions("1")),
        (None, strategy(), assumptions("1", 1500)),
        (off_grid_ask_within_the_limit, strategy(), assumptions("0", 1500)),
        # This balance affords one level at 0.50, so the default replay's reserve for two levels fails too.
        (two_asks_within_the_limit, strategy(capital="1.180099", quantity="100"), assumptions("1")),
    ],
)
def test_a_decision_both_replays_refuse_keeps_the_default_replays_reason(change, reason, book, config, options):
    # The first later book's market refuses the order. Removed depth and the cash reserve must not answer first.
    frames = [observation(NOW), observation(NOW + 1000), observation(NOW + 2000)]
    change(frames)
    if book:
        book(frames)
    data = recording(*frames)
    plain = [event for event in outcomes(replay(data, config)) if event[0] == "refused"]
    assert plain == [("refused", reason, None)]
    queued = replay(data, config, execution=options)
    assert [event for event in outcomes(queued) if event[0] == "refused"] == plain
    assert queued["account"]["orders"] == []


def test_an_off_grid_level_refuses_a_delayed_order_only_where_the_default_match_reaches_it():
    # The default replay fills both contracts at 0.48 and never reaches the off-grid 0.495 level.
    first = ladder(observation(NOW + 1000), asks=(("0.48", "10"), ("0.495", "1")))
    arrival = ladder(observation(NOW + 2000), asks=(("0.48", "10"),))
    data = recording(observation(NOW), first, arrival)
    event = replay(data, exact())["events"][1]
    plain = event["order"]
    assert (event["status"], plain["filled"]) == ("filled", "2")
    delayed = replay(data, exact(), execution=assumptions(latency=1500))
    assert [event["status"] for event in delayed["events"]] == ["waiting", "waiting", "filled"]
    assert delayed["events"][2]["order"] == plain
    # With nine contracts ahead, the order reaches that level, and the ledger refuses it there.
    queued = replay(data, exact(), execution=assumptions("9", 1500))
    assert outcomes(queued)[1:] == [
        ("waiting", "awaiting_simulated_latency", None),
        ("refused", "off_grid_depth", None),
    ]
    assert queued["account"]["orders"] == []


def test_a_queue_refusal_drops_the_decision_like_the_default_replay():
    spoiled = ladder(observation(NOW + 1000), asks=(("0.495", "1"), ("0.50", "10")))
    data = recording(observation(NOW), spoiled, observation(NOW + 2000))
    plain = replay(data, exact())
    assert outcomes(plain)[1:] == [("refused", "off_grid_depth", None), ("waiting", "awaiting_post_intent_book", None)]
    queued = replay(data, exact(), execution=assumptions("1"))
    assert outcomes(queued) == outcomes(plain) and queued["account"]["orders"] == []


def test_competition_never_relaxes_the_cash_reserve_of_the_default_replay():
    # This balance buys 2.28 contracts at 0.50 in one fill. A second level at or below 0.50 needs a larger reserve.
    config = strategy(capital="1.180099", quantity="100")
    data = recording(observation(NOW), ladder(observation(NOW + 1000), asks=(("0.49", "1"), ("0.50", "10"))))
    assert outcomes(replay(data, config))[1] == ("refused", "insufficient_available_cash", None)
    queued = replay(data, config, execution=assumptions("1"))
    assert outcomes(queued)[1] == ("refused", "insufficient_available_cash", None)
    assert queued["account"]["orders"] == []


def test_a_cash_refusal_keeps_its_reason_when_competition_sends_the_order_to_an_off_grid_level():
    # The default replay fills at 0.48 alone, but its reserve for both levels within the limit fails.
    # One contract ahead would send the rest on to the off-grid 0.495 level. The reserve check answers first.
    config = strategy(capital="1.180099", quantity="100")
    data = recording(observation(NOW), ladder(observation(NOW + 1000), asks=(("0.48", "3"), ("0.495", "5"))))
    assert outcomes(replay(data, config))[1] == ("refused", "insufficient_available_cash", None)
    queued = replay(data, config, execution=assumptions("1"))
    assert outcomes(queued)[1] == ("refused", "insufficient_available_cash", None)
    assert queued["account"]["orders"] == []


def test_latency_past_the_market_close_never_fills():
    # The recording's last observation is settled, so the delayed order arrives too late.
    delayed = replay(tape(), exact(), execution=assumptions(latency=1500))
    assert [event["status"] for event in delayed["events"]] == ["waiting", "waiting", "refused"]
    assert delayed["account"]["orders"] == [] and not delayed["pending_at_end"]


def test_queue_replay_ignores_the_callers_decimal_rounding():
    data, pack, options = tape(), exact(), assumptions("9.25", 1000)
    expected = replay(data, pack, execution=options)
    assert expected["events"][1]["order"]["filled"] == "0.75"
    for rounding in (ROUND_DOWN, ROUND_UP):
        with localcontext(Context(prec=28, rounding=rounding, Emin=0)):
            assert replay(data, pack, execution=options) == expected


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_queue_uses_native_no_depth_and_never_expands_the_limit(workstation, tmp_path, provider):
    _, _, venues = workstation
    market = events.config(provider)["market_id"]
    data = capture(tmp_path, provider, market, venues)
    data["observations"] += capture(tmp_path, provider, market, venues)["observations"]
    config = strategy(quantity="5", probability_yes="0.10")
    plain = replay(data, config)
    assert plain["events"][1]["order"]["filled"] == "5"
    zero = replay(data, config, execution=assumptions())
    assert (zero["events"], zero["account"]) == (plain["events"], plain["account"])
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

    assert post(None)[0] == 400
    for invalid in (
        {},
        assumptions(9),
        assumptions(None),
        assumptions("1.001"),
        assumptions("-1"),
        assumptions("-0"),
        assumptions("1e3"),
        assumptions("1000000.01"),
        assumptions("9" * 100_000),
        assumptions(latency=True),
        assumptions(latency=1000.0),
        assumptions(latency=60001),
        assumptions(latency=-1),
        {**assumptions(), "secret": "x"},
    ):
        status, _, reply = post(invalid)
        assert (status, reply["error"]["message"]) == (400, "Invalid execution scenario.")
    status, _, result = post(assumptions("9"))
    assert status == 200
    evidence = result["evidence"]
    body.update(
        recording_sha256=evidence["recording_sha256"],
        comparison={"scenario_sha256": evidence["scenario_sha256"], "rerun_index": 1},
    )
    assert post(assumptions("9"))[2]["event"] == result["events"][1]
    assert post(assumptions("8"))[0] == 400


def test_a_present_but_malformed_execution_scenario_is_named_in_the_refusal(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)

    def post(body):
        return call(app, PATH, headers, "POST", json.dumps(body).encode())

    for value in (None, [], [assumptions()], "9", 9, True):
        status, _, reply = post({"recording": tape(), "strategy": exact(), "execution": value})
        assert (status, reply["error"]["message"]) == (400, "Invalid execution scenario.")
    status, _, reply = post({"recording": tape(), "execution": assumptions()})
    assert (status, reply["error"]["message"]) == (400, "Supply a recording and strategy.")


def test_competition_cannot_hide_invalid_prices_on_the_execution_book():
    data = tape()
    book = data["observations"][1]["book"]
    book["yes_asks"].insert(0, {"price": "0.495", "quantity": "1"})
    book["no_bids"].insert(0, {"price": "0.505", "quantity": "1"})
    for options in ({}, {"execution": assumptions("1")}):
        result = replay(data, exact(), **options)
        assert result["events"][1]["reason"] == "off_grid_depth"
        assert result["account"]["orders"] == []
